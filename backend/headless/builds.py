"""Trigger frontend builds through the Cloudflare Workers Builds deploy hook.

A snapshot change schedules one deployment `BUILD_DEBOUNCE_SECONDS` ahead;
further changes join it until it fires. Cloudflare also merges hook calls
while an earlier build is still queued (`already_exists`). The deploy hook
URL carries its own credential; the build status API needs an API token
with Workers CI Read.
"""

import logging
import uuid
from datetime import datetime, timedelta

import requests
from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from .models import Deployment, HeadlessState

logger = logging.getLogger(__name__)

HTTP_TIMEOUT_SECONDS = 15
BUILD_API_URL = (
    "https://api.cloudflare.com/client/v4/accounts/{account_id}/builds/builds/{build_uuid}"
)
# A deployment stuck while triggering (worker killed mid-request) is given up after this long.
TRIGGERING_TIMEOUT = timedelta(minutes=15)

Status = Deployment.Status


def schedule_build(
    *, reason: str, full_rebuild: bool = False, user=None, immediate: bool = False
) -> Deployment:
    """Schedule a deployment, or join the one already scheduled.

    `immediate` skips the debounce delay (the admin "Rebuild now" button).
    """
    with transaction.atomic():
        deployment, created = _scheduled_deployment(reason, full_rebuild, user)
        if not created and full_rebuild and not deployment.full_rebuild:
            deployment.full_rebuild = True
            deployment.save(update_fields=["full_rebuild"])
        if created or immediate:
            # A named function, not functools.partial: Django 5.2 logs a failing
            # robust callback by its __qualname__, which partial objects lack.
            def enqueue():
                _enqueue_trigger(deployment.pk, delayed=not immediate)

            # When joining with `immediate`, the earlier delayed task still runs
            # later and finds the deployment already handled.
            transaction.on_commit(enqueue, robust=True)
    return deployment


def _scheduled_deployment(reason: str, full_rebuild: bool, user) -> tuple[Deployment, bool]:
    while True:
        existing = Deployment.objects.select_for_update().filter(status=Status.SCHEDULED).first()
        if existing is not None:
            return existing, False
        try:
            with transaction.atomic():
                created = Deployment.objects.create(
                    reason=reason[:255], full_rebuild=full_rebuild, requested_by=user
                )
            return created, True
        except IntegrityError:
            # Another process scheduled one at the same moment; join it.
            continue


def request_full_rebuild(*, reason: str = "Full rebuild requested", user=None) -> Deployment:
    """Change the manifest's full_rebuild_token and deploy now.

    The new token makes the frontend rebuild every page instead of building incrementally.
    """
    with transaction.atomic():
        HeadlessState.load()
        HeadlessState.objects.filter(pk=1).update(
            full_rebuild_counter=F("full_rebuild_counter") + 1
        )
        return schedule_build(reason=reason, full_rebuild=True, user=user, immediate=True)


def _enqueue_trigger(deployment_id: int, *, delayed: bool) -> None:
    from .tasks import trigger_build

    task = trigger_build
    # Backends that cannot defer (the immediate backend in tests) run it at once.
    if delayed and task.get_backend().supports_defer:
        task = task.using(
            run_after=timezone.now() + timedelta(seconds=settings.BUILD_DEBOUNCE_SECONDS)
        )
    task.enqueue(deployment_id)


def _finish(deployment: Deployment, status: str, message: str = "") -> None:
    deployment.status = status
    deployment.message = message
    deployment.finished_at = timezone.now()
    deployment.save(update_fields=["status", "message", "finished_at"])


def run_deployment(deployment_id: int) -> None:
    """Bring snapshots up to date, then call the deploy hook (body of the trigger task)."""
    from .snapshots import drain, take_changed_paths

    claimed = Deployment.objects.filter(pk=deployment_id, status=Status.SCHEDULED).update(
        status=Status.TRIGGERING, triggered_at=timezone.now()
    )
    if not claimed:
        return  # already triggered by an earlier task for the same deployment
    deployment = Deployment.objects.get(pk=deployment_id)

    try:
        # Changes made since scheduling are part of this build, so do not schedule another.
        drain(schedule_build=False)
    except Exception as error:
        _finish(deployment, Status.ERROR, f"Content snapshots could not be updated: {error}")
        raise
    # Everything recorded so far is in the content this build will fetch.
    deployment.changed_paths = take_changed_paths()
    deployment.save(update_fields=["changed_paths"])

    hook_url = settings.CLOUDFLARE_DEPLOY_HOOK_URL
    if not hook_url:
        logger.info("Deployment %s skipped: CLOUDFLARE_DEPLOY_HOOK_URL is not set", deployment.pk)
        _finish(deployment, Status.SKIPPED, "No deploy hook is configured for this environment.")
        return

    try:
        response = requests.post(hook_url, timeout=HTTP_TIMEOUT_SECONDS)
        response.raise_for_status()
        body = response.json()
        result = body["result"]
        build_uuid = uuid.UUID(result["build_uuid"])
    except (requests.RequestException, ValueError, KeyError, TypeError) as error:
        # The hook URL is a credential; log the failure without it.
        logger.warning(
            "Deploy hook call failed for deployment %s: %s", deployment.pk, type(error).__name__
        )
        _finish(deployment, Status.ERROR, f"The deploy hook call failed ({type(error).__name__}).")
        return

    deployment.build_uuid = build_uuid
    if result.get("already_exists"):
        deployment.status = Status.DEDUPLICATED
        deployment.message = "Joined a build that was already queued."
    else:
        deployment.status = Status.QUEUED
    deployment.save(update_fields=["build_uuid", "status", "message"])
    logger.info("Deployment %s triggered build %s", deployment.pk, build_uuid)


def after_successful_deploy(deployment: Deployment) -> None:
    """Called once when a deployment's build succeeds: the extension point for follow-up work.

    Never raises, so one deployment's follow-up cannot stop the sync of the others.
    """
    from .indexnow import announce_changes

    logger.info("Deployment %s succeeded (build %s)", deployment.pk, deployment.build_uuid)
    announce_changes(deployment)


def _parse_datetime(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def apply_build_result(deployment: Deployment, result: dict) -> None:
    """Store a Workers Builds `GET builds/{build_uuid}` result on the deployment."""
    build_status = result.get("status")
    outcome = result.get("build_outcome") or ""
    if build_status in ("queued", "initializing"):
        new_status = (
            Status.QUEUED if deployment.status != Status.DEDUPLICATED else deployment.status
        )
    elif build_status == "running":
        new_status = Status.BUILDING
    elif build_status == "stopped":
        new_status = {
            "success": Status.SUCCEEDED,
            "cancelled": Status.CANCELLED,
            "skipped": Status.CANCELLED,
        }.get(outcome, Status.FAILED)
    else:
        logger.warning("Unknown build status %r for deployment %s", build_status, deployment.pk)
        return

    became_successful = new_status == Status.SUCCEEDED and deployment.status != Status.SUCCEEDED
    deployment.status = new_status
    deployment.build_outcome = outcome
    if build_status == "stopped":
        deployment.finished_at = _parse_datetime(result.get("stopped_on")) or timezone.now()
    deployment.save(update_fields=["status", "build_outcome", "finished_at"])
    if became_successful:
        after_successful_deploy(deployment)


def sync_deployments() -> int:
    """Poll Cloudflare for builds whose outcome is still unknown; return how many were updated."""
    stale = Deployment.objects.filter(
        status=Status.TRIGGERING, triggered_at__lt=timezone.now() - TRIGGERING_TIMEOUT
    )
    for deployment in stale:
        _finish(deployment, Status.ERROR, "The deploy hook call did not complete.")

    account_id = settings.CLOUDFLARE_ACCOUNT_ID
    api_token = settings.CLOUDFLARE_API_TOKEN
    pending = Deployment.objects.filter(
        status__in=Deployment.PENDING_STATUSES, build_uuid__isnull=False
    )
    if not (account_id and api_token):
        if pending.exists():
            logger.warning(
                "Cannot sync deployments: CLOUDFLARE_ACCOUNT_ID or CLOUDFLARE_API_TOKEN is not set"
            )
        return 0

    updated = 0
    for deployment in pending:
        url = BUILD_API_URL.format(account_id=account_id, build_uuid=deployment.build_uuid)
        try:
            response = requests.get(
                url,
                headers={"Authorization": f"Bearer {api_token}"},
                timeout=HTTP_TIMEOUT_SECONDS,
            )
            if response.status_code == 404:
                _finish(deployment, Status.ERROR, "Cloudflare does not know this build.")
                updated += 1
                continue
            response.raise_for_status()
            result = response.json()["result"]
        except (requests.RequestException, ValueError, KeyError) as error:
            logger.warning("Could not fetch build %s: %s", deployment.build_uuid, error)
            continue
        apply_build_result(deployment, result)
        updated += 1
    return updated
