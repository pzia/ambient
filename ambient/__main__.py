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


def supervise(task):
    from . import observability

    failures = 0
    while True:
        started = time.monotonic()
        try:
            task()
            raise RuntimeError("Retour prématuré")
        except BaseException as exc:
            failures = 1 if time.monotonic() - started >= 60 else failures + 1
            delay = min(30, 2 ** min(5, failures - 1))
            # Ne jamais journaliser str(exc) : il peut contenir un secret.
            observability.log_event(
                "WORKER.EXIT",
                level="error",
                component=task.__module__,
                error_code="WORKER.EXIT",
                ids={"worker": task.__module__, "attempt": failures},
                duration_ms=(time.monotonic() - started) * 1000,
                kind=type(exc).__name__,
                retry_seconds=delay,
            )
            from . import workers

            workers.record_retry(task.__module__, failures, delay, "WORKER.EXIT")
            if failures >= 6:
                # systemd restarts the entire core, including capture and recovery.
                workers.record_dead(task.__module__, "WORKER.EXIT")
                os._exit(1)
            time.sleep(delay)


def main():
    os.umask(0o077)
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    args = sys.argv[2:]
    if cmd == "version":
        from .version import REVISION_UNKNOWN, VERSION, revision

        rev = revision()
        print(VERSION if rev == REVISION_UNKNOWN else f"{VERSION} ({rev})")
        return
    if cmd in ("start", "stop", "restart", "status", "uninstall"):
        action = ["disable", "--now"] if cmd == "uninstall" else [cmd]
        sys.exit(sp.call(["systemctl", "--user", *action, *units]))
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
    if cmd == "doctor":
        from .diagnostics import doctor

        print(json.dumps(doctor("--deep" in args), indent=2))
        return
    if cmd == "support-bundle":
        from .diagnostics import (
            DEFAULT_LOGS_WINDOW_MINUTES,
            support_bundle,
            support_bundle_text,
        )

        if not args or args[0].startswith("--"):
            sys.exit(
                "Usage : ambient support-bundle <chemin> [--deep]"
                " [--logs-window=MINUTES] [--format=zip|text]"
            )
        window = DEFAULT_LOGS_WINDOW_MINUTES
        fmt = "zip"
        i = 1
        while i < len(args):
            arg = args[i]
            if arg == "--deep":
                i += 1
            elif arg == "--format" and i + 1 < len(args):
                fmt = args[i + 1]
                i += 2
            elif arg.startswith("--format="):
                fmt = arg.split("=", 1)[1]
                i += 1
            elif arg.startswith("--logs-window="):
                try:
                    window = int(arg.split("=", 1)[1])
                except ValueError:
                    sys.exit(f"Fenêtre invalide : {arg}")
                if not 1 <= window <= 1440:
                    sys.exit("Fenêtre hors bornes (1 à 1440 minutes)")
                i += 1
            else:
                sys.exit(f"Argument inconnu pour support-bundle : {arg}")
        if fmt not in ("zip", "text"):
            sys.exit(f"Format inconnu : {fmt} (zip ou text)")
        if fmt == "text":
            support_bundle_text(args[0], "--deep" in args, logs_window=window)
        else:
            support_bundle(args[0], "--deep" in args, logs_window=window)
        return
    if cmd == "compact":
        from .compact import format_report, run

        sid = None
        apply_requested = False
        json_out = False
        for arg in args:
            if arg == "--apply":
                apply_requested = True
            elif arg == "--json":
                json_out = True
            elif arg.isdigit():
                sid = int(arg)
            else:
                sys.exit(f"Argument inconnu pour compact : {arg}")
        report = run(sid=sid, apply=apply_requested)
        if json_out:
            print(json.dumps(report, indent=2, ensure_ascii=False))
        else:
            print(format_report(report), end="")
        if report.get("apply_refused"):
            sys.exit(2)
        if report.get("aborted"):
            sys.exit(3)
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
