"""Short-lived local observations. The operation journal remains authoritative."""

import json
import time
import unicodedata

PREFIX = "lexical:"
TTL = 30 * 86400
MAX_PER_SESSION = 64
MAX_SESSIONS = 128
JOIN_SECONDS = 15


def _word(c: str) -> bool:
    return c.isalnum() or c in "_'’-‑-" or unicodedata.category(c).startswith("M")


def _phrase(text: str) -> bool:
    return (
        1 < len(text) <= 100
        and len(text.split()) <= 6
        and any(c.isalpha() for c in text)
        and all(_word(c) or c == " " for c in text)
    )


def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", s.strip())


def _read(value: str, now: float) -> list[dict]:
    return [
        r
        for r in json.loads(value)
        if now - r["at"] < (TTL if _phrase(r["after"].strip()) else JOIN_SECONDS)
    ]


def _write(d, key, items):
    if items:
        d.execute(
            "insert or replace into runtime(key,value) values(?,?)",
            (key, json.dumps(items[-MAX_PER_SESSION:], ensure_ascii=False)),
        )
    else:
        d.execute("delete from runtime where key=?", (key,))


def _sessions(d):
    return d.execute(
        "select key,value from runtime where key glob 'lexical:*'"
    ).fetchall()


def purge(d):
    """Expire even if the user never opens Settings."""
    now = time.time()
    for key, raw in _sessions(d):
        records = _read(raw, now)
        if len(records) != len(json.loads(raw)):
            _write(d, key, records)


def _candidate(old, body, pos, end, stop, previous, now):
    # Recover the unmodified characters on both sides of the editor's minimal diff.
    left, right = pos, end
    while left > 0 and pos - left <= 100 and _word(old[left - 1]):
        left -= 1
    while right < len(old) and right - end <= 100 and _word(old[right]):
        right += 1
    if previous:
        left = min(left, previous["pos"])
        right = max(right, previous["pos"] + len(previous["after"]))
    if right - left > 100 or right + stop - end - left > 100:
        return None
    original = old[left:right]
    corrected = body[left : right + stop - end]
    if previous:
        i = previous["pos"] - left
        original = (
            original[:i] + previous["before"] + original[i + len(previous["after"]) :]
        )
    elif stop == pos and old[pos:end].strip() != old[pos:end]:
        # Removing a whole neighbouring word is an editorial deletion.
        return None
    elif pos == end and (pos == left or end == right):
        # Typing a new word or extending the current draft is not evidence.
        return None
    if not original.strip() or _norm(original) == _norm(corrected):
        return None
    if not _phrase(original.strip()) or (
        corrected
        and not _phrase(corrected.strip())
        and not (len(corrected) == 1 and _word(corrected))
    ):
        return None
    for doc in (old, body):
        line = doc[doc.rfind("\n", 0, left) + 1 : left].lstrip()
        if line.startswith(("!", "#", "@")) or line.endswith(("#", "@")):
            return None
    return dict(pos=left, before=original, after=corrected, at=now)


def observe(d, sid, seq, old, body, edit, human):
    """Called after rebase, in the same transaction. Track ranges across edits."""
    key = PREFIX + str(sid)
    row = d.execute("select value from runtime where key=?", (key,)).fetchone()
    if not human and not row:
        return
    now = time.time()
    pos = edit.pos
    end, stop = pos + len(edit.before), pos + len(edit.insert)
    keep, touched = [], []
    for r in _read(row[0], now) if row else []:
        a, b = r["pos"], r["pos"] + len(r["after"])
        if old[a:b] != r["after"]:
            continue
        joins = (
            human
            and now - r["at"] < JOIN_SECONDS
            and pos == end
            and pos in (a, b)
            and edit.insert
            and all(_word(c) for c in edit.insert)
        )
        if not r["after"] and not joins:
            continue
        if end <= a and not joins:
            r["pos"] += stop - end
        elif pos < b or joins:
            touched.append(r)
            continue
        keep.append(r)
    if human and max(len(edit.before), len(edit.insert)) <= 100:
        if len(touched) <= 1:
            previous = touched[0] if touched else None
            record = _candidate(old, body, pos, end, stop, previous, now)
            if record:
                keep.append(dict(record, seq=seq, sid=sid))
    if (row and keep != json.loads(row[0])) or (not row and keep):
        _write(d, key, keep)
    if not row and keep:
        d.execute(
            "delete from runtime where key in (select key from runtime "
            "where key glob 'lexical:*' order by rowid desc limit -1 offset ?)",
            (MAX_SESSIONS,),
        )


def groups(d, known, state):
    now = time.time()
    grouped: dict[tuple[str, str], list] = {}
    for _, raw in _sessions(d):
        for r in _read(raw, now):
            term, replacement = _norm(r["before"]), _norm(r["after"])
            if term in known or str(r["seq"]) in state or not _phrase(replacement):
                continue
            grouped.setdefault((term, replacement), []).append(r)
    return grouped


def discard(d, sequences):
    for key, raw in _sessions(d):
        items = json.loads(raw)
        rest = [r for r in items if r["seq"] not in sequences]
        if len(rest) != len(items):
            _write(d, key, rest)
