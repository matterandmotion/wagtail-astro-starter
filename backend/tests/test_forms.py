import json
import time
import uuid

import pytest
from django.core import mail
from django.test import Client
from wagtail.contrib.forms.models import FormSubmission

from headless.forms_intake import signature_for
from headless.models import FormIntake
from pages.models import FormField, FormPage

from .conftest import add_page

pytestmark = pytest.mark.django_db

SECRET = "test-forms-signing-secret"


@pytest.fixture
def form_page(home):
    page = FormPage(title="Contact", slug="contact", to_address="hello@example.com")
    page.form_fields = [
        FormField(label="Your name", field_type="singleline", required=True),
        FormField(label="Email", field_type="email", required=True),
        FormField(
            label="Topics", field_type="checkboxes", choices="Projects\nCareers", required=False
        ),
        FormField(label="Newsletter", field_type="checkbox", required=False),
    ]
    return add_page(home, page)


def payload(**overrides):
    body = {
        "submission_id": str(uuid.uuid4()),
        "submitted_at": "2026-12-14T09:30:00Z",
        "data": {"your_name": "Sam", "email": "sam@example.com"},
    }
    body.update(overrides)
    return body


def post(page, body, *, secret=SECRET, timestamp=None, signature=None):
    raw = json.dumps(body).encode() if not isinstance(body, bytes) else body
    timestamp = str(int(time.time())) if timestamp is None else timestamp
    headers = {
        "X-Headless-Timestamp": timestamp,
        "X-Headless-Signature": signature or signature_for(secret, timestamp, raw),
    }
    return Client().post(
        f"/api/headless/v1/forms/{page.pk}/submissions",
        data=raw,
        content_type="application/json",
        headers=headers,
    )


def test_stores_a_valid_submission_without_sending_email(form_page):
    body = payload(
        data={
            "your_name": "Sam",
            "email": "sam@example.com",
            "topics": ["Projects", "Careers"],
            "newsletter": True,
        }
    )
    response = post(form_page, body)

    assert response.status_code == 201
    assert response.json() == {"submission_id": body["submission_id"], "status": "stored"}
    submission = FormSubmission.objects.get(page=form_page)
    assert submission.form_data == {
        "your_name": "Sam",
        "email": "sam@example.com",
        "topics": ["Projects", "Careers"],
        "newsletter": True,
    }
    assert submission.submit_time.isoformat() == "2026-12-14T09:30:00+00:00"
    intake = FormIntake.objects.get()
    assert str(intake.submission_id) == body["submission_id"]
    assert intake.form_submission == submission
    assert mail.outbox == []


def test_redelivery_is_acknowledged_once(form_page):
    body = payload()
    assert post(form_page, body).status_code == 201
    response = post(form_page, body)
    assert response.status_code == 200
    assert response.json() == {"submission_id": body["submission_id"], "status": "duplicate"}
    assert FormSubmission.objects.count() == 1


def test_bad_signature_is_rejected(form_page):
    response = post(form_page, payload(), secret="wrong-secret")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "bad_signature"
    assert not FormSubmission.objects.exists()


class TestSharedSignatureVector:
    """The same vector is asserted by the frontend's signer, so both sides agree byte for byte."""

    SECRET = "test-secret"
    TIMESTAMP = "1765700000"
    BODY = (
        b'{"submission_id":"00000000-0000-4000-8000-000000000000",'
        b'"submitted_at":"2026-12-14T10:00:00Z","data":{"email":"a@example.com"}}'
    )
    SIGNATURE = "sha256=b2e7e07e584adab6caf850fbfa312b86decfaef25d41cc7118b11ee2317d9c08"

    @pytest.fixture
    def email_form(self, home, settings, monkeypatch):
        settings.FORMS_SIGNING_SECRET = self.SECRET
        # The vector's timestamp is fixed, so pin the clock next to it.
        monkeypatch.setattr("headless.forms_intake.time.time", lambda: int(self.TIMESTAMP) + 5)
        page = FormPage(title="Newsletter", slug="newsletter")
        page.form_fields = [FormField(label="Email", field_type="email", required=True)]
        return add_page(home, page)

    def test_signature_matches_the_vector(self):
        assert signature_for(self.SECRET, self.TIMESTAMP, self.BODY) == self.SIGNATURE

    def test_the_endpoint_accepts_the_vector(self, email_form):
        response = post(email_form, self.BODY, timestamp=self.TIMESTAMP, signature=self.SIGNATURE)
        assert response.status_code == 201

    def test_the_endpoint_rejects_a_one_byte_change(self, email_form):
        changed = self.BODY.replace(b"a@example.com", b"b@example.com")
        assert len(changed) == len(self.BODY)
        response = post(email_form, changed, timestamp=self.TIMESTAMP, signature=self.SIGNATURE)
        assert response.status_code == 401


def test_tampered_body_is_rejected(form_page):
    body = payload()
    timestamp = str(int(time.time()))
    signature = signature_for(SECRET, timestamp, json.dumps(body).encode())
    body["data"]["your_name"] = "Mallory"
    assert post(form_page, body, timestamp=timestamp, signature=signature).status_code == 401


@pytest.mark.parametrize("age", [301, -301])
def test_stale_or_future_timestamp_is_rejected(form_page, age):
    response = post(form_page, payload(), timestamp=str(int(time.time()) - age))
    assert response.status_code == 401


def test_malformed_timestamp_is_rejected(form_page):
    assert post(form_page, payload(), timestamp="soon").status_code == 401


def test_everything_is_rejected_when_no_secret_is_configured(form_page, settings):
    settings.FORMS_SIGNING_SECRET = ""
    assert post(form_page, payload(), secret="").status_code == 401


def test_invalid_data_lists_the_fields(form_page):
    response = post(form_page, payload(data={"your_name": "", "email": "not-an-email"}))
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "invalid_data"
    assert set(error["fields"]) == {"your_name", "email"}
    assert not FormSubmission.objects.exists()
    assert not FormIntake.objects.exists()


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[]",
        json.dumps({"submitted_at": "2026-12-14T09:30:00Z", "data": {}}).encode(),
        json.dumps(payload(submission_id="not-a-uuid")).encode(),
        json.dumps(payload(submitted_at="yesterday")).encode(),
        json.dumps(payload(data=["a"])).encode(),
    ],
)
def test_malformed_payloads_are_rejected(form_page, body):
    response = post(form_page, body)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_payload"


def test_unknown_or_unpublished_form(form_page):
    other = FormPage.objects.get(pk=form_page.pk)
    assert post(other, payload()).status_code == 201
    form_page.unpublish()
    assert post(form_page, payload()).status_code == 404


def test_only_post_is_allowed(form_page):
    response = Client().get(f"/api/headless/v1/forms/{form_page.pk}/submissions")
    assert response.status_code == 405
