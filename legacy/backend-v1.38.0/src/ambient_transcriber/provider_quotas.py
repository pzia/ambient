from __future__ import annotations

from datetime import datetime, timedelta, timezone
import re
from typing import Any, Mapping

from .config import AppConfig
from .storage import get_provider_block, list_provider_quota_snapshots, upsert_provider_quota_snapshot


def _number(value: Any) -> float | None:
    if value is None: return None
    try: return float(str(value).strip())
    except (TypeError,ValueError): return None


def _reset_at(value: Any) -> str | None:
    if value is None: return None
    text=str(value).strip()
    if not text: return None
    try:
        if text.isdigit() and len(text)>=9:
            return datetime.fromtimestamp(float(text),tz=timezone.utc).isoformat(timespec="seconds")
    except (ValueError,OSError,OverflowError): pass
    try:
        dt=datetime.fromisoformat(text.replace("Z","+00:00"))
        if dt.tzinfo is None: dt=dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat(timespec="seconds")
    except ValueError: pass
    m=re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+(?:\.\d+)?)s)?",text.lower())
    if m and any(m.groups()):
        seconds=int(m.group(1) or 0)*3600+int(m.group(2) or 0)*60+float(m.group(3) or 0)
        return (datetime.now(timezone.utc)+timedelta(seconds=seconds)).isoformat(timespec="seconds")
    return None


def quota_hints_from_headers(headers: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    if not headers: return []
    h={str(k).lower():str(v) for k,v in headers.items()}
    out=[]
    for unit in ("requests","tokens"):
        limit=_number(h.get(f"x-ratelimit-limit-{unit}"))
        remaining=_number(h.get(f"x-ratelimit-remaining-{unit}"))
        reset=_reset_at(h.get(f"x-ratelimit-reset-{unit}"))
        if limit is None and remaining is None and reset is None and unit=="requests":
            limit=_number(h.get("ratelimit-limit")); remaining=_number(h.get("ratelimit-remaining")); reset=_reset_at(h.get("ratelimit-reset"))
        if limit is None and remaining is None and reset is None: continue
        used=(limit-remaining) if limit is not None and remaining is not None else None
        if remaining is not None and remaining <= 0: status="exhausted"
        elif limit and remaining is not None and remaining/limit <= .10: status="warning"
        else: status="ok"
        out.append({"unit":unit,"used":used,"limit":limit,"remaining":remaining,"resets_at":reset,"status":status,
                    "detail":{"header_names":[k for k in h if "ratelimit" in k]}})
    return out


def persist_quota_headers(cfg: AppConfig, provider_name: str, service: str, headers: Mapping[str, Any] | None) -> None:
    for item in quota_hints_from_headers(headers):
        upsert_provider_quota_snapshot(cfg.storage.database_path,provider_name=provider_name,service=service,unit=item["unit"],used=item["used"],quota_limit=item["limit"],remaining=item["remaining"],resets_at=item["resets_at"],status=item["status"],detail=item["detail"])


def provider_quota_status(cfg: AppConfig) -> dict[str, Any]:
    snapshots=list_provider_quota_snapshots(cfg.storage.database_path)
    by_key={(x["provider_name"],x["service"],x["unit"]):x for x in snapshots}
    expected:set[tuple[str,str]]={(cfg.speech.provider,"stt"),(cfg.refinement.provider,"llm"),(cfg.documents.provider,"llm"),(cfg.speaker.identity_provider,"llm")}
    items=[]
    providers=sorted({p for p,_ in expected}|{x["provider_name"] for x in snapshots})
    for provider in providers:
        services=sorted({svc for p,svc in expected if p==provider}|{x["service"] for x in snapshots if x["provider_name"]==provider})
        for service in services:
            matches=[x for x in snapshots if x["provider_name"]==provider and x["service"]==service]
            if matches:
                for x in matches:
                    block=get_provider_block(cfg.storage.database_path,provider)
                    item={
                        "provider_name":x.get("provider_name"),"service":x.get("service"),"period":None,"unit":x.get("unit"),
                        "used":x.get("used"),"limit":x.get("limit"),"remaining":x.get("remaining"),"resets_at":x.get("resets_at"),
                        "status":x.get("status") or "unknown","provenance":"response_headers","freshness_at":x.get("observed_at"),
                        "provider_block_kind":block.get("kind") if block else None,
                    }
                    if block and block.get("kind")=="quota_exhausted": item["status"]="exhausted"; item["resets_at"]=item.get("resets_at") or block.get("blocked_until")
                    items.append(item)
            else:
                block=get_provider_block(cfg.storage.database_path,provider)
                items.append({"provider_name":provider,"service":service,"period":None,"unit":None,"used":None,"limit":None,"remaining":None,
                              "resets_at":block.get("blocked_until") if block and block.get("kind")=="quota_exhausted" else None,
                              "status":"exhausted" if block and block.get("kind")=="quota_exhausted" else "unknown",
                              "provenance":"provider_block" if block else "unavailable","freshness_at":block.get("updated_at") if block else None,
                              "provider_block_kind":block.get("kind") if block else None})
    return {"items":items}
