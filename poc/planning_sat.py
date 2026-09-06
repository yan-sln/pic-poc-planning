#!/usr/bin/env python3
"""Prototype SAT du planning des permanences.

python planning_sat.py --template standard
python planning_sat.py --template jeudi
"""

import argparse
import json
from datetime import datetime
from pathlib import Path

from pysat.card import CardEnc, EncType
from pysat.solvers import Solver

BASE_DIR = Path(__file__).resolve().parent
PLANNING_FILE = BASE_DIR / "planning.json"
PARTICIPANTS_FILE = BASE_DIR / "participants.json"


def minutes(hhmm):
    return datetime.strptime(hhmm, "%H:%M").hour * 60 + datetime.strptime(hhmm, "%H:%M").minute


def slot_bounds(slot):
    start, end = slot.split("-")
    return minutes(start), minutes(end)


def available(participant, slot):
    """La plage du participant doit couvrir tout le créneau."""
    p_start = minutes(participant["heure_debut"])
    p_end = minutes(participant["heure_fin"])
    h_start, h_end = slot_bounds(slot)
    return p_start <= h_start and p_end >= h_end


class PlanningSAT:
    def __init__(self, planning, participants, template_name):
        self.planning = planning
        self.participants = participants["participants"]
        self.template = planning["templates"][template_name]
        self.slots = planning["meta"]["slots"]
        self.tasks = planning["tasks"]

        self.solver = Solver(name="glucose4")
        self.var = {}
        self.info = {}
        self.next_var = 1

        self.create_variables()
        self.add_constraints()

    def new_var(self, person, slot, task):
        key = (person, slot, task)
        self.var[key] = self.next_var
        self.info[self.next_var] = key
        self.next_var += 1
        return self.var[key]

    def x(self, person, slot, task):
        return self.var.get((person, slot, task))

    def allowed_tasks(self, slot):
        """Tâches autorisées sur un créneau."""
        allowed = set(self.template[slot].keys())

        # Exception métier : la sécurité commencée à 21:30 continue
        # éventuellement sur 22:00-22:30.
        if slot == "22:00-22:30":
            allowed.update(("Sécu Pente", "Sécu Escalier"))

        return allowed

    def create_variables(self):
        # Une variable n'existe que si la personne est disponible pendant
        # l'intégralité du créneau et si la tâche est autorisée.
        for p in self.participants:
            for slot in self.slots:
                if not available(p, slot):
                    continue
                for task in self.allowed_tasks(slot):
                    if task in self.tasks:
                        self.new_var(p["nom"], slot, task)

    def add_constraints(self):
        self.add_one_task_per_slot()
        self.add_staffing()
        self.add_security_continuity()
        self.add_menage_rules()

    def add_one_task_per_slot(self):
        """Chaque participant fait au plus une tâche par créneau."""
        for p in self.participants:
            for slot in self.slots:
                lits = [
                    self.x(p["nom"], slot, task)
                    for task in self.tasks
                    if self.x(p["nom"], slot, task) is not None
                ]
                if len(lits) > 1:
                    enc = CardEnc.atmost(
                        lits=lits,
                        bound=1,
                        top_id=self.next_var - 1,
                        encoding=EncType.seqcounter,
                    )
                    self.solver.append_formula(enc.clauses)
                    self.next_var = max(self.next_var, enc.nv + 1)

    def add_staffing(self):
        """
        Pour chaque tâche explicitement présente dans le template :
            somme_p X[p,h,t] == besoin

        Une tâche absente est interdite par create_variables(), sauf la
        continuité sécurité explicitement autorisée à 22:00.
        """
        for slot, requirements in self.template.items():
            for task, requirement in requirements.items():
                if not isinstance(requirement, int):
                    continue

                lits = [
                    self.x(p["nom"], slot, task)
                    for p in self.participants
                    if self.x(p["nom"], slot, task) is not None
                ]

                if len(lits) < requirement:
                    self.solver.add_clause([])
                    continue

                enc = CardEnc.equals(
                    lits=lits,
                    bound=requirement,
                    top_id=self.next_var - 1,
                    encoding=EncType.totalizer,
                )
                self.solver.append_formula(enc.clauses)
                self.next_var = max(self.next_var, enc.nv + 1)

    def add_security_continuity(self):
        """21:30 sécurité => même sécurité à 22:00."""
        before = "21:30-22:00"
        after = "22:00-22:30"

        for p in self.participants:
            for task in ("Sécu Pente", "Sécu Escalier"):
                a = self.x(p["nom"], before, task)
                b = self.x(p["nom"], after, task)

                if a is not None and b is not None:
                    self.solver.add_clause([-a, b])
                elif a is not None:
                    self.solver.add_clause([-a])

    def add_menage_rules(self):
        """Encode Ménage=rest et Ménage=all."""
        for slot, requirements in self.template.items():
            mode = requirements.get("Ménage")
            if mode not in ("rest", "all"):
                continue

            for p in self.participants:
                person = p["nom"]
                menage = self.x(person, slot, "Ménage")
                if menage is None:
                    continue

                if mode == "all":
                    # Toute personne disponible doit être au ménage.
                    self.solver.add_clause([menage])

                else:  # rest
                    # Disponible => (une autre tâche OU ménage).
                    other = [
                        self.x(person, slot, task)
                        for task in self.tasks
                        if task != "Ménage"
                        and self.x(person, slot, task) is not None
                    ]
                    self.solver.add_clause(other + [menage])

    def solve(self):
        return self.solver.solve()

    def decode(self):
        positive = {v for v in self.solver.get_model() if v > 0}
        assigned = {
            (slot, person): task
            for v, (person, slot, task) in self.info.items()
            if v in positive
        }

        result = {slot: [] for slot in self.slots}

        for slot in self.slots:
            for p in self.participants:
                person = p["nom"]
                if not available(p, slot):
                    continue

                task = assigned.get((slot, person))

                if task is None:
                    result[slot].append(("Pause", person))
                else:
                    result[slot].append((task, person))

            result[slot].sort(key=lambda x: (x[0] == "Pause", x[0], x[1]))

        return result


def print_result(model, template_name):
    print(f"\nTemplate : {template_name}")
    print("=" * 70)

    for slot, assignments in model.decode().items():
        print(f"\n{slot}")
        for task, person in assignments:
            print(f"  {task:<18} {person}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--template", choices=("standard", "jeudi"), default="standard")
    args = parser.parse_args()

    with PLANNING_FILE.open(encoding="utf-8") as f:
        planning = json.load(f)
    with PARTICIPANTS_FILE.open(encoding="utf-8") as f:
        participants = json.load(f)

    model = PlanningSAT(planning, participants, args.template)

    print(f"Variables métier : {len(model.info)}")
    print(f"Variables SAT    : {model.next_var - 1}")

    if model.solve():
        print("Résultat : SAT")
        print_result(model, args.template)
        return 0

    print("Résultat : UNSAT")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())