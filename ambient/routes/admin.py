"""#254 : routes d'administration et de supervision (settings, modèles,
capture, jobs, workers, provider)."""

from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, StrictBool

from .. import api_models, model_catalog
from ..config import Settings, STTProfile
from ..diagnostics import doctor
from ..store import db, rows, settings

router = APIRouter(prefix="/api/v1")


# #96 : réponses typées des endpoints de supervision.
class JobState(BaseModel):
    id: int
    asset: str
    sid: int | None = None
    profile: STTProfile
    state: api_models.JobStatus
    tries: int
    due: float


class JobListResponse(BaseModel):
    items: list[JobState]
    total: int
    offset: int
    limit: int


class WorkerState(BaseModel):
    worker: str
    state: str
    heartbeat: float | None = None
    retry_count: int = 0
    next_retry_at: float | None = None
    last_error_code: str | None = None


class WorkerListResponse(BaseModel):
    items: list[WorkerState]


class CaptureToggle(BaseModel):
    enabled: StrictBool


@router.get("/status")
def status() -> api_models.DoctorResponse:
    return doctor()


@router.get("/settings")
def config() -> Settings:
    with db() as d:
        return settings(d)


@router.get("/devices")
def devices() -> api_models.DeviceList:
    from .. import archive, audio

    return api_models.DeviceList(
        sources=audio.sources(), volumes=list(archive.volumes())
    )


@router.put("/settings")
def configure(c: Settings) -> Settings:
    with db(True) as d:
        d.execute("update config set value=?", (c.model_dump_json(),))
    return c


# #93 : catalogue des modèles STT, installation explicite et activation.
@router.get("/models", response_model=list[model_catalog.ModelStatus])
def list_models() -> list[model_catalog.ModelStatus]:
    with db() as d:
        return model_catalog.list_models(d)


@router.post(
    "/models/{profile}/install",
    response_model=model_catalog.ModelInstallResponse,
)
def install_model(profile: str) -> model_catalog.ModelInstallResponse:
    """#93 : installation sur action explicite, checksum vérifié, atomique.

    Exécuté HORS transaction (téléchargement réseau + filesystem).
    """
    if profile not in model_catalog.CATALOG:
        raise HTTPException(404)
    if profile not in model_catalog.INSTALLABLE:
        raise HTTPException(409, "Installation par téléchargement non disponible")
    try:
        return model_catalog.install_model(profile)
    except model_catalog.ModelInstallError as exc:
        raise HTTPException(409, str(exc)) from None


@router.put(
    "/models/{profile}/active",
    response_model=model_catalog.ModelStatus,
)
def set_model_active(
    profile: str, req: model_catalog.ProfileActiveRequest
) -> model_catalog.ModelStatus:
    """#93 : active/désactive un profil dans Settings.profiles (aucune installation)."""
    if profile not in model_catalog.CATALOG:
        raise HTTPException(404)
    try:
        with db(True) as d:
            return model_catalog.set_profile_active(d, profile, req.active)
    except model_catalog.ModelInstallError as exc:
        raise HTTPException(409, str(exc)) from None


@router.put("/capture/record")
def set_record(t: CaptureToggle) -> bool:
    with db(True) as d:
        d.execute(
            "update config set value=json_set(value,'$.record',?) where id=1",
            (t.enabled,),
        )
    return t.enabled


@router.put("/capture/live")
def set_live(t: CaptureToggle) -> bool:
    with db(True) as d:
        d.execute(
            "update config set value=json_set(value,'$.live',?) where id=1",
            (t.enabled,),
        )
    return t.enabled


@router.get("/jobs")
def list_jobs(
    state: str = "", profile: str = "", offset: int = 0, limit: int = 100
) -> JobListResponse:
    """#96 : liste paginée et typée des jobs (filtres state/profile)."""
    where, params = ["1=1"], []
    if state:
        where.append("jobs.state=?")
        params.append(state)
    if profile:
        where.append("jobs.profile=?")
        params.append(profile)
    clause = " and ".join(where)
    with db() as d:
        total = d.execute(
            f"select count(*) from jobs where {clause}", params
        ).fetchone()[0]
        items = rows(
            d,
            f"select jobs.id,asset,profile,state,tries,due,assets.sid from jobs"
            f" left join assets on assets.id=asset where {clause}"
            " order by jobs.id desc limit ? offset ?",
            *params,
            max(1, min(limit, 200)),
            max(offset, 0),
        )
    return JobListResponse(
        items=[JobState(**i) for i in items], total=total, offset=offset, limit=limit
    )


@router.get("/jobs/{jid}")
def get_job(jid: int) -> JobState:
    """#96 : état typé d'un job."""
    with db() as d:
        row = d.execute(
            "select jobs.id,asset,profile,state,tries,due,assets.sid from jobs"
            " left join assets on assets.id=asset where jobs.id=?", (jid,)
        ).fetchone()
    if not row:
        raise KeyError
    return JobState(**dict(row))


@router.get("/workers")
def list_workers() -> WorkerListResponse:
    """#96 : état observable (heartbeat/retry) des workers."""
    from .. import workers

    return WorkerListResponse(
        items=[WorkerState(**w) for w in workers.list_workers()]
    )


@router.post("/jobs/{jid}/{action}")
def control_job(jid: int, action: Literal["cancel", "retry"]) -> str:
    from .. import core

    with db(True) as d:
        try:
            return core.control_job(d, jid, action)
        except core.Conflict:
            raise HTTPException(409, "État incompatible") from None


@router.post("/provider-key")
async def key(request: Request) -> bool:
    from .. import archive, providers

    data = await request.body()
    if len(data) > 4096 or not data.isascii() or b"\n" in data:
        raise HTTPException(422)
    with db() as d:
        c = settings(d)
    if not c.provider:
        raise HTTPException(409)
    archive.publish(providers.credentials(c.provider), data)
    return True
