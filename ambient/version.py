"""Source unique de la version applicative et de la révision de build (#159).

La version d'exécution est définie ici une seule fois (CLI, doctor, journaux,
API) ; ``pyproject.toml`` reste la référence de packaging, avec un test de
cohérence. La révision de construction est lue depuis ``.source-rev``, fichier
écrit par l'updater canal git dans la release activée : lecture de fichier,
donc utilisable sans répertoire Git.
"""

VERSION = "2.0.0-alpha.3"
REVISION_UNKNOWN = "unknown"


def revision() -> str:
    """Révision de construction déployée, ou « unknown » si indisponible (#159)."""
    from .store import root

    try:
        value = (root() / "current" / ".source-rev").read_text().strip()
    except OSError:
        return REVISION_UNKNOWN
    return value or REVISION_UNKNOWN
