import functools
import hashlib
import json
import os
import subprocess as sp
import tempfile
import time
import wave

import psutil

from .core import finish
from .store import db, root, settings

HASH = {
    "fr-de.tzf": "18d414e8063fc51930fde88790432d1072043f8a23962c494371471d3cdbb4dc",
    "silero_vad.onnx": "f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31",
    "nano.gguf": "8371a9b6f043166d2775094de78bf070f949959abb5739be247c5300b8deb3b6",
    "2b.gguf": "1d20179c4e6a1025b88be8b688e0fd3889064d81e78ba035c5dc9d1e1a722960",
}


@functools.lru_cache(maxsize=12)
def verified(path, mtime):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == HASH[path.name]


def available(profile, deep=False):
    m = root() / "models"
    tiny = profile == "tiny"
    files = (
        [m / "fr-de.tzf", m / "silero_vad.onnx"] if tiny else [m / (profile + ".gguf")]
    )
    return os.access(m / ("tiny" if tiny else "crispasr"), os.X_OK) and all(
        f.name in HASH
        and f.is_file()
        and (not deep or verified(f, f.stat().st_mtime_ns))
        for f in files
    )


def heavy():
    try:
        bat = psutil.sensors_battery()
    except OSError:
        return False
    return (
        (bat is None or bat.power_plugged is True)
        and psutil.virtual_memory().available > 5 * 1024**3
        and psutil.cpu_percent() < 70
    )


def infer(j, threads):
    m = root() / "models"
    profile = j["profile"]
    if not available(profile, True):
        raise ValueError
    audio = root() / "hot" / j["asset"]
    if hashlib.sha256(audio.read_bytes()).hexdigest() != j["sha"]:
        raise ValueError
    tiny = profile == "tiny"
    with (
        tempfile.TemporaryDirectory() as tmp,
        tempfile.TemporaryFile() as output,
        audio.open("rb") as f,
    ):
        if tiny:
            with wave.open(f, "rb") as wav:
                pcm = wav.readframes(wav.getnframes())
            inp = tempfile.TemporaryFile()
            inp.write(pcm)
            inp.seek(0)
            cmd = [m / "tiny", m / "fr-de.tzf", m / "silero_vad.onnx", str(threads)]
        else:
            inp = tempfile.TemporaryFile()
            cmd = [
                m / "crispasr",
                "-m",
                m / (profile + ".gguf"),
                "-l",
                "fr",
                "-t",
                str(threads),
                "-f",
                audio,
                "-otxt",
                "-oj",
                "-of",
                tmp + "/out",
                "--no-gpu",
            ]
        with (
            inp,
            sp.Popen(
                [
                    "prlimit",
                    "--as=8589934592",
                    "--cpu=300",
                    "--",
                    "nice",
                    "-n",
                    "10",
                    *cmd,
                ],
                stdin=inp,
                stdout=output,
                stderr=sp.DEVNULL,
            ) as p,
        ):
            deadline = time.monotonic() + 180
            try:
                while p.poll() is None:
                    time.sleep(0.15 if tiny else 0.6)
                    if time.monotonic() > deadline:
                        raise TimeoutError
                    with db() as d:
                        c = settings(d)
                        if (
                            d.execute(
                                "select 1 from jobs where id=? and state='cancelling'",
                                (j["id"],),
                            ).fetchone()
                            or not c.live
                            or profile not in c.profiles
                            or (
                                not tiny
                                and (
                                    not heavy()
                                    or d.execute(
                                        "select 1 from jobs where profile='tiny' and state='pending' and due<=?",
                                        (time.time(),),
                                    ).fetchone()
                                    and "tiny" in c.profiles
                                    and available("tiny")
                                )
                            )
                        ):
                            return None
                if p.returncode:
                    raise ValueError
            finally:
                if p.poll() is None:
                    p.kill()
        if tiny:
            output.seek(0)
            events = [event for line in output for event in json.loads(line)]
            return " ".join(
                w["text"] for e in events if e["type"] == "commit" for w in e["words"]
            ), events
        with open(tmp + "/out.txt") as result, open(tmp + "/out.json") as meta:
            return result.read().strip(), json.load(meta)["transcription"]


def step():
    with db() as d:
        c = settings(d)
    if not c.live:
        return False
    for profile in ("tiny", "nano", "2b"):
        if (
            profile not in c.profiles
            or not available(profile)
            or (profile != "tiny" and not heavy())
        ):
            continue
        with db(True) as d:
            j = d.execute(
                "select jobs.*,sid,sha from jobs join assets on assets.id=asset where state='pending' and due<=? and profile=? order by jobs.id limit 1",
                (time.time(), profile),
            ).fetchone()
            if not j:
                continue
            d.execute("update jobs set state='running' where id=?", (j["id"],))
        try:
            result = infer(j, c.threads)
            with db(True) as d:
                if acknowledge_cancel(d, j["id"]):
                    return True
                if result is None:
                    d.execute(
                        "update jobs set state='pending' where id=? and state='running'",
                        (j["id"],),
                    )
                else:
                    finish(d, j, result[0])
                    d.execute(
                        "update jobs set events=? where id=?",
                        (json.dumps(result[1]), j["id"]),
                    )
        except Exception:
            with db(True) as d:
                if acknowledge_cancel(d, j["id"]):
                    return True
                d.execute(
                    "update jobs set tries=tries+1,due=?,state=case when tries>=2 then 'failed' else 'pending' end where id=?",
                    (time.time() + 10, j["id"]),
                )
        return True
    return False


def acknowledge_cancel(d, jid: int) -> bool:
    return (
        d.execute(
            "update jobs set state='cancelled' where id=? and state='cancelling'",
            (jid,),
        ).rowcount
        == 1
    )


def recover_jobs():
    with db(True) as d:
        d.execute("update jobs set state='cancelled' where state='cancelling'")
        d.execute("update jobs set state='pending' where state='running'")


def run():
    recover_jobs()
    while True:
        if not step():
            time.sleep(0.6)
