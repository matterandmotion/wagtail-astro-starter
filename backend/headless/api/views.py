from django.contrib.contenttypes.models import ContentType
from django.core.signing import BadSignature
from django.utils import timezone

from headless.dependencies import GLOBALS_KEY, REDIRECTS_KEY
from headless.models import Snapshot
from headless.paths import page_path
from headless.serializers import SCHEMA_VERSION
from headless.serializers.common import iso_datetime
from headless.serializers.entries import serialize_entry
from headless.serializers.pages import PAGE_SERIALIZERS
from headless.snapshots import drain, ensure_initialized, full_rebuild_token

from .responses import api_view, error_response, json_response

MAX_ENTRIES_PER_REQUEST = 100


def build_manifest(*, generated_at=None) -> dict:
    snapshots = dict(
        Snapshot.objects.filter(key__in=[GLOBALS_KEY, REDIRECTS_KEY]).values_list("key", "hash")
    )
    entries = [
        {"id": key, "hash": hash_, "path": path, "type": content_type}
        for key, hash_, path, content_type in Snapshot.objects.filter(kind=Snapshot.Kind.ENTRY)
        .order_by("path", "key")
        .values_list("key", "hash", "path", "content_type")
    ]
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": iso_datetime(generated_at or timezone.now()),
        "full_rebuild_token": full_rebuild_token(),
        "globals_hash": snapshots[GLOBALS_KEY],
        "redirects_hash": snapshots[REDIRECTS_KEY],
        "count": len(entries),
        "entries": entries,
    }


@api_view(methods=("GET",))
def manifest(request):
    ensure_initialized()
    drain()
    return json_response(build_manifest())


def build_entries(ids: list[str]) -> dict:
    found = dict(
        Snapshot.objects.filter(kind=Snapshot.Kind.ENTRY, key__in=ids).values_list("key", "payload")
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "items": [found[entry_id] for entry_id in ids if entry_id in found],
        "missing": [entry_id for entry_id in ids if entry_id not in found],
    }


@api_view(methods=("GET",))
def entries(request):
    requested = (part.strip() for part in request.GET.get("ids", "").split(","))
    ids = list(dict.fromkeys(part for part in requested if part))
    if not ids:
        return error_response(400, "missing_ids", "Pass the entry ids to fetch in ?ids=.")
    if len(ids) > MAX_ENTRIES_PER_REQUEST:
        return error_response(
            400, "too_many_ids", f"Request at most {MAX_ENTRIES_PER_REQUEST} ids at a time."
        )
    ensure_initialized()
    return json_response(build_entries(ids))


def _snapshot_payload(key: str):
    ensure_initialized()
    snapshot = Snapshot.objects.filter(key=key).first()
    if snapshot is None:
        # Only reachable before the first drain has run; the manifest builds it.
        drain()
        snapshot = Snapshot.objects.get(key=key)
    return snapshot.payload


@api_view(methods=("GET",), allow_preview_token=True)
def globals_view(request):
    return json_response(_snapshot_payload(GLOBALS_KEY))


@api_view(methods=("GET",))
def redirects(request):
    return json_response(_snapshot_payload(REDIRECTS_KEY))


@api_view(methods=("GET",), allow_preview_token=True)
def preview(request):
    content_type = request.GET.get("content_type", "")
    token = request.GET.get("token", "")
    app_label, _, model_name = content_type.partition(".")
    if not (app_label and model_name and token):
        return error_response(400, "invalid_request", "Pass content_type and token.")
    try:
        model = ContentType.objects.get_by_natural_key(app_label, model_name).model_class()
    except ContentType.DoesNotExist:
        model = None
    if model not in PAGE_SERIALIZERS:
        return error_response(400, "invalid_content_type", "Unknown page type.")
    try:
        page = model.get_page_from_preview_token(token)
    except BadSignature:
        return error_response(400, "invalid_token", "The preview token is not valid.")
    if page is None:
        return error_response(404, "preview_not_found", "This preview has expired; preview again.")
    if page_path(page) is None:
        return error_response(404, "not_in_site", "This page is not part of the site.")
    return json_response({"schema_version": SCHEMA_VERSION, "entry": serialize_entry(page)})
