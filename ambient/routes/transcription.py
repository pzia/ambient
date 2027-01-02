"""#254 : routes de transcription STT (jobs bruts, versions d'assets,
sélection de version, audio et retraitement externe)."""

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .. import api_models, core
from ..config import STTProfile
from ..store import db, rows, settings

router = APIRouter(prefix="/api/v1")


@router.get("/sessions/{sid}/raw")
def raw(sid: int) -> list[api_models.RawJob]:
    with db() as d:
        return rows(
            d,
            "select jobs.id,asset,profile,state,tries,due,result,events from jobs join assets on assets.id=asset"
            " where sid=? and assets.id not like 'tech-%' order by jobs.id",  # #102 : pas les assets techniques
            sid,
        )


class ReprocessRequest(BaseModel):
    profile: STTProfile


@router.post("/assets/{aid}/reprocess")
def reprocess(aid: str, req: ReprocessRequest) -> int:
    from .. import jobs

    try:
        return jobs.reprocess(aid, req.profile)
    except KeyError:
        raise HTTPException(404, "Asset introuvable") from None
    except ValueError as e:
        raise HTTPException(409, str(e)) from None


@router.get("/assets/{aid}/versions")
def versions(aid: str, profile: str = "tiny") -> list[api_models.JobVersion]:
    from .. import jobs

    return [
        api_models.JobVersion(**row) for row in jobs.job_versions(aid, profile)
    ]


@router.get("/assets/{aid}/compare")
def compare(aid: str) -> api_models.EngineComparison:
    from .. import jobs

    return api_models.EngineComparison(**jobs.compare_engines(aid))


class SelectVersionRequest(BaseModel):
    profile: str
    text: str | None = None
    force: bool = False


@router.post("/sessions/{sid}/assets/{aid}/select-version")
def select_version(
    sid: int, aid: str, req: SelectVersionRequest
) -> api_models.SelectVersionResponse:
    """#80 : choisit explicitement une version STT de manière réversible."""
    with db(True) as d:
        try:
            return api_models.SelectVersionResponse(
                **core.select_asset_version(d, sid, aid, req.profile, req.text, req.force)
            )
        except KeyError as e:
            raise HTTPException(404, str(e)) from None
        except ValueError as e:
            raise HTTPException(409, str(e)) from None


@router.get(
    "/audio/{aid}",
    response_class=FileResponse,
    responses={
        200: {
            "content": {
                "audio/wav": {"schema": {"type": "string", "format": "binary"}}
            }
        }
    },
)
def preview(aid: str) -> FileResponse:
    from .. import archive

    with db() as d:
        if settings(d).record:
            raise HTTPException(409, "Suspendre la capture pour écouter")
        a = d.execute("select * from assets where id=?", (aid,)).fetchone()
        if not a:
            raise KeyError
    path = archive.location(a)
    if not path.is_file() or path.is_symlink():
        raise KeyError
    return FileResponse(path, media_type="audio/wav")


@router.post("/sessions/{sid}/stt/{aid}")
def external(sid: int, aid: str) -> bool:
    from .. import providers

    with db(True) as d:
        if not settings(d).allow_stt:
            raise HTTPException(403)
        if not d.execute(
            "select 1 from assets where sid=? and id=?", (sid, aid)
        ).fetchone():
            raise KeyError
        providers.enqueue(d, sid, aid)
    return True
