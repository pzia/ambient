from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from typing import Any, Iterable

from .audio import list_audio, list_client_streams
from .config import AppConfig
from .util import run


@dataclass(frozen=True, slots=True)
class CaptureTarget:
    """Source Pulse/PipeWire à capturer, indépendante des marques et applications."""

    key: str
    capture_source: str
    endpoint_name: str
    kind: str                 # microphone | system-monitor
    direction: str            # input | output
    device_key: str
    device_label: str
    default: bool
    reasons: tuple[str, ...]
    client_stream_ids: tuple[str, ...]
    applications: tuple[str, ...]
    properties: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _string(value: Any) -> str:
    return "" if value is None else str(value)


def _first(props: dict[str, Any], keys: Iterable[str]) -> str | None:
    for key in keys:
        value = props.get(key)
        if value not in (None, "", "null"):
            return str(value)
    return None


def physical_device_key(node_name: str, properties: dict[str, Any] | None = None) -> str:
    """Construit une clé physique stable sans dépendre d'un fabricant.

    Les propriétés matérielles sont prioritaires. Le nom PipeWire/Pulse n'est
    utilisé qu'en repli et est normalisé pour faire correspondre input/output.
    """
    props = properties or {}
    address = _first(props, ("api.bluez5.address", "bluez5.address", "device.address"))
    if address:
        return f"bluetooth:{address.lower()}"

    serial = _first(props, ("device.serial", "alsa.id", "device.string"))
    bus_path = _first(props, ("device.bus_path", "api.alsa.path", "alsa.path"))
    if serial and bus_path:
        return f"hw:{bus_path}:{serial}"
    if serial:
        return f"serial:{serial}"
    if bus_path:
        return f"bus:{bus_path}"

    # Repli BlueZ: bluez_input.AA_BB... / bluez_output.AA_BB...
    match = re.match(r"bluez_(?:input|output)\.([0-9A-Fa-f_:-]{11,})", node_name)
    if match:
        return f"bluetooth:{match.group(1).lower()}"

    # Repli ALSA: input/output partagent normalement le préfixe avant le profil.
    match = re.match(r"alsa_(?:input|output)\.(.+)", node_name)
    if match:
        base = match.group(1).split(".", 1)[0]
        return f"alsa:{base}"

    normalized = re.sub(r"^(?:input|output)[.:_-]", "", node_name, flags=re.I)
    digest = hashlib.sha1(normalized.encode("utf-8", errors="replace")).hexdigest()[:16]
    return f"node:{digest}"


def device_label(node: dict[str, Any]) -> str:
    props = dict(node.get("properties") or {})
    return (
        _first(props, ("device.description", "device.product.name", "alsa.card_name"))
        or _string(node.get("description"))
        or _string(node.get("name"))
        or "Audio device"
    )


def _client_app(item: dict[str, Any]) -> str:
    props = dict(item.get("properties") or {})
    return (
        _first(props, ("application.name", "application.process.binary", "media.name"))
        or f"client-{item.get('client', item.get('index', '?'))}"
    )


def _is_ignored_client(item: dict[str, Any], ignore_pids: set[int]) -> bool:
    props = dict(item.get("properties") or {})
    app_id = _string(props.get("application.id")).lower()
    app_name = _string(props.get("application.name")).lower()
    media_name = _string(props.get("media.name")).lower()
    if "ambient-transcriber" in app_id or "ambient-transcriber" in app_name or media_name.startswith("ambient-transcriber"):
        return True
    pid = props.get("application.process.id")
    try:
        if pid is not None and int(pid) in ignore_pids:
            return True
    except (TypeError, ValueError):
        pass
    return False





def is_physical_microphone(source: dict[str, Any]) -> bool:
    """Heuristique conservative pour les entrées matérielles.

    Les monitors sont exclus en amont. ALSA et BlueZ correspondent aux deux
    familles matérielles usuelles sous Ubuntu/PipeWire. Les sources virtuelles
    restent disponibles via les streams clients réellement ouverts.
    """
    if str(source.get("kind") or "") != "microphone":
        return False
    name = _string(source.get("name")).lower()
    props = dict(source.get("properties") or {})
    if name.endswith(".monitor") or source.get("monitor_of_sink") not in (None, "", "4294967295", 4294967295):
        return False
    api = _string(props.get("device.api")).lower()
    media_class = _string(props.get("media.class"))
    if media_class and media_class != "Audio/Source":
        return False
    if api in {"alsa", "bluez5", "bluez"}:
        return True
    if name.startswith(("alsa_input.", "bluez_input.")):
        return True
    return bool(_first(props, ("alsa.card", "api.alsa.path", "api.bluez5.address", "bluez5.address", "device.bus_path")))


def _client_identity(item: dict[str, Any]) -> str:
    """Identité logique commune aux vues PipeWire-Pulse et PipeWire natives."""
    props = dict(item.get("properties") or {})
    serial = _first(props, ("object.serial",))
    if serial:
        return f"serial:{serial}"
    pid = _first(props, ("application.process.id",))
    media_class = _first(props, ("media.class",)) or ""
    node_name = _first(props, ("node.name",)) or ""
    target = _first(props, ("target.object",)) or _string(item.get("endpoint_name"))
    if pid:
        digest = hashlib.sha1(f"{pid}|{media_class}|{node_name}|{target}".encode()).hexdigest()[:12]
        return f"proc:{pid}:{digest}"
    return f"raw:{item.get('index', '?')}"

def _pw_props(obj: dict[str, Any]) -> dict[str, Any]:
    info = obj.get("info") or {}
    props = info.get("props") or obj.get("props") or {}
    return dict(props) if isinstance(props, dict) else {}


def _pw_link_node(info: dict[str, Any], props: dict[str, Any], direction: str) -> str | None:
    candidates = (
        f"{direction}-node-id",
        f"{direction}_node_id",
        f"link.{direction}.node",
    )
    for key in candidates:
        value = info.get(key) if key in info else props.get(key)
        if value not in (None, ""):
            return str(value)
    return None


def _parse_pw_dump_payload(text: str) -> list[dict[str, Any]]:
    """Tolère un snapshot JSON unique ou plusieurs documents JSON concaténés.

    Certaines versions/environnements PipeWire peuvent produire plusieurs
    snapshots/updates à la suite. json.loads() échoue alors avec ``Extra data``.
    On décode chaque valeur JSON successivement et on aplatit les listes.
    """
    raw = text or "[]"
    decoder = json.JSONDecoder()
    pos = 0
    objects: list[dict[str, Any]] = []
    length = len(raw)
    while pos < length:
        while pos < length and raw[pos].isspace():
            pos += 1
        if pos >= length:
            break
        try:
            value, end = decoder.raw_decode(raw, pos)
        except json.JSONDecodeError:
            # Saute un éventuel bruit non JSON et reprend au prochain objet/tableau.
            starts = [i for i in (raw.find("[", pos + 1), raw.find("{", pos + 1)) if i >= 0]
            if not starts:
                break
            pos = min(starts)
            continue
        if isinstance(value, list):
            objects.extend(item for item in value if isinstance(item, dict))
        elif isinstance(value, dict):
            objects.append(value)
        pos = end
    return objects


def list_native_pipewire_activity(*, ignore_pids: set[int] | None = None) -> dict[str, list[dict[str, Any]]]:
    """Découvre les streams audio natifs PipeWire liés à leurs devices.

    WirePlumber classe les streams de playback en `Stream/Output/Audio` reliés
    à `Audio/Sink`, et les streams de capture en `Stream/Input/Audio` reliés
    depuis `Audio/Source`. On utilise les objets Link pour récupérer le device.
    """
    ignore_pids = ignore_pids or set()
    proc = run(["pw-dump", "--no-colors"], timeout=15)
    payload = _parse_pw_dump_payload(proc.stdout or "[]")

    nodes: dict[str, dict[str, Any]] = {}
    links: list[dict[str, Any]] = []
    for obj in payload:
        if not isinstance(obj, dict):
            continue
        type_name = str(obj.get("type") or "")
        if type_name.endswith(":Node") or "Interface:Node" in type_name:
            nodes[str(obj.get("id"))] = obj
        elif type_name.endswith(":Link") or "Interface:Link" in type_name:
            links.append(obj)

    result: dict[str, list[dict[str, Any]]] = {"capture": [], "playback": []}
    seen: set[tuple[str, str]] = set()
    for link in links:
        info = link.get("info") or {}
        props = _pw_props(link)
        out_id = _pw_link_node(info, props, "output")
        in_id = _pw_link_node(info, props, "input")
        if out_id is None or in_id is None:
            continue
        out_node, in_node = nodes.get(out_id), nodes.get(in_id)
        if not out_node or not in_node:
            continue
        out_props, in_props = _pw_props(out_node), _pw_props(in_node)
        out_class = str(out_props.get("media.class") or "")
        in_class = str(in_props.get("media.class") or "")

        stream_node: dict[str, Any] | None = None
        endpoint_node: dict[str, Any] | None = None
        direction: str | None = None
        if out_class == "Audio/Source" and in_class == "Stream/Input/Audio":
            endpoint_node, stream_node, direction = out_node, in_node, "capture"
        elif out_class == "Stream/Output/Audio" and in_class == "Audio/Sink":
            stream_node, endpoint_node, direction = out_node, in_node, "playback"
        else:
            continue

        stream_props = _pw_props(stream_node)
        try:
            pid = int(stream_props.get("application.process.id"))
        except (TypeError, ValueError):
            pid = None
        identity = " ".join(str(stream_props.get(k) or "") for k in ("application.id", "application.name", "media.name")).lower()
        if pid in ignore_pids or "ambient-transcriber" in identity:
            continue
        endpoint_props = _pw_props(endpoint_node)
        endpoint_name = str(endpoint_props.get("node.name") or "")
        if not endpoint_name:
            continue
        key = (direction, f"{stream_node.get('id')}:{endpoint_name}")
        if key in seen:
            continue
        seen.add(key)
        result[direction].append({
            "index": f"pw:{stream_node.get('id')}",
            "endpoint_name": endpoint_name,
            "properties": stream_props,
            "application": _first(stream_props, ("application.name", "application.process.binary", "media.name")),
        })
    return result

def discover_capture_targets(cfg: AppConfig, *, ignore_pids: set[int] | None = None) -> list[CaptureTarget]:
    """Retourne les endpoints à observer/capturer maintenant.

    - Les defaults peuvent être gardés en capture ambiante permanente.
    - Les flux clients ouverts sur des endpoints non-default ajoutent ces endpoints.
    - Les processus de capture Ambient sont exclus pour ne pas s'auto-maintenir.
    """
    ignore_pids = ignore_pids or set()
    inventory = list_audio()
    clients = list_client_streams()

    sources = {str(item.get("index")): item for item in inventory["sources"]}
    source_by_name = {str(item["name"]): item for item in inventory["sources"]}
    sinks = {str(item.get("index")): item for item in inventory["sinks"]}
    sink_by_name = {str(item["name"]): item for item in inventory["sinks"]}
    # Préférences persistantes pilotées par l'UI. Un choix explicite prend le pas
    # sur la découverte automatique (defaults/clients/micros physiques).
    try:
        from .storage import capture_source_preferences
        source_preferences = capture_source_preferences(cfg.storage.database_path)
    except Exception:
        source_preferences = {}

    wanted: dict[str, dict[str, Any]] = {}

    def add_source(source: dict[str, Any], *, reason: str, client: dict[str, Any] | None = None) -> None:
        kind = str(source.get("kind") or "microphone")
        if kind == "microphone" and not cfg.daemon.capture_microphone:
            return
        if kind == "system-monitor":
            if not cfg.daemon.capture_system_monitor:
                return
            monitor_of = source.get("monitor_of_sink")
            if monitor_of is not None and str(monitor_of) in sinks:
                add_sink(sinks[str(monitor_of)], reason=reason.replace("input", "output"), client=client)
                return
        name = str(source.get("name") or "")
        if not name:
            return
        direction = "input" if kind == "microphone" else "output"
        key = f"{direction}:{name}"
        entry = wanted.setdefault(key, {"source": source, "reasons": set(), "clients": {}, "direction": direction, "endpoint_name": name})
        entry["reasons"].add(reason)
        if client is not None:
            entry["clients"][_client_identity(client)] = client

    def add_sink(sink: dict[str, Any], *, reason: str, client: dict[str, Any] | None = None) -> None:
        if not cfg.daemon.capture_system_monitor:
            return
        monitor_name = str(sink.get("monitor_source") or "")
        source = source_by_name.get(monitor_name)
        if source is None:
            return
        key = f"output:{sink.get('name')}"
        entry = wanted.setdefault(key, {"source": source, "sink": sink, "reasons": set(), "clients": {}, "direction": "output", "endpoint_name": str(sink.get("name"))})
        entry["reasons"].add(reason)
        if client is not None:
            entry["clients"][_client_identity(client)] = client

    # Les sources explicitement activées par l'utilisateur restent observées même
    # lorsqu'elles ne sont ni default ni actuellement ouvertes par une application.
    for pref_key, enabled in source_preferences.items():
        if not enabled:
            continue
        if pref_key.startswith("input:"):
            src = source_by_name.get(pref_key[len("input:"):])
            if src is not None:
                add_source(src, reason="user-enabled")
        elif pref_key.startswith("output:"):
            sink = sink_by_name.get(pref_key[len("output:"):])
            if sink is not None:
                add_sink(sink, reason="user-enabled")

    if cfg.daemon.capture_all_physical_microphones and cfg.daemon.capture_microphone:
        for source in inventory["sources"]:
            if is_physical_microphone(source):
                add_source(source, reason="physical-input")

    if cfg.daemon.capture_default_fallback:
        if cfg.daemon.capture_microphone:
            default_source = source_by_name.get(str(inventory.get("default_source") or ""))
            if default_source and default_source.get("kind") == "microphone":
                add_source(default_source, reason="default-input")
        if cfg.daemon.capture_system_monitor:
            default_sink = sink_by_name.get(str(inventory.get("default_sink") or ""))
            if default_sink:
                add_sink(default_sink, reason="default-output")

    if cfg.daemon.capture_active_streams:
        for client in clients["source_outputs"]:
            if _is_ignored_client(client, ignore_pids):
                continue
            source = sources.get(str(client.get("source")))
            if source is None:
                source = source_by_name.get(str(client.get("source_name") or ""))
            if source is not None:
                add_source(source, reason="client-input", client=client)

        for client in clients["sink_inputs"]:
            if _is_ignored_client(client, ignore_pids):
                continue
            sink = sinks.get(str(client.get("sink")))
            if sink is None:
                sink = sink_by_name.get(str(client.get("sink_name") or ""))
            if sink is not None:
                add_sink(sink, reason="client-output", client=client)

        if cfg.daemon.capture_native_pipewire_streams:
            try:
                native = list_native_pipewire_activity(ignore_pids=ignore_pids)
            except Exception:
                native = {"capture": [], "playback": []}
            for client in native["capture"]:
                source = source_by_name.get(str(client.get("endpoint_name") or ""))
                if source is not None:
                    add_source(source, reason="native-client-input", client=client)
            for client in native["playback"]:
                sink = sink_by_name.get(str(client.get("endpoint_name") or ""))
                if sink is not None:
                    add_sink(sink, reason="native-client-output", client=client)

    result: list[CaptureTarget] = []
    for key, entry in wanted.items():
        if source_preferences.get(key) is False:
            continue
        source = entry["source"]
        endpoint = entry.get("sink") or source
        props = dict(endpoint.get("properties") or {})
        node_name = str(endpoint.get("name") or source.get("name") or "")
        clients_for_target = list(entry["clients"].values())
        apps = sorted({_client_app(item) for item in clients_for_target})
        result.append(CaptureTarget(
            key=key,
            capture_source=str(source["name"]),
            endpoint_name=str(entry["endpoint_name"]),
            kind=str(source.get("kind") or "microphone"),
            direction=str(entry["direction"]),
            device_key=physical_device_key(node_name, props),
            device_label=device_label(endpoint),
            default=("default-input" in entry["reasons"] or "default-output" in entry["reasons"]),
            reasons=tuple(sorted(entry["reasons"])),
            client_stream_ids=tuple(sorted(entry["clients"])),
            applications=tuple(apps),
            properties=props,
        ))

    # Defaults d'abord, puis endpoints réellement ouverts. Évite l'explosion si un
    # environnement exotique expose un très grand nombre de périphériques virtuels.
    result.sort(key=lambda item: (not item.default and "physical-input" not in item.reasons, item.direction, item.endpoint_name))
    limit = max(1, cfg.daemon.max_concurrent_capture_streams)
    return result[:limit]


def capture_source_inventory(cfg: AppConfig) -> list[dict[str, Any]]:
    """Inventaire stable des endpoints audio avec préférence/effective selection."""
    inventory = list_audio()
    try:
        from .storage import capture_source_preferences
        prefs = capture_source_preferences(cfg.storage.database_path)
    except Exception:
        prefs = {}
    default_source = str(inventory.get("default_source") or "")
    default_sink = str(inventory.get("default_sink") or "")
    items: list[dict[str, Any]] = []
    for source in inventory.get("sources", []):
        if str(source.get("kind") or "") != "microphone":
            continue
        name = str(source.get("name") or "")
        if not name:
            continue
        key = f"input:{name}"
        props = dict(source.get("properties") or {})
        auto = bool(cfg.daemon.capture_microphone and ((cfg.daemon.capture_default_fallback and name == default_source) or (cfg.daemon.capture_all_physical_microphones and is_physical_microphone(source))))
        pref = prefs.get(key)
        items.append({
            "key": key, "kind": "microphone", "direction": "input", "endpoint_name": name,
            "device_key": physical_device_key(name, props), "device_label": device_label(source),
            "default": name == default_source, "preference": pref,
            "effective_enabled": bool(pref if pref is not None else auto),
        })
    source_by_name = {str(x.get("name") or ""): x for x in inventory.get("sources", [])}
    for sink in inventory.get("sinks", []):
        name = str(sink.get("name") or "")
        if not name:
            continue
        monitor = str(sink.get("monitor_source") or "")
        if not monitor or monitor not in source_by_name:
            continue
        key = f"output:{name}"
        props = dict(sink.get("properties") or {})
        auto = bool(cfg.daemon.capture_system_monitor and cfg.daemon.capture_default_fallback and name == default_sink)
        pref = prefs.get(key)
        items.append({
            "key": key, "kind": "system-monitor", "direction": "output", "endpoint_name": name,
            "device_key": physical_device_key(name, props), "device_label": device_label(sink),
            "default": name == default_sink, "preference": pref,
            "effective_enabled": bool(pref if pref is not None else auto),
        })
    items.sort(key=lambda x: (x["direction"], not x["default"], x["device_label"], x["endpoint_name"]))
    return items


def targets_snapshot(cfg: AppConfig, *, ignore_pids: set[int] | None = None) -> dict[str, Any]:
    targets = discover_capture_targets(cfg, ignore_pids=ignore_pids)
    clients = list_client_streams()
    try:
        native = list_native_pipewire_activity(ignore_pids=ignore_pids)
    except Exception as exc:
        native = {"error": str(exc), "capture": [], "playback": []}
    return {
        "targets": [target.as_dict() for target in targets],
        "sources": capture_source_inventory(cfg),
        "source_outputs": clients["source_outputs"],
        "sink_inputs": clients["sink_inputs"],
        "native_pipewire": native,
    }
