import json
import time
import uuid

import pytest
from django.core import mail
from django.db import IntegrityError
from django.test import Client
from wagtail.contrib.forms.models import FormSubmission
from wagtail.test.utils.form_data import inline_formset, nested_form_data, rich_text

from headless import forms_intake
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


def signed_headers(raw, *, secret=SECRET, timestamp=None, signature=None):
    timestamp = str(int(time.time())) if timestamp is None else timestamp
    return {
        "X-Headless-Timestamp": timestamp,
        "X-Headless-Signature": signature or signature_for(secret, timestamp, raw),
    }


def post(page, body, *, secret=SECRET, timestamp=None, signature=None):
    raw = json.dumps(body).encode() if not isinstance(body, bytes) else body
    headers = signed_headers(raw, secret=secret, timestamp=timestamp, signature=signature)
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
    assert response.json() == {
        "submission_id": body["submission_id"],
        "status": "stored",
        "review": None,
    }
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
    assert (intake.review_reason, intake.data, intake.form_id) == ("", None, form_page.pk)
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


class TestSubmissionsTheFormNoLongerAccepts:
    """The visitor was told it worked: these are stored and flagged, never refused."""

    def test_data_the_form_now_rejects_is_stored_as_received(self, form_page):
        # As if a field became required after the build the visitor used.
        data = {"your_name": "", "email": "not-an-email", "newsletter": False}
        response = post(form_page, payload(data=data))

        assert response.status_code == 201
        assert response.json()["review"] == "invalid_data"
        intake = FormIntake.objects.get()
        assert intake.data == data
        assert set(intake.errors) == {"your_name", "email"}
        assert intake.form_submission.form_data == data
        assert list(FormIntake.to_review()) == [intake]

    def test_unpublished_form(self, form_page):
        form_page.unpublish()
        response = post(form_page, payload())

        assert response.status_code == 201
        assert response.json()["review"] == "form_not_live"
        intake = FormIntake.objects.get()
        assert intake.form_submission.page_id == form_page.pk
        assert intake.data == payload()["data"]

    def test_deleted_form(self, form_page):
        page_id = form_page.pk
        form_page.delete()
        body = payload()
        response = Client().post(
            f"/api/headless/v1/forms/{page_id}/submissions",
            data=json.dumps(body),
            content_type="application/json",
            headers=signed_headers(json.dumps(body).encode()),
        )

        assert response.status_code == 201
        assert response.json()["review"] == "form_missing"
        intake = FormIntake.objects.get()
        assert (intake.page, intake.form_id, intake.form_submission) == (None, page_id, None)
        assert intake.data == body["data"]
        assert intake.submitted_at.isoformat() == "2026-12-14T09:30:00+00:00"

    def test_deleting_the_form_keeps_the_record(self, form_page):
        post(form_page, payload())
        form_page.delete()
        intake = FormIntake.objects.get()
        assert (intake.page, intake.form_id) == (None, form_page.pk)

    def test_a_redelivery_of_a_flagged_submission_is_a_duplicate(self, form_page):
        body = payload(data={"your_name": ""})
        assert post(form_page, body).status_code == 201
        assert post(form_page, body).json()["status"] == "duplicate"
        assert FormSubmission.objects.count() == 1

    def test_deleting_the_submission_deletes_the_flagged_copy(self, form_page):
        # An editor erasing a visitor's data must not leave a hidden copy behind.
        post(form_page, payload(data={"your_name": ""}))
        FormSubmission.objects.get().delete()
        intake = FormIntake.objects.get()
        assert (intake.data, intake.errors, intake.form_submission) == (None, None, None)
        assert intake.reviewed_at is not None
        assert intake.review_reason == "invalid_data"

    def test_deleting_the_form_deletes_the_flagged_copies(self, form_page):
        form_page.unpublish()
        post(form_page, payload())
        form_page.delete()  # Wagtail deletes the page's submissions with it
        intake = FormIntake.objects.get()
        assert (intake.data, intake.form_id) == (None, form_page.pk)


class TestNulCharacters:
    """PostgreSQL cannot store NUL in text or JSON; a submission with one is still stored."""

    def test_nul_is_dropped_before_the_form_validates(self, form_page):
        data = {"your_name": "Sa\u0000m", "email": "sam@example.com", "topics": ["Pro\u0000jects"]}
        response = post(form_page, payload(data=data))
        assert response.status_code == 201
        assert response.json()["review"] is None
        assert FormSubmission.objects.get().form_data["your_name"] == "Sam"
        assert FormSubmission.objects.get().form_data["topics"] == ["Projects"]

    def test_a_flagged_submission_is_stored_without_nul(self, form_page):
        data = {"your_name": "", "email": "not\u0000an-email", "no\u0000te": "x"}
        response = post(form_page, payload(data=data))
        assert response.status_code == 201
        assert response.json()["review"] == "invalid_data"
        intake = FormIntake.objects.get()
        assert intake.data == {"your_name": "", "email": "notan-email", "note": "x"}


def raise_integrity_error(*args, **kwargs):
    raise IntegrityError("insert or update violates a constraint")


def test_a_concurrent_delivery_of_the_same_submission_is_a_duplicate(form_page, monkeypatch):
    # The other delivery stored it between the first check and this insert.
    stored = iter([False, True])
    monkeypatch.setattr(forms_intake, "_already_stored", lambda submission_id: next(stored))
    monkeypatch.setattr(forms_intake, "_store", raise_integrity_error)
    response = post(form_page, payload())
    assert response.status_code == 200
    assert response.json()["status"] == "duplicate"


def test_any_other_integrity_error_is_retried(form_page, monkeypatch):
    # Say the form page was deleted mid-request (PostgreSQL checks the foreign
    # key at commit): acknowledging it as a duplicate would lose it.
    monkeypatch.setattr(forms_intake, "_store", raise_integrity_error)
    response = post(form_page, payload())
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "server_error"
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
        json.dumps(payload(data={"name": {"first": "Sam"}})).encode(),
        json.dumps(payload(data={"topics": [1, 2]})).encode(),
    ],
)
def test_malformed_payloads_are_rejected(form_page, body):
    response = post(form_page, body)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_payload"


def test_only_post_is_allowed(form_page):
    response = Client().get(f"/api/headless/v1/forms/{form_page.pk}/submissions")
    assert response.status_code == 405


class TestFormPageAdmin:
    """The admin refuses a form the website could not render or notify about."""

    @staticmethod
    def form_data(fields, *, action="action-publish", to_address="hello@example.com"):
        return nested_form_data(
            {
                "title": "Contact",
                "slug": "contact",
                "intro": rich_text(""),
                "thank_you": rich_text(""),
                "submit_label": "Send",
                "to_address": to_address,
                "subject": "",
                "form_fields": inline_formset(fields, min=1),
                action: "1",
            }
        )

    @staticmethod
    def field(label):
        return {"label": label, "field_type": "singleline", "required": "on", "help_text": ""}

    def add(self, admin_client, home, data):
        return admin_client.post(f"/admin/pages/add/pages/formpage/{home.pk}/", data)

    def test_a_form_without_fields_cannot_be_published(self, home, admin_client):
        response = self.add(admin_client, home, self.form_data([]))
        assert response.status_code == 200
        assert not FormPage.objects.exists()

    def test_a_draft_may_have_no_fields_yet(self, home, admin_client):
        response = self.add(admin_client, home, self.form_data([], action="action-save"))
        assert response.status_code == 302
        assert FormPage.objects.get().live is False

    def test_a_form_with_a_field_is_published(self, home, admin_client):
        response = self.add(admin_client, home, self.form_data([self.field("Your name")]))
        assert response.status_code == 302
        assert FormPage.objects.get().live is True

    def test_a_label_must_give_the_field_a_name(self, home, admin_client):
        response = self.add(admin_client, home, self.form_data([self.field("???")]))
        assert response.status_code == 200
        assert "the label also names the field" in response.content.decode()

    def test_notification_addresses_must_be_deliverable(self, home, admin_client):
        data = self.form_data([self.field("Name")], to_address="ops@[192.0.2.1]")
        response = self.add(admin_client, home, data)
        assert response.status_code == 200
        assert not FormPage.objects.exists()

    def test_international_notification_addresses_are_accepted(self, home, admin_client):
        data = self.form_data([self.field("Name")], to_address="info@bücher.de")
        assert self.add(admin_client, home, data).status_code == 302


class TestReviewAdmin:
    URL = "/admin/form-submissions-to-review/"

    @pytest.fixture
    def flagged(self, form_page):
        post(form_page, payload(data={"your_name": ""}))
        return FormIntake.objects.get()

    def test_lists_submissions_to_review(self, flagged, admin_client):
        response = admin_client.get(self.URL)
        assert response.status_code == 200
        assert list(response.context["intakes"]) == [flagged]
        assert "Does not match the form as it is now" in response.content.decode()

    def test_mark_reviewed(self, flagged, admin_client):
        response = admin_client.post(f"{self.URL}{flagged.submission_id}/reviewed/")
        assert response.status_code == 302
        flagged.refresh_from_db()
        assert flagged.reviewed_at is not None
        assert flagged.reviewed_by.is_superuser
        assert not FormIntake.to_review().exists()
        # The copy of the visitor's data goes; the id stays for idempotency.
        assert (flagged.data, flagged.errors) == (None, None)
        assert flagged.form_submission is not None

    def test_the_dashboard_says_how_many_need_a_look(self, flagged, admin_client):
        content = admin_client.get("/admin/").content.decode()
        assert "1 form submission" in content
        assert self.URL in content

    def test_needs_permission(self, flagged, client, django_user_model):
        from django.contrib.auth.models import Permission

        editor = django_user_model.objects.create_user(email="editor@example.com", password="pw")
        editor.user_permissions.add(Permission.objects.get(codename="access_admin"))
        client.force_login(editor)
        assert client.get(self.URL).status_code == 302  # Wagtail's permission-denied redirect
        response = client.post(f"{self.URL}{flagged.submission_id}/reviewed/")
        assert response.status_code == 302
        flagged.refresh_from_db()
        assert flagged.reviewed_at is None
        assert self.URL not in client.get("/admin/").content.decode()


class TestUnusableNotificationAddresses:
    """An address the website leaves out means lost leads: every editor sees it."""

    @pytest.fixture
    def broken(self, form_page):
        # Stored without the admin's validation (an import, a script).
        FormPage.objects.filter(pk=form_page.pk).update(
            to_address="ops@[192.0.2.1], hello@example.com"
        )
        return form_page

    def test_the_dashboard_lists_them(self, broken, admin_client):
        content = admin_client.get("/admin/").content.decode()
        assert "Some form notifications cannot be sent." in content
        assert "ops@[192.0.2.1]" in content
        assert f"/admin/pages/{broken.pk}/edit/" in content

    def test_the_deployments_page_lists_them(self, broken, admin_client):
        response = admin_client.get("/admin/deployments/")
        assert response.context["unusable_addresses"] == [(broken, ["ops@[192.0.2.1]"])]

    def test_nothing_is_shown_when_every_address_works(self, form_page, admin_client):
        assert "Some form notifications" not in admin_client.get("/admin/").content.decode()
