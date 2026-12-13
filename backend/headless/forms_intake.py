"""Store form submissions delivered by the frontend's queue consumer.

The Worker has already verified Turnstile, validated the fields and sent
the notification email. This endpoint only authenticates the delivery
(HMAC over timestamp and body), validates the data again with the page's
own form and stores a normal Wagtail FormSubmission, once per submission id.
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
from django.utils.datastructures import MultiValueDict
from django.views.decorators.csrf import csrf_exempt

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
    if not isinstance(data, dict):
        raise ValueError("data must be an object")
    return submission_id, submitted_at, data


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

    page = FormPage.objects.live().filter(pk=page_id).first()
    if page is None:
        return error_response(404, "form_not_found", "No live form page with this id.")

    if FormIntake.objects.filter(submission_id=submission_id).exists():
        return json_response({"submission_id": str(submission_id), "status": "duplicate"})

    form = page.get_form(_form_input(data), page=page)
    if not form.is_valid():
        return error_response(
            400,
            "invalid_data",
            "The submission does not match the form.",
            fields=form.errors.get_json_data(),
        )

    try:
        with transaction.atomic():
            intake = FormIntake.objects.create(submission_id=submission_id, page=page)
            # Stored directly rather than through process_form_submission(),
            # which would email the notification a second time.
            submission = page.get_submission_class().objects.create(
                form_data=form.cleaned_data, page=page
            )
            # submit_time is auto_now_add; record when the visitor actually submitted.
            type(submission).objects.filter(pk=submission.pk).update(submit_time=submitted_at)
            intake.form_submission = submission
            intake.save(update_fields=["form_submission"])
    except IntegrityError:
        # A concurrent delivery of the same submission won the race.
        return json_response({"submission_id": str(submission_id), "status": "duplicate"})

    return json_response({"submission_id": str(submission_id), "status": "stored"}, status=201)
