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
import os
import time
import uuid
import wave

from . import core
from .store import root
from .timeline import (
    AudioReference,
    legacy_reference,
    persist_reference,
    reference_key,
)

MAX_GAP_S = 2.0
MAX_GROUP_MS = 30_000


def pending_groups(d) -> list[list]:
    """Groupes de jobs Nano pending compatibles, triés par session/source/start."""
    rows = d.execute(
        "select jobs.id as job_id, assets.id as asset, assets.sid, assets.source,"
        " assets.start, assets.ms, assets.sha, runtime.value as timeline"
        " from jobs join assets on assets.id=asset"
        " left join runtime on runtime.key='timeline:'||assets.id"
        " where jobs.profile='nano' and jobs.state='pending' and jobs.due<=?"
        " and assets.id not like 'tech-%'"  # #102 : exclut les assets techniques
        " order by assets.sid, assets.source, assets.start",
        (time.time(),),
    ).fetchall()
    groups: list[list] = []
    current: list = []
    references: dict[str, AudioReference] = {}
    for row in rows:
        reference = (
            AudioReference.model_validate_json(row["timeline"])
            if row["timeline"]
            else legacy_reference(row["source"], row["start"], row["ms"])
        )
        references[row["asset"]] = reference
        if current:
            prev = current[-1]
            previous = references[prev["asset"]]
            same_ctx = (row["sid"], row["source"]) == (
                prev["sid"],
                prev["source"],
            ) and (reference.clock_domain, reference.time_base) == (
                previous.clock_domain,
                previous.time_base,
            )
            if (
                reference.start_sample is not None
                and reference.end_sample is not None
                and previous.end_sample is not None
                and reference.segmentation_version >= 2
                and previous.segmentation_version >= 2
            ):
                gap = (reference.start_sample - previous.end_sample) / reference.sample_rate
            else:
                gap = row["start"] - (prev["start"] + prev["ms"] / 1000)
            total_ms = sum(item["ms"] for item in current) + row["ms"]
            if not same_ctx or gap > MAX_GAP_S or total_ms > MAX_GROUP_MS:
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
    # #102 : les assets techniques sont typés par le préfixe "tech-" pour les
    # exclure des passages utilisateur et des futurs regroupements, sans
    # migration de schéma.
    aid = "tech-" + uuid.uuid4().hex
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        for pcm in pcms:
            w.writeframes(pcm)
    data = buf.getvalue()
    # #102 : publication atomique du WAV technique (écriture temporaire +
    # os.replace + fsync du répertoire), comme le spool.
    hot = root() / "hot"
    tmp = hot / ("tmp-" + aid)
    tmp.write_bytes(data)
    target = hot / aid
    os.replace(tmp, target)
    fd = os.open(hot, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    sha = hashlib.sha256(data).hexdigest()
    d.execute(
        "insert into assets(id,sid,source,start,ms,sha) values(?,?,?,?,?,?)",
        (aid, first["sid"], first["source"], first["start"], total_ms, sha),
    )
    persist_reference(
        d,
        aid,
        legacy_reference(first["source"], first["start"], total_ms),
    )
    cur = d.execute(
        "insert into jobs(asset,profile,state,created) values(?, 'nano', 'running', unixepoch())",
        (aid,),
    )
    for row in group:
        d.execute("update jobs set state='running' where id=?", (row["job_id"],))
    return aid, cur.lastrowid


def discard_group_asset(d, aid: str, job_id: int) -> None:
    """Supprime l'asset technique et son job après échec ou préemption."""
    d.execute("delete from jobs where id=?", (job_id,))
    d.execute("delete from assets where id=?", (aid,))
    d.execute("delete from runtime where key=?", (reference_key(aid),))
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
