"""Small helpers for reading configuration from the process environment.

Production gets its environment from systemd (`EnvironmentFile=`); locally,
use `uv run --env-file .env ...` or export the variables in your shell.
"""

import os
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured


def env(name: str, default: str = "") -> str:
    """Return the variable, treating an empty value like an unset one."""
    return os.environ.get(name, "").strip() or default


def env_list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in env(name, default).split(",") if item.strip()]


def env_int(name: str, default: int) -> int:
    raw = env(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as error:
        raise ImproperlyConfigured(f"{name} must be an integer, got {raw!r}.") from error


def require_env(*names: str) -> dict[str, str]:
    """Return the named variables, failing loudly if any of them is empty.

    All missing names are reported at once so a broken deploy can be fixed in
    one go instead of one restart per variable.
    """
    values = {name: env(name) for name in names}
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise ImproperlyConfigured("Missing required environment variables: " + ", ".join(missing))
    return values


def require_https_url(name: str, value: str) -> None:
    """Fail loudly unless `value` is an https:// URL with a host name."""
    try:
        parts = urlsplit(value)
        valid = parts.scheme == "https" and bool(parts.hostname)
    except ValueError:  # e.g. an unclosed [ in the host
        valid = False
    if not valid:
        raise ImproperlyConfigured(f"{name} must be an https:// URL, got {value!r}.")
