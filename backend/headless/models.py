import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q, Value
from django.db.models.functions import Coalesce
from django.utils import timezone


class Snapshot(models.Model):
    """The stored, serialized form of one thing the frontend fetches.

    One row per live routable page (`page:{pk}`) plus one row each for
    `globals` and `redirects`. The manifest is built from these rows alone,
    so it stays cheap however large the site is.
    """

    class Kind(models.TextChoices):
        ENTRY = "entry", "Entry"
        GLOBALS = "globals", "Globals"
        REDIRECTS = "redirects", "Redirects"

    key = models.CharField(max_length=64, unique=True)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    content_type = models.CharField(max_length=100, blank=True)
    path = models.TextField(blank=True)
    payload = models.JSONField()
    hash = models.CharField(max_length=64)
    # Keys of other entries whose payload embeds this one (e.g. an article's
    # index page). Stored so they can still be found after this entry is gone.
    embedded_in = models.JSONField(default=list)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["kind", "path"])]

    def __str__(self):
        return self.key


class DirtyKey(models.Model):
    """A snapshot key that must be regenerated before the next manifest.

    Every mark gets a fresh token, so a key marked again while it is being
    regenerated stays dirty and is processed once more.

    A key that cannot be serialized stays dirty, so every drain, and with it
    every manifest, fails on it. The failure is kept on the row for the admin
    (`failing_since`, `error`) and goes with it: the row is deleted once the
    key serializes or no longer needs to (its page was unpublished, say).
    """

    key = models.CharField(max_length=64, unique=True)
    token = models.UUIDField(default=uuid.uuid4)
    marked_at = models.DateTimeField(auto_now=True)
    # When serializing this key first failed, and the latest error ("Class: message").
    failing_since = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True, default="", db_default="")

    def __str__(self):
        return self.key


class ChangedPath(models.Model):
    """A site path whose entry was added, changed or removed, not yet handed to a deployment.

    Recorded together with the snapshot change. The next deployment takes
    every recorded path, and announces them through IndexNow once its build
    has succeeded and the change is public.
    """

    path = models.TextField(unique=True)

    def __str__(self):
        return self.path


class HeadlessState(models.Model):
    """Singleton holding the counter behind the manifest's `full_rebuild_token`."""

    full_rebuild_counter = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = "headless state"

    def __str__(self):
        return f"Full rebuild counter {self.full_rebuild_counter}"

    @classmethod
    def load(cls) -> HeadlessState:
        state, _ = cls.objects.get_or_create(pk=1)
        return state


class Deployment(models.Model):
    """One request to rebuild and deploy the frontend through the Cloudflare deploy hook."""

    class Status(models.TextChoices):
        SCHEDULED = "scheduled", "Scheduled"
        TRIGGERING = "triggering", "Triggering"
        RETRYING = "retrying", "Waiting to retry"
        SUPERSEDED = "superseded", "Included in a newer deployment"
        SKIPPED = "skipped", "Skipped (no deploy hook configured)"
        DEDUPLICATED = "deduplicated", "Merged into a queued build"
        QUEUED = "queued", "Queued"
        BUILDING = "building", "Building"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"
        ERROR = "error", "Could not trigger"

    # A build has been requested from Cloudflare and its outcome is still unknown.
    PENDING_STATUSES = (Status.QUEUED, Status.DEDUPLICATED, Status.BUILDING)
    # The website did not get the change: shown to editors on the dashboard.
    FAILED_STATUSES = (Status.FAILED, Status.ERROR)
    # Statuses that say how the website build went.
    OUTCOME_STATUSES = (Status.SUCCEEDED, Status.CANCELLED, *FAILED_STATUSES)

    reason = models.CharField(max_length=255)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.SCHEDULED)
    full_rebuild = models.BooleanField(default=False)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    requested_at = models.DateTimeField(auto_now_add=True)
    triggered_at = models.DateTimeField(null=True, blank=True)
    # Deploy hook calls made so far; failed calls are retried a few times.
    trigger_attempts = models.PositiveSmallIntegerField(default=0, db_default=0, editable=False)
    finished_at = models.DateTimeField(null=True, blank=True)
    build_uuid = models.UUIDField(null=True, blank=True)
    build_outcome = models.CharField(max_length=32, blank=True)
    message = models.TextField(blank=True)
    # Until then the task queue holds the next check of this build
    # (headless.builds.follow_deployment); the tick timer checks only the
    # builds nobody follows.
    followed_until = models.DateTimeField(null=True, blank=True, editable=False)
    # Paths of entries added, changed or removed since the previous deployment
    # was triggered; announced through IndexNow after a successful build.
    changed_paths = models.JSONField(default=list, blank=True)
    changes_announced = models.BooleanField(default=False)

    class Meta:
        ordering = ["-requested_at", "-pk"]
        constraints = [
            # Debounce: changes made while a build is scheduled join that build.
            models.UniqueConstraint(
                fields=["status"],
                condition=Q(status="scheduled"),
                name="headless_one_scheduled_deployment",
            )
        ]
        permissions = [("trigger_deployment", "Can trigger site rebuilds")]

    def __str__(self):
        return f"{self.get_status_display()}: {self.reason}"

    @property
    def is_finished(self) -> bool:
        return self.status not in (
            self.Status.SCHEDULED,
            self.Status.TRIGGERING,
            self.Status.RETRYING,
            *self.PENDING_STATUSES,
        )


class FormIntake(models.Model):
    """Records each delivered submission id so retried deliveries are stored once.

    The frontend validated a submission against the form as it was built, and
    the visitor saw it succeed. If the form has changed or gone by the time it
    arrives, it is stored anyway and flagged for review (`review_reason`), with
    the data as received; the admin lists those under Reports.
    """

    class ReviewReason(models.TextChoices):
        INVALID_DATA = "invalid_data", "Does not match the form as it is now"
        FORM_NOT_LIVE = "form_not_live", "The form page is not live"
        FORM_MISSING = "form_missing", "The form page no longer exists"

    submission_id = models.UUIDField(primary_key=True)
    # Null once the page is deleted, or when it was gone before the submission arrived.
    page = models.ForeignKey(
        "wagtailcore.Page", null=True, on_delete=models.SET_NULL, related_name="+"
    )
    # The page id the submission was made on, kept when the page is gone.
    form_id = models.PositiveIntegerField(null=True)
    # Kept when an editor deletes the submission, so a late retry does not resurrect it.
    form_submission = models.ForeignKey(
        "wagtailforms.FormSubmission",
        null=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    received_at = models.DateTimeField(auto_now_add=True)
    submitted_at = models.DateTimeField(null=True)
    review_reason = models.CharField(
        max_length=32, choices=ReviewReason.choices, blank=True, default="", db_default=""
    )
    # For flagged submissions: the data as received, and why the form rejected
    # it. Dropped once reviewed or when the Wagtail submission is deleted.
    data = models.JSONField(null=True, blank=True)
    errors = models.JSONField(null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    def __str__(self):
        return str(self.submission_id)

    @classmethod
    def to_review(cls):
        """Flagged submissions nobody has marked as reviewed yet."""
        return cls.objects.exclude(review_reason="").filter(reviewed_at__isnull=True)

    def mark_reviewed(self, user) -> None:
        """Record the review and drop the copy of the visitor's data.

        Kept beyond the review, the copy would outlive the Wagtail submission
        an editor deletes on request (the right to erasure). The submission id
        stays, so a late redelivery is still recognised as a duplicate.
        """
        self.reviewed_at = timezone.now()
        self.reviewed_by = user
        self.data = None
        self.errors = None
        self.save(update_fields=["reviewed_at", "reviewed_by", "data", "errors"])

    @classmethod
    def forget_submission_data(cls, form_submission_id: int) -> None:
        """The linked Wagtail submission is being deleted: drop the copy of its data too.

        A deleted submission needs no further review.
        """
        cls.objects.filter(form_submission_id=form_submission_id).update(
            data=None, errors=None, reviewed_at=Coalesce("reviewed_at", Value(timezone.now()))
        )
