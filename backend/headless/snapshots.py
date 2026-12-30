"""Stored snapshots, dirty marking and draining.

Changes mark keys dirty in the same transaction as the content change
(headless.signals). Draining regenerates each dirty key and, when a
snapshot really changed, marks whatever embeds it:

- the entries it declares itself embedded in (an article's index page);
- when a page's path, title or liveness changed: its descendants
  (breadcrumbs), everything referencing it (links, menus) and redirects.

The public paths of entries that were added, changed or removed are recorded
(ChangedPath) in the same transaction; the next deployment takes them and
announces them through IndexNow once its build succeeds (headless.indexnow).

Every transaction that writes DirtyKey rows first takes one row lock on
HeadlessState (`_lock`). So only one drain runs at a time and can never
write an older version of a snapshot over a newer one, and an editor's
transaction and a drain cannot deadlock on DirtyKey rows, whatever order
keys are marked in. A key marked again while it is processed keeps its row
(the token no longer matches) and is processed once more. The manifest
drains before answering, so it is never older than the content even if the
task worker lags behind.

A key that cannot be serialized fails the drain, and every drain after it,
so no build gets content until it is fixed. It stays dirty with the error
recorded on its row, which the admin shows on the dashboard and the
Deployments page, until it serializes or no longer needs to.
"""

import logging
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field

from django.db import transaction
from django.db.models import Value
from django.db.models.functions import Coalesce
from django.utils import timezone
from wagtail.models import Page

from .dependencies import (
    GLOBALS_KEY,
    REDIRECTS_KEY,
    all_keys,
    entry_key,
    keys_referencing,
    page_id_from_key,
)
from .models import ChangedPath, DirtyKey, HeadlessState, Snapshot
from .paths import path_from_url_path, routable_pages, site_root

logger = logging.getLogger(__name__)

DRAIN_BATCH_SIZE = 200
# A safety net against fan-out that never settles (e.g. non-deterministic
# output); far above what any real site needs for one drain.
MAX_REFRESHES_PER_DRAIN = 200_000


class SnapshotError(RuntimeError):
    pass


class _SerializationFailed(Exception):
    """compute() raised (the cause); carries the token of the mark being processed."""

    def __init__(self, token: uuid.UUID):
        super().__init__()
        self.token = token


@dataclass(frozen=True)
class Computed:
    kind: str
    payload: dict
    content_type: str = ""
    path: str = ""
    embedded_in: list[str] = field(default_factory=list)

    @property
    def hash(self) -> str:
        return self.payload["hash"]


def compute(key: str) -> Computed | None:
    """Serialize the current state for `key`, or None if it should not exist."""
    # Serializers import page models and settings; keep this module importable early.
    from .serializers.entries import serialize_entry
    from .serializers.pages import serializer_for
    from .serializers.redirects import serialize_redirects
    from .serializers.site import serialize_globals

    if key == GLOBALS_KEY:
        return Computed(kind=Snapshot.Kind.GLOBALS, payload=serialize_globals())
    if key == REDIRECTS_KEY:
        return Computed(kind=Snapshot.Kind.REDIRECTS, payload=serialize_redirects())
    page_id = page_id_from_key(key)
    if page_id is None:
        raise SnapshotError(f"Unknown snapshot key {key!r}")
    page = routable_pages().filter(pk=page_id).specific().first()
    if page is None:
        return None
    payload = serialize_entry(page)
    return Computed(
        kind=Snapshot.Kind.ENTRY,
        payload=payload,
        content_type=payload["type"],
        path=payload["path"],
        embedded_in=sorted(entry_key(p.pk) for p in serializer_for(page).embedded_in(page)),
    )


def _lock() -> None:
    """Hold the snapshot lock until the current transaction ends (see module docstring)."""
    HeadlessState.objects.select_for_update().get_or_create(pk=1)


def _upsert_dirty(keys: Iterable[str]) -> None:
    if keys:
        DirtyKey.objects.bulk_create(
            [DirtyKey(key=key, token=uuid.uuid4()) for key in keys],
            update_conflicts=True,
            unique_fields=["key"],
            update_fields=["token", "marked_at"],
        )


def mark_dirty(keys: Iterable[str]) -> None:
    """Mark keys for regeneration and queue a background drain after commit."""
    keys = sorted(set(keys))
    if not keys:
        return
    with transaction.atomic():
        _lock()
        _upsert_dirty(keys)
    transaction.on_commit(_enqueue_drain, robust=True)


def _enqueue_drain() -> None:
    from .tasks import process_dirty_snapshots

    process_dirty_snapshots.enqueue()


def mark_all_dirty() -> None:
    mark_dirty(all_keys())


def ensure_initialized() -> None:
    """Build every snapshot on first use (fresh install, or before the first deploy step)."""
    if not Snapshot.objects.filter(key=GLOBALS_KEY).exists():
        logger.info("No snapshots yet; marking everything for a first build")
        mark_all_dirty()


def _identity_changed(old: Snapshot | None, new: Computed | None) -> bool:
    if old is None or new is None:
        return True
    return old.path != new.path or old.payload.get("title") != new.payload.get("title")


def _fan_out(key: str, old: Snapshot | None, new: Computed | None) -> set[str]:
    keys = set(old.embedded_in if old else []) | set(new.embedded_in if new else [])
    page_id = page_id_from_key(key)
    if page_id is not None and _identity_changed(old, new):
        if (page := Page.objects.filter(pk=page_id).first()) is not None:
            keys.update(entry_key(pk) for pk in page.get_descendants().values_list("pk", flat=True))
        # References to a deleted page are captured when it is deleted (signals).
        keys |= keys_referencing([Page(pk=page_id)])
        keys.add(REDIRECTS_KEY)
    keys.discard(key)
    return keys


def _record_changed_paths(paths: Iterable[str]) -> None:
    ChangedPath.objects.bulk_create(
        [ChangedPath(path=path) for path in sorted(set(paths))], ignore_conflicts=True
    )


def _public_paths(old: Snapshot | None, new: Computed | None) -> set[str]:
    """Paths whose public content an entry change affects: the new one and any it left."""
    return {snapshot.path for snapshot in (old, new) if snapshot is not None}


def record_all_entry_paths() -> None:
    """Record every routable page's path, so the next deployment announces the whole site."""
    root = site_root()
    url_paths = routable_pages(root).values_list("url_path", flat=True)
    with transaction.atomic():
        _lock()
        _record_changed_paths(path_from_url_path(url_path, root) for url_path in url_paths)


def take_changed_paths() -> list[str]:
    """Remove and return the recorded paths, for the deployment that is about to build."""
    with transaction.atomic():
        _lock()
        paths = list(ChangedPath.objects.order_by("path").values_list("path", flat=True))
        ChangedPath.objects.all().delete()
    return paths


def _describe(error: BaseException) -> str:
    """The error as "Class: message"; PostgreSQL cannot store NUL characters."""
    message = str(error).replace("\x00", "")
    name = type(error).__name__
    return f"{name}: {message}" if message else name


def _process(key: str) -> bool:
    """Regenerate one dirty key; return True if its snapshot changed.

    If the key cannot be serialized, the error is recorded on its row and
    SnapshotError raised: the key stays dirty and the drain fails closed.
    """
    try:
        return _regenerate(key)
    except _SerializationFailed as failed:
        error = failed.__cause__
        # Only once the failed transaction has rolled back: after a database
        # error inside the serializer, PostgreSQL refuses further queries in it.
        _record_failure(key, failed.token, error)
        raise SnapshotError(f"Could not serialize {key}: {_describe(error)}") from error


def _record_failure(key: str, token: uuid.UUID, error: BaseException) -> None:
    """Keep the error on the key's row for the admin, unless it was marked again meanwhile.

    A new mark is processed again, and records its own outcome.
    """
    with transaction.atomic():
        _lock()
        DirtyKey.objects.filter(key=key, token=token).update(
            failing_since=Coalesce("failing_since", Value(timezone.now())),
            error=_describe(error),
        )


def _regenerate(key: str) -> bool:
    with transaction.atomic():
        _lock()
        token = DirtyKey.objects.filter(key=key).values_list("token", flat=True).first()
        if token is None:
            return False  # another drain got to it first

        old = Snapshot.objects.filter(key=key).first()
        try:
            new = compute(key)
        except Exception as error:
            raise _SerializationFailed(token) from error
        changed = new is None and old is not None
        if new is None:
            if old is not None:
                old.delete()
        elif old is None or old.hash != new.hash or old.embedded_in != new.embedded_in:
            Snapshot.objects.update_or_create(
                key=key,
                defaults={
                    "kind": new.kind,
                    "content_type": new.content_type,
                    "path": new.path,
                    "payload": new.payload,
                    "hash": new.hash,
                    "embedded_in": new.embedded_in,
                },
            )
            changed = old is None or old.hash != new.hash

        if changed:
            _upsert_dirty(sorted(_fan_out(key, old, new)))
            if page_id_from_key(key) is not None:
                _record_changed_paths(_public_paths(old, new))
        # Deleting by token never drops a mark made after the token was read.
        deleted, _ = DirtyKey.objects.filter(key=key, token=token).delete()
        if not deleted:
            # Marked again meanwhile, so it is processed once more; but it did serialize.
            DirtyKey.objects.filter(key=key).update(failing_since=None, error="")
    return changed


def drain(*, schedule_build: bool = True, reason: str = "") -> list[str]:
    """Process dirty keys until none are left; return the keys whose snapshot changed.

    When anything changed, a build is scheduled with `reason` (or a summary of the keys).
    """
    changed: list[str] = []
    refreshes = 0
    while batch := list(
        DirtyKey.objects.order_by("marked_at", "pk").values_list("key", flat=True)[
            :DRAIN_BATCH_SIZE
        ]
    ):
        for key in batch:
            refreshes += 1
            if refreshes > MAX_REFRESHES_PER_DRAIN:
                raise SnapshotError(
                    "Snapshot regeneration did not settle; check for unstable output"
                )
            if _process(key):
                changed.append(key)
    if changed and schedule_build:
        from .builds import schedule_build as schedule

        schedule(reason=reason or describe_changes(changed))
    return changed


def describe_changes(keys: list[str]) -> str:
    unique = list(dict.fromkeys(keys))
    shown = ", ".join(unique[:5])
    more = f" and {len(unique) - 5} more" if len(unique) > 5 else ""
    return f"Content changed: {shown}{more}"


def full_rebuild_token() -> str:
    from .serializers import SERIALIZER_VERSION

    return f"{SERIALIZER_VERSION}:{HeadlessState.load().full_rebuild_counter}"
