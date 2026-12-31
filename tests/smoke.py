"""Run only on synthetic/authorized WAV, against installed models and a fresh DB."""

import hashlib
import json
import os
import re
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from ambient import audio, jobs, store


def errors(ref, hyp):
    row = list(range(len(hyp) + 1))
    for i, a in enumerate(ref, 1):
        nextrow = [i]
        for j, b in enumerate(hyp, 1):
            nextrow.append(min(row[j] + 1, nextrow[-1] + 1, row[j - 1] + int(a != b)))
        row = nextrow
    return row[-1] / len(ref)


def normalize(text):
    return " ".join(re.findall(r"\w+", text.casefold()))


def main():
    models = store.root() / "models"
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["XDG_DATA_HOME"] = tmp
        store.root().mkdir()
        (store.root() / "models").symlink_to(models)
        store.init()
        profiles = sys.argv[2:] or ["tiny"]
        ref = (
            normalize(Path(os.environ["REFERENCE"]).read_text())
            if "REFERENCE" in os.environ
            else ""
        )
        local = [p for p in profiles if p != "turbo"]
        if "turbo" in profiles:
            with (models / "turbo.bin").open("rb") as f:
                if (
                    hashlib.file_digest(f, "sha256").hexdigest()
                    != "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2"
                ):
                    sys.exit("Whisper invalide")
        if any(not jobs.available(p, True) for p in local):
            sys.exit("Modèle absent ou invalide")
        with store.db(True) as d:
            d.execute(
                "update config set value=?",
                (json.dumps({"profiles": local, "idle_seconds": 0}),),
            )
        with open(sys.argv[1], "rb") as f:
            audio.decode(f)
        for p in profiles:
            texts = []
            start = time.monotonic()
            with store.db() as d:
                if p == "turbo":
                    items = store.rows(
                        d, "select id asset,ms from assets order by start"
                    )
                else:
                    items = store.rows(
                        d,
                        "select jobs.*,sid,ms,sha from jobs join assets on asset=assets.id where profile=? order by start",
                        p,
                    )
            for j in items:
                if p != "tiny" and not jobs.heavy():
                    sys.exit("Ressources insuffisantes ou alimentation inconnue")
                if p == "turbo":
                    subprocess.run(
                        [
                            "prlimit",
                            "--as=8589934592",
                            "--",
                            models / "crispasr",
                            "--no-gpu",
                            "-t",
                            "2",
                            "-l",
                            "fr",
                            "-m",
                            models / "turbo.bin",
                            "-f",
                            store.root() / "hot" / j["asset"],
                            "-otxt",
                            "-of",
                            tmp + "/result",
                        ],
                        timeout=180,
                        check=True,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    texts.append(Path(tmp, "result.txt").read_text())
                    continue
                try:
                    result = jobs.infer(j, 2)
                except jobs.EmptyTranscript:
                    # Finale vide sur parole (#76) : compte comme clip vide,
                    # ne fait pas planter le smoke.
                    result = ("", [])
                if result is None:
                    sys.exit("Préemption")
                with store.db(True) as d:
                    d.execute("update jobs set state='running' where id=?", (j["id"],))
                    jobs.finish(d, j, result[0])
                texts.append(result[0])
            elapsed = time.monotonic() - start
            hyp = normalize(" ".join(texts))
            print(
                json.dumps(
                    dict(
                        profile=p,
                        clips=len(texts),
                        empty_clips=sum(not t.strip() for t in texts),
                        recognized_words=len(hyp.split()),
                        wer=errors(ref.split(), hyp.split()) if ref else None,
                        cer=errors(ref, hyp) if ref else None,
                        seconds=elapsed,
                        rtf=elapsed * 1000 / sum(j["ms"] for j in items),
                        children_peak_kib=resource.getrusage(
                            resource.RUSAGE_CHILDREN
                        ).ru_maxrss,
                    )
                )
            )


if __name__ == "__main__":
    main()
