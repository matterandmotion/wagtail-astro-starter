import hashlib
import json


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def content_hash(obj: dict) -> str:
    """SHA-256 of the canonical JSON of `obj` without its own `hash` key (see the contract)."""
    body = {key: value for key, value in obj.items() if key != "hash"}
    return hashlib.sha256(canonical_json(body).encode()).hexdigest()


def set_hash(obj: dict) -> dict:
    """Fill in `obj["hash"]` in place (keeping the key's position if present) and return `obj`."""
    obj["hash"] = content_hash(obj)
    return obj
