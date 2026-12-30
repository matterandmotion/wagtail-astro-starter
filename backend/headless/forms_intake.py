"""Store form submissions delivered by the frontend's queue consumer.

The Worker has already verified Turnstile, validated the fields against the
form as it was built, queued the submission and told the visitor it
succeeded. It sends the notification email after that, best effort, so the
email may arrive before or after this delivery. This endpoint authenticates
the delivery (HMAC over timestamp and body) and stores it, once per
submission id, as a normal Wagtail FormSubmission validated by the page's
own form.

A signed, well-formed submission is never refused: the form may have changed
or been unpublished since the build, or the submission may have waited in
the queue while the backend slept. Such submissions are stored with the data
as received and flagged for review (FormIntake.review_reason), including
those for a form page that no longer exists. Only a bad signature (401) or a
malformed payload (400) is turned away.
"""

import hashlib
import hmac
import json
import logging
import time
import uuid
from datetime import datetime

from django.conf import settings
from django.core.exceptions import RequestDataTooBig
from django.db import IntegrityError, transaction
from django.db.models.signals import pre_delete
from django.dispatch import receiver
from django.utils.datastructures import MultiValueDict
from django.views.decorators.csrf import csrf_exempt
from wagtail.contrib.forms.models import FormSubmission

from pages.models import FormPage

from .api.responses import api_view, error_response, json_response
from .models import FormIntake

logger = logging.getLogger(__name__)

MAX_CLOCK_SKEW_SECONDS = 300


def signature_for(secret: str, timestamp: str, body: bytes) -> str:
    digest = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256)
    return "sha256=" + digest.hexdigest()


def _authentic(request, body: bytes) -> bool:
    secret = settings.FORMS_SIGNING_SECRET
    if not secret:
        logger.error("FORMS_SIGNING_SECRET is not set; refusing form submissions")
        return False
    timestamp = request.headers.get("X-Headless-Timestamp", "")
    signature = request.headers.get("X-Headless-Signature", "")
    if not timestamp.isdigit() or not hmac.compare_digest(
        signature.encode(), signature_for(secret, timestamp, body).encode()
    ):
        return False
    return abs(time.time() - int(timestamp)) <= MAX_CLOCK_SKEW_SECONDS


def _form_input(data: dict) -> MultiValueDict:
    """Shape JSON field values the way a browser would post them to the form."""
    values = MultiValueDict()
    for name, value in data.items():
        if value is None or value is False:
            continue
        if isinstance(value, list):
            values.setlist(name, [str(item) for item in value])
        elif value is True:
            values[name] = "on"
        else:
            values[name] = str(value)
    return values


def _parse_payload(body: bytes):
    """Return (submission_id, submitted_at, data) or raise ValueError."""
    payload = json.loads(body)
    if not isinstance(payload, dict):
        raise ValueError("payload must be an object")
    submission_id = uuid.UUID(str(payload["submission_id"]))
    submitted_at = datetime.fromisoformat(str(payload["submitted_at"]))
    if submitted_at.tzinfo is None:
        raise ValueError("submitted_at needs a timezone")
    data = payload["data"]
    if not isinstance(data, dict) or not all(map(_is_field_value, data.values())):
        raise ValueError("data must map field names to field values")
    return submission_id, submitted_at, _without_nul(data)


def _without_nul(value):
    """Drop NUL characters, which PostgreSQL cannot store in text or JSON.

    The Worker refuses them as Django's forms do, so they can only come from
    a client that bypassed it; the rest of the submission is kept.
    """
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, list):
        return [_without_nul(item) for item in value]
    if isinstance(value, dict):
        return {_without_nul(key): _without_nul(item) for key, item in value.items()}
    return value


def _is_field_value(value) -> bool:
    """What the frontend sends for a field: text, a checkbox, or a list of choices."""
    if isinstance(value, list):
        return all(isinstance(item, str) for item in value)
    return value is None or isinstance(value, (str, bool, int, float))


@csrf_exempt
@api_view(methods=("POST",), auth=False)
def form_submission(request, page_id: int):
    try:
        body = request.body
    except RequestDataTooBig:
        return error_response(400, "too_large", "The submission is too large.")
    if not _authentic(request, body):
        return error_response(401, "bad_signature", "Invalid signature or stale timestamp.")
    try:
        submission_id, submitted_at, data = _parse_payload(body)
    except ValueError, KeyError, TypeError:
        return error_response(400, "invalid_payload", "The submission payload is malformed.")

    duplicate = {"submission_id": str(submission_id), "status": "duplicate"}
    if _already_stored(submission_id):
        return json_response(duplicate)

    try:
        with transaction.atomic():
            intake = _store(submission_id, submitted_at, data, page_id)
    except IntegrityError:
        # A concurrent delivery of the same submission won the race. Anything
        # else (the form page deleted meanwhile, which PostgreSQL reports at
        # commit) is an error, so the consumer delivers it again later.
        if _already_stored(submission_id):
            return json_response(duplicate)
        raise

    return json_response(
        {
            "submission_id": str(submission_id),
            "status": "stored",
            "review": intake.review_reason or None,
        },
        status=201,
    )


def _already_stored(submission_id) -> bool:
    return FormIntake.objects.filter(submission_id=submission_id).exists()


def _store(submission_id, submitted_at, data: dict, page_id: int) -> FormIntake:
    intake = FormIntake(submission_id=submission_id, form_id=page_id, submitted_at=submitted_at)
    page = FormPage.objects.filter(pk=page_id).first()
    if page is None:
        # Nothing to attach a Wagtail submission to: the intake keeps the data.
        intake.review_reason = FormIntake.ReviewReason.FORM_MISSING
        intake.data = data
        intake.save(force_insert=True)
        logger.warning("Stored submission %s for missing form page %s", submission_id, page_id)
        return intake

    form = page.get_form(_form_input(data), page=page)
    if form.is_valid():
        form_data = form.cleaned_data
        if not page.live:
            intake.review_reason = FormIntake.ReviewReason.FORM_NOT_LIVE
    else:
        form_data = data
        intake.review_reason = FormIntake.ReviewReason.INVALID_DATA
        intake.errors = form.errors.get_json_data()
    if intake.review_reason:
        intake.data = data
        logger.warning("Stored submission %s for review (%s)", submission_id, intake.review_reason)
    intake.page = page
    # An insert, so a concurrent delivery of the same submission fails here.
    intake.save(force_insert=True)
    # Stored directly rather than through process_form_submission(), which
    # would email the notification a second time.
    submission = page.get_submission_class().objects.create(form_data=form_data, page=page)
    # submit_time is auto_now_add; record when the visitor actually submitted.
    type(submission).objects.filter(pk=submission.pk).update(submit_time=submitted_at)
    intake.form_submission = submission
    intake.save(update_fields=["form_submission"])
    return intake


@receiver(pre_delete, sender=FormSubmission, dispatch_uid="headless_forget_submission_data")
def forget_submission_data(sender, instance, **kwargs):
    # Before the delete, while the intake still links to the submission.
    FormIntake.forget_submission_data(instance.pk)
