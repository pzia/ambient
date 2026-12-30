from pathlib import Path

__all__ = ["__version__"]


def _read_version() -> str:
    current = Path(__file__).resolve()
    for parent in current.parents:
        version_file = parent / "VERSION"
        if version_file.is_file():
            return version_file.read_text(encoding="utf-8").strip()
    return "1.38.0"


__version__ = _read_version()
