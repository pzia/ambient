import hashlib
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

from . import lexical, spool
from .audio import room
from .store import db, root, rows, settings


def volumes():
    try:
        devices = json.loads(
            subprocess.check_output(
                ["lsblk", "-J", "-l", "-o", "UUID,MOUNTPOINT,FSTYPE"], timeout=3
            )
        )["blockdevices"]
        return {
            r["uuid"]: Path(r["mountpoint"])
            for r in devices
            if r["uuid"]
            and r["mountpoint"]
            and r["fstype"] in ("ext4", "btrfs", "xfs", "exfat")
            and os.path.ismount(r["mountpoint"])
            and os.access(r["mountpoint"], os.W_OK)
        }
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def verify_mount(uuid):
    """Vérifie qu'un volume est toujours monté avec le bon UUID."""
    if not uuid:
        return True
    return uuid in volumes()


def folder(volume, create=True):
    if not volume:
        return root() / "archive"
    vols = volumes()
    if volume not in vols:
        raise KeyError(f"Volume {volume} non monté")
    p = vols[volume] / "Ambient-2"
    if p.is_symlink():
        raise OSError("Lien symbolique détecté")
    if create:
        p.mkdir(mode=0o700, exist_ok=True)
    elif not p.exists():
        raise FileNotFoundError(f"Dossier Ambient-2 absent sur {volume}")
    return p


def location(a):
    if a["volume"] == "purged":
        raise KeyError
    if not a["volume"]:
        return root() / "hot" / a["id"]
    return folder(a["volume"], create=False) / (a["id"] + ".wav")


def publish(path, data, uuid=None):
    """Publie un fichier de manière atomique avec vérification du montage."""
    if uuid and not verify_mount(uuid):
        raise OSError(f"Volume {uuid} démonté pendant la publication")
    parent = path.parent
    if uuid:
        try:
            expected = volumes()[uuid] / "Ambient-2"
            if parent != expected and not str(parent).startswith(str(expected)):
                raise OSError(f"Chemin inattendu : {parent}")
        except KeyError:
            raise OSError(f"Volume {uuid} non monté") from None
    with tempfile.NamedTemporaryFile(dir=parent, delete=False) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    tmp = Path(f.name)
    try:
        if uuid and not verify_mount(uuid):
            raise OSError(f"Volume {uuid} démonté pendant l'écriture")
        if tmp.read_bytes() != data:
            raise OSError("Vérification du contenu échouée")
        tmp.replace(path)
        fd = os.open(parent, os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        tmp.unlink(missing_ok=True)


def transfer_state(asset_id):
    """Récupère l'état persistant d'un transfert."""
    with db() as d:
        row = d.execute(
            "select value from runtime where key=?", ("transfer:" + asset_id,)
        ).fetchone()
        return row[0] if row else None


def set_transfer_state(asset_id, state):
    """Définit l'état persistant d'un transfert."""
    with db(True) as d:
        d.execute(
            "insert or replace into runtime values(?,?)",
            ("transfer:" + asset_id, state),
        )


def clear_transfer_state(asset_id):
    """Efface l'état persistant d'un transfert."""
    with db(True) as d:
        d.execute("delete from runtime where key=?", ("transfer:" + asset_id,))


def _set_runtime(key: str, value: str):
    """Best-effort : l'observability ne doit jamais masquer l'erreur d'origine.

    Ces helpers sont appelés y compris depuis des gestionnaires d'exception :
    une panne de base y ne doit pas faire échapper une nouvelle exception
    (régression #158, couverte par tests/test_backlog.py::test_duplicate_purge).
    """
    try:
        with db(True) as d:
            d.execute(
                "insert into runtime(key,value) values(?,?)"
                " on conflict(key) do update set value=excluded.value",
                (key, value),
            )
    except Exception:
        pass


def _inc_runtime(key: str) -> int:
    """Best-effort, voir _set_runtime ; retourne 0 si la base est indisponible."""
    try:
        with db(True) as d:
            row = d.execute("select value from runtime where key=?", (key,)).fetchone()
            val = int(row[0]) + 1 if row else 1
            d.execute(
                "insert into runtime(key,value) values(?,?)"
                " on conflict(key) do update set value=excluded.value",
                (key, str(val)),
            )
            return val
    except Exception:
        return 0


def archive_status() -> dict:
    """Retourne l'état observable des transferts et échecs d'archivage (#158)."""
    with db() as d:
        c = settings(d)
        rt = {
            r["key"]: r["value"]
            for r in rows(
                d,
                "select key,value from runtime where key like 'archive:%'",
            )
        }
        pending_count = 0
        oldest_age_s = None
        if c.volume:
            row = d.execute(
                "select count(*), min(done) from assets"
                " where done is not null and volume=''"
                " and not exists(select 1 from jobs where asset=assets.id and state!='completed')"
            ).fetchone()
            pending_count = int(row[0] or 0)
            if pending_count > 0 and row[1] is not None:
                oldest_age_s = max(0.0, time.time() - float(row[1]))
    return {
        "pending_transfers": pending_count,
        "pending_oldest_age_s": oldest_age_s,
        "pending_volume": c.volume or None,
        "last_success_at": (
            float(rt["archive:last_success_at"])
            if "archive:last_success_at" in rt
            else None
        ),
        "last_error_code": rt.get("archive:last_error_code"),
        "retries": int(rt.get("archive:retries", 0)),
    }


def reconcile_transfers():
    """Réconcilie les transferts interrpus au démarrage."""
    with db() as d:
        pending = rows(
            d,
            "select key,value from runtime where key like 'transfer:%'",
        )
    for item in pending:
        asset_id = item["key"].replace("transfer:", "")
        state = item["value"]
        try:
            with db() as d:
                asset = d.execute(
                    "select * from assets where id=?", (asset_id,)
                ).fetchone()
            if not asset:
                clear_transfer_state(asset_id)
                continue
            if state == "copying":
                # Transfert interrompu pendant la copie : on reprise từ zero
                source = root() / "hot" / asset_id
                if source.exists() and not source.is_symlink():
                    data = source.read_bytes()
                    if hashlib.sha256(data).hexdigest() == asset["sha"]:
                        set_transfer_state(asset_id, "copied")
                    else:
                        clear_transfer_state(asset_id)
                else:
                    clear_transfer_state(asset_id)
            elif state == "copied":
                # Copie terminée mais SQLite pas encore mis à jour
                target_volume = asset["volume"] or None
                if target_volume and verify_mount(target_volume):
                    with db(True) as d:
                        d.execute(
                            "update assets set volume=? where id=?",
                            (target_volume, asset_id),
                        )
                    source = root() / "hot" / asset_id
                    if source.exists():
                        source.unlink()
                    clear_transfer_state(asset_id)
                else:
                    # Volume démonté : on garde l'état pour reprise ultérieure
                    pass
        except (KeyError, OSError):
            continue


def finish_purge(a):
    # Vérifie que le volume est toujours monté avant toute opération
    if a["volume"] and a["volume"] != "purged" and not verify_mount(a["volume"]):
        raise OSError(f"Volume {a['volume']} démonté, purge annulée")
    try:
        path = location(a)
    except KeyError:
        # Volume non monté ou asset purgé : on ne peut pas purger
        raise OSError(f"Impossible de localiser l'asset {a['id']}") from None
    if path.is_symlink():
        raise OSError("Lien audio")
    path.unlink(missing_ok=True)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    with db(True) as d:
        d.execute("delete from runtime where key=?", ("purge:" + a["id"],))


def _count_purge_blocked() -> None:
    """#103 : incrémente le compteur des purges bloquées par protection du
    seul exemplaire local (exposé dans doctor)."""
    with db(True) as d:
        row = d.execute(
            "select value from runtime where key='purge:blocked'"
        ).fetchone()
        count = int(row["value"]) if row else 0
        d.execute(
            "insert into runtime(key,value) values('purge:blocked',?)"
            " on conflict(key) do update set value=excluded.value",
            (str(count + 1),),
        )


def maintain():
    # Réconciliation des transferts interrpus au démarrage
    reconcile_transfers()
    with db(True) as d:
        lexical.purge(d)
        # Repair duplicates left by older builds. No job means no future completion.
        d.execute(
            "update assets set done=? where done is null and not exists(select 1 from jobs where asset=assets.id)",
            (time.time(),),
        )
        pending = rows(
            d,
            "select id,value as volume from assets join runtime on key='purge:'||assets.id where volume='purged'",
        )
    for item in pending:
        try:
            finish_purge(item)
        except (KeyError, OSError):
            continue
    with db() as d:
        c = settings(d)
        docs = rows(d, "select id,body,rev from sessions")
        items = rows(
            d,
            "select * from assets where done is not null and volume!='purged' and not exists(select 1 from jobs where asset=assets.id and state!='completed') order by done",
        )
    # Repli local borné : si le volume USB configuré n'est pas disponible,
    # on n'écrit PAS dans le dossier local par défaut pour les sessions.
    # On utilise le dossier local uniquement si aucun volume n'est configuré.
    if c.volume and not verify_mount(c.volume):
        # Volume configuré mais démonté : on saute l'écriture USB,
        # on ne crée rien dans un mauvais point de montage.
        dest = None
        if any(not a["volume"] for a in items):
            from . import observability

            _set_runtime("archive:last_error_code", "ARCHIVE.VOLUME_UNAVAILABLE")
            _inc_runtime("archive:retries")
            observability.log_event(
                "ARCHIVE.VOLUME_UNAVAILABLE",
                level="warning",
                component="archive",
                error_code="ARCHIVE.VOLUME_UNAVAILABLE",
                ids={"volume": c.volume},
            )
    else:
        try:
            dest = folder(c.volume) if c.volume else folder("")
        except (KeyError, OSError):
            dest = None
    if dest is not None:
        for doc in docs:
            path = dest / f"session-{doc['id']}.md"
            data = doc["body"].encode()
            uuid = c.volume if c.volume else None
            if not path.exists() or path.is_symlink() or path.read_bytes() != data:
                try:
                    publish(path, data, uuid=uuid)
                except OSError:
                    continue
    for a in items:
        try:
            path = location(a)
            if path.is_symlink() or not path.is_file():
                continue
            # Priorité à la migration USB : si un volume est configuré et que
            # l'asset est en local, on le migre AVANT de le purger.
            # La purge ne concerne que les assets déjà sur USB ou sans USB configuré.
            if c.volume and not a["volume"] and verify_mount(c.volume):
                # Migration vers USB avec suivi d'état persistant
                state = transfer_state(a["id"])
                if state is None:
                    set_transfer_state(a["id"], "copying")
                    state = "copying"
                data = path.read_bytes()
                if hashlib.sha256(data).hexdigest() != a["sha"]:
                    from . import observability

                    clear_transfer_state(a["id"])
                    _set_runtime("archive:last_error_code", "ARCHIVE.HASH_MISMATCH")
                    _inc_runtime("archive:retries")
                    observability.log_event(
                        "ARCHIVE.TRANSFER_FAILED",
                        level="error",
                        component="archive",
                        error_code="ARCHIVE.HASH_MISMATCH",
                        ids={"asset": a["id"], "volume": c.volume},
                    )
                    continue
                target = folder(c.volume) / (a["id"] + ".wav")
                if state == "copying":
                    publish(target, data, uuid=c.volume)
                    set_transfer_state(a["id"], "copied")
                if state == "copied" or transfer_state(a["id"]) == "copied":
                    from . import observability

                    with db(True) as d:
                        d.execute(
                            "update assets set volume=? where id=?", (c.volume, a["id"])
                        )
                    path.unlink()
                    clear_transfer_state(a["id"])
                    _set_runtime("archive:last_success_at", str(time.time()))
                    observability.log_event(
                        "ARCHIVE.TRANSFER_COMPLETED",
                        level="info",
                        component="archive",
                        ids={"asset": a["id"], "volume": c.volume},
                    )
            elif a["done"] < time.time() - 86400 * c.days or not room():
                # #103 : ne jamais purger silencieusement le seul exemplaire
                # local. La purge exige soit une copie redondante sur un
                # volume monté, soit la politique de rétention locale (aucun
                # volume configuré) avec ancienneté dépassée. En pression
                # disque sans copie redondante, on applique une contre-pression
                # (room() déjà faux) au lieu de purger, et on compte le blocage
                # pour l'exposer dans doctor.
                if not a["volume"]:
                    if c.volume and not verify_mount(c.volume):
                        # USB configuré mais débranché + asset local uniquement :
                        # on conserve le seul exemplaire.
                        _count_purge_blocked()
                        continue
                    if not room() and a["done"] >= time.time() - 86400 * c.days:
                        # Pression disque sans ancienneté et sans copie
                        # redondante : contre-pression, pas de purge.
                        _count_purge_blocked()
                        continue
                elif not verify_mount(a["volume"]):
                    # Copie sur un volume débranché : le local peut être le
                    # seul exemplaire accessible, on conserve.
                    _count_purge_blocked()
                    continue
                with db(True) as d:
                    if d.execute(
                        "select pin from sessions where id=?", (a["sid"],)
                    ).fetchone()[0]:
                        continue
                    d.execute(
                        "insert into runtime values(?,?)",
                        ("purge:" + a["id"], a["volume"]),
                    )
                    d.execute(
                        "update assets set volume='purged' where id=?", (a["id"],)
                    )
                finish_purge(a)
        except (KeyError, OSError):
            from . import observability

            _set_runtime("archive:last_error_code", "ARCHIVE.WRITE_FAILED")
            _inc_runtime("archive:retries")
            observability.log_event(
                "ARCHIVE.TRANSFER_FAILED",
                level="warning",
                component="archive",
                error_code="ARCHIVE.WRITE_FAILED",
                ids={"asset": a["id"]},
            )
            continue


def run():
    from . import workers

    while True:
        workers.heartbeat("archive")
        if spool.pending_count():
            spool.recover()
        maintain()
        time.sleep(10)
