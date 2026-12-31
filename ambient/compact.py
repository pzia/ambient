"""Compaction de l'historique des opérations : inventaire et simulation (#39, phase 1).

Phase 1 volontairement SANS suppression : l'analyse de rejeu (ADR-0039) montre
que les ops portent l'idempotence (recherche par ``oid`` dans ``reconcile`` et
``change``), les ancres audio (``anchors``) et les chaînes de rebase
(``rebase_edit``). Toute suppression exige une preuve d'équivalence, prévue en
phase 2. Cette phase livre la commande avec inventaire, simulation détaillée,
snapshot vérifié obligatoire, contrôle d'intégrité SQLite et mesures — sans
aucune mutation des ops. ``--apply`` prépare le snapshot vérifié puis refuse
tant que la preuve d'équivalence n'existe pas.
"""

import sqlite3
import time
from datetime import datetime
from pathlib import Path

from .core import Edit, anchors
from .store import db, root, rows

INTEGRITY_OK = "ok"
BASE_ORIGINS = ("append", "chronological")
CHAIN_ORIGINS = ("upgrade",)


def _quick_check(d) -> str:
    return d.execute("pragma quick_check").fetchone()[0]


def _snapshot_path(now=None) -> Path:
    """Chemin de snapshot unique, même pour deux exécutions rapprochées."""
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S-%f")
    base = root() / "backups" / "compact"
    dest = base / f"compact-{stamp}.db"
    n = 1
    while dest.exists():
        dest = base / f"compact-{stamp}-{n}.db"
        n += 1
    return dest


def snapshot_verified(dest: Path) -> Path:
    """Snapshot SQLite cohérent puis vérifié (intégrité + contenu) (#39)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    source = root() / "hot/db"
    with sqlite3.connect(source) as src, sqlite3.connect(dest) as snap:
        src.backup(snap)
        tables = [
            r[0]
            for r in src.execute(
                "select name from sqlite_master where type='table'"
                " and name not like 'sqlite_%'"
            )
        ]
    with sqlite3.connect(dest) as snap:
        integrity = snap.execute("pragma quick_check").fetchone()[0]
        if integrity != INTEGRITY_OK:
            raise RuntimeError(f"Snapshot invalide : {integrity}")
        counts = {
            t: snap.execute(f"select count(*) from {t}").fetchone()[0] for t in tables
        }
    with sqlite3.connect(source) as src:
        for table, count in counts.items():
            if src.execute(f"select count(*) from {table}").fetchone()[0] != count:
                raise RuntimeError(f"Snapshot divergent sur la table {table}")
    return dest


def _sessions(d, sid):
    if sid is not None:
        return [r["id"] for r in rows(d, "select id from sessions where id=?", sid)]
    return [r["id"] for r in rows(d, "select id from sessions order by id")]


def inventory(d, sid=None) -> dict:
    """Inventaire des ops par session et par origine, sans mutation (#39)."""
    sessions = []
    for sid_ in _sessions(d, sid):
        by_origin = rows(
            d,
            "select origin, count(*) as n,"
            " coalesce(sum(length(payload)),0) as bytes from ops where sid=?"
            " group by origin order by origin",
            sid_,
        )
        total = d.execute(
            "select count(*), coalesce(sum(length(payload)),0) from ops where sid=?",
            (sid_,),
        ).fetchone()
        sessions.append(
            {
                "sid": sid_,
                "ops": total[0],
                "payload_bytes": total[1],
                "by_origin": {r["origin"]: {"ops": r["n"], "bytes": r["bytes"]} for r in by_origin},
                "assets": d.execute(
                    "select count(*) from assets where sid=?", (sid_,)
                ).fetchone()[0],
                "job_versions": d.execute(
                    "select count(*) from job_versions j join assets a on a.id=j.asset"
                    " where a.sid=?",
                    (sid_,),
                ).fetchone()[0],
            }
        )
    return {"sessions": sessions}


def analyze_session(d, sid: int) -> dict:
    """Analyse des chaînes d'upgrades par ancre, avec verdicts de sécurité (#39).

    Une chaîne est une suite d'ops ``upgrade`` rattachées à la même ancre
    (``oid`` préfixé par ``audio:<aid>:``). Les bloqueurs listés interdisent
    toute suppression tant que la preuve d'équivalence (phase 2) n'existe pas ;
    même sans bloqueur, le verdict reste « candidate » et non « sûr ».
    """
    ops = rows(d, "select rev,origin,payload,oid from ops where sid=? order by rev", sid)
    edit_requests = {
        r["key"][len("edit-request:") :]
        for r in rows(d, "select key from runtime where key like 'edit-request:%'")
    }

    spans = anchors(d, sid)
    chains = []
    bases = [
        op
        for op in ops
        if op["origin"] in BASE_ORIGINS
        and op["oid"].startswith("audio:")
        and ":" not in op["oid"][len("audio:") :]
    ]
    for base in bases:
        aid = base["oid"][len("audio:") :]
        prefix = base["oid"] + ":"
        chain = [op for op in ops if op["rev"] > base["rev"] and op["oid"].startswith(prefix)]
        if len(chain) < 2:
            continue
        revs = {op["rev"] for op in chain}
        edits = [Edit.model_validate_json(op["payload"]) for op in chain]
        lo_pos = min(e.pos for e in edits)
        hi_pos = max(e.pos + len(e.insert) for e in edits)
        blockers = []
        for op in ops:
            if base["rev"] < op["rev"] <= max(revs) and op["rev"] not in revs:
                blockers.append(f"interleaved:{op['origin']}:{op['rev']}")
        for op in chain:
            if op["oid"] in edit_requests:
                blockers.append(f"edit-request:{op['oid']}")
            if op["origin"] not in CHAIN_ORIGINS:
                blockers.append(f"origin:{op['origin']}:{op['rev']}")
        for other, span in spans.items():
            if other == aid:
                continue
            if span[0] < hi_pos and span[1] > lo_pos:
                blockers.append(f"overlapping-anchor:{other}")
        chains.append(
            {
                "asset": aid,
                "base_rev": base["rev"],
                "chain_ops": len(chain),
                "chain_bytes": sum(len(op["payload"]) for op in chain),
                "body_region": [lo_pos, hi_pos],
                "blockers": sorted(set(blockers)),
                "verdict": "blocked" if blockers else "candidate",
            }
        )
    return {"sid": sid, "chains": chains}


def run(sid=None, apply=False) -> dict:
    """Exécute la simulation (ou prépare --apply sans supprimer) (#39, phase 1)."""
    started = time.monotonic()
    report = {"phase": 1, "apply": bool(apply), "sid": sid}
    with db() as d:
        integrity = _quick_check(d)
        report["integrity"] = integrity
        if integrity != INTEGRITY_OK:
            report["aborted"] = f"intégrité SQLite : {integrity}"
            return report
        report["inventory"] = inventory(d, sid)
        report["analysis"] = [
            analyze_session(d, s) for s in _sessions(d, sid)
        ]
    candidates = [
        c
        for a in report["analysis"]
        for c in a["chains"]
        if c["verdict"] == "candidate"
    ]
    blocked = [
        c for a in report["analysis"] for c in a["chains"] if c["verdict"] == "blocked"
    ]
    total_bytes = sum(s["payload_bytes"] for s in report["inventory"]["sessions"])
    candidate_bytes = sum(c["chain_bytes"] for c in candidates)
    report["measurements"] = {
        "ops_total": sum(s["ops"] for s in report["inventory"]["sessions"]),
        "payload_bytes_total": total_bytes,
        "chains_candidates": len(candidates),
        "chains_blocked": len(blocked),
        "candidate_bytes": candidate_bytes,
        "projected_savings_ratio": (
            round(candidate_bytes / total_bytes, 4) if total_bytes else 0.0
        ),
        "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
    }
    if apply:
        dest = _snapshot_path()
        report["snapshot"] = str(snapshot_verified(dest))
        report["apply_refused"] = True
        report["refusal"] = (
            "Phase 2 requise : preuve d'équivalence du rejeu (ancres, rebase, "
            "idempotence par oid) avant toute suppression — voir ADR-0039. "
            "Snapshot vérifié conservé, aucune op supprimée."
        )
    return report


def format_report(report: dict) -> str:
    """Rendu humain de la simulation (#39)."""
    lines = [
        "Ambient compact — simulation (phase 1, aucune suppression)",
        f"Intégrité SQLite : {report.get('integrity')}",
    ]
    if report.get("aborted"):
        lines.append(f"ABANDON : {report['aborted']}")
        return "\n".join(lines) + "\n"
    for s in report["inventory"]["sessions"]:
        lines.append(
            f"Session {s['sid']} : {s['ops']} ops, {s['payload_bytes']} octets de payload, "
            f"{s['assets']} assets, {s['job_versions']} versions brutes (conservées)"
        )
        for origin, stats in sorted(s["by_origin"].items()):
            lines.append(f"  - {origin}: {stats['ops']} ops, {stats['bytes']} octets")
    for a in report["analysis"]:
        for c in a["chains"]:
            lines.append(
                f"Chaîne ancre {c['asset']} (base rev {c['base_rev']}) : "
                f"{c['chain_ops']} upgrades, {c['chain_bytes']} octets, "
                f"verdict {c['verdict']}"
            )
            for b in c["blockers"]:
                lines.append(f"    bloqueur : {b}")
    m = report["measurements"]
    lines.append(
        f"Mesures : {m['ops_total']} ops, {m['payload_bytes_total']} octets, "
        f"{m['chains_candidates']} chaînes candidates, {m['chains_blocked']} bloquées, "
        f"économie projetée {m['projected_savings_ratio'] * 100:.1f} %, "
        f"{m['elapsed_ms']} ms"
    )
    if report.get("snapshot"):
        lines.append(f"Snapshot vérifié : {report['snapshot']}")
    if report.get("refusal"):
        lines.append(f"APPLICATION REFUSÉE : {report['refusal']}")
    return "\n".join(lines) + "\n"
