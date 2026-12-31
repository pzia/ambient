"""Regroupement des extraits courts pour la consolidation Nano (#75).

Des assets avec job Nano pending sont groupés s'ils partagent la même session
et la même source, sont consécutifs avec un gap <= 2 s, et si la durée totale
du groupe ne dépasse pas 30 s. Leur WAV est concaténé en un asset technique
transcrit par Nano ; les mots sont ensuite rattachés aux extraits originaux
selon leurs offsets, sans doublon. Les WAV originaux sont conservés intacts.
Un asset isolé suit le repli individuel (transcription Nano normale).
"""

import hashlib
import io
import json
import time
import uuid
import wave

from . import core
from .store import root

MAX_GAP_S = 2.0
MAX_GROUP_MS = 30_000


def pending_groups(d) -> list[list]:
    """Groupes de jobs Nano pending compatibles, triés par session/source/start."""
    rows = d.execute(
        "select jobs.id as job_id, assets.id as asset, assets.sid, assets.source,"
        " assets.start, assets.ms, assets.sha from jobs join assets on assets.id=asset"
        " where jobs.profile='nano' and jobs.state='pending' and jobs.due<=?"
        " order by assets.sid, assets.source, assets.start",
        (time.time(),),
    ).fetchall()
    groups: list[list] = []
    current: list = []
    for row in rows:
        if current:
            prev = current[-1]
            same_ctx = (row["sid"], row["source"]) == (prev["sid"], prev["source"])
            gap = row["start"] - (prev["start"] + prev["ms"] / 1000)
            span_ms = (row["start"] + row["ms"] / 1000 - current[0]["start"]) * 1000
            if not same_ctx or gap > MAX_GAP_S or span_ms > MAX_GROUP_MS:
                if len(current) > 1:
                    groups.append(current)
                current = []
        current.append(row)
    if len(current) > 1:
        groups.append(current)
    return groups


def build_group_asset(d, group: list) -> tuple[str, int]:
    """Concatène les WAV du groupe en un asset technique + job Nano pending.

    Les jobs originaux passent à 'running' : ils seront complétés par la
    distribution des mots. Retourne (asset_id, job_id) du groupe.
    """
    pcms = []
    total_ms = 0
    for row in group:
        with wave.open(str(root() / "hot" / row["asset"]), "rb") as w:
            pcms.append(w.readframes(w.getnframes()))
        total_ms += row["ms"]
    first = group[0]
    aid = uuid.uuid4().hex
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        for pcm in pcms:
            w.writeframes(pcm)
    data = buf.getvalue()
    (root() / "hot" / aid).write_bytes(data)
    sha = hashlib.sha256(data).hexdigest()
    d.execute(
        "insert into assets(id,sid,source,start,ms,sha) values(?,?,?,?,?,?)",
        (aid, first["sid"], first["source"], first["start"], total_ms, sha),
    )
    cur = d.execute(
        "insert into jobs(asset,profile,state) values(?, 'nano', 'running')", (aid,)
    )
    for row in group:
        d.execute("update jobs set state='running' where id=?", (row["job_id"],))
    return aid, cur.lastrowid


def discard_group_asset(d, aid: str, job_id: int) -> None:
    """Supprime l'asset technique et son job après échec ou préemption."""
    d.execute("delete from jobs where id=?", (job_id,))
    d.execute("delete from assets where id=?", (aid,))
    (root() / "hot" / aid).unlink(missing_ok=True)


def distribute(d, group: list, group_job, text: str, events: list) -> None:
    """Rattache les mots du résultat groupé aux extraits originaux (#75).

    Chaque mot est assigné à l'extrait qui contient son offset de début ;
    les offsets sont recalculés relatifs à l'extrait. Les jobs originaux sont
    complétés via finish() (propagation session), le job groupé conserve la
    trace du résultat groupé sans propagation supplémentaire.
    """
    spans = []
    offset = 0
    for row in group:
        spans.append((row, offset, offset + row["ms"]))
        offset += row["ms"]
    words = [w for segment in events for w in segment.get("words", [])]
    for row, start_ms, end_ms in spans:
        assigned = [w for w in words if start_ms <= w["offsets"]["from"] < end_ms]
        if assigned:
            seg_words = [
                {
                    **w,
                    "offsets": {
                        "from": w["offsets"]["from"] - start_ms,
                        "to": w["offsets"]["to"] - start_ms,
                    },
                }
                for w in assigned
            ]
            asset_text = " ".join(w["text"] for w in assigned)
            asset_events = [{"text": asset_text, "words": seg_words}]
        else:
            asset_text = ""
            asset_events = []
        j = {
            "id": row["job_id"],
            "sid": row["sid"],
            "asset": row["asset"],
            "profile": "nano",
        }
        core.finish(d, j, asset_text)
        d.execute(
            "update jobs set events=? where id=?",
            (json.dumps(asset_events), row["job_id"]),
        )
    d.execute(
        "update jobs set state='completed',result=?,events=? where id=? and state='running'",
        (text, json.dumps(events), group_job["id"]),
    )
