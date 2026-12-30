from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence


class CommandError(RuntimeError):
    def __init__(self, command: Sequence[str], returncode: int, stderr: str = "") -> None:
        self.command = list(command)
        self.returncode = returncode
        self.stderr = stderr
        super().__init__(f"Commande échouée ({returncode}): {' '.join(command)}\n{stderr}".strip())


def which(command: str) -> str | None:
    return shutil.which(command)


def run(
    command: Sequence[str],
    *,
    timeout: float | None = 30,
    check: bool = True,
    text: bool = True,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    try:
        proc = subprocess.run(
            list(command),
            capture_output=True,
            text=text,
            timeout=timeout,
            env=merged_env,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise CommandError(command, 124, f"délai dépassé après {timeout}s") from exc
    if check and proc.returncode != 0:
        raise CommandError(command, proc.returncode, (proc.stderr or "").strip())
    return proc


def json_dump(data: Any, path: Path | None = None) -> str:
    def default(obj: Any) -> Any:
        if is_dataclass(obj):
            return asdict(obj)
        if isinstance(obj, Path):
            return str(obj)
        raise TypeError(f"Type non sérialisable: {type(obj)!r}")

    payload = json.dumps(data, ensure_ascii=False, indent=2, default=default)
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(payload + "\n", encoding="utf-8")
    return payload


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def xdg_runtime_dir() -> Path:
    value = os.environ.get("XDG_RUNTIME_DIR")
    if value:
        return Path(value)
    return Path(f"/run/user/{os.getuid()}")


def xdg_data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))


def xdg_config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))


def default_install_root() -> Path:
    return xdg_data_home() / "ambient-transcriber"


def default_data_dir() -> Path:
    return default_install_root() / "data"


def default_temp_dir() -> Path:
    return xdg_runtime_dir() / "ambient-transcriber"


def secure_temp_dir(prefix: str = "job-") -> tempfile.TemporaryDirectory[str]:
    base = default_temp_dir()
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        base.chmod(0o700)
    except PermissionError:
        pass
    return tempfile.TemporaryDirectory(prefix=prefix, dir=base)


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def clamp_text(value: str, limit: int = 500) -> str:
    value = value.strip()
    return value if len(value) <= limit else value[: limit - 1] + "…"


def bool_label(value: bool) -> str:
    return "OK" if value else "ECHEC"


def parse_key_value_lines(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            result[key.strip()] = value.strip().strip('"')
    return result


def ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def unique_existing(paths: Iterable[Path]) -> list[Path]:
    seen: set[Path] = set()
    output: list[Path] = []
    for path in paths:
        resolved = path.expanduser().resolve()
        if resolved.exists() and resolved not in seen:
            seen.add(resolved)
            output.append(resolved)
    return output


def atomic_json_write(path: Path, data: Any) -> None:
    ensure_parent(path)
    temp = path.with_name(path.name + f".tmp-{os.getpid()}")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, path)


def json_read(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return default
