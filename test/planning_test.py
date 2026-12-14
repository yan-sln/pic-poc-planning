#!/usr/bin/env python3
"""Lanceur de test du moteur de planning CP-SAT."""

import argparse
import json
from pathlib import Path

from pic_poc_planning import PlanningCPSAT

BASE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = BASE_DIR.parent
INTEGRATION_DIR = PROJECT_DIR / "src" / "pic_poc_planning"

PLANNING_FILE = INTEGRATION_DIR / "planning.json"
PARTICIPANTS_FILE = BASE_DIR / "participants.json"


def print_result(model: PlanningCPSAT, template_name: str) -> None:
    """Affiche le planning généré."""
    print(f"\nTemplate : {template_name}")
    print("=" * 70)

    for slot, assignments in model.decode().items():
        print(f"\n{slot}")
        for task, person in assignments:
            print(f"  {task:<18} {person}")


def print_solver_metrics(model: PlanningCPSAT) -> None:
    """Affiche les métriques CP-SAT disponibles."""
    status = getattr(model, "status", None)
    objective_value = getattr(model, "objective_value", None)
    best_bound = getattr(model, "best_bound", None)
    load_spread = getattr(model, "load_spread", None)

    if status is not None:
        print(f"Statut CP-SAT       : {status}")
    if objective_value is not None:
        print(f"Valeur objectif     : {objective_value}")
    if best_bound is not None:
        print(f"Borne objectif      : {best_bound}")
    if load_spread is not None:
        print(f"Écart de charge     : {load_spread}")


def main() -> int:
    """Charge les données et exécute le moteur CP-SAT."""
    parser = argparse.ArgumentParser(description="Test du moteur de planning CP-SAT.")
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

    model = PlanningCPSAT(
        planning,
        participants_data["participants"],
        args.template,
    )

    if model.solve():
        print("\nRésultat : SAT (solution trouvée)")
        print_solver_metrics(model)
        print_result(model, args.template)
        return 0

    print("\nRésultat : UNSAT")
    print("Aucune affectation ne satisfait les contraintes.")
    print_solver_metrics(model)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
