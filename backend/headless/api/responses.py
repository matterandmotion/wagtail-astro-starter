import functools
import hmac
import logging

from django.conf import settings
from django.http import JsonResponse

logger = logging.getLogger("headless.api")


def json_response(data, status: int = 200) -> JsonResponse:
    response = JsonResponse(data, status=status, json_dumps_params={"ensure_ascii": False})
    response["Cache-Control"] = "no-store"
    return response


def error_response(status: int, code: str, message: str, **extra) -> JsonResponse:
    return json_response({"error": {"code": code, "message": message, **extra}}, status=status)


def _bearer_token(request) -> str:
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


def _authenticated(request, *, allow_preview_token: bool) -> bool:
    if not settings.HEADLESS_BUILD_TOKEN:
        logger.error("HEADLESS_BUILD_TOKEN is not set; refusing build requests")
    accepted = [settings.HEADLESS_BUILD_TOKEN]
    if allow_preview_token:
        accepted.append(settings.HEADLESS_PREVIEW_TOKEN)
    provided = _bearer_token(request).encode()
    # Each accepted token is compared in constant time; an unset one never
    # matches, not even an empty bearer token.
    matches = [bool(token) and hmac.compare_digest(provided, token.encode()) for token in accepted]
    return any(matches)


def api_view(*, methods: tuple[str, ...], auth: bool = True, allow_preview_token: bool = False):
    """Wrap a headless API view: method check, bearer auth and JSON errors.

    Views require the build token; with `allow_preview_token` they also accept
    the preview token, the narrower credential the frontend Worker holds at
    runtime. Unexpected exceptions become a JSON 500 so the frontend sees a
    clear, retryable failure instead of an HTML error page.
    """

    def decorator(view):
        @functools.wraps(view)
        def wrapper(request, *args, **kwargs):
            if request.method not in methods:
                response = error_response(405, "method_not_allowed", "Method not allowed.")
                response["Allow"] = ", ".join(methods)
                return response
            if auth and not _authenticated(request, allow_preview_token=allow_preview_token):
                return error_response(401, "unauthorized", "A valid API token is required.")
            try:
                return view(request, *args, **kwargs)
            except Exception:
                logger.exception("Headless API request failed: %s", request.path)
                return error_response(500, "server_error", "The request could not be completed.")

        return wrapper

    return decorator
