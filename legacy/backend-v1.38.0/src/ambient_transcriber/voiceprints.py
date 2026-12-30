from __future__ import annotations

import math
import wave
import uuid
from array import array
from pathlib import Path

MODEL = "portable-spectral-pitch-v1"

from .speaker_vectors import (
    Voiceprint,
    cosine_similarity,
    decode_vector,
    encode_vector,
    normalize_vector as _normalize,
)

def _read_mono_pcm16(path: Path) -> tuple[int, array]:
    with wave.open(str(path), "rb") as wf:
        rate = wf.getframerate(); channels = wf.getnchannels(); width = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    if width != 2:
        raise ValueError(f"voiceprint attend PCM16, width={width}")
    samples = array("h"); samples.frombytes(raw)
    if channels <= 1:
        return rate, samples
    mono = array("h")
    for i in range(0, len(samples), channels):
        frame = samples[i:i+channels]
        mono.append(int(sum(frame) / max(1, len(frame))))
    return rate, mono


def _slice(samples: array, rate: int, start_s: float | None, end_s: float | None) -> array:
    start = max(0, int((start_s or 0.0) * rate))
    stop = len(samples) if end_s is None else min(len(samples), max(start, int(end_s * rate)))
    return samples[start:stop]


def _frame_features(frame: list[float], rate: int) -> list[float]:
    n = len(frame)
    if n < 64:
        return []
    mean = sum(frame) / n
    x = [v - mean for v in frame]
    energy = sum(v*v for v in x) / n
    if energy <= 1e-10:
        return []
    rms = math.sqrt(energy)
    zcr = sum(1 for i in range(1, n) if (x[i-1] < 0) != (x[i] < 0)) / (n - 1)
    # Normalized autocorrelation at speech-pitch lags. These values are cheap,
    # robust enough for conservative matching, and avoid a heavy ML dependency.
    lags_hz = [80, 100, 125, 160, 200, 250, 315]
    ac: list[float] = []
    denom = sum(v*v for v in x) + 1e-12
    for hz in lags_hz:
        lag = max(1, int(rate / hz))
        if lag >= n:
            ac.append(0.0); continue
        ac.append(sum(x[i] * x[i-lag] for i in range(lag, n)) / denom)
    # Spectral-envelope proxy: normalized first differences at multiple strides.
    env: list[float] = []
    for stride in (1, 2, 4, 8, 16, 32):
        if stride >= n:
            env.append(0.0); continue
        d = sum(abs(x[i] - x[i-stride]) for i in range(stride, n)) / (n - stride)
        env.append(math.log1p(d / (rms + 1e-9)))
    peak = max(abs(v) for v in x)
    crest = peak / (rms + 1e-9)
    return [math.log1p(rms), zcr, crest, *ac, *env]


def extract_voiceprint(path: Path, *, start_s: float | None = None, end_s: float | None = None) -> Voiceprint | None:
    rate, samples = _read_mono_pcm16(path)
    samples = _slice(samples, rate, start_s, end_s)
    duration = len(samples) / max(1, rate)
    if duration < 0.7:
        return None
    frame_len = max(256, int(rate * 0.032))
    hop = max(128, int(rate * 0.016))
    feats: list[list[float]] = []
    for start in range(0, max(0, len(samples) - frame_len + 1), hop):
        raw = samples[start:start+frame_len]
        frame = [float(v) / 32768.0 for v in raw]
        f = _frame_features(frame, rate)
        if f:
            feats.append(f)
    if len(feats) < 12:
        return None
    dims = len(feats[0])
    means = [sum(row[i] for row in feats) / len(feats) for i in range(dims)]
    stds = []
    for i, m in enumerate(means):
        stds.append(math.sqrt(sum((row[i]-m)**2 for row in feats) / len(feats)))
    # Duration saturates at ~6s. Activity proxy penalizes tiny/weak samples.
    quality = min(1.0, duration / 6.0) * min(1.0, len(feats) / 80.0)
    vector = _normalize(means + stds)
    return Voiceprint(vector=vector, quality=quality, duration_seconds=duration)


def _profile_scores(
    path: Path,
    vector: list[float],
    *,
    model: str = MODEL,
    excluded_profile_ids: set[int] | None = None,
    max_refs_per_device: int = 1,
) -> list[tuple[int, float, dict]]:
    from .storage import speaker_embedding_candidates
    excluded_profile_ids = excluded_profile_ids or set()
    # Cap each device/node so one microphone cannot dominate a global identity.
    groups: dict[int, dict[str, list[float]]] = {}
    for row in speaker_embedding_candidates(path, model=model, min_quality=0.12):
        profile_id = int(row["speaker_profile_id"])
        if profile_id in excluded_profile_ids:
            continue
        try:
            score = cosine_similarity(vector, decode_vector(row["embedding"]))
        except Exception:
            continue
        device = str(row.get("source_node") or row.get("source_kind") or "unknown")
        groups.setdefault(profile_id, {}).setdefault(device, []).append(score)
    scored: list[tuple[int, float, dict]] = []
    cap=max(1,int(max_refs_per_device))
    for profile_id, by_device in groups.items():
        selected=[]
        device_best={}
        for device, values in by_device.items():
            values.sort(reverse=True); refs=values[:cap]; selected.extend(refs); device_best[device]=refs[0]
        selected.sort(reverse=True)
        # Robust consensus: best refs, with device diversity, not an unbounded nearest-neighbour pile.
        top=selected[:3]
        base=sum(top)/len(top) if top else -1.0
        diversity=len(by_device)
        bonus=min(0.008, max(0,diversity-1)*0.004)
        scored.append((profile_id,min(1.0,base+bonus),{"device_count":diversity,"device_best":device_best,"reference_count":len(selected)}))
    return sorted(scored,key=lambda x:x[1],reverse=True)

def _acoustic_rejected_profiles(
    path: Path,
    *,
    session_id: int,
    vector: list[float],
    threshold: float,
    model: str = MODEL,
) -> set[int]:
    """Étend un rejet Sx -> profil aux nouveaux chunks de la même voix dans la session.

    Le cluster intra-session peut ne pas encore avoir été réconcilié au moment où
    le voiceprint d'un nouveau chunk est évalué. On compare donc la voix courante
    aux références acoustiques explicitement désactivées par une correction humaine.
    """
    from .storage import speaker_rejection_embedding_candidates
    rejected: set[int] = set()
    for row in speaker_rejection_embedding_candidates(
        path, session_id=session_id, model=model, min_quality=0.12
    ):
        try:
            score = cosine_similarity(vector, decode_vector(row["embedding"]))
        except Exception:
            continue
        if score >= threshold:
            rejected.add(int(row["rejected_profile_id"]))
    return rejected



def _save_preview_sample(db_path: Path, audio_path: Path, *, session_id: int, segment_id: int,
                         raw_speaker: str | None, speaker_cluster: str | None, start_s: float, end_s: float,
                         quality: float, source_kind: str, max_seconds: float, keep_per_cluster: int) -> int | None:
    """Copie un extrait PCM déjà capturé dans le stockage durable de preview."""
    from .storage import create_speaker_audio_sample
    duration = max(0.0, min(float(max_seconds), end_s - start_s))
    if duration <= 0:
        return None
    out_dir = db_path.parent / "speaker-samples"
    out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    out = out_dir / f"{uuid.uuid4().hex}.wav"
    try:
        with wave.open(str(audio_path), "rb") as src:
            rate = src.getframerate(); channels = src.getnchannels(); width = src.getsampwidth()
            start_frame = max(0, int(start_s * rate))
            frames = max(1, int(duration * rate))
            src.setpos(min(start_frame, src.getnframes()))
            pcm = src.readframes(frames)
        if not pcm:
            return None
        with wave.open(str(out), "wb") as dst:
            dst.setnchannels(channels); dst.setsampwidth(width); dst.setframerate(rate); dst.writeframes(pcm)
        actual_ms = round(len(pcm) / max(1, rate * channels * width) * 1000)
        sample_id, removed = create_speaker_audio_sample(
            db_path, session_id=session_id, segment_id=segment_id, raw_speaker=raw_speaker,
            speaker_cluster=speaker_cluster, audio_path=str(out), duration_ms=actual_ms,
            quality=quality, source_kind=source_kind, keep_per_cluster=keep_per_cluster,
        )
        for old in removed:
            Path(old).unlink(missing_ok=True)
        return sample_id
    except Exception:
        out.unlink(missing_ok=True)
        return None

def _normalized_model_confidence(score: float, proposed_threshold: float, auto_threshold: float) -> float:
    """Map model-specific cosine ranges onto a comparable 0..1 evidence scale."""
    score=float(score); proposed=float(proposed_threshold); auto=float(auto_threshold)
    if score < proposed:
        lo=max(-1.0, proposed-0.45)
        return max(0.0, min(0.49, 0.49*(score-lo)/max(1e-6, proposed-lo)))
    if score < auto:
        return 0.50 + 0.34*(score-proposed)/max(1e-6, auto-proposed)
    return min(1.0, 0.84 + 0.16*(score-auto)/max(1e-6, 1.0-auto))


def _ensemble_scores(db_path: Path, voiceprints: list[Voiceprint], *, excluded_profile_ids: set[int], max_refs_per_device: int,
                     portable_proposed: float, portable_auto: float, neural_proposed: float, neural_auto: float,
                     neural_weight: float) -> list[tuple[int,float,dict]]:
    per_profile: dict[int, list[tuple[str,float,float,dict]]] = {}
    for vp in voiceprints:
        is_neural=vp.model.startswith("speakeronnx:")
        pth=neural_proposed if is_neural else portable_proposed
        ath=neural_auto if is_neural else portable_auto
        weight=float(neural_weight if is_neural else (1.0-neural_weight if len(voiceprints)>1 else 1.0))
        for pid, raw, evidence in _profile_scores(db_path, vp.vector, model=vp.model, excluded_profile_ids=excluded_profile_ids,
                                                   max_refs_per_device=max_refs_per_device):
            conf=_normalized_model_confidence(raw,pth,ath)
            per_profile.setdefault(int(pid),[]).append((vp.model,float(raw),max(0.05,weight),evidence|{"normalized":conf}))
    out=[]
    for pid, rows in per_profile.items():
        total=sum(w for _,_,w,_ in rows); combined=sum(e["normalized"]*w for _,_,w,e in rows)/max(1e-9,total)
        models={m for m,_,_,_ in rows}
        # Independent agreement is valuable; disagreement is handled by margin at the caller.
        if len(models)>1:
            combined=min(1.0,combined+0.025)
        out.append((pid,combined,{"models":[{"model":m,"raw_score":round(r,4),**e} for m,r,_,e in rows],"model_count":len(models)}))
    return sorted(out,key=lambda x:x[1],reverse=True)



def _session_cluster_scores(
    path: Path,
    *,
    session_id: int,
    vector: list[float],
    model: str,
    exclude_segment_id: int,
    min_quality: float = 0.12,
    max_refs_per_cluster: int = 3,
) -> list[tuple[str, float, dict]]:
    """Nearest acoustic Sx references inside one session.

    Unlike global identity matching, all session-local observations are useful:
    the purpose here is continuity/clustering, not learning a biometric profile.
    """
    from .storage import speaker_cluster_embedding_candidates

    grouped: dict[str, list[tuple[float, dict]]] = {}
    for row in speaker_cluster_embedding_candidates(
        path,
        session_id=session_id,
        model=model,
        min_quality=min_quality,
        exclude_segment_id=exclude_segment_id,
    ):
        cluster = str(row.get("speaker_cluster") or "").strip()
        if not cluster:
            continue
        try:
            raw_score = cosine_similarity(vector, decode_vector(row["embedding"]))
        except Exception:
            continue
        grouped.setdefault(cluster, []).append((raw_score, row))

    out: list[tuple[str, float, dict]] = []
    cap = max(1, int(max_refs_per_cluster))
    for cluster, refs in grouped.items():
        refs.sort(key=lambda x: x[0], reverse=True)
        selected = refs[:cap]
        # A small consensus is more stable than an unbounded nearest-neighbour
        # pile while still allowing a cluster to bootstrap from one reference.
        score = sum(x[0] for x in selected) / len(selected)
        out.append((
            cluster,
            float(score),
            {
                "reference_count": len(refs),
                "used_reference_count": len(selected),
                "best_raw_score": round(float(selected[0][0]), 4),
                "source_nodes": sorted({str(x[1].get("source_node") or x[1].get("source_kind") or "unknown") for x in selected}),
            },
        ))
    return sorted(out, key=lambda x: x[1], reverse=True)


def _session_cluster_ensemble_scores(
    db_path: Path,
    voiceprints: list[Voiceprint],
    *,
    session_id: int,
    exclude_segment_id: int,
    portable_proposed: float,
    portable_auto: float,
    neural_proposed: float,
    neural_auto: float,
    neural_weight: float,
) -> list[tuple[str, float, dict]]:
    per_cluster: dict[str, list[tuple[str, float, float, dict]]] = {}
    for vp in voiceprints:
        is_neural = vp.model.startswith("speakeronnx:")
        pth = neural_proposed if is_neural else portable_proposed
        ath = neural_auto if is_neural else portable_auto
        weight = float(neural_weight if is_neural else (1.0 - neural_weight if len(voiceprints) > 1 else 1.0))
        for cluster, raw, evidence in _session_cluster_scores(
            db_path,
            session_id=session_id,
            vector=vp.vector,
            model=vp.model,
            exclude_segment_id=exclude_segment_id,
        ):
            normalized = _normalized_model_confidence(raw, pth, ath)
            per_cluster.setdefault(cluster, []).append((
                vp.model,
                float(raw),
                max(0.05, weight),
                evidence | {"normalized": normalized},
            ))

    out: list[tuple[str, float, dict]] = []
    for cluster, rows in per_cluster.items():
        total = sum(w for _, _, w, _ in rows)
        combined = sum(e["normalized"] * w for _, _, w, e in rows) / max(1e-9, total)
        models = {m for m, _, _, _ in rows}
        if len(models) > 1:
            combined = min(1.0, combined + 0.025)
        out.append((
            cluster,
            float(combined),
            {
                "models": [{"model": m, "raw_score": round(r, 4), **e} for m, r, _, e in rows],
                "model_count": len(models),
            },
        ))
    return sorted(out, key=lambda x: x[1], reverse=True)


def _assign_acoustic_session_cluster(
    db_path: Path,
    *,
    session_id: int,
    segment_id: int,
    current_cluster: str | None,
    current_reason: str | None,
    voiceprints: list[Voiceprint],
    enabled: bool,
    match_confidence: float,
    split_confidence: float,
    match_margin: float,
    portable_proposed: float,
    portable_auto: float,
    neural_proposed: float,
    neural_auto: float,
    neural_weight: float,
) -> tuple[str, float, str, dict]:
    from .storage import assign_segment_speaker_cluster

    current = str(current_cluster or "").strip() or None
    if str(current_reason or "") == "manual-segment-reassignment" and current:
        return current, 1.0, "manual-segment-reassignment", {}

    if not enabled:
        if current:
            return current, 0.35, "provider-prior", {}
        created = assign_segment_speaker_cluster(
            db_path, segment_id, speaker_cluster=None, confidence=0.0,
            reason="provider-prior-no-label",
        )
        return created, 0.0, "provider-prior-no-label", {}

    scores = _session_cluster_ensemble_scores(
        db_path,
        voiceprints,
        session_id=session_id,
        exclude_segment_id=segment_id,
        portable_proposed=portable_proposed,
        portable_auto=portable_auto,
        neural_proposed=neural_proposed,
        neural_auto=neural_auto,
        neural_weight=neural_weight,
    )
    by_cluster = {cluster: score for cluster, score, _ in scores}
    best_cluster, best_score, best_evidence = scores[0] if scores else (None, -1.0, {})
    second_score = scores[1][1] if len(scores) > 1 else -1.0
    margin = float(best_score - second_score) if best_cluster is not None else 0.0

    if best_cluster is not None and best_score >= float(match_confidence) and margin >= float(match_margin):
        target = assign_segment_speaker_cluster(
            db_path, segment_id, speaker_cluster=best_cluster, confidence=best_score,
            reason="acoustic-session-match",
        )
        return target, float(best_score), "acoustic-session-match", best_evidence | {"margin": round(margin, 4)}

    if current:
        # If this raw-provider cluster has no acoustic reference yet, it is only a
        # bootstrap label. Keep it until segment evidence exists.
        if current not in by_cluster:
            target = assign_segment_speaker_cluster(
                db_path, segment_id, speaker_cluster=current, confidence=0.35,
                reason="acoustic-bootstrap-provider-prior",
            )
            return target, 0.35, "acoustic-bootstrap-provider-prior", {"best_candidate": best_cluster, "best_score": best_score}

        current_score = float(by_cluster[current])
        if current_score <= float(split_confidence):
            target = assign_segment_speaker_cluster(
                db_path, segment_id, speaker_cluster=None,
                confidence=max(0.0, min(1.0, 1.0 - current_score)),
                reason="acoustic-session-split",
            )
            return target, max(0.0, min(1.0, 1.0 - current_score)), "acoustic-session-split", {
                "previous_cluster": current,
                "previous_cluster_score": round(current_score, 4),
                "best_candidate": best_cluster,
                "best_score": round(float(best_score), 4),
            }

        # Ambiguous sample: provider label is only a fallback, never a 1.0 proof.
        target = assign_segment_speaker_cluster(
            db_path, segment_id, speaker_cluster=current, confidence=current_score,
            reason="acoustic-abstain-provider-prior",
        )
        return target, current_score, "acoustic-abstain-provider-prior", {
            "best_candidate": best_cluster,
            "best_score": round(float(best_score), 4),
            "margin": round(margin, 4),
        }

    # No provider speaker label: bootstrap purely from acoustics. A strong match
    # was handled above; otherwise create a provisional speaker rather than force
    # a dubious merge.
    target = assign_segment_speaker_cluster(
        db_path, segment_id, speaker_cluster=None,
        confidence=0.5 if not scores else max(0.0, min(1.0, 1.0 - max(0.0, float(best_score)))),
        reason="acoustic-session-bootstrap" if not scores else "acoustic-session-new-speaker",
    )
    return target, (0.5 if not scores else max(0.0, min(1.0, 1.0 - max(0.0, float(best_score))))), (
        "acoustic-session-bootstrap" if not scores else "acoustic-session-new-speaker"
    ), {"best_candidate": best_cluster, "best_score": best_score}

def process_transcription_voiceprints(
    db_path: Path,
    audio_path: Path,
    *,
    session_id: int,
    segment_ids: list[int],
    payload: dict,
    source_kind: str,
    auto_match_threshold: float = 0.975,
    proposed_match_threshold: float = 0.94,
    auto_match_margin: float = 0.02,
    proposed_match_margin: float = 0.012,
    max_matching_refs_per_device: int = 1,
    min_quality: float = 0.16,
    backend: str = "portable",
    neural_model: str = "wespeaker-resnet34",
    neural_allow_download: bool = False,
    neural_auto_match_threshold: float = 0.68,
    neural_proposed_match_threshold: float = 0.50,
    neural_weight: float = 0.72,
    preview_samples_enabled: bool = True,
    preview_sample_min_seconds: float = 2.0,
    preview_sample_max_seconds: float = 15.0,
    preview_samples_per_cluster: int = 3,
    intra_session_recognition: bool = True,
    intra_session_match_confidence: float = 0.80,
    intra_session_split_confidence: float = 0.45,
    intra_session_match_margin: float = 0.03,
) -> dict:
    """Recognize speakers segment-by-segment before temporary audio deletion.

    V1.25 makes the acoustic segment embedding authoritative for the session Sx
    assignment. Provider/diarizer speaker labels remain provenance/bootstrap only.
    Global profile identity is then evaluated acoustically from the same segment;
    a raw provider label can no longer propagate a profile with confidence 1.0.
    """
    from .storage import (
        add_speaker_embedding,
        assign_segment_speaker_profile,
        rejected_profiles_for_cluster,
        segment_rows,
        cluster_profile_human_confirmed,
        add_speaker_observation,
        assign_segment_speaker_unresolved,
        profile_for_session_cluster,
    )

    rows_by_id = {int(r["id"]): r for r in segment_rows(db_path, segment_ids)}
    api_segments = [s for s in (payload.get("segments") or []) if str(s.get("text") or "").strip()]
    assigned = created = skipped = proposed = rejection_blocks = preview_samples = 0
    neural_extracted = neural_unavailable = 0
    cluster_matches = cluster_splits = cluster_bootstraps = cluster_abstentions = 0
    backend = str(backend or "portable").lower()

    for segment_id, api_seg in zip(segment_ids, api_segments):
        row = rows_by_id.get(int(segment_id))
        if not row:
            skipped += 1
            continue
        try:
            start_s = float(api_seg.get("start") or 0.0)
            end_s = float(api_seg.get("end") or start_s)
        except (TypeError, ValueError):
            skipped += 1
            continue

        portable = extract_voiceprint(audio_path, start_s=start_s, end_s=end_s)
        voiceprints: list[Voiceprint] = []
        if portable is not None and portable.quality >= min_quality and backend in {"portable", "hybrid"}:
            voiceprints.append(portable)
        if backend in {"neural", "hybrid"}:
            try:
                from .speaker_neural import extract_neural_voiceprint
                neural = extract_neural_voiceprint(
                    audio_path, start_s=start_s, end_s=end_s,
                    model=neural_model, allow_download=neural_allow_download,
                )
            except Exception:
                neural = None
            if neural is not None and neural.quality >= min_quality:
                voiceprints.append(neural)
                neural_extracted += 1
            else:
                neural_unavailable += 1
        if not voiceprints:
            skipped += 1
            continue

        primary = portable if portable is not None and portable in voiceprints else voiceprints[0]
        raw = str(row.get("session_speaker") or "").strip() or None
        cluster, cluster_confidence, cluster_method, _cluster_evidence = _assign_acoustic_session_cluster(
            db_path,
            session_id=session_id,
            segment_id=int(segment_id),
            current_cluster=str(row.get("speaker_cluster") or "").strip() or None,
            current_reason=str(row.get("speaker_cluster_reason") or "").strip() or None,
            voiceprints=voiceprints,
            enabled=bool(intra_session_recognition),
            match_confidence=float(intra_session_match_confidence),
            split_confidence=float(intra_session_split_confidence),
            match_margin=float(intra_session_match_margin),
            portable_proposed=float(proposed_match_threshold),
            portable_auto=float(auto_match_threshold),
            neural_proposed=float(neural_proposed_match_threshold),
            neural_auto=float(neural_auto_match_threshold),
            neural_weight=float(neural_weight),
        )
        if cluster_method == "acoustic-session-match":
            cluster_matches += 1
        elif cluster_method == "acoustic-session-split":
            cluster_splits += 1
        elif "bootstrap" in cluster_method or cluster_method == "acoustic-session-new-speaker":
            cluster_bootstraps += 1
        elif "abstain" in cluster_method:
            cluster_abstentions += 1

        if preview_samples_enabled and primary.duration_seconds >= float(preview_sample_min_seconds):
            saved = _save_preview_sample(
                db_path, audio_path,
                session_id=session_id, segment_id=int(segment_id), raw_speaker=raw,
                speaker_cluster=cluster or None, start_s=start_s, end_s=end_s,
                quality=primary.quality, source_kind=source_kind,
                max_seconds=float(preview_sample_max_seconds),
                keep_per_cluster=max(1, int(preview_samples_per_cluster)),
            )
            if saved is not None:
                preview_samples += 1

        rejected_profile_ids = rejected_profiles_for_cluster(db_path, session_id, cluster) if cluster else set()
        for vp in voiceprints:
            threshold = max(0.96, float(proposed_match_threshold)) if vp.model == MODEL else float(neural_auto_match_threshold)
            acoustic = _acoustic_rejected_profiles(
                db_path, session_id=session_id, vector=vp.vector,
                threshold=threshold, model=vp.model,
            )
            rejected_profile_ids |= acoustic
            rejection_blocks += len(acoustic)

        profile_id: int | None = None
        confidence = 0.0
        method = "voiceprint-unresolved"
        best_id: int | None = None

        # A human-confirmed cluster identity may propagate only after this segment
        # itself acoustically matched that cluster. The raw STT label is irrelevant.
        if cluster_method == "acoustic-session-match":
            confirmed_profile = profile_for_session_cluster(db_path, session_id, cluster)
            if (
                confirmed_profile is not None
                and confirmed_profile not in rejected_profile_ids
                and cluster_profile_human_confirmed(db_path, session_id, cluster, int(confirmed_profile))
            ):
                profile_id = int(confirmed_profile)
                confidence = max(float(cluster_confidence), float(intra_session_match_confidence))
                method = "acoustic-cluster-confirmed-profile"

        if profile_id is None:
            scores = _ensemble_scores(
                db_path,
                voiceprints,
                excluded_profile_ids=rejected_profile_ids,
                max_refs_per_device=max_matching_refs_per_device,
                portable_proposed=proposed_match_threshold,
                portable_auto=auto_match_threshold,
                neural_proposed=neural_proposed_match_threshold,
                neural_auto=neural_auto_match_threshold,
                neural_weight=neural_weight,
            )
            best_id, best, best_evidence = scores[0] if scores else (None, -1.0, {})
            second = scores[1][1] if len(scores) > 1 else -1.0
            margin = best - second
            model_count = int(best_evidence.get("model_count") or 0)
            auto_cut = 0.80 if model_count > 1 else 0.84
            proposed_cut = 0.50
            if best_id is not None and best >= auto_cut and margin >= auto_match_margin:
                profile_id = best_id
                confidence = best
                method = "voiceprint-ensemble-auto" if model_count > 1 else "voiceprint-auto"
            elif best_id is not None and best >= proposed_cut and margin >= proposed_match_margin:
                proposed += 1
                confidence = best
                method = f"voiceprint-ensemble-proposed:{best_id}"
            else:
                confidence = max(0.0, best)
                method = "voiceprint-unresolved"

        if profile_id is None:
            assign_segment_speaker_unresolved(db_path, int(segment_id), float(confidence), method)
            for vp in voiceprints:
                add_speaker_observation(
                    db_path,
                    session_id=session_id,
                    segment_id=int(segment_id),
                    speaker_cluster=cluster or None,
                    raw_speaker=raw,
                    embedding=encode_vector(vp.vector),
                    model=vp.model,
                    quality=vp.quality,
                    source_kind=source_kind,
                    source_node=str(row.get("source_node") or "") or None,
                    duration_seconds=vp.duration_seconds,
                    proposed_profile_id=best_id,
                    proposed_score=confidence if "proposed:" in method else None,
                )
        else:
            assign_segment_speaker_profile(db_path, int(segment_id), int(profile_id), float(confidence), method)
            learning_eligible = bool(
                cluster and cluster_profile_human_confirmed(db_path, session_id, cluster, int(profile_id))
            )
            for vp in voiceprints:
                add_speaker_embedding(
                    db_path,
                    profile_id=int(profile_id),
                    embedding=encode_vector(vp.vector),
                    model=vp.model,
                    quality=vp.quality,
                    source_kind=source_kind,
                    segment_id=int(segment_id),
                    session_id=session_id,
                    raw_speaker=raw,
                    duration_seconds=vp.duration_seconds,
                    source_node=str(row.get("source_node") or "") or None,
                    matching_eligible=learning_eligible,
                )
            assigned += 1

    return {
        "assigned": assigned,
        "created_profiles": created,
        "proposed_matches": proposed,
        "rejection_blocks": rejection_blocks,
        "skipped": skipped,
        "preview_samples": preview_samples,
        "backend": backend,
        "portable_model": MODEL,
        "neural_model": f"speakeronnx:{neural_model}",
        "neural_extracted": neural_extracted,
        "neural_unavailable": neural_unavailable,
        "session_cluster_matches": cluster_matches,
        "session_cluster_splits": cluster_splits,
        "session_cluster_bootstraps": cluster_bootstraps,
        "session_cluster_abstentions": cluster_abstentions,
        "session_cluster_mode": "acoustic-segment" if intra_session_recognition else "provider-prior",
    }


def duplicate_profile_candidates(db_path: Path, *, threshold: float = 0.78, limit: int = 100) -> list[dict]:
    """Multi-model, multi-device backoffice hints; never merges automatically."""
    from .storage import connection, ensure_database_ready, speaker_learning_generation
    ensure_database_ready(db_path)
    generation = speaker_learning_generation(db_path)
    with connection(db_path) as con:
        rows=[dict(r) for r in con.execute(
            """SELECT e.*,p.display_name,p.status FROM speaker_embeddings e JOIN speaker_profiles p ON p.id=e.speaker_profile_id
               WHERE COALESCE(e.matching_eligible,1)=1 AND COALESCE(e.learning_generation,0)>=?
                 AND p.status NOT IN ('merged','reset') ORDER BY e.id DESC""",
            (generation,),
        )]
        cals={str(r["model"]):dict(r) for r in con.execute("SELECT * FROM speaker_model_calibrations").fetchall()}
        # Textual evidence where a cluster already assigned to A was suggested as B by the LLM (and vice versa).
        text_rows=[dict(r) for r in con.execute(
            """SELECT DISTINCT s.speaker_profile_id AS assigned_profile_id,i.candidate_profile_id,i.text_score
               FROM speaker_identity_suggestions i JOIN segments s ON s.session_id=i.session_id AND s.speaker_cluster=i.speaker_cluster
               WHERE s.speaker_profile_id IS NOT NULL AND i.candidate_profile_id IS NOT NULL AND s.speaker_profile_id!=i.candidate_profile_id"""
        )]
    by_model_profile: dict[str,dict[int,list[dict]]]={}
    names={}
    for r in rows:
        m=str(r["model"]); pid=int(r["speaker_profile_id"]); names[pid]=r.get("display_name")
        by_model_profile.setdefault(m,{}).setdefault(pid,[]).append(r)
    text_evidence: dict[tuple[int,int],float]={}
    for r in text_rows:
        a,b=sorted((int(r["assigned_profile_id"]),int(r["candidate_profile_id"])))
        text_evidence[(a,b)]=max(text_evidence.get((a,b),0.0),float(r.get("text_score") or 0.0))
    ids=sorted({pid for byp in by_model_profile.values() for pid in byp})
    out=[]
    for i,a in enumerate(ids):
        for b in ids[i+1:]:
            model_scores=[]; devices=set(); sessions=set(); evidence_count=0
            normalized=[]
            for model,byp in by_model_profile.items():
                if a not in byp or b not in byp: continue
                scores=[]
                for ra in byp[a][:8]:
                    for rb in byp[b][:8]:
                        try: scores.append(cosine_similarity(decode_vector(ra["embedding"]),decode_vector(rb["embedding"])))
                        except Exception: continue
                        devices.add(str(ra.get("source_node") or ra.get("source_kind") or "unknown")); devices.add(str(rb.get("source_node") or rb.get("source_kind") or "unknown"))
                        if ra.get("session_id") is not None: sessions.add(int(ra["session_id"]))
                        if rb.get("session_id") is not None: sessions.add(int(rb["session_id"]))
                if not scores: continue
                scores.sort(reverse=True); top=scores[:4]; raw=sum(top)/len(top); evidence_count+=len(top)
                cal=cals.get(model); rec=float(cal["recommended_threshold"]) if cal else (0.50 if model.startswith("speakeronnx:") else 0.94)
                auto=(min(0.98,rec+0.15) if model.startswith("speakeronnx:") else max(0.975,rec+0.02))
                norm=_normalized_model_confidence(raw,rec,auto); normalized.append((model,norm))
                model_scores.append({"model":model,"score":round(raw,4),"normalized":round(norm,4),"calibrated":bool(cal)})
            if not normalized: continue
            # Neural models get more influence; agreement across independent models is an explicit confidence boost.
            total=0.0; weight=0.0
            for model,norm in normalized:
                w=0.72 if model.startswith("speakeronnx:") else 0.28
                total+=norm*w; weight+=w
            combined=total/max(weight,1e-9)
            if len(normalized)>1: combined=min(1.0,combined+0.03)
            text=float(text_evidence.get((a,b),0.0))
            if text>0.65: combined=min(1.0,combined+min(0.04,0.04*(text-0.65)/0.35))
            if combined>=float(threshold):
                out.append({"profile_a_id":a,"profile_a_name":names.get(a),"profile_b_id":b,"profile_b_name":names.get(b),
                    "combined_score":round(combined,4),"acoustic_score":round(combined,4),"text_score":round(text,4) if text else None,
                    "device_count":len(devices),"session_count":len(sessions),"evidence_count":evidence_count,"model_scores":model_scores,
                    "action":"review-merge","automatic_merge":False})
    out.sort(key=lambda x:(x["combined_score"],x["device_count"],x["evidence_count"]),reverse=True)
    return out[:max(1,int(limit))]

