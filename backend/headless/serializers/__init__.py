"""Turn Wagtail content into the JSON shapes defined in contract/README.md."""

# Bump when serialized output changes for unchanged content, so the frontend
# runs a full rebuild instead of trusting its incremental cache.
SERIALIZER_VERSION = 1

SCHEMA_VERSION = 1
