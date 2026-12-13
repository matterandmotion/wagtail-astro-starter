"""Media storage configuration and the single way payloads reference files.

Locally, media lives on disk under MEDIA_ROOT. In production it lives in a
private Cloudflare R2 bucket and is served by the site's own Worker at
`/media/...` on the public domain. Both layouts give a file the same
site-relative path, so `media_path()` works unchanged in every environment.
"""

from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from botocore.config import Config
from django.utils.encoding import filepath_to_uri

if TYPE_CHECKING:
    # Settings import this module, so it must not load the ORM at import time.
    from django.db.models.fields.files import FieldFile

MEDIA_PREFIX = "/media/"
# Uploaded names never change (file_overwrite is off), so objects can be cached forever.
IMMUTABLE_CACHE_CONTROL = "public, max-age=31536000, immutable"


def media_path(file: FieldFile) -> str:
    """Return the site-relative URL path of a stored file, e.g. `/media/original_images/a.jpg`.

    The R2 object key is this path without its leading slash, because the
    production storage uses `location="media"`.
    """
    return MEDIA_PREFIX + filepath_to_uri(file.name)


def r2_storage(
    *,
    account_id: str,
    bucket: str,
    access_key_id: str,
    secret_access_key: str,
    frontend_url: str,
) -> dict:
    """Build the `STORAGES["default"]` entry for a site's private R2 bucket."""
    return {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "endpoint_url": f"https://{account_id}.r2.cloudflarestorage.com",
            "bucket_name": bucket,
            "access_key": access_key_id,
            "secret_key": secret_access_key,
            "region_name": "auto",
            "location": "media",
            "file_overwrite": False,
            # R2 has no object ACLs; the bucket stays private and the Worker reads it.
            "default_acl": None,
            "querystring_auth": False,
            # Admin thumbnails and document links resolve through the site's Worker.
            "custom_domain": urlsplit(frontend_url).netloc,
            "object_parameters": {"CacheControl": IMMUTABLE_CACHE_CONTROL},
            # Recent botocore adds extra integrity checksums by default, which
            # S3-compatible stores such as R2 have not always accepted. Only
            # send them when an operation requires one.
            "client_config": Config(
                signature_version="s3v4",
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        },
    }
