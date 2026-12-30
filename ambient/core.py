import json
import re
import time

from pydantic import BaseModel, Field

from .store import rows


class Conflict(Exception):
    pass


class Edit(BaseModel):
    oid: str = Field(min_length=1, max_length=100)
    base: int = Field(ge=0)
    pos: int = Field(ge=0)
    before: str
    insert: str


def parse(body):
    out: dict[str, list] = {"annotations": [], "tags": [], "speakers": []}
    for i, line in enumerate(body.split("\n"), 1):
        if line.startswith("!"):
            out["annotations"].append([i, line])
        if m := re.match(r"^@([^:\n]+):", line):
            name = m[1].strip()
            if name:
                out["speakers"].append([i, name, name.casefold()])
        for tag in re.findall(r"(?<!\w)#\w+(?:[.-]\w+)*", line):
            out["tags"].append([i, tag])
    return out


def create(d, title="Conversation", active=None):
    return d.execute(
        "insert into sessions(title,active,created) values(?,?,?)",
        (title, active, time.time()),
    ).lastrowid


def session(d, sid):
    row = d.execute("select * from sessions where id=?", (sid,)).fetchone()
    if not row:
        raise KeyError
    return dict(row)


def change(d, sid, e, origin="human"):
    data = e.model_dump_json()
    prev = d.execute(
        "select sid,rev,payload,origin from ops where oid=?", (e.oid,)
    ).fetchone()
    if prev:
        if (sid, data, origin) != (prev[0], prev[2], prev[3]):
            raise Conflict
        return prev[1]
    s = session(d, sid)
    # Unicode scalar offsets, LF. Replay across pure tail appends only.
    if e.base > s["rev"]:
        raise Conflict
    limit = len(s["body"])
    for op in rows(
        d,
        "select origin,payload from ops where sid=? and rev>? order by rev",
        sid,
        e.base,
    ):
        if op["origin"] != "append":
            raise Conflict
        limit = min(limit, json.loads(op["payload"])["pos"])
    end = e.pos + len(e.before)
    if end > limit or s["body"][e.pos : end] != e.before:
        raise Conflict
    body = s["body"][: e.pos] + e.insert + s["body"][end:]
    rev = s["rev"] + 1
    d.execute(
        "insert into ops(sid,rev,origin,payload,oid) values(?,?,?,?,?)",
        (sid, rev, origin, data, e.oid),
    )
    d.execute("update sessions set body=?,rev=? where id=?", (body, rev, sid))
    d.execute("delete from search where rowid=?", (sid,))
    d.execute("insert into search(rowid,body) values(?,?)", (sid, body))
    return rev


def finish(d, j, text):
    if not d.execute(
        "update jobs set state='completed',result=? where id=? and state='running'",
        (text, j["id"]),
    ).rowcount:
        return
    sid = j["sid"]
    asset = j["asset"]
    d.execute("update assets set done=? where id=?", (time.time(), asset))
    reconcile(d, sid, asset, j["profile"], text)


def reconcile(d, sid, asset, profile, text):
    s = session(d, sid)
    oid = "audio:" + asset
    if not text.strip():
        return
    prior = d.execute("select rev,payload from ops where oid=?", (oid,)).fetchone()
    if prior:
        # Narrow substitution: only a complete untouched asset, same source and interval.
        if profile == "partial" or (
            profile == "tiny"
            and d.execute(
                "select 1 from jobs where asset=? and profile!='tiny' and state='completed'",
                (asset,),
            ).fetchone()
        ):
            return
        if (
            profile == "nano"
            and d.execute(
                "select 1 from jobs where asset=? and profile='2b' and state='completed'",
                (asset,),
            ).fetchone()
        ):
            return
        anchor = Edit.model_validate_json(prior["payload"])
        start = anchor.pos
        expected = anchor.insert
        for r in rows(
            d,
            "select origin,payload from ops where sid=? and rev>? order by rev",
            sid,
            prior["rev"],
        ):
            op = Edit.model_validate_json(r["payload"])
            end = op.pos + len(op.before)
            if r["origin"] == "append":
                continue
            if r["origin"] == "upgrade" and op.pos == start and op.before == expected:
                expected = op.insert
            elif end < start or (
                end == start
                and (
                    r["origin"] == "chronological"
                    or (op.before and expected.startswith("\n"))
                )
            ):
                start += len(op.insert) - len(op.before)
            elif op.pos <= start + len(expected):
                return
        replacement = (
            ("\n" if expected.startswith("\n") else "")
            + text.strip()
            + ("\n" if expected.endswith("\n") else "")
        )
        if expected != replacement:
            change(
                d,
                sid,
                Edit(
                    oid=f"{oid}:{profile}",
                    base=s["rev"],
                    pos=start,
                    before=expected,
                    insert=replacement,
                ),
                "upgrade",
            )
        return
    pos = len(s["body"])
    following = d.execute(
        """select a.id from assets a join assets b on b.id=? and a.sid=b.sid
        join ops o on o.oid='audio:'||a.id where (a.start,a.id)>(b.start,b.id)
        order by a.start,a.id limit 1""",
        (asset,),
    ).fetchone()
    if following:
        pos = anchors(d, sid)[following[0]][0]
    middle = pos < len(s["body"])
    # Insert at a line boundary. Never split a replacement or an annotation.
    if middle and s["body"][pos] != "\n":
        pos = s["body"].rfind("\n", 0, pos) + 1
        insert = text.strip() + "\n"
    else:
        insert = ("\n" if s["body"] else "") + text.strip()
    change(
        d,
        sid,
        Edit(
            oid=oid,
            base=s["rev"],
            pos=pos,
            before="",
            insert=insert,
        ),
        "chronological" if middle else "append",
    )


def anchors(d, sid):
    """Map original asset ranges through edits. Ambiguous overlaps remain approximate."""
    spans = {}
    for row in d.execute(
        "select origin,payload from ops where sid=? order by rev", (sid,)
    ):
        op = Edit.model_validate_json(row["payload"])
        if row["origin"] == "append":
            spans[op.oid.removeprefix("audio:")] = [op.pos, op.pos + len(op.insert)]
            continue
        end = op.pos + len(op.before)
        delta = len(op.insert) - len(op.before)
        for span in spans.values():
            if end <= span[0]:
                span[0] += delta
                span[1] += delta
            elif op.pos < span[1]:
                span[0] = min(span[0], op.pos)
                span[1] = max(op.pos + len(op.insert), span[1] + delta)
        if row["origin"] == "chronological":
            spans[op.oid.removeprefix("audio:")] = [op.pos, op.pos + len(op.insert)]
    return spans


def transcript(d, sid):
    s = session(d, sid)
    meta = parse(s["body"])
    profiles = dict(d.execute("select alias,id from speakers"))
    spans = anchors(d, sid)
    passages = rows(
        d,
        "select id,source,start,ms,volume='purged' as purged from assets where sid=? order by start",
        sid,
    )
    for p in passages:
        p["range"] = spans.get(p["id"])
    return dict(
        **s,
        **meta,
        profiles={alias: profiles.get(alias) for _, _, alias in meta["speakers"]},
        passages=passages,
    )


def confirm(d, sid, alias):
    names = {a: n for _, n, a in parse(session(d, sid)["body"])["speakers"]}
    if alias not in names:
        raise KeyError
    d.execute(
        "insert or ignore into speakers(alias,name) values(?,?)", (alias, names[alias])
    )
    return d.execute("select id from speakers where alias=?", (alias,)).fetchone()[0]


def control_job(d, jid: int, action: str) -> str:
    """Only the worker can acknowledge cancellation of an in-flight inference."""
    row = d.execute("select state from jobs where id=?", (jid,)).fetchone()
    if not row:
        raise KeyError
    state = row["state"]
    if action == "cancel":
        if state in ("cancelling", "cancelled"):
            return state
        if state not in ("pending", "running"):
            raise Conflict
        state = "cancelling" if state == "running" else "cancelled"
        d.execute("update jobs set state=? where id=?", (state, jid))
        return state
    if action == "retry" and state in ("failed", "cancelled"):
        d.execute("update jobs set state='pending',tries=0,due=0 where id=?", (jid,))
        return "pending"
    raise Conflict
