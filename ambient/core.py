import importlib.util
import json
import re
import time

from pydantic import BaseModel, Field

from . import observability
from .config import PROFILE_PRIORITY
from .store import rows
from .timeline import get_reference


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


MAX_TITLE_CHARS = 200  # #115 : longueur bornée du titre manuel


def rename(d, sid, title: str) -> str:
    """#115 : renomme manuellement une session (titre seul).

    ``body`` et ``rev`` ne sont pas modifiés. Titre non vide et borné ;
    trace d'audit structurée sans le titre (contenu potentiellement privé).
    Retourne le titre validé.
    """
    title = title.strip()
    if not title:
        raise ValueError("Titre vide")
    if len(title) > MAX_TITLE_CHARS:
        raise ValueError(f"Titre trop long (>{MAX_TITLE_CHARS} caractères)")
    session(d, sid)  # KeyError si la session n'existe pas
    d.execute("update sessions set title=? where id=?", (title, sid))
    from . import observability

    observability.log_event(
        "SESSION.RENAMED", component="core", ids={"sid": sid}
    )
    return title


def rebase_position(pos: int, before: str, op: Edit) -> int:
    end = pos + len(before)
    op_end = op.pos + len(op.before)
    if not before and op.before and op.pos == pos:
        raise Conflict
    if op_end <= pos:
        return pos + len(op.insert) - len(op.before)
    if op.pos < end:
        raise Conflict
    return pos


def rebase_edit(d, sid: int, e: Edit) -> int:
    pos = e.pos
    for row in rows(
        d,
        "select origin,payload from ops where sid=? and rev>? order by rev",
        sid,
        e.base,
    ):
        if row["origin"] not in ("append", "chronological", "upgrade"):
            raise Conflict
        pos = rebase_position(pos, e.before, Edit.model_validate_json(row["payload"]))
    return pos


def change(d, sid, e, origin="human"):
    original_data = e.model_dump_json()
    prev = d.execute(
        "select sid,rev,payload,origin from ops where oid=?", (e.oid,)
    ).fetchone()
    if prev:
        original = d.execute(
            "select value from runtime where key=?", ("edit-request:" + e.oid,)
        ).fetchone()
        expected = original[0] if original else prev[2]
        if (sid, original_data, origin) != (prev[0], expected, prev[3]):
            raise Conflict
        return prev[1]
    s = session(d, sid)
    if e.base > s["rev"]:
        raise Conflict
    pos = rebase_edit(d, sid, e)
    end = pos + len(e.before)
    if end > len(s["body"]) or s["body"][pos:end] != e.before:
        raise Conflict
    applied = e.model_copy(update={"base": s["rev"], "pos": pos})
    data = applied.model_dump_json()
    body = s["body"][:pos] + e.insert + s["body"][end:]
    rev = s["rev"] + 1
    d.execute(
        "insert into ops(sid,rev,origin,payload,oid) values(?,?,?,?,?)",
        (sid, rev, origin, data, e.oid),
    )
    if data != original_data:
        d.execute(
            "insert into runtime(key,value) values(?,?)",
            ("edit-request:" + e.oid, original_data),
        )
    d.execute("update sessions set body=?,rev=? where id=?", (body, rev, sid))
    d.execute("delete from search where rowid=?", (sid,))
    d.execute("insert into search(rowid,body) values(?,?)", (sid, body))
    return rev


def finish(d, j, text):
    # Archive la version précédente avant de mettre à jour
    prev = d.execute(
        "select result,events from jobs where id=?", (j["id"],)
    ).fetchone()
    if prev and prev["result"] is not None:
        d.execute(
            "insert into job_versions(job_id,asset,profile,result,events,created) values(?,?,?,?,?,?)",
            (j["id"], j["asset"], j["profile"], prev["result"], prev["events"], time.time()),
        )
    if not d.execute(
        "update jobs set state='completed',result=? where id=? and state='running'",
        (text, j["id"]),
    ).rowcount:
        return
    sid = j["sid"]
    asset = j["asset"]
    d.execute("update assets set done=? where id=?", (time.time(), asset))
    reconcile(d, sid, asset, j["profile"], text)


def propose(d, sid, asset, profile, text, rev):
    d.execute(
        "insert or replace into documents(sid,rev,kind,source,value) values(?,?,?,?,?)",
        (sid, rev, f"stt_proposal:{profile}", asset, text.strip()),
    )


def select_asset_version(
    d, sid: int, asset: str, profile: str, text: str | None = None, force: bool = False
) -> dict:
    """#80 : choix explicite et réversible d'une version STT sans écraser les éditions humaines."""
    s = session(d, sid)
    oid = "audio:" + asset
    prior = d.execute("select rev,payload from ops where oid=?", (oid,)).fetchone()
    if not prior:
        raise KeyError("Asset sans ancre dans cette session")
    if text is None:
        row = d.execute(
            "select result from jobs where asset=? and profile=? and state='completed' order by id desc limit 1",
            (asset, profile),
        ).fetchone()
        if not row or not (row["result"] or "").strip():
            raise KeyError("Version introuvable pour ce profil")
        text = row["result"]
    anchor = Edit.model_validate_json(prior["payload"])
    pos = anchor.pos
    expected = anchor.insert
    overlap = False
    for r in rows(
        d,
        "select origin,payload,oid from ops where sid=? and rev>? order by rev",
        sid,
        prior["rev"],
    ):
        op = Edit.model_validate_json(r["payload"])
        if (
            r["origin"] in ("upgrade", "version_choice")
            and r["oid"].startswith(oid + ":")
            and op.pos == pos
            and op.before == expected
        ):
            expected = op.insert
            continue
        try:
            pos = rebase_position(pos, expected, op)
        except Conflict:
            overlap = True
            break
    if (overlap or s["body"][pos : pos + len(expected)] != expected) and not force:
        raise ValueError("HUMAN_EDIT_CONFLICT")
    replacement = (
        ("\n" if expected.startswith("\n") else "")
        + text.strip()
        + ("\n" if expected.endswith("\n") else "")
    )
    if expected == replacement:
        return {"rev": s["rev"], "asset": asset, "profile": profile, "before": expected, "after": replacement}
    rev = change(
        d,
        sid,
        Edit(
            oid=f"{oid}:choice:{profile}:{s['rev']}",
            base=s["rev"],
            pos=pos,
            before=expected,
            insert=replacement,
        ),
        "version_choice",
    )
    return {"rev": rev, "asset": asset, "profile": profile, "before": expected, "after": replacement}


def known_start(d, asset, start=None):
    """Début audio connu d'un asset (#140) : appelant, ligne assets, mémo runtime.

    Le mémo ``asset-start:<aid>`` est écrit dès le premier partiel, avant que
    la ligne ``assets`` n'existe : l'ordre canonique ne doit pas dépendre de
    la visibilité temporaire de cette ligne.
    """
    if start is not None:
        return float(start)
    row = d.execute("select start from assets where id=?", (asset,)).fetchone()
    if row:
        return float(row["start"])
    memo = d.execute(
        "select value from runtime where key=?", ("asset-start:" + asset,)
    ).fetchone()
    return float(memo["value"]) if memo else None


def following_anchor(d, sid, asset, start, spans):
    """Ancre du clip suivant dans l'ordre audio parmi les ancres posées (#140).

    Contrairement à la jointure SQL historique, le clip suivant n'a pas besoin
    de sa ligne ``assets`` : son début mémorisé suffit. Retourne
    ``(asset suivant, ligne assets visible)`` ; ``(None, None)`` si le début
    courant est inconnu (repli historique : fin de document).
    """
    if start is None:
        return None, None
    starts = {
        r["id"]: float(r["start"])
        for r in d.execute("select id,start from assets where sid=?", (sid,))
    }
    for r in d.execute(
        "select key,value from runtime where key like 'asset-start:%'"
    ):
        starts.setdefault(r["key"][len("asset-start:") :], float(r["value"]))
    best = None
    for aid in spans:
        other = starts.get(aid)
        if aid == asset or other is None:
            continue
        key = (other, aid)
        if key > (start, asset) and (best is None or key < best):
            best = key
    if best is None:
        return None, None
    aid = best[1]
    visible = (
        d.execute("select 1 from assets where id=?", (aid,)).fetchone() is not None
    )
    return aid, visible


def placement_event(sid, asset, profile, rev, origin, pos, following=None, visible=None):
    observability.log_event(
        "TRANSCRIPT.RECONCILE",
        component="core",
        ids={"sid": sid, "asset": asset, "profile": profile},
        rev=rev,
        origin=origin,
        pos=pos,
        following=following,
        following_visible=visible,
    )


def reconcile(d, sid, asset, profile, text, start=None):
    s = session(d, sid)
    oid = "audio:" + asset
    if not text.strip():
        return
    if (
        profile == "partial"
        and d.execute(
            "select 1 from jobs where asset=? and state='completed'", (asset,)
        ).fetchone()
    ):
        return
    prior = d.execute("select rev,payload from ops where oid=?", (oid,)).fetchone()
    if prior:
        # #104 : politique de priorité explicite (config.PROFILE_PRIORITY),
        # indépendante de l'ordre d'arrivée. Un profil ne remplace une
        # transcription existante que s'il est strictement plus prioritaire ;
        # sinon la substitution est refusée (ex. Nano ne peut pas écraser
        # Turbo ou 2B).
        others = d.execute(
            "select profile from jobs where asset=? and state='completed' and profile!=?",
            (asset, profile),
        ).fetchall()
        if others:
            current = PROFILE_PRIORITY.get(profile, 0)
            if any(current <= PROFILE_PRIORITY.get(r["profile"], 0) for r in others):
                return
        anchor = Edit.model_validate_json(prior["payload"])
        pos = anchor.pos
        expected = anchor.insert
        overlap = False
        for r in rows(
            d,
            "select origin,payload,oid from ops where sid=? and rev>? order by rev",
            sid,
            prior["rev"],
        ):
            op = Edit.model_validate_json(r["payload"])
            if (
                r["origin"] == "upgrade"
                and r["oid"].startswith(oid + ":")
                and op.pos == pos
                and op.before == expected
            ):
                expected = op.insert
                continue
            try:
                pos = rebase_position(pos, expected, op)
            except Conflict:
                overlap = True
                break
        replacement = (
            ("\n" if expected.startswith("\n") else "")
            + text.strip()
            + ("\n" if expected.endswith("\n") else "")
        )
        if expected != replacement:
            if overlap or s["body"][pos : pos + len(expected)] != expected:
                propose(d, sid, asset, profile, text, s["rev"])
                placement_event(sid, asset, profile, s["rev"], "proposal", pos)
                return
            try:
                rev = change(
                    d,
                    sid,
                    Edit(
                        oid=f"{oid}:{profile}:{s['rev']}"
                        if profile == "partial"
                        else f"{oid}:{profile}",
                        base=s["rev"],
                        pos=pos,
                        before=expected,
                        insert=replacement,
                    ),
                    "upgrade",
                )
            except Conflict:
                propose(d, sid, asset, profile, text, s["rev"])
                placement_event(sid, asset, profile, s["rev"], "proposal", pos)
                return
            placement_event(sid, asset, profile, rev, "upgrade", pos)
        return
    known = known_start(d, asset, start)
    if known is not None:
        d.execute(
            "insert or replace into runtime(key,value) values(?,?)",
            ("asset-start:" + asset, repr(known)),
        )
    spans = anchors(d, sid)
    following, visible = following_anchor(d, sid, asset, known, spans)
    pos = spans[following][0] if following else len(s["body"])
    middle = pos < len(s["body"])
    # Insert at a line boundary. Never split a replacement or an annotation.
    if middle and s["body"][pos] != "\n":
        pos = s["body"].rfind("\n", 0, pos) + 1
        insert = text.strip() + "\n"
    else:
        insert = ("\n" if s["body"] else "") + text.strip()
    origin = "chronological" if middle else "append"
    try:
        rev = change(
            d,
            sid,
            Edit(
                oid=oid,
                base=s["rev"],
                pos=pos,
                before="",
                insert=insert,
            ),
            origin,
        )
    except Conflict:
        propose(d, sid, asset, profile, text, s["rev"])
        placement_event(sid, asset, profile, s["rev"], "proposal", pos, following, visible)
        return
    placement_event(sid, asset, profile, rev, origin, pos, following, visible)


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


# --- Décorations éditeur (provenance visuelle, sans marquage textuel) ---


MD_PATTERNS = [
    (re.compile(r"^#{1,6}\s"), "heading"),
    (re.compile(r"\*\*[^*]+\*\*"), "bold"),
    (re.compile(r"\*[^*]+\*"), "italic"),
    (re.compile(r"__[^_]+__"), "bold"),
    (re.compile(r"_[^_]+_"), "italic"),
    (re.compile(r"`[^`]+`"), "code"),
    (re.compile(r"^[-*+]\s"), "bullet"),
    (re.compile(r"^\d+\.\s"), "numbered"),
    (re.compile(r"\[[^\]]+\]\([^)]+\)"), "link"),
    (re.compile(r"^>\s"), "quote"),
]


def markdown_spans(body: str) -> list[dict]:
    """Parseur Markdown déterministe et tolérant. Retourne des plages de syntaxe."""
    spans = []
    lines = body.split("\n")
    for i, line in enumerate(lines):
        line_start = sum(len(x) + 1 for x in lines[:i])
        for pattern, kind in MD_PATTERNS:
            for m in pattern.finditer(line):
                spans.append(
                    {
                        "start": line_start + m.start(),
                        "end": line_start + m.end(),
                        "kind": "markdown_" + kind,
                    }
                )
    return spans


def provenance_spans(d, sid) -> list[dict]:
    """Track provenance of text ranges through all operations.

    Retourne des plages [start, end, origin, oid] remappées dans la révision courante.
    """
    spans: list[list] = []  # [start, end, origin, oid]
    for row in d.execute(
        "select origin,payload,oid from ops where sid=? order by rev", (sid,)
    ):
        op = Edit.model_validate_json(row["payload"])
        origin = row["origin"]
        oid = row["oid"]
        if not op.insert:
            continue
        if origin == "append":
            spans.append([op.pos, op.pos + len(op.insert), origin, oid])
            continue
        end = op.pos + len(op.before)
        delta = len(op.insert) - len(op.before)
        new_spans = []
        for span in spans:
            start, span_end, s_origin, s_oid = span
            if end <= start:
                new_spans.append([start + delta, span_end + delta, s_origin, s_oid])
            elif op.pos >= span_end:
                new_spans.append(span)
            else:
                # Chevauchement : on tronque la plage existante
                if start < op.pos:
                    new_spans.append([start, op.pos, s_origin, s_oid])
                if span_end > end:
                    new_spans.append([end, span_end + delta, s_origin, s_oid])
        spans = new_spans
        spans.append([op.pos, op.pos + len(op.insert), origin, oid])
    return [
        {"start": s, "end": e, "origin": o, "oid": oid}
        for s, e, o, oid in spans
        if e > s
    ]


def decorations(d, sid) -> list[dict]:
    """Calcule les décorations éditeur pour la révision courante.

    Chaque décoration : {start, end, kind, origin, state, approximate}.
    kinds : annotation, tag, speaker, markdown_*, human, append, chronological, upgrade
    """
    s = session(d, sid)
    body = s["body"]
    decs: list[dict] = []

    # 1. Provenance depuis les opérations
    finalized = {
        row[0]
        for row in d.execute(
            "select distinct asset from jobs join assets on assets.id=asset where sid=? and state='completed' and trim(result)!=''",
            (sid,),
        )
    }
    for span in provenance_spans(d, sid):
        kind = span["origin"]
        oid = span["oid"]
        provisional = (
            (kind == "append" or (kind == "upgrade" and ":partial:" in oid))
            and oid.startswith("audio:")
            and oid.split(":")[1] not in finalized
        )
        if provisional:
            kind = "machine_append"
        elif kind == "human":
            kind = "human_correction"
        elif kind == "append":
            kind = (
                "machine_chronological"
                if oid.startswith("audio:")
                else "machine_append"
            )
        elif kind == "chronological":
            kind = "machine_chronological"
        elif kind == "upgrade":
            kind = "machine_upgrade"
        decs.append(
            {
                "start": span["start"],
                "end": span["end"],
                "kind": kind,
                "origin": span["origin"],
                "state": "provisional" if provisional else "applied",
                "approximate": False,
            }
        )

    # 2. Structure depuis le parsing du body
    meta = parse(body)
    lines = body.split("\n")
    for line_no, line in meta["annotations"]:
        start = sum(len(x) + 1 for x in lines[: line_no - 1])
        decs.append(
            {
                "start": start,
                "end": start + len(line),
                "kind": "annotation",
                "origin": "human",
                "state": "applied",
                "approximate": False,
            }
        )
    for line_no, _name, _ in meta["speakers"]:
        start = sum(len(x) + 1 for x in lines[: line_no - 1])
        line = lines[line_no - 1]
        m = re.match(r"^@([^:\n]+):", line)
        if m:
            decs.append(
                {
                    "start": start,
                    "end": start + m.end(),
                    "kind": "speaker",
                    "origin": "human",
                    "state": "applied",
                    "approximate": False,
                }
            )
    for line_no, tag in meta["tags"]:
        start = sum(len(x) + 1 for x in lines[: line_no - 1])
        idx = body.find(tag, start, start + len(lines[line_no - 1]))
        if idx >= 0:
            decs.append(
                {
                    "start": idx,
                    "end": idx + len(tag),
                    "kind": "tag",
                    "origin": "human",
                    "state": "applied",
                    "approximate": False,
                }
            )

    # 3. Markdown manuel
    for span in markdown_spans(body):
        decs.append(
            {
                "start": span["start"],
                "end": span["end"],
                "kind": span["kind"],
                "origin": "human",
                "state": "applied",
                "approximate": False,
            }
        )

    # Trier par position
    decs.sort(key=lambda x: (x["start"], x["end"]))
    return decs


def transcript(d, sid):
    s = session(d, sid)
    meta = parse(s["body"])
    profiles = dict(d.execute("select alias,id from speakers"))
    spans = anchors(d, sid)
    passages = rows(
        d,
        "select id,source,start,ms,volume='purged' as purged from assets"
        " where sid=? and id not like 'tech-%' order by start",  # #102 : pas les assets techniques
        sid,
    )
    for p in passages:
        p["range"] = spans.get(p["id"])
        p["timeline"] = get_reference(d, p["id"]).model_dump(mode="json")
    return dict(
        **s,
        **meta,
        profiles={alias: profiles.get(alias) for _, _, alias in meta["speakers"]},
        passages=passages,
        decorations=decorations(d, sid),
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


# --- Sessions : fusion, découpage, continuation (#28) ---


def merge(d, target_sid, source_sid):
    """Fusionne source_sid dans target_sid.

    Concatène le texte de source à target, réassigne les assets et copie les ops
    avec de nouveaux oid (préfixés par le sid source) pour préserver les ancrages.
    Marque source comme fusionnée dans runtime pour l'audit.
    Retourne le rev de target après fusion.
    """
    target = session(d, target_sid)
    source = session(d, source_sid)
    if target_sid == source_sid:
        raise Conflict("Impossible de fusionner une session avec elle-même")
    # Vérifie que source n'a pas déjà été fusionnée
    existing = d.execute(
        "select value from runtime where key=?", (f"merged:{source_sid}",)
    ).fetchone()
    if existing:
        raise Conflict(f"Session {source_sid} déjà fusionnée")
    # Concatène les textes (source après target, sur une nouvelle ligne)
    sep = "\n" if target["body"] and source["body"] else ""
    new_body = target["body"] + sep + source["body"]
    # Réassigne les assets de source vers target
    d.execute("update assets set sid=? where sid=?", (target_sid, source_sid))
    # Copie les ops de source vers target avec de nouveaux oid uniques
    offset = len(target["body"]) + len(sep)
    source_ops = rows(d, "select origin,payload,oid from ops where sid=? order by rev", source_sid)
    rev = target["rev"]
    for op in source_ops:
        rev += 1
        payload = json.loads(op["payload"])
        payload["pos"] += offset
        payload["base"] += target["rev"]
        new_oid = f"merged:{source_sid}:{op['oid']}"
        d.execute(
            "insert into ops(sid,rev,origin,payload,oid) values(?,?,?,?,?)",
            (target_sid, rev, op["origin"], json.dumps(payload), new_oid),
        )
    # Met à jour target avec le texte concaténé
    d.execute(
        "update sessions set body=?,rev=? where id=?",
        (new_body, rev, target_sid),
    )
    d.execute("delete from search where rowid=?", (target_sid,))
    d.execute("insert into search(rowid,body) values(?,?)", (target_sid, new_body))
    # Marque source comme fusionnée (audit) — les ops originales restent dans source
    d.execute(
        "insert into runtime values(?,?)",
        (f"merged:{source_sid}", str(target_sid)),
    )
    # Met à jour le titre de source pour l'audit
    d.execute(
        "update sessions set title=? where id=?",
        (f"[fusionnée dans {target_sid}] {source['title']}", source_sid),
    )
    return rev


def split(d, sid, pos):
    """Divise une session en deux à la position de caractère pos.

    Crée une nouvelle session avec le texte après pos.
    Réassigne les assets dont l'ancre est après pos vers la nouvelle session.
    Retourne le nouvel id de session.
    """
    s = session(d, sid)
    if pos <= 0 or pos >= len(s["body"]):
        raise Conflict(f"Position de split invalide : {pos}")
    # Vérifie que la session n'a pas déjà été split
    existing = d.execute(
        "select value from runtime where key like ?", (f"split:{sid}:%",)
    ).fetchone()
    if existing:
        raise Conflict(f"Session {sid} déjà divisée")
    body_before = s["body"][:pos]
    body_after = s["body"][pos:]
    # Crée la nouvelle session avec le texte après pos
    new_sid = create(d, title=f"{s['title']} (suite)", active=None)
    d.execute(
        "update sessions set body=?,rev=? where id=?",
        (body_after, 1, new_sid),
    )
    d.execute("insert into search(rowid,body) values(?,?)", (new_sid, body_after))
    # Met à jour la session originale
    d.execute(
        "update sessions set body=?,rev=? where id=?",
        (body_before, s["rev"] + 1, sid),
    )
    d.execute("delete from search where rowid=?", (sid,))
    d.execute("insert into search(rowid,body) values(?,?)", (sid, body_before))
    # Réassigne les assets dont l'ancre est après pos
    spans = anchors(d, sid)
    for asset_id, span in spans.items():
        if span and span[0] >= pos:
            d.execute("update assets set sid=? where id=?", (new_sid, asset_id))
    # #150 : les jobs restent liés à leur asset par identifiant ; la session
    # d'un job est dérivée de assets.sid. Tout réassigner les jobs vers le
    # premier asset de la nouvelle session corromprait leur liaison
    # (unicité asset,profile violée ou travaux sur le mauvais extrait).
    # Les assignments locuteurs lient sid ET asset : leur sid suit l'asset.
    d.execute(
        "update speaker_assignments set sid=? where asset in (select id from assets where sid=?)",
        (new_sid, new_sid),
    )
    # Marque le split dans runtime (audit)
    d.execute(
        "insert into runtime values(?,?)",
        (f"split:{sid}:{new_sid}", str(pos)),
    )
    return new_sid


def continue_session(d, sid):
    """Rouvre une session close pour continuation.

    Met active à maintenant si la session était close.
    Ne crée pas de fausse continuité : la session garde son historique.
    Retourne le rev inchangé.
    """
    s = session(d, sid)
    now = time.time()
    # Si la session est active depuis plus de 5 min, on la considère close
    if s["active"] and now - s["active"] > 300:
        d.execute("update sessions set active=? where id=?", (now, sid))
        return s["rev"]
    if not s["active"]:
        d.execute("update sessions set active=? where id=?", (now, sid))
        return s["rev"]
    raise Conflict("Session déjà active")


# --- Profils vocaux enrichis (#30) ---

SHERPA_AVAILABLE = importlib.util.find_spec("sherpa_onnx") is not None


def compute_embedding(audio_path):
    """Calcule un embedding vocal via sherpa-onnx si disponible.

    Retourne None si sherpa-onnx ou le modèle n'est pas disponible.
    L'embedding est une liste de floats (vecteur).
    """
    if not SHERPA_AVAILABLE:
        return None
    # TODO: charger le modèle sherpa-onnx de speaker embedding
    # Nécessite un modèle .onnx installé dans root()/models
    # Non validé : pas de modèle fourni dans l'environnement de dev
    return None


def confirm_speaker(d, sid, alias, name=None, asset=None, origin="manual"):
    """Confirme ou crée un profil vocal pour un alias.

    L'attribution manuelle est prioritaire.
    Si un embedding est calculé (sherpa-onnx disponible), il est stocké.
    Retourne l'id du profil.
    """
    alias_norm = alias.casefold().strip()
    if not alias_norm:
        raise KeyError("Alias vide")
    # Vérifie si le profil existe
    existing = d.execute(
        "select * from speaker_profiles where alias=?", (alias_norm,)
    ).fetchone()
    now = time.time()
    if existing:
        # Met à jour le nom si fourni
        if name and name != existing["name"]:
            d.execute(
                "update speaker_profiles set name=?,updated=? where id=?",
                (name, now, existing["id"]),
            )
        profile_id = existing["id"]
    else:
        # Calcule l'embedding si un asset est fourni
        embedding = None
        embedding_model = None
        if asset:
            emb = compute_embedding(None)  # audio_path à résoudre
            if emb is not None:
                import json as _json
                embedding = _json.dumps(emb).encode()
                embedding_model = "sherpa-onnx-unspecified"
        cur = d.execute(
            "insert into speaker_profiles(alias,name,embedding,embedding_model,created,updated) values(?,?,?,?,?,?)",
            (alias_norm, name or alias, embedding, embedding_model, now, now),
        )
        profile_id = cur.lastrowid
    # Enregistre l'assignation avec provenance
    if asset:
        d.execute(
            "insert into speaker_assignments(sid,asset,alias,profile_id,origin,provenance,created) values(?,?,?,?,?,?,?)",
            (sid, asset, alias_norm, profile_id, origin, "manual confirmation", now),
        )
    # Met aussi à jour l'ancienne table speakers pour compatibilité
    d.execute(
        "insert or ignore into speakers(alias,name) values(?,?)",
        (alias_norm, name or alias),
    )
    return profile_id


def detect_speaker_conflicts(d, sid):
    """Détecte les conflits de speakers dans une session.

    Un conflit existe si deux assets avec le même alias ont des embeddings
    différents (voix différentes) ou si un alias est assigné à plusieurs profils.
    Retourne une liste de conflits.
    """
    conflicts = []
    # Récupère les assignations de la session
    assignments = rows(
        d,
        "select asset,alias,profile_id from speaker_assignments where sid=?",
        sid,
    )
    # Groupe par alias
    by_alias: dict[str, list] = {}
    for a in assignments:
        by_alias.setdefault(a["alias"], []).append(a)
    for alias, items in by_alias.items():
        if len(items) > 1:
            # Vérifie si les profiles sont différents
            profile_ids = {i["profile_id"] for i in items}
            if len(profile_ids) > 1:
                conflicts.append({
                    "alias": alias,
                    "type": "multiple_profiles",
                    "assets": [i["asset"] for i in items],
                    "profile_ids": list(profile_ids),
                })
    # Détecte aussi les assets sans assignation mais avec un label @ dans le texte
    s = session(d, sid)
    meta = parse(s["body"])
    labeled_names = {name.casefold() for _, name, _ in meta["speakers"]}
    assigned_aliases = {a["alias"] for a in assignments}
    # Ajoute les alias des profils confirmés (même sans asset)
    confirmed = {r[0] for r in d.execute("select alias from speaker_profiles")}
    assigned_aliases |= confirmed
    for name in labeled_names - assigned_aliases:
        conflicts.append({
            "alias": name,
            "type": "unassigned_label",
            "message": f"Label @{name} dans le texte sans profil assigné",
        })
    return conflicts


def reassign_speaker(d, sid, asset, new_alias, origin="reassigned"):
    """Réassigne un asset à un nouveau profil vocal avec provenance conservée.

    L'ancienne assignation est conservée dans speaker_assignments.
    Retourne le nouvel id de profil.
    """
    new_alias_norm = new_alias.casefold().strip()
    if not new_alias_norm:
        raise KeyError("Alias vide")
    # Vérifie que l'asset appartient à la session
    a = d.execute("select sid from assets where id=?", (asset,)).fetchone()
    if not a or a["sid"] != sid:
        raise KeyError(f"Asset {asset} introuvable dans la session {sid}")
    # Crée ou récupère le nouveau profil (sans assignation)
    profile_id = confirm_speaker(d, sid, new_alias_norm, asset=None, origin=origin)
    # Crée l'assignation avec provenance de réassignation
    now = time.time()
    d.execute(
        "insert into speaker_assignments(sid,asset,alias,profile_id,origin,provenance,created) values(?,?,?,?,?,?,?)",
        (sid, asset, new_alias_norm, profile_id, origin, "réassignation depuis alias précédent", now),
    )
    return profile_id


def speaker_profile(d, alias):
    """Récupère un profil vocal par alias."""
    row = d.execute(
        "select * from speaker_profiles where alias=?", (alias.casefold().strip(),)
    ).fetchone()
    return dict(row) if row else None


def speaker_assignments(d, sid):
    """Liste les assignations de speakers d'une session avec provenance."""
    return rows(
        d,
        "select sa.*,sp.name,sp.embedding_model from speaker_assignments sa left join speaker_profiles sp on sa.profile_id=sp.id where sa.sid=? order by sa.created",
        sid,
    )
