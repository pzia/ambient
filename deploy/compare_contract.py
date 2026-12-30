#!/usr/bin/env python3
"""Compare deux contrats OpenAPI et détecte les ruptures sémantiques.

Usage: compare_contract.py <ancien.json> <nouveau.json>

Code de sortie :
  0 : compatible (évolutions additives uniquement)
  1 : rupture détectée
  2 : erreur d'utilisation (fichiers invalides)
"""

import json
import sys
from typing import Any


class BreakingChange:
    def __init__(self, severity: str, path: str, message: str):
        self.severity = severity
        self.path = path
        self.message = message

    def __str__(self):
        return f"[{self.severity}] {self.path}: {self.message}"


def get_paths(spec: dict) -> dict:
    return spec.get("paths", {})


def get_operations(path_item: dict) -> dict:
    """Retourne les opérations HTTP d'un path item."""
    methods = {"get", "post", "put", "delete", "patch", "head", "options"}
    return {k: v for k, v in path_item.items() if k in methods}


def get_required_params(operation: dict) -> set:
    """Retourne l'ensemble des noms de paramètres requis."""
    required = set()
    for param in operation.get("parameters", []):
        if param.get("required", False):
            required.add(param.get("name", ""))
    # Vérifie aussi le requestBody
    rb = operation.get("requestBody", {})
    if rb.get("required", False):
        required.add("__body__")
    return required


def get_response_codes(operation: dict) -> set:
    """Retourne les codes de réponse documentés."""
    responses = operation.get("responses", {})
    return set(responses.keys())


def compare_schemas(old: Any, new: Any, path: str, changes: list) -> None:
    """Compare deux schemas et détecte les ruptures."""
    if old == new:
        return
    if not isinstance(old, dict) or not isinstance(new, dict):
        # Type changé = rupture potentielle
        if old != new:
            changes.append(
                BreakingChange("ERROR", path, f"Schema changé: {old} → {new}")
            )
        return
    # Comparison récursive des sous-schemas (items, additionalProperties)
    for key in ("items", "additionalProperties"):
        if key in old or key in new:
            compare_schemas(
                old.get(key, {}), new.get(key, {}), f"{path}.{key}", changes
            )
    # Propriétés supprimées
    old_props = old.get("properties", {})
    new_props = new.get("properties", {})
    for prop in old_props:
        if prop not in new_props:
            changes.append(
                BreakingChange(
                    "ERROR", f"{path}.{prop}", "Propriété supprimée du schema"
                )
            )
    # Propriétés requises ajoutées
    old_required = set(old.get("required", []))
    new_required = set(new.get("required", []))
    for prop in new_required - old_required:
        changes.append(
            BreakingChange(
                "ERROR", f"{path}.{prop}", "Propriété requise ajoutée"
            )
        )
    # Comparison récursive des propriétés communes
    for prop in old_props:
        if prop in new_props:
            compare_schemas(
                old_props[prop], new_props[prop], f"{path}.{prop}", changes
            )


def compare_contracts(old_spec: dict, new_spec: dict) -> list[BreakingChange]:
    changes: list[BreakingChange] = []
    old_paths = get_paths(old_spec)
    new_paths = get_paths(new_spec)

    # Chemins supprimés
    for path in old_paths:
        if path not in new_paths:
            changes.append(
                BreakingChange("ERROR", path, "Chemin supprimé")
            )

    # Chemins communs : comparaison des opérations
    for path in old_paths:
        if path not in new_paths:
            continue
        old_ops = get_operations(old_paths[path])
        new_ops = get_operations(new_paths[path])

        # Opérations supprimées
        for method in old_ops:
            if method not in new_ops:
                changes.append(
                    BreakingChange(
                        "ERROR", f"{path} ({method.upper()})", "Opération supprimée"
                    )
                )

        # Opérations communes
        for method in old_ops:
            if method not in new_ops:
                continue
            old_op = old_ops[method]
            new_op = new_ops[method]
            op_path = f"{path} ({method.upper()})"

            # Paramètres requis
            old_req = get_required_params(old_op)
            new_req = get_required_params(new_op)
            for param in new_req - old_req:
                changes.append(
                    BreakingChange(
                        "ERROR", op_path, f"Paramètre requis ajouté: {param}"
                    )
                )

            # Codes de réponse supprimés
            old_codes = get_response_codes(old_op)
            new_codes = get_response_codes(new_op)
            for code in old_codes - new_codes:
                if code == "default":
                    continue  # Le default est optionnel
                changes.append(
                    BreakingChange(
                        "ERROR", op_path, f"Code de réponse supprimé: {code}"
                    )
                )

            # Comparison des schemas de réponse
            old_responses = old_op.get("responses", {})
            new_responses = new_op.get("responses", {})
            for code in old_codes & new_codes:
                old_resp = old_responses.get(code, {})
                new_resp = new_responses.get(code, {})
                old_content = old_resp.get("content", {})
                new_content = new_resp.get("content", {})
                for mime in old_content:
                    if mime not in new_content:
                        changes.append(
                            BreakingChange(
                                "ERROR",
                                f"{op_path} response {code}",
                                f"Type MIME supprimé: {mime}",
                            )
                        )
                        continue
                    compare_schemas(
                        old_content[mime].get("schema", {}),
                        new_content[mime].get("schema", {}),
                        f"{op_path} response {code} {mime}",
                        changes,
                    )

    return changes


def main():
    if len(sys.argv) != 3:
        print("Usage: compare_contract.py <ancien.json> <nouveau.json>", file=sys.stderr)
        sys.exit(2)

    try:
        with open(sys.argv[1]) as f:
            old_spec = json.load(f)
        with open(sys.argv[2]) as f:
            new_spec = json.load(f)
    except (json.JSONDecodeError, OSError) as e:
        print(f"Erreur de lecture: {e}", file=sys.stderr)
        sys.exit(2)

    changes = compare_contracts(old_spec, new_spec)
    if changes:
        print("Ruptures détectées dans le contrat OpenAPI:", file=sys.stderr)
        for change in changes:
            print(f"  {change}", file=sys.stderr)
        sys.exit(1)
    print("Contrat compatible : aucune rupture détectée.")
    sys.exit(0)


if __name__ == "__main__":
    main()
