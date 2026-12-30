"""Measure real worker interruption with synthetic PCM in an isolated store."""

import json
import os
import tempfile
import threading
import time
from pathlib import Path

import psutil

from ambient import audio, jobs, store


def probe(profile):
    models = store.root() / "models"
    if not jobs.available(profile, True):
        raise SystemExit("Profil absent ou empreinte invalide")
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["XDG_DATA_HOME"] = tmp
        store.root().mkdir()
        (store.root() / "models").symlink_to(models)
        store.init()
        with store.db(True) as d:
            d.execute(
                "update config set value=?",
                (json.dumps(dict(profiles=[profile], idle_seconds=0)),),
            )
        audio.save(bytes([1, 2]) * 128000, "synthetic", 0.0)
        with store.db() as d:
            job = store.rows(
                d, "select jobs.*,sha from jobs join assets on asset=assets.id"
            )[0]
        # Exercise the actual inference and Live toggle even without a battery sensor.
        jobs.heavy = lambda: True
        signal = []

        def interrupt():
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                for p in psutil.Process().children():
                    if p.name() != "crispasr":
                        continue
                    time.sleep(0.8)
                    if not p.is_running():
                        return
                    with store.db(True) as d:
                        d.execute("update config set value=json_set(value,'$.live',0)")
                    signal.append(time.monotonic())
                    return
                time.sleep(0.02)

        thread = threading.Thread(target=interrupt)
        thread.start()
        result = jobs.infer(job, 2)
        end = time.monotonic()
        thread.join()
        if result is not None or not signal:
            raise SystemExit("Interruption non mesurée")
        print(
            json.dumps(
                dict(
                    profile=profile,
                    seconds=end - signal[0],
                    cpu=next(
                        line.split(":", 1)[1].strip()
                        for line in Path("/proc/cpuinfo").read_text().splitlines()
                        if line.startswith("model name")
                    ),
                )
            )
        )
        os.environ["XDG_DATA_HOME"] = str(models.parent.parent)


if __name__ == "__main__":
    for profile in ("nano", "2b"):
        probe(profile)
