"""#254 : routes des pièces jointes et de l'import audio."""

import json
import subprocess

from fastapi import APIRouter, HTTPException, UploadFile

from .. import api_models, audio
from ..store import db

router = APIRouter(prefix="/api/v1")

ATTACHMENTS_KEY = "attachments"


def _load_attachments() -> list[dict]:
    with db() as d:
        row = d.execute(
            "select value from runtime where key=?", (ATTACHMENTS_KEY,)
        ).fetchone()
        return json.loads(row[0]) if row else []


def _update_attachments(mutator):
    """#152 : applique ``mutator(items) -> items`` dans UNE transaction
    ``begin immediate``. La lecture et l'écriture sont sérialisées entre
    writers concurrentes : aucune modification confirmée n'est perdue."""
    with db(True) as d:
        row = d.execute(
            "select value from runtime where key=?", (ATTACHMENTS_KEY,)
        ).fetchone()
        items = json.loads(row[0]) if row else []
        items = mutator(items)
        d.execute(
            "insert or replace into runtime values(?,?)",
            (ATTACHMENTS_KEY, json.dumps(items)),
        )
        return items


@router.post("/attachments")
async def upload_attachment(file: UploadFile) -> api_models.AttachmentSummary:
    from .. import attachments as att

    content = await file.read()
    try:
        result = att.extract_attachment(file.filename or "attachment", content)
    except att.TooLarge:
        raise HTTPException(413, "Fichier trop volumineux") from None
    except att.UnsupportedFormat:
        raise HTTPException(415, "Format non supporté") from None
    except att.Malformed:
        raise HTTPException(422, "Fichier malformé") from None
    except att.ExtractionError:
        raise HTTPException(422, "Extraction impossible") from None
    item = {
        "id": result["sha256"][:16],
        "filename": result["filename"],
        "format": result["format"],
        "sha256": result["sha256"],
        "size": result["size"],
        "text": result["text"],
        "created_at": __import__("time").time(),
    }
    _update_attachments(lambda items: items + [item])
    # Ne pas retourner le texte complet dans la réponse de liste
    return api_models.AttachmentSummary(
        **{k: v for k, v in item.items() if k != "text"}
    )


@router.get("/attachments")
def list_attachments() -> list[api_models.AttachmentSummary]:
    items = _load_attachments()
    return [
        api_models.AttachmentSummary(
            **{k: v for k, v in item.items() if k != "text"}
        )
        for item in items
    ]


@router.get("/attachments/{aid}")
def get_attachment(aid: str) -> api_models.AttachmentDetail:
    for item in _load_attachments():
        if item["id"] == aid:
            return api_models.AttachmentDetail(**item)
    raise KeyError


@router.delete("/attachments/{aid}")
def delete_attachment(aid: str) -> bool:
    def mutator(items: list[dict]) -> list[dict]:
        new_items = [item for item in items if item["id"] != aid]
        if len(new_items) == len(items):
            raise KeyError(aid)
        return new_items

    _update_attachments(mutator)
    return True


@router.post("/import")
def ingest(file: UploadFile) -> int:
    if not (file.content_type or "").startswith("audio/"):
        raise HTTPException(415)
    try:
        return audio.decode(file.file)
    except audio.Oversized:
        raise HTTPException(413) from None
    except (ValueError, subprocess.SubprocessError):
        raise HTTPException(422) from None
