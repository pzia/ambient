import importlib.util
import json
import re
import time
import uuid

from pydantic import BaseModel, Field

from . import lexical, observability, reconciliation, speaker_embedding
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


class Layout(BaseModel):
    """Audio and provenance after a structural edit, in Unicode offsets."""

    anchors: dict[str, list[int]] = {}
    protected: set[str] = set()
    chosen: set[str] = set()
    provenance: list[dict] = []


class JournalEdit(Edit):
    # Only the server can attach a layout. The public Edit model ignores extras.
    layout: Layout | None = None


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


def suggest_title(body: str) -> str | None:
    """#187 : proposition de titre locale depuis le transcript (template).

    Première ligne non vide, bornée à ``MAX_TITLE_CHARS``. Calcul pur :
    aucune mutation, aucun appel distant. La proposition reste distincte du
    titre confirmé et ne l'écrase jamais. ``None`` si le transcript est vide
    (mode indisponible explicite).
    """
    for line in body.splitlines():
        candidate = line.strip()
        if candidate:
            return candidate[:MAX_TITLE_CHARS]
    return None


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


# --- #115 phase 1 : état ouvert/fermé et unicité de la cible d'acquisition ---
# L'état est stocké dans la table `runtime` existante (AUCUN changement de
# schéma : user_version reste 1, from_source.py validate() passe). La clé
# unique `open-target` garantit transactionnellement l'unicité : ouvrir une
# autre conversation remplace atomiquement la cible précédente.
OPEN_TARGET_KEY = "open-target"


def open_target(d, sid: int) -> dict:
    """#115 : ouvre ``sid`` comme UNIQUE cible d'acquisition.

    La frontière audio est la révision courante de la session (référence #108) :
    tout nouvel extrait sera rattaché à cette session tant qu'elle reste ouverte.
    Ouvrir une autre conversation ferme implicitement la précédente.
    """
    s = session(d, sid)  # KeyError si la session n'existe pas
    target = {"sid": sid, "rev": s["rev"], "since": time.time()}
    d.execute(
        "insert or replace into runtime values(?,?)",
        (OPEN_TARGET_KEY, json.dumps(target)),
    )
    observability.log_event("SESSION.TARGET_OPENED", component="core", ids={"sid": sid})
    return target


def current_target(d) -> dict | None:
    """#115 : la cible d'acquisition actuellement ouverte, ou None."""
    row = d.execute(
        "select value from runtime where key=?", (OPEN_TARGET_KEY,)
    ).fetchone()
    return json.loads(row[0]) if row else None


def close_target(d, sid: int) -> bool:
    """#115 : ferme la cible si c'est ``sid``. Retourne True si fermé."""
    target = current_target(d)
    if target and target["sid"] == sid:
        d.execute("delete from runtime where key=?", (OPEN_TARGET_KEY,))
        observability.log_event(
            "SESSION.TARGET_CLOSED", component="core", ids={"sid": sid}
        )
        return True
    return False


def is_open(d, sid: int) -> bool:
    """#115 : ``sid`` est-elle la conversation ouverte en acquisition ?"""
    target = current_target(d)
    return bool(target and target["sid"] == sid)


def migrate_active_to_target(d) -> None:
    """#115 : migration des valeurs ``active`` existantes (une seule fois).

    Si aucune cible n'est matérialisée dans ``runtime`` mais qu'une session
    porte un timestamp ``active`` récent (capture en cours avant la mise à
    jour), elle devient la cible ouverte. Idempotent : ne fait rien si la
    cible existe déjà ou si aucune session n'est active récemment.
    """
    if current_target(d) is not None:
        return
    row = d.execute(
        "select id,rev,active from sessions where active is not null"
        " order by active desc limit 1"
    ).fetchone()
    if row and time.time() - row["active"] <= 300:
        open_target(d, row["id"])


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
    op = d.execute(
        "insert into ops(sid,rev,origin,payload,oid) values(?,?,?,?,?)",
        (sid, rev, origin, data, e.oid),
    )
    lexical.observe(d, sid, op.lastrowid, s["body"], body, applied,
                    origin == "human" and getattr(applied, "layout", None) is None)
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
    asset = j["asset"]
    # A worker may have claimed this clip before a split or a merge.
    sid = d.execute("select sid from assets where id=?", (asset,)).fetchone()[0]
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
    spans, protected, _ = audio_layout(d, sid)
    if asset not in spans:
        raise KeyError("Asset sans ancre dans cette session")
    if text is None:
        row = d.execute(
            "select result from jobs where asset=? and profile=? and state='completed' order by id desc limit 1",
            (asset, profile),
        ).fetchone()
        if not row or not (row["result"] or "").strip():
            raise KeyError("Version introuvable pour ce profil")
        text = row["result"]
    pos, end = spans[asset]
    expected = s["body"][pos:end]
    if asset in protected and not force:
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
            oid=f"{oid}:choice:{profile}:{sid}:{s['rev']}",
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
    owner = d.execute("select sid from assets where id=?", (asset,)).fetchone()
    if owner and owner[0] != sid:
        return
    # For successive partials, replay only from this clip's local anchor.
    # An imported anchor lives in a structural edit, not in the original session.
    prior = d.execute(
        "select rev from ops where sid=? and oid=? and origin in ('append','chronological')",
        (sid, oid),
    ).fetchone()
    spans, protected, chosen = audio_layout(d, sid, prior[0] if prior else 1)
    if asset in spans:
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
        pos, end = spans[asset]
        expected = s["body"][pos:end]
        replacement = (
            ("\n" if expected.startswith("\n") else "")
            + text.strip()
            + ("\n" if expected.endswith("\n") else "")
        )
        if expected != replacement:
            if asset in protected or asset in chosen:
                propose(d, sid, asset, profile, text, s["rev"])
                placement_event(sid, asset, profile, s["rev"], "proposal", pos)
                return
            try:
                rev = change(
                    d,
                    sid,
                    Edit(
                        oid=f"{oid}:{profile}:{sid}:{s['rev']}",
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


def audio_layout(d, sid, from_rev=1):
    """Track clip ranges and edits that forbid automatic replacement."""
    spans: dict[str, list[int]] = {}
    protected: set[str] = set()
    chosen: set[str] = set()
    for row in d.execute(
        "select origin,payload from ops where sid=? and rev>=? order by rev",
        (sid, from_rev),
    ):
        op = JournalEdit.model_validate_json(row["payload"])
        if op.layout is not None:
            spans = op.layout.anchors
            protected = op.layout.protected
            chosen = op.layout.chosen
            continue
        origin = row["origin"]
        if origin != "append":
            end = op.pos + len(op.before)
            delta = len(op.insert) - len(op.before)
            for aid, span in spans.items():
                if end <= span[0]:
                    span[0] += delta
                    span[1] += delta
                elif op.pos < span[1]:
                    own = op.oid.startswith(f"audio:{aid}:") and [op.pos, end] == span
                    if own and origin == "version_choice":
                        chosen.add(aid)
                        protected.discard(aid)
                    elif not own or origin != "upgrade":
                        protected.add(aid)
                    span[0] = min(span[0], op.pos)
                    span[1] = max(op.pos + len(op.insert), span[1] + delta)
        if origin in ("append", "chronological"):
            spans[op.oid.removeprefix("audio:")] = [op.pos, op.pos + len(op.insert)]
    return spans, protected, chosen


def anchors(d, sid):
    return audio_layout(d, sid)[0]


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
        op = JournalEdit.model_validate_json(row["payload"])
        if op.layout is not None:
            spans = [
                [r["start"], r["end"], r["origin"], r["oid"]]
                for r in op.layout.provenance
            ]
            continue
        origin = row["origin"]
        oid = row["oid"]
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
                    new_spans.append([end + delta, span_end + delta, s_origin, s_oid])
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
        is_open=is_open(d, sid),  # #115 phase 1 : état ouvert/fermé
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


def editable_session(d, sid):
    s = session(d, sid)
    if s["active"] is not None and s["active"] > time.time() - 300:
        raise Conflict("Session en cours de capture")
    if d.execute("select 1 from runtime where key=?", (f"merged:{sid}",)).fetchone():
        raise Conflict(f"Session {sid} déjà fusionnée")
    return s


def layout_slice(d, sid, start, end, offset=0):
    """Clip the provenance to [start, end) and translate it into the new body."""
    return [
        {
            **span,
            "start": max(start, span["start"]) - start + offset,
            "end": min(end, span["end"]) - start + offset,
        }
        for span in provenance_spans(d, sid)
        if span["start"] < end and span["end"] > start
    ]


def structural_change(d, s, pos, before, insert, layout):
    # Like any manual edit this must conflict with overlapping drafts in SSE.
    return change(
        d,
        s["id"],
        JournalEdit(
            oid=uuid.uuid4().hex,
            base=s["rev"],
            pos=pos,
            before=before,
            insert=insert,
            layout=layout,
        ),
    )


def move_assets(d, source, target, aids):
    # Jobs, versions, WAV and timeline references are keyed by immutable asset ID.
    d.executemany(
        "update assets set sid=? where id=? and sid=?",
        [(target, aid, source) for aid in aids],
    )
    d.execute(
        """update speaker_assignments set sid=?
           where sid=? and asset in (select id from assets where sid=?)""",
        (target, source, target),
    )


def merge(d, target_sid, source_sid):
    """Append one manual edit to the target, preserving both original journals."""
    target = editable_session(d, target_sid)
    source = editable_session(d, source_sid)
    if target_sid == source_sid:
        raise Conflict("Impossible de fusionner une session avec elle-même")
    sep = "\n" if target["body"] and source["body"] else ""
    pos = len(target["body"])
    offset = pos + len(sep)
    ranges, protected, chosen = audio_layout(d, target_sid)
    incoming, corrections, choices = audio_layout(d, source_sid)
    ranges.update({a: [i + offset, j + offset] for a, (i, j) in incoming.items()})
    provenance = provenance_spans(d, target_sid)
    provenance.extend(layout_slice(d, source_sid, 0, len(source["body"]), offset))
    rev = structural_change(
        d, target, pos, "", sep + source["body"],
        Layout(anchors=ranges, protected=protected | corrections, chosen=chosen | choices, provenance=provenance),
    )
    aids = [r[0] for r in d.execute("select id from assets where sid=?", (source_sid,))]
    move_assets(d, source_sid, target_sid, aids)
    # #174 : fusionne les états de réconciliation dans la même transaction.
    source_state = reconciliation.get_state(d, source_sid)
    if source_state.assets or source_state.runs or source_state.hypotheses:
        target_state = reconciliation.get_state(d, target_sid)
        merged_state = reconciliation.merge_states(
            target_state, source_state, target_sid
        )
        reconciliation.save_state(d, merged_state)
        reconciliation.save_state(
            d, reconciliation.ReconciliationState(sid=source_sid)
        )
    if incoming:
        # Keep the source text for audit, but its clips now belong to the target.
        structural_change(
            d, source, 0, "", "", Layout(provenance=provenance_spans(d, source_sid))
        )
    d.execute(
        "insert into runtime values(?,?)",
        (f"merged:{source_sid}", str(target_sid)),
    )
    d.execute(
        "update sessions set title=? where id=?",
        (f"[fusionnée dans {target_sid}] {source['title']}", source_sid),
    )
    return rev


def split(d, sid, pos):
    """Move a suffix and its anchors without ever reassigning a job to another clip."""
    s = editable_session(d, sid)
    body = s["body"]
    if pos <= 0 or pos >= len(body):
        raise Conflict(f"Position de split invalide : {pos}")
    if d.execute("select 1 from runtime where key like ?", (f"split:{sid}:%",)).fetchone():
        raise Conflict(f"Session {sid} déjà divisée")
    ranges, protected, chosen = audio_layout(d, sid)
    left = Layout(provenance=layout_slice(d, sid, 0, pos))
    right = Layout(provenance=layout_slice(d, sid, pos, len(body)))
    for aid, (start, end) in ranges.items():
        # An append includes its leading newline. A cut immediately after that
        # newline must carry the WAV with the words, not the separator.
        if start < pos < end and body[start:pos].strip() and body[pos:end].strip():
            raise Conflict("Couper entre deux extraits audio")
        if start >= pos or (end > pos and not body[start:pos].strip()):
            layout = right
            right.anchors[aid] = [max(start - pos, 0), end - pos]
        else:
            layout = left
            left.anchors[aid] = [start, min(end, pos)]
        if aid in protected:
            layout.protected.add(aid)
        if aid in chosen:
            layout.chosen.add(aid)
    new_sid = create(d, title=f"{s['title']} (suite)")
    structural_change(d, s, pos, body[pos:], "", left)
    structural_change(d, session(d, new_sid), 0, "", body[pos:], right)
    move_assets(d, sid, new_sid, right.anchors)
    # #174 : synchronise l'état de réconciliation avec la scission, dans la
    # même transaction. La partition refuse les cas ambigus (références des
    # deux côtés, cartes temporelles partagées) avant toute perte ; en cas
    # de Conflict, la transaction est annulée atomiquement.
    rec_state = reconciliation.get_state(d, sid)
    if rec_state.assets or rec_state.runs or rec_state.hypotheses:
        old_rec, new_rec = reconciliation.partition_for_split(
            rec_state, set(right.anchors), new_sid
        )
        reconciliation.save_state(d, old_rec)
        reconciliation.save_state(d, new_rec)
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
        # #81 : embedding vocal local optionnel — seulement avec consentement
        # explicite et asset fourni ; moteur simulé réservé aux tests CI.
        # Priorité humaine : aucun calcul automatique en arrière-plan.
        embedding = None
        embedding_model = None
        if asset and speaker_embedding.consent_given(d):
            pcm = speaker_embedding.load_asset_audio(asset)
            emb = (
                speaker_embedding.compute_embedding(
                    pcm, simulated=speaker_embedding.simulated_enabled(d)
                )
                if pcm
                else None
            )
            if emb is not None:
                embedding = json.dumps(emb["vector"]).encode()
                embedding_model = f"{emb['model']}:{emb['version']}"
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


# --- #235 : attribution des locuteurs au niveau du passage de texte ---


def next_speaker_alias(d, sid) -> str:
    """#235 : prochain alias générique « speakerN » disponible pour ``sid``.

    Évite les alias déjà présents dans le texte et les profils confirmés.
    Numérotation déterministe à partir de 1 ; jamais de nom inventé.
    """
    s = session(d, sid)
    used = {alias for _, _, alias in parse(s["body"])["speakers"]}
    used |= {r[0] for r in d.execute("select alias from speaker_profiles")}
    n = 1
    while f"speaker{n}" in used:
        n += 1
    return f"speaker{n}"


def detach_speaker(d, sid, alias: str, line: int | None = None) -> int:
    """#235 : retire le label `@alias:` du texte (désolidarisation d'un passage).

    Si ``line`` est fourni (1-indexé), une seule occurrence est retirée ;
    sinon toutes les occurrences de l'alias le sont. Chaque retrait est une
    édition tracée dans ``ops`` avec ``origin='human'`` (provenance conservée,
    rebase et conflits gérés par ``change``). Retourne le nombre de labels
    retirés. KeyError si l'alias est absent du texte.
    """
    alias_norm = alias.casefold().strip()
    if not alias_norm:
        raise KeyError("Alias vide")
    removed = 0
    while True:
        s = session(d, sid)
        body = s["body"]
        # Dernière occurrence d'abord : les positions des précédentes restent valides.
        target = None
        acc = 0
        for idx, ln in enumerate(body.split("\n")):
            m = re.match(r"^@([^:\n]+):[ ]?", ln)
            if m and m[1].strip().casefold() == alias_norm:
                if line is None or idx + 1 == line:
                    target = (acc, m.group(0))
            acc += len(ln) + 1
        if target is None:
            break
        start, prefix = target
        change(
            d,
            sid,
            Edit(
                oid=uuid.uuid4().hex,
                base=s["rev"],
                pos=start,
                before=prefix,
                insert="",
            ),
            origin="human",
        )
        removed += 1
        if line is not None:
            break
    if removed == 0:
        raise KeyError(f"Alias {alias} absent du texte")
    return removed
