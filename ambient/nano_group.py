"""Regroupement des extraits courts pour la consolidation Nano (#75).

Des assets avec job Nano pending sont groupés s'ils partagent la même session
et la même source, sont consécutifs sans recouvrement avec un gap de 0 à 2 s,
et si la durée totale du groupe ne dépasse pas 30 s. Leur WAV est concaténé
en un asset technique transcrit par Nano ; les mots sont ensuite rattachés
aux extraits originaux selon leurs offsets, sans doublon. Les WAV originaux
sont conservés intacts.
Un asset isolé suit le repli individuel (transcription Nano normale).
"""

import hashlib
import io
import json
import os
import re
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
TECH_ID_RE = re.compile(r"tech-[0-9a-f]{32}")
TMP_TECH_ID_RE = re.compile(r"tmp-tech-[0-9a-f]{32}")


def transition_gap(previous, current, previous_row, current_row) -> tuple[float, bool]:
    """Refuse tout recouvrement tant que la déduplication de #108 est absente."""
    if (
        previous.start_sample is not None
        and current.start_sample is not None
        and previous.end_sample is not None
        and previous.segmentation_version >= 2
        and current.segmentation_version >= 2
    ):
        overlap = max(0, previous.end_sample - current.start_sample)
        compatible = (
            overlap == 0
            and previous.trailing_overlap_samples == 0
            and current.leading_overlap_samples == 0
            and previous.sample_rate == current.sample_rate
        )
        gap = (current.start_sample - previous.end_sample) / current.sample_rate
        return gap, compatible
    gap = current_row["start"] - (previous_row["start"] + previous_row["ms"] / 1000)
    return gap, gap >= -0.000001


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
            gap, compatible = transition_gap(previous, reference, prev, row)
            total_ms = sum(item["ms"] for item in current) + row["ms"]
            if (
                not same_ctx
                or not compatible
                or gap > MAX_GAP_S
                or total_ms > MAX_GROUP_MS
            ):
                if len(current) > 1:
                    groups.append(current)
                current = []
        current.append(row)
    if len(current) > 1:
        groups.append(current)
    return groups


def remove_file(path) -> None:
    path.unlink(missing_ok=True)


def publish_technical(data: bytes, aid: str) -> str:
    """Fsync le fichier et le répertoire, puis vérifie le SHA-256 publié."""
    if not TECH_ID_RE.fullmatch(aid):
        raise ValueError("NANO_GROUP.INVALID_TECHNICAL_ASSET")
    hot = root() / "hot"
    tmp = hot / ("tmp-" + aid)
    target = hot / aid
    with tmp.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, target)
    fd = os.open(hot, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    sha = hashlib.sha256(data).hexdigest()
    with target.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != sha:
            raise ValueError("NANO_GROUP.CHECKSUM")
    return sha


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
    sha = publish_technical(data, aid)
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
        "insert into jobs(asset,profile,state) values(?, 'nano', 'running')", (aid,)
    )
    for row in group:
        claimed = d.execute(
            "update jobs set state='running' where id=? and state='pending'",
            (row["job_id"],),
        )
        if claimed.rowcount != 1:
            raise ValueError("NANO_GROUP.JOB_STATE")
    return aid, cur.lastrowid


def recover_technical(d) -> None:
    """Nettoie les IDs techniques exacts incomplets ou orphelins, en rejouable.

    Les groupes completed sont conservés. jobs.recover_jobs réactive les
    originaux seulement après cette réconciliation ; un échec stoppe la reprise.
    """
    rows = d.execute(
        "select assets.id, jobs.state as jstate from assets"
        " left join jobs on jobs.asset=assets.id where assets.id like 'tech-%'"
    ).fetchall()
    states: dict[str, set[str | None]] = {}
    for row in rows:
        if TECH_ID_RE.fullmatch(row["id"]):
            states.setdefault(row["id"], set()).add(row["jstate"])
    completed = {aid for aid, values in states.items() if values == {"completed"}}
    incomplete = set(states) - completed
    hot = root() / "hot"
    for path in hot.iterdir():
        if TMP_TECH_ID_RE.fullmatch(path.name) or (
            TECH_ID_RE.fullmatch(path.name) and path.name not in completed
        ):
            remove_file(path)
    for aid in incomplete:
        d.execute("delete from jobs where asset=?", (aid,))
        d.execute("delete from assets where id=?", (aid,))
    for row in d.execute(
        "select key from runtime where key like 'timeline:tech-%'"
    ).fetchall():
        aid = row["key"].removeprefix("timeline:")
        if TECH_ID_RE.fullmatch(aid) and aid not in completed:
            d.execute("delete from runtime where key=?", (row["key"],))


def discard_group_asset(d, aid: str, job_id: int) -> None:
    """Supprime l'asset technique et son job après échec ou préemption."""
    if not TECH_ID_RE.fullmatch(aid):
        raise ValueError("NANO_GROUP.INVALID_TECHNICAL_ASSET")
    d.execute("delete from jobs where id=?", (job_id,))
    d.execute("delete from assets where id=?", (aid,))
    d.execute("delete from runtime where key=?", (reference_key(aid),))
    remove_file(root() / "hot" / aid)


def distribute(d, group: list, group_job, text: str, events: list) -> None:
    """Rattache les mots du résultat groupé aux extraits originaux (#75).

    Chaque mot est assigné à l'extrait qui contient son offset de début ;
    les offsets sont recalculés relatifs à l'extrait. Un mot à cheval conserve
    sa fin non tronquée et marque l'extrait suivant dans boundary_asset. Les
    jobs originaux sont complétés via finish(), sans propagation du job groupé.
    """
    spans = []
    offset = 0
    for row in group:
        spans.append((row, offset, offset + row["ms"]))
        offset += row["ms"]
    words = [w for segment in events for w in segment.get("words", [])]
    for index, (row, start_ms, end_ms) in enumerate(spans):
        assigned = [w for w in words if start_ms <= w["offsets"]["from"] < end_ms]
        if assigned:
            seg_words = []
            for word in assigned:
                item = {
                    **word,
                    "offsets": {
                        "from": word["offsets"]["from"] - start_ms,
                        "to": word["offsets"]["to"] - start_ms,
                    },
                }
                if word["offsets"]["to"] > end_ms:
                    item["crosses_boundary"] = True
                    item["boundary_asset"] = (
                        spans[index + 1][0]["asset"]
                        if index + 1 < len(spans)
                        else None
                    )
                seg_words.append(item)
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
    completed = d.execute(
        "update jobs set state='completed',result=?,events=? where id=? and state='running'",
        (text, json.dumps(events), group_job["id"]),
    )
    if completed.rowcount != 1:
        raise ValueError("NANO_GROUP.JOB_STATE")
