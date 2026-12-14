"""Trigger frontend builds through the Cloudflare Workers Builds deploy hook.

A snapshot change schedules one deployment `BUILD_DEBOUNCE_SECONDS` ahead;
further changes join it until it fires. Cloudflare also merges hook calls
while an earlier build is still queued (`already_exists`). The deploy hook
URL carries its own credential; the build status API needs an API token
with Workers CI Read.

A failed hook call (Cloudflare's rate limit of 10 calls a minute, a network
blip) is retried after `TRIGGER_RETRY_DELAYS`; only when every attempt has
failed does the deployment end as "Could not trigger". A newer deployment
that triggers meanwhile includes the waiting one's changes and replaces it.

Once a build is triggered, a `sync_deployment` task checks it every
`FOLLOW_INTERVAL` until it finishes. The task queue keeps those checks while
the backend sleeps and the tick timer runs them, so the timer itself only
checks builds nobody follows (see `sync_deployments`).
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
# Under settings.CLOUDFLARE_API_URL.
BUILD_API_PATH = "/accounts/{account_id}/builds/builds/{build_uuid}"
# Waits before the second, third and fourth deploy hook call.
TRIGGER_RETRY_DELAYS = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=15))
# A deployment stuck while triggering (worker killed mid-request) is given up after this long.
TRIGGERING_TIMEOUT = timedelta(minutes=15)
# How often a triggered build is checked, and for how long after the trigger.
# Workers Builds stops a build after 20 minutes; the rest allows for queueing.
# Later checks are left to the tick timer.
FOLLOW_INTERVAL = timedelta(seconds=60)
FOLLOW_TIMEOUT = timedelta(minutes=45)
# A queued check still not done this long after it was due counts as lost (a
# busy or killed worker); the tick timer then checks the build itself.
FOLLOW_GRACE = timedelta(minutes=2)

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


def _enqueue_trigger(
    deployment_id: int, *, delayed: bool, delay: timedelta | None = None, attempt: int = 0
) -> None:
    """Queue the hook call that follows `attempt` earlier ones (0 for the first call)."""
    from .tasks import trigger_build

    task = trigger_build
    # Backends that cannot defer (the immediate backend in tests) run it at once.
    if delayed and task.get_backend().supports_defer:
        delay = delay if delay is not None else timedelta(seconds=settings.BUILD_DEBOUNCE_SECONDS)
        task = task.using(run_after=timezone.now() + delay)
    task.enqueue(deployment_id, attempt)


def _finish(deployment: Deployment, status: str, message: str = "") -> None:
    deployment.status = status
    deployment.message = message
    deployment.finished_at = timezone.now()
    deployment.save(update_fields=["status", "message", "finished_at"])


def run_deployment(deployment_id: int, attempt: int = 0) -> None:
    """Bring snapshots up to date, then call the deploy hook (body of the trigger task).

    `attempt` is the number of hook calls made before the one this task is
    for. A scheduled deployment has made none; one waiting to retry is claimed
    only by the task queued for its next call, so a stale task (the debounced
    one after "Rebuild now", say) cannot cut the retry delay short.
    """
    from .snapshots import drain, take_changed_paths

    claimed = Deployment.objects.filter(
        pk=deployment_id,
        status=Status.RETRYING if attempt else Status.SCHEDULED,
        trigger_attempts=attempt,
    ).update(status=Status.TRIGGERING, triggered_at=timezone.now())
    if not claimed:
        return  # handled by another task for the same deployment
    deployment = Deployment.objects.get(pk=deployment_id)

    try:
        # Changes made since scheduling are part of this build, so do not schedule another.
        drain(schedule_build=False)
    except Exception as error:
        _finish(deployment, Status.ERROR, f"Content snapshots could not be updated: {error}")
        raise
    # Everything recorded so far is in the content this build will fetch (a
    # retry keeps the paths its earlier attempts took), including the changes
    # of older deployments still waiting to retry, which this one replaces.
    superseded_paths = _supersede_retries(deployment)
    deployment.changed_paths = sorted(
        {*deployment.changed_paths, *superseded_paths, *take_changed_paths()}
    )
    deployment.save(update_fields=["changed_paths", "full_rebuild"])

    hook_url = settings.CLOUDFLARE_DEPLOY_HOOK_URL
    if not hook_url:
        logger.info("Deployment %s skipped: CLOUDFLARE_DEPLOY_HOOK_URL is not set", deployment.pk)
        _finish(deployment, Status.SKIPPED, "No deploy hook is configured for this environment.")
        return

    deployment.trigger_attempts += 1
    deployment.save(update_fields=["trigger_attempts"])
    try:
        response = requests.post(hook_url, timeout=HTTP_TIMEOUT_SECONDS)
        response.raise_for_status()
        body = response.json()
        result = body["result"]
        build_uuid = uuid.UUID(result["build_uuid"])
    except (requests.RequestException, ValueError, KeyError, TypeError) as error:
        _hook_call_failed(deployment, error)
        return

    deployment.build_uuid = build_uuid
    if result.get("already_exists"):
        deployment.status = Status.DEDUPLICATED
        deployment.message = "Joined a build that was already queued."
    else:
        deployment.status = Status.QUEUED
    deployment.save(update_fields=["build_uuid", "status", "message"])
    logger.info("Deployment %s triggered build %s", deployment.pk, build_uuid)
    _follow_later(deployment)


def _supersede_retries(deployment: Deployment) -> set[str]:
    """End older deployments waiting to retry: this build includes their changes.

    Returns their changed paths, for IndexNow once this build succeeds; a full
    rebuild they asked for carries over to this deployment.
    """
    paths: set[str] = set()
    for older in Deployment.objects.filter(status=Status.RETRYING, pk__lt=deployment.pk):
        # Conditional, in case its retry task claims it at this moment.
        superseded = Deployment.objects.filter(pk=older.pk, status=Status.RETRYING).update(
            status=Status.SUPERSEDED,
            message=f"Included in a newer deployment (#{deployment.pk}).",
            finished_at=timezone.now(),
        )
        if superseded:
            paths.update(older.changed_paths)
            deployment.full_rebuild = deployment.full_rebuild or older.full_rebuild
    return paths


def _hook_call_failed(deployment: Deployment, error: Exception) -> None:
    """Retry the hook call later, or give up once every attempt has failed."""
    # The hook URL is a credential; log the failure without it.
    reason = type(error).__name__
    if isinstance(error, requests.HTTPError) and error.response is not None:
        reason = f"HTTP {error.response.status_code}"
    attempts = deployment.trigger_attempts
    logger.warning(
        "Deploy hook call %s failed for deployment %s: %s", attempts, deployment.pk, reason
    )
    if attempts > len(TRIGGER_RETRY_DELAYS):
        _finish(
            deployment,
            Status.ERROR,
            f"The deploy hook call failed {attempts} times (last: {reason}).",
        )
        return
    delay = TRIGGER_RETRY_DELAYS[attempts - 1]
    deployment.status = Status.RETRYING
    deployment.message = (
        f"The deploy hook call failed ({reason}); trying again in "
        f"{int(delay.total_seconds() // 60)} min."
    )
    deployment.save(update_fields=["status", "message"])
    _enqueue_trigger(deployment.pk, delayed=True, delay=delay, attempt=attempts)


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

    changes = {"status": new_status, "build_outcome": outcome}
    if build_status == "stopped":
        changes["finished_at"] = _parse_datetime(result.get("stopped_on")) or timezone.now()
    # The worker and the tick timer can check the same build at once. Only a
    # pending deployment changes, so a finished one is never reopened and the
    # follow-up of a success runs once.
    updated = Deployment.objects.filter(
        pk=deployment.pk, status__in=Deployment.PENDING_STATUSES
    ).update(**changes)
    if not updated:
        return
    for field, value in changes.items():
        setattr(deployment, field, value)
    if new_status == Status.SUCCEEDED:
        after_successful_deploy(deployment)


def _api_credentials() -> tuple[str, str] | None:
    account_id = settings.CLOUDFLARE_ACCOUNT_ID
    api_token = settings.CLOUDFLARE_API_TOKEN
    return (account_id, api_token) if account_id and api_token else None


def builds_are_tracked() -> bool:
    """Whether build outcomes can be fetched from Cloudflare (and IndexNow can follow them)."""
    return _api_credentials() is not None


def _check_build(deployment: Deployment, account_id: str, api_token: str) -> bool:
    """Fetch the build's status from Cloudflare and store it; False if it could not be fetched."""
    url = settings.CLOUDFLARE_API_URL + BUILD_API_PATH.format(
        account_id=account_id, build_uuid=deployment.build_uuid
    )
    try:
        response = requests.get(
            url,
            headers={"Authorization": f"Bearer {api_token}"},
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        if response.status_code == 404:
            _finish(deployment, Status.ERROR, "Cloudflare does not know this build.")
            return True
        response.raise_for_status()
        result = response.json()["result"]
    except (requests.RequestException, ValueError, KeyError) as error:
        logger.warning("Could not fetch build %s: %s", deployment.build_uuid, error)
        return False
    apply_build_result(deployment, result)
    return True


def _follow_later(deployment: Deployment) -> None:
    """Queue the next check of a pending build, unless it is the timer's job by now."""
    from .tasks import sync_deployment

    now = timezone.now()
    if deployment.triggered_at is None or now - deployment.triggered_at >= FOLLOW_TIMEOUT:
        return
    # Without credentials there is nothing to check; backends that cannot defer
    # (the immediate backend in tests) would check again at once, forever.
    if _api_credentials() is None or not sync_deployment.get_backend().supports_defer:
        return
    run_after = now + FOLLOW_INTERVAL
    Deployment.objects.filter(pk=deployment.pk).update(followed_until=run_after + FOLLOW_GRACE)
    sync_deployment.using(run_after=run_after).enqueue(deployment.pk)


def follow_deployment(deployment_id: int) -> None:
    """Check one build, and queue the next check while it is pending (body of the sync task)."""
    deployment = Deployment.objects.filter(
        pk=deployment_id, status__in=Deployment.PENDING_STATUSES, build_uuid__isnull=False
    ).first()
    credentials = _api_credentials()
    if deployment is None or credentials is None:
        return  # finished meanwhile, or nothing to check with
    _check_build(deployment, *credentials)
    if deployment.status in Deployment.PENDING_STATUSES:
        _follow_later(deployment)


def sync_deployments(*, include_followed: bool = True) -> int:
    """Poll Cloudflare for builds whose outcome is still unknown; return how many were updated.

    The tick timer passes `include_followed=False` and leaves builds whose next
    check is queued (`follow_deployment`) to the task worker.
    """
    now = timezone.now()
    stale = Deployment.objects.filter(
        status=Status.TRIGGERING, triggered_at__lt=now - TRIGGERING_TIMEOUT
    )
    for deployment in stale:
        _finish(deployment, Status.ERROR, "The deploy hook call did not complete.")
    # A retry runs at most TRIGGER_RETRY_DELAYS[-1] after the attempt before it.
    lost_retries = Deployment.objects.filter(
        status=Status.RETRYING,
        triggered_at__lt=now - TRIGGER_RETRY_DELAYS[-1] - TRIGGERING_TIMEOUT,
    )
    for deployment in lost_retries:
        _finish(deployment, Status.ERROR, "The deploy hook call was not retried in time.")

    pending = Deployment.objects.filter(
        status__in=Deployment.PENDING_STATUSES, build_uuid__isnull=False
    )
    if not include_followed:
        pending = pending.exclude(followed_until__gte=timezone.now())
    credentials = _api_credentials()
    if credentials is None:
        if pending.exists():
            logger.warning(
                "Cannot sync deployments: CLOUDFLARE_ACCOUNT_ID or CLOUDFLARE_API_TOKEN is not set"
            )
        return 0
    return sum(_check_build(deployment, *credentials) for deployment in pending)
