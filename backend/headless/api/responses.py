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


def api_view(*, methods: tuple[str, ...], auth: bool = True):
    """Wrap a headless API view: method check, bearer auth and JSON errors.

    Unexpected exceptions become a JSON 500 so the frontend sees a clear,
    retryable failure instead of an HTML error page.
    """

    def decorator(view):
        @functools.wraps(view)
        def wrapper(request, *args, **kwargs):
            if request.method not in methods:
                response = error_response(405, "method_not_allowed", "Method not allowed.")
                response["Allow"] = ", ".join(methods)
                return response
            if auth:
                expected = settings.HEADLESS_BUILD_TOKEN
                if not expected:
                    logger.error("HEADLESS_BUILD_TOKEN is not set; refusing all API requests")
                provided = _bearer_token(request)
                if not expected or not hmac.compare_digest(provided.encode(), expected.encode()):
                    return error_response(401, "unauthorized", "A valid build token is required.")
            try:
                return view(request, *args, **kwargs)
            except Exception:
                logger.exception("Headless API request failed: %s", request.path)
                return error_response(500, "server_error", "The request could not be completed.")

        return wrapper

    return decorator
