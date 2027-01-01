"""Paired native #227 smoke. Only generated French, no production data."""

import hashlib
import json
import os
import random
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from ambient import audio, bench, jobs, live, scoring, store, tiny_quality


def synth(text):
    wav = subprocess.check_output(["espeak-ng", "--stdout", "-v", "fr", "-s", "165", text])
    return subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", "-", "-ar", "16000", "-ac", "1", "-f", "s16le", "-"],
        input=wav,
    )


def metrics(ref, text):
    ref, hyp = scoring.normalize(ref), scoring.normalize(text)
    # Minimum word edit path with deletion/insertion counts.
    row = [(i, 0, i) for i in range(len(hyp.split()) + 1)]
    for i, a in enumerate(ref.split(), 1):
        nextrow = [(i, i, 0)]
        for j, b in enumerate(hyp.split(), 1):
            c, d, n = row[j - 1]
            x, y, z = row[j]
            u, v, w = nextrow[-1]
            nextrow.append(min((c + (a != b), d, n), (x + 1, y + 1, z), (u + 1, v, w + 1)))
        row = nextrow
    return dict(wer=round(scoring.errors(ref.split(), hyp.split()), 3) if ref else None,
                cer=round(scoring.errors(ref, hyp), 3) if ref else None,
                deletions=row[-1][1], insertions=row[-1][2], empty=bool(ref and not hyp))


def measure(models, samples, candidate):
    if not jobs.available("tiny", True):
        raise RuntimeError("invalid native installation")
    cmd = [models / "tiny", models / "fr-de.tzf", models / "silero_vad.onnx", "1"]
    print("BINARY", bench._sha256_file(cmd[0]), flush=True)
    for name, pcm, ref in samples:
        print("PCM", name, hashlib.sha256(pcm).hexdigest(), flush=True)
        for beam in (4, 1):
            for rms in (12, 0):
                signal = jobs.add_decoder_noise(pcm, rms)
                start = time.monotonic()
                before = resource.getrusage(resource.RUSAGE_CHILDREN)
                data = subprocess.check_output(
                    cmd, input=signal, timeout=90, env=dict(os.environ, AMBIENT_TINY_BEAM=str(beam))
                )
                elapsed = time.monotonic() - start
                after = resource.getrusage(resource.RUSAGE_CHILDREN)
                events = [e for line in data.splitlines() for e in json.loads(line)]
                text = " ".join(w["text"] for e in events if e["type"] == "commit" for w in e["words"])
                result = dict(case=name, beam=beam, rms=rms, **metrics(ref, text),
                              guard=tiny_quality.classify(pcm, 0, events, []),
                              seconds=round(elapsed, 3), rtf=round(elapsed * 32000 / len(pcm), 3),
                              cpu=round(after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime, 3),
                              children_peak_kib=after.ru_maxrss)
                print("DIRECT", json.dumps(result), flush=True)

        audio.save(pcm, "synthetic", time.time())
        durations = []
        before = resource.getrusage(resource.RUSAGE_CHILDREN)
        for _ in range(3):
            start = time.monotonic()
            if not jobs.step():
                raise RuntimeError("job blocked")
            durations.append((time.monotonic() - start) * 1000)
            with store.db(True) as d:
                job = d.execute("select * from jobs order by id desc limit 1").fetchone()
                events = json.loads(job["events"] or "[]")
                raw = " ".join(w["text"] for e in events if e["type"] == "commit" for w in e["words"])
                guard = next((e["code"] for e in events if e["type"] == "tiny_quality"), None)
                print("ATTEMPT", json.dumps(dict(
                    case=name, number=len(durations), guard=guard,
                    sections=1 + sum(e["type"] == "tiny_section" for e in events),
                    ms=round(durations[-1]), **metrics(ref, raw))), flush=True)
                if job["state"] != "pending":
                    break
                d.execute("update jobs set due=0 where id=?", (job["id"],))
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        print("JOB", json.dumps(dict(case=name, state=job["state"], attempts=len(durations),
              cpu=round(after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime, 3),
              children_peak_kib=after.ru_maxrss, rtf=round(sum(durations) * 32 / len(pcm), 3),
              p95_ms=bench._latency_p95(durations), replay_s=(len(durations)-1)*len(pcm)/32000,
              **metrics(ref, job["result"] or ""))), flush=True)
        if not job["events"] or job["state"] not in ("failed", "completed"):
            raise RuntimeError("native inference failed")
        if candidate and not ref and job["result"]:
            raise RuntimeError("insertions on silence or stationary noise")
        if candidate and ref and not job["result"]:
            raise RuntimeError(f"no final on French control {name}")

    # Feed at capture speed, including a forced cut followed by another
    # segment, then a pause and a fresh utterance. No provisional text in logs.
    clips = {name: pcm for name, pcm, _ in samples}
    preview("short", clips["short"])
    marks = preview("long", clips["long"])
    if candidate and marks[30] <= marks[12]:
        raise RuntimeError("long preview stopped progressing")
    preview("pause", clips["pause"])
    time.sleep(2.2)
    preview("resumed", clips["short"])


def preview(name, pcm):
    p = live.Preview(time.time())
    start = time.monotonic()
    marks = {}
    try:
        for i in range(0, len(pcm), 6400):
            p.feed(pcm[i:i+6400].ljust(6400, b"\0"))
            time.sleep(max(0, start + (i + 6400)/32000 - time.monotonic()))
            if i + 6400 in (8*32000, 12*32000, 20*32000, 30*32000):
                marks[(i+6400)//32000] = len(p.previous.split())
    finally:
        p.close()
    deadline = time.monotonic() + 5
    while p.started and time.monotonic() < deadline:
        time.sleep(0.02)
    if p.started:
        raise RuntimeError("preview still running")
    print("PREVIEW", name, "restart", p.restarted, "words", len(p.previous.split()),
          "marks", marks, flush=True)
    return marks


def main():
    first = "Bonjour, nous allons vérifier la transcription en français aujourd'hui."
    last = "La réunion reprend cet après-midi."
    short = synth(first)
    tail = synth(last)
    # Fit whole utterances in the 30 s capture window. Leave room for
    # the final marker, keeping all reference words even across eSpeak versions.
    unit = short + tail
    count = (30 * 32000 - len(tail)) // len(unit)
    long_clip = (unit * count + tail).ljust(30 * 32000, b"\0")
    long_ref = (first + " " + last + " ") * count + last
    rng = random.Random(227)
    noise = b"".join(rng.choice((-600, 600)).to_bytes(2, "little", signed=True)
                     for _ in range(32000))
    cases = [("short", short, first),
             ("pause", short + bytes(23680) + tail, first + " " + last),
             ("silence", bytes(32000), ""),
             ("noise", noise, ""),
             ("long", long_clip, long_ref)]
    for directory in sys.argv[1:]:
        models = Path(directory).resolve(strict=True)
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["XDG_DATA_HOME"] = tmp
            store.root().mkdir()
            (store.root() / "models").symlink_to(models)
            store.init()
            measure(models, cases, candidate=directory == sys.argv[-1])


if __name__ == "__main__":
    main()
