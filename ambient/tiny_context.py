"""Supply only human-approved spellings, using an anonymous inherited file."""

import os
import unicodedata
from contextlib import contextmanager

from . import glossary

FD = "AMBIENT_TINY_CONTEXT_FD"
MAX_BYTES = 2048
MAX_TERMS = 32


def terms(d) -> list[str]:
    result: list[str] = []
    seen = set()
    remaining = MAX_BYTES
    for entry in reversed(glossary.list_entries(d)):
        value = entry.get("replacement") or entry.get("term")
        if not isinstance(value, str) or not value.isprintable():
            continue
        value = unicodedata.normalize("NFC", " ".join(value.split()))
        size = len(value.encode()) + 1
        if not (2 <= len(value) <= 100 and len(value.split()) <= 6):
            continue
        if value.casefold() in seen or size > remaining:
            continue
        result.append(value)
        seen.add(value.casefold())
        remaining -= size
        if len(result) == MAX_TERMS:
            break
    return result


@contextmanager
def options(context: list[str], env=None):
    """Do not put the glossary in argv, the environment, or a named file."""
    child = dict(os.environ if env is None else env)
    child.pop(FD, None)
    if not context:
        yield {"env": child}
        return
    with os.fdopen(os.memfd_create("ambient-tiny"), "w+b") as f:
        f.write("\n".join(context).encode())
        f.seek(0)
        child[FD] = str(f.fileno())
        yield {"env": child, "pass_fds": (f.fileno(),)}
