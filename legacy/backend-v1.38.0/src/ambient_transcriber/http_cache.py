from __future__ import annotations

import hashlib
from urllib.parse import urlparse

# API 1.23 cache policy.  The default for mutable business GETs is
# conditional revalidation: clients may retain a representation but must
# validate it before reuse.  Runtime snapshots and mutation responses remain
# strictly non-cacheable.

OPENAPI_CACHE = "public, max-age=300"
STORAGE_CACHE = "private, max-age=30, stale-while-revalidate=60"
CATALOG_CACHE = "private, max-age=30, stale-while-revalidate=120"
PROBED_CATALOG_CACHE = "private, max-age=5, stale-while-revalidate=15"
REVALIDATE_CACHE = "private, no-cache"
NO_STORE = "no-store"

_OPENAPI_PATHS = {"/openapi.json", "/api/v1/openapi.json"}
_STORAGE_PATHS = {"/api/v1/storage"}
_CATALOG_PATHS = {
    "/api/v1/stt/models",
    "/api/v1/stt/comparison-targets",
}
_PROBED_CATALOG_PATHS = {
    "/api/v1/stt/backends",
    "/api/v1/diarization/backends",
}
_RUNTIME_PATHS = {
    "/api/v1/health",
    "/api/v1/status",
    "/api/v1/metrics",
    "/api/v1/audio-retention",
    "/api/v1/capture-sources",
    "/api/v1/capture/state",
    "/api/v1/stt",
    "/api/v1/stt/status",
    "/api/v1/stt/routing",
    "/api/v1/stt/routing/stats",
    "/api/v1/stt/hallucination-guard",
    "/api/v1/diarization/status",
    "/api/v1/provider-quotas",
    "/api/v1/batch/status",
    "/api/v1/speaker-recognition/status",
}


def cache_control_for_request(method: str, target: str, status: int) -> str:
    """Return the default Cache-Control value for an API response.

    Explicit response headers may still override this in the HTTP handler.
    Errors and all mutations are always no-store.
    """
    method = method.upper()
    if method not in {"GET", "HEAD"} or status < 200 or status >= 300:
        return NO_STORE
    path = urlparse(target).path.rstrip("/") or "/"
    if path in _OPENAPI_PATHS:
        return OPENAPI_CACHE
    if path in _STORAGE_PATHS:
        return STORAGE_CACHE
    if path in _CATALOG_PATHS:
        return CATALOG_CACHE
    if path in _PROBED_CATALOG_PATHS:
        return PROBED_CATALOG_CACHE
    if path in _RUNTIME_PATHS:
        return NO_STORE
    if path.startswith("/api/v1/"):
        return REVALIDATE_CACHE
    return NO_STORE


def cache_uses_validator(cache_control: str) -> bool:
    """Whether an ETag is useful/allowed for this representation."""
    directives = {part.strip().lower() for part in cache_control.split(",")}
    return "no-store" not in directives


def etag_for_bytes(raw: bytes) -> str:
    """Strong content validator for the exact serialized representation."""
    return '"sha256-' + hashlib.sha256(raw).hexdigest() + '"'


def if_none_match_matches(value: str | None, etag: str) -> bool:
    """RFC-style If-None-Match comparison for GET/HEAD revalidation.

    Weak validators are accepted for semantic comparison, which is valid for
    If-None-Match.  Multiple comma-separated validators and `*` are handled.
    """
    if not value:
        return False

    def normalize(tag: str) -> str:
        tag = tag.strip()
        if tag.startswith("W/") or tag.startswith("w/"):
            tag = tag[2:].strip()
        return tag

    expected = normalize(etag)
    for candidate in value.split(","):
        candidate = candidate.strip()
        if candidate == "*" or normalize(candidate) == expected:
            return True
    return False
