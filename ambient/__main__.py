import json
import os
import signal
import subprocess as sp
import sys
import threading
import time
import webbrowser

from . import access
from .store import init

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
    if cmd == "migrate":
        # Usage interne à l'updater (#243) : quand le code installé est plus
        # ancien que le schéma source, la migration est déléguée au code du
        # stage, qui connaît le schéma déployé. Pas une commande utilisateur.
        from pathlib import Path

        from .update import run_schema_migrations

        migrate_live = migrate_source = migrate_snapshot = None
        i = 0
        while i < len(args):
            arg = args[i]
            if arg == "--live" and i + 1 < len(args):
                migrate_live = Path(args[i + 1])
                i += 2
            elif arg == "--source" and i + 1 < len(args):
                migrate_source = Path(args[i + 1])
                i += 2
            elif arg == "--snapshot" and i + 1 < len(args):
                migrate_snapshot = Path(args[i + 1])
                i += 2
            else:
                sys.exit(f"Argument inconnu pour migrate : {arg}")
        if migrate_live is None or migrate_source is None or migrate_snapshot is None:
            sys.exit("migrate : --live, --source et --snapshot sont requis")
        run_schema_migrations(migrate_live, migrate_source, migrate_snapshot)
        return
    if cmd == "core":
        from . import archive, audio, jobs, metro, providers, spool

        metro.start_metrics_sampler()  # #265 : métriques continues
        signal.signal(signal.SIGTERM, lambda *_: sys.exit())
        if spool.recover():
            print('{"error":"SPOOL.PENDING"}', flush=True)
        for task in (jobs.run, archive.run, providers.run):
            threading.Thread(target=supervise, args=(task,), daemon=True).start()
        audio.capture()
        return
    if cmd == "backup":
        from . import backup

        if not args:
            sys.exit("Usage : ambient backup <chemin.zip>")
        manifest = backup.create_backup(args[0])
        print(
            json.dumps(
                {
                    "backup": args[0],
                    "version": manifest["version"],
                    "categories": manifest["categories"],
                    "counts": manifest["counts"],
                },
                ensure_ascii=False,
            )
        )
        return
    if cmd == "restore":
        from . import backup

        if not args:
            sys.exit("Usage : ambient restore <chemin.zip>")
        manifest = backup.restore_backup(args[0])
        print(
            json.dumps(
                {"restored": args[0], "counts": manifest["counts"]},
                ensure_ascii=False,
            )
        )
        return
    if cmd == "doctor":
        from .diagnostics import build_llm_preanalysis, doctor

        if "--llm" in args:
            # #265 : préanalyse LLM agrégée et expurgée, produite localement.
            # Derrière le consentement allow_diagnostic ; aucun envoi réseau.
            from .store import db, settings

            with db() as d:
                allowed = settings(d).allow_diagnostic
            if not allowed:
                sys.exit(
                    "doctor --llm : consentement allow_diagnostic requis"
                    " (Paramètres → diagnostic)"
                )
            report = build_llm_preanalysis()
            text = json.dumps(report, indent=2, ensure_ascii=False)
            if "--out" in args:
                i = args.index("--out")
                if i + 1 >= len(args):
                    sys.exit("doctor --llm : --out attend un chemin")
                with open(args[i + 1], "w", encoding="utf-8") as f:
                    f.write(text + "\n")
                print(f"Préanalyse écrite dans {args[i + 1]}")
            else:
                print(text)
            return
        print(json.dumps(doctor("--deep" in args), indent=2))
        return
    if cmd == "models":
        # #93 phase 3 : la CLI partage les MÊMES services métier que l'UI
        # (ambient.model_catalog) — aucune duplication.
        from . import model_catalog
        from .store import db

        sub = args[0] if args else "list"
        if sub in ("list", ""):
            with db() as d:
                statuses = model_catalog.list_models(d)
            if "--json" in args:
                print(
                    json.dumps(
                        [s.model_dump(mode="json") for s in statuses],
                        indent=2,
                        ensure_ascii=False,
                    )
                )
            else:
                for s in statuses:
                    state = (
                        "installé ✓"
                        if s.installed and s.verified
                        else ("non installé" if s.installable else "installation CLI")
                    )
                    active_label = " · actif" if s.active else ""
                    print(f"{s.profile:9} {s.label} — {state}{active_label}")
            return
        if sub == "install":
            if len(args) < 2:
                sys.exit("Usage : ambient models install <profil>")
            try:
                result = model_catalog.install_model(args[1])
            except model_catalog.ModelInstallError as exc:
                sys.exit(str(exc))
            except KeyError:
                sys.exit(f"Profil inconnu : {args[1]}")
            print(result.message)
            return
        if sub in ("activate", "deactivate"):
            if len(args) < 2:
                sys.exit(f"Usage : ambient models {sub} <profil>")
            active = sub == "activate"
            with db(True) as d:
                try:
                    status = model_catalog.set_profile_active(d, args[1], active)
                except model_catalog.ModelInstallError as exc:
                    sys.exit(str(exc))
                except KeyError:
                    sys.exit(f"Profil inconnu : {args[1]}")
            print(f"{args[1]} : {'activé' if status.active else 'désactivé'}")
            return
        sys.exit(f"Sous-commande inconnue : {sub}")
    if cmd == "bench":
        # #200 : benchmark reproductible multi-profils sur corpus synthétique,
        # dans un environnement temporaire isolé. --simulated étiquette les
        # moteurs simulés pour la CI (aucun téléchargement de corpus/poids).
        from . import bench

        if args == ["--list-sources"]:
            for name, spec in bench.bench_sources.SOURCES.items():
                print(name, spec.licence, len(spec.files), spec.url)
            print("fixtures (local) | --common-voice DIR (local, FR, CC0-1.0)")
            return
        profiles = None
        source = None
        common_voice = None
        compare_glossary = False
        corpus = None
        corpus_url = None
        output = None
        simulated = False
        i = 0
        while i < len(args):
            arg = args[i]
            if arg == "--profiles" and i + 1 < len(args):
                profiles = [p for p in args[i + 1].split(",") if p]
                i += 2
            elif arg == "--source" and i + 1 < len(args):
                source = args[i + 1]
                i += 2
            elif arg == "--compare-glossary":
                compare_glossary = True
                i += 1
            elif arg == "--common-voice" and i + 1 < len(args):
                common_voice = args[i + 1]
                i += 2
            elif arg == "--corpus" and i + 1 < len(args):
                corpus = args[i + 1]
                i += 2
            elif arg == "--corpus-url" and i + 1 < len(args):
                corpus_url = args[i + 1]
                i += 2
            elif arg == "--output" and i + 1 < len(args):
                output = args[i + 1]
                i += 2
            elif arg == "--simulated":
                simulated = True
                i += 1
            else:
                sys.exit(f"Argument inconnu pour bench : {arg}")
        try:
            bench.main(
                profiles=profiles,
                corpus=corpus,
                corpus_url=corpus_url,
                source=source,
                common_voice=common_voice,
                compare_glossary=compare_glossary,
                output=output,
                simulated=simulated,
            )
        except bench.BenchError as exc:
            sys.exit(str(exc))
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

        from . import metro

        metro.start_metrics_sampler()  # #265 : métriques continues
        uvicorn.run(
            api.app, host="127.0.0.1", port=8765, access_log=False, proxy_headers=False
        )
    elif cmd == "open":
        webbrowser.open(api.URL + "/#" + access.token())
    else:
        sys.exit("Commande inconnue")


if __name__ == "__main__":
    main()
