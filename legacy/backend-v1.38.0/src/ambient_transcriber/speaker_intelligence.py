from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from .config import AppConfig
from .providers import chat_text, provider_client, find_text_models, list_models
from .storage import enabled_attachment_context, get_session, list_identity_suggestions, list_speaker_profiles, replace_identity_suggestions

PROMPT_VERSION="speaker-identity-fr-v1"
DEFAULT_PROMPT="""Tu aides à identifier les locuteurs d'une conversation à partir du texte uniquement.
Tu reçois des clusters S1/S2..., des extraits de ce qu'ils disent, et une liste fermée de profils connus.
Utilise seulement des indices conversationnels explicites ou fortement contextualisés (appel par prénom, réponse immédiate, rôle clairement énoncé).
N'invente jamais une identité ni un nouveau nom. Si l'indice est faible, ne propose rien.
Retourne du JSON strict: {"suggestions":[{"speaker_cluster":"S2","candidate_profile_id":3,"confidence":0.0-1.0,"reasons":["..."],"evidence":["courts extraits"]}]}.
La confidence mesure uniquement la preuve textuelle, pas l'acoustique."""


def _resolve(cfg:AppConfig)->tuple[str,str]:
    provider=cfg.speaker.identity_provider or cfg.refinement.provider
    model=cfg.speaker.identity_model
    if not model or model=="auto":
        if provider==cfg.refinement.provider and cfg.refinement.model and cfg.refinement.model!="auto": model=cfg.refinement.model
        else:
            models=find_text_models(list_models(cfg,provider))
            if not models: raise ValueError("speaker_identity_model_missing")
            general=[m for m in models if "coder" not in str(m).lower() and "openweight-code" not in str(m).lower()]
            model=str((general or models)[0].get("id") or "")
    if not model: raise ValueError("speaker_identity_model_missing")
    return provider,model


def _cluster_context(cfg:AppConfig,session_id:int)->tuple[list[dict[str,Any]],dict[str,float]]:
    from .api_domain import transcript_segments
    rows=transcript_segments(cfg.storage.database_path,session_id,include_duplicates=False)
    if rows is None: raise KeyError("session")
    grouped:dict[str,list[str]]={}; acoustic:dict[str,float]={}; candidate:dict[str,int]={}
    for r in rows:
        cluster=str(r.get("speaker_cluster") or "").strip()
        if not cluster: continue
        text=str(r.get("text") or r.get("refined_text") or r.get("final_text") or r.get("raw_text") or "").strip()
        if text and sum(len(x) for x in grouped.setdefault(cluster,[])) < 1800: grouped[cluster].append(text)
        method=str(r.get("speaker_match_method") or "")
        m=re.match(r"voiceprint-proposed:(\d+)",method)
        if m:
            candidate[cluster]=int(m.group(1)); acoustic[cluster]=max(acoustic.get(cluster,0.0),float(r.get("speaker_confidence") or 0))
    return [{"speaker_cluster":c,"text":" ".join(v),"acoustic_candidate_profile_id":candidate.get(c),"acoustic_score":acoustic.get(c)} for c,v in sorted(grouped.items())], acoustic


def suggest_identities(cfg:AppConfig,session_id:int,*,custom_prompt:str|None=None)->dict[str,Any]:
    if not cfg.speaker.identity_llm_enabled: raise ValueError("speaker_identity_llm_disabled")
    if not get_session(cfg.storage.database_path,session_id): raise KeyError("session")
    clusters,acoustic_scores=_cluster_context(cfg,session_id)
    profiles=[p for p in list_speaker_profiles(cfg.storage.database_path) if p.get("display_name") and p.get("status")!="merged"]
    if not clusters: return {"session_id":session_id,"items":[],"reason":"no_speaker_clusters"}
    if not profiles: return {"session_id":session_id,"items":[],"reason":"no_named_profiles"}
    attachment_ids,attachments=enabled_attachment_context(cfg.storage.database_path,session_id,max_chars=max(1000,int(cfg.attachments.llm_context_chars)//2))
    prompt=(custom_prompt or cfg.speaker.identity_prompt or DEFAULT_PROMPT).strip()
    provider_name,model=_resolve(cfg)
    user={"profiles":[{"id":int(p['id']),"name":p['display_name']} for p in profiles],"clusters":clusters,"attachments_context":attachments}
    source_hash=hashlib.sha256(json.dumps(user,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    payload=provider_client(cfg,provider_name).chat_completion(model=model,messages=[{"role":"system","content":prompt},{"role":"user","content":json.dumps(user,ensure_ascii=False)}],temperature=0.0,max_completion_tokens=int(cfg.speaker.identity_max_completion_tokens),response_format={"type":"json_object"})
    raw=chat_text(payload).strip(); data=json.loads(raw)
    allowed={int(p['id']) for p in profiles}; by_cluster={x['speaker_cluster']:x for x in clusters}
    items=[]
    for x in data.get("suggestions",[]) if isinstance(data,dict) else []:
        try: cluster=str(x['speaker_cluster']); pid=int(x['candidate_profile_id']); text_score=max(0.0,min(1.0,float(x.get('confidence',0))))
        except Exception: continue
        if cluster not in by_cluster or pid not in allowed or text_score < 0.35: continue
        ac_pid=by_cluster[cluster].get('acoustic_candidate_profile_id'); ac_score=by_cluster[cluster].get('acoustic_score') if ac_pid==pid else None
        if ac_score is None: combined=0.45*text_score
        else: combined=min(1.0,0.55*float(ac_score)+0.45*text_score+0.03)
        items.append({"speaker_cluster":cluster,"candidate_profile_id":pid,"text_score":round(text_score,4),"acoustic_score":ac_score,"combined_score":round(combined,4),"reasons":[str(v)[:300] for v in x.get('reasons',[])][:5],"evidence":[str(v)[:300] for v in x.get('evidence',[])][:5]})
    stored=replace_identity_suggestions(cfg.storage.database_path,session_id=session_id,source_hash=source_hash,provider_name=provider_name,model=model,prompt_version=PROMPT_VERSION,items=items)
    return {"session_id":session_id,"attachment_ids":attachment_ids,"provider":provider_name,"model":model,"prompt_version":PROMPT_VERSION,"items":stored}
