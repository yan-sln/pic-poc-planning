
#!/usr/bin/env python3
"""Lanceur de test du moteur de planning SAT."""

import argparse
import json
from pathlib import Path

from integration import PlanningSAT

BASE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = BASE_DIR.parent
INTEGRATION_DIR = PROJECT_DIR / "integration"

PLANNING_FILE = INTEGRATION_DIR / "planning.json"
PARTICIPANTS_FILE = BASE_DIR / "participants.json"


def print_result(model: PlanningSAT, template_name: str) -> None:
    """Affiche le planning généré."""
    print(f"\nTemplate : {template_name}")
    print("=" * 70)

    for slot, assignments in model.decode().items():
        print(f"\n{slot}")
        for task, person in assignments:
            print(f"  {task:<18} {person}")


def main() -> int:
    """Charge les données et exécute le moteur SAT."""
    parser = argparse.ArgumentParser(
        description="Test du moteur de planning SAT."
    )
    parser.add_argument(
        "--template",
        choices=("standard", "jeudi"),
        default="standard",
        help="Template de planning à utiliser (défaut : standard).",
    )
    args = parser.parse_args()

    with PLANNING_FILE.open(encoding="utf-8") as file:
        planning = json.load(file)

    with PARTICIPANTS_FILE.open(encoding="utf-8") as file:
        participants_data = json.load(file)

    model = PlanningSAT(
        planning,
        participants_data["participants"],
        args.template,
    )

    print(f"Variables métier : {len(model.info)}")
    print(f"Variables SAT     : {model.next_var - 1}")

    if model.solve():
        print("\nRésultat : SAT")
        print_result(model, args.template)
        return 0

    print("\nRésultat : UNSAT")
    print("Aucune affectation ne satisfait les contraintes.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
