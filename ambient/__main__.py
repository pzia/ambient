import hashlib
import json
import os
import signal
import sqlite3
import subprocess as sp
import sys
import threading
import time
import webbrowser
import zipfile

from . import access
from .store import init, root

units = ["ambient-api.service", "ambient-core.service"]
applet_unit = "ambient-applet.service"


def supervise(task):
    failures = 0
    while True:
        started = time.monotonic()
        try:
            task()
            raise RuntimeError("Retour prématuré")
        except BaseException as exc:
            failures = 1 if time.monotonic() - started >= 60 else failures + 1
            delay = min(30, 2 ** min(5, failures - 1))
            print(
                json.dumps(
                    dict(
                        error="WORKER.EXIT",
                        worker=task.__module__,
                        kind=type(exc).__name__,
                        attempt=failures,
                        retry_seconds=delay,
                    )
                ),
                file=sys.stderr,
                flush=True,
            )
            if failures >= 6:
                # systemd restarts the entire core, including capture and recovery.
                os._exit(1)
            time.sleep(delay)


def main():
    os.umask(0o077)
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    args = sys.argv[2:]
    if cmd == "version":
        print("2.0.0-alpha.3")
        return
    if cmd in ("start", "stop", "restart", "status", "uninstall"):
        action = ["disable", "--now"] if cmd == "uninstall" else [cmd]
        all_units = units + ([applet_unit] if cmd == "uninstall" else [])
        sys.exit(sp.call(["systemctl", "--user", *action, *all_units]))
    if cmd == "logs":
        sys.exit(
            sp.call(
                ["journalctl", "--user", "-u", units[0], "-u", units[1], "-n", "100"]
            )
        )
    if cmd == "update":
        from .update import CHANNEL_GIT, CHANNEL_RELEASE, update

        ref = None
        channel = CHANNEL_GIT
        prerelease = False
        i = 0
        while i < len(args):
            arg = args[i]
            if arg == "--ref" and i + 1 < len(args):
                ref = args[i + 1]
                i += 2
            elif arg == "--channel" and i + 1 < len(args):
                channel = args[i + 1]
                if channel not in (CHANNEL_GIT, CHANNEL_RELEASE):
                    sys.exit(f"Canal inconnu : {channel}")
                i += 2
            elif arg == "--prerelease":
                prerelease = True
                i += 1
            elif arg == "--release":
                channel = CHANNEL_RELEASE
                i += 1
            else:
                sys.exit(f"Argument inconnu pour update : {arg}")
        return update(ref=ref, channel=channel, prerelease=prerelease)
    if cmd == "core":
        from . import archive, audio, jobs, providers, spool

        signal.signal(signal.SIGTERM, lambda *_: sys.exit())
        if spool.recover():
            print('{"error":"SPOOL.PENDING"}', flush=True)
        for task in (jobs.run, archive.run, providers.run):
            threading.Thread(target=supervise, args=(task,), daemon=True).start()
        audio.capture()
        return
    if cmd == "applet":
        from .applet.indicator import main as applet_main

        signal.signal(signal.SIGTERM, lambda *_: sys.exit())
        applet_main()
        return
    if cmd == "backup":
        with (
            sqlite3.connect(root() / "hot/db") as d,
            zipfile.ZipFile(args[0], "x", zipfile.ZIP_DEFLATED) as z,
        ):
            with sqlite3.connect(":memory:") as target:
                d.backup(target)
                target.execute(
                    """update config set value=json_set(value,'$.record',json('false'),'$.allow_summary',json('false'),'$.allow_stt',json('false'))"""
                )
                target.commit()
                data = target.serialize()
                z.writestr("database", data)
                z.writestr("sha256", hashlib.sha256(data).hexdigest())
        return
    if cmd == "restore":
        with zipfile.ZipFile(args[0]) as z:
            data = z.read("database")
            if hashlib.sha256(data).hexdigest() != z.read("sha256").decode():
                raise ValueError
            (root() / "hot").mkdir(parents=True, exist_ok=True)
            with (root() / "hot/db").open("xb") as f:
                f.write(data)
        return
    if cmd in ("doctor", "support-bundle"):
        from .diagnostics import doctor

        report = json.dumps(doctor("--deep" in args), indent=2)
        if cmd == "doctor":
            print(report)
        else:
            with zipfile.ZipFile(args[0], "x") as z:
                z.writestr("doctor.json", report)
        return
    if cmd == "mcp":
        from .agent import server

        server(access.reader_token()).run()
        return
    if cmd == "mcp-clients":
        sub = args[0] if args else "list"
        if sub == "add":
            name = args[1] if len(args) > 1 else "client"
            client_id, token_value = access.register_client(name)
            print(json.dumps({"id": client_id, "token": token_value}, indent=2))
        elif sub == "list":
            print(json.dumps(access.list_clients(), indent=2))
        elif sub == "revoke":
            if len(args) < 2:
                sys.exit("Usage: ambient mcp-clients revoke <client_id>")
            if access.revoke_client(args[1]):
                print(f"Client {args[1]} révoqué")
            else:
                sys.exit(f"Client {args[1]} introuvable ou déjà révoqué")
        else:
            sys.exit(f"Sous-commande inconnue: {sub}")
        return
    from . import api

    if cmd == "setup":
        init()
        access.issue()
    elif cmd == "api":
        import uvicorn

        uvicorn.run(
            api.app, host="127.0.0.1", port=8765, access_log=False, proxy_headers=False
        )
    elif cmd == "open":
        webbrowser.open(api.URL + "/#" + access.token())
    else:
        sys.exit("Commande inconnue")


if __name__ == "__main__":
    main()
