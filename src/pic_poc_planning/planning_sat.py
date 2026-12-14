#!/usr/bin/env python3
"""Prototype SAT du planning des permanences."""

import json
from datetime import datetime
from pathlib import Path

from pysat.card import CardEnc, EncType
from pysat.solvers import Solver

BASE_DIR = Path(__file__).resolve().parent
PLANNING_FILE = BASE_DIR / "planning.json"
PARTICIPANTS_FILE = BASE_DIR / "participants.json"


def minutes(hhmm):
    return (
        datetime.strptime(hhmm, "%H:%M").hour * 60
        + datetime.strptime(hhmm, "%H:%M").minute
    )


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
    def __init__(self, planning, participants, template_name, modifications=None):
        self.planning = planning
        self.participants = participants
        self.template_name = template_name
        self.template = {
            slot: dict(reqs)
            for slot, reqs in planning["templates"][template_name].items()
        }
        self.modifications = modifications or []
        self.apply_modifications()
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

    def apply_modifications(self):
        """Reproduit les modifications d'effectifs de l'ancien service PHP."""
        for modif in self.modifications:
            horaire = modif.get("horaire")
            permanence = modif.get("permanence")
            nombre = int(modif.get("nombre", 0))

            if horaire not in self.template:
                raise ValueError(f"Horaire invalide dans une modification : {horaire}")

            if permanence in self.template[horaire]:
                self.template[horaire][permanence] = nombre
            elif modif.get("autre_permanence"):
                self.template[horaire][modif["autre_permanence"]] = nombre
            else:
                raise ValueError(
                    f"Permanence invalide dans une modification : {permanence}"
                )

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
        """
        Interdit deux créneaux de sécurité consécutifs,
        quel que soit le type de sécurité.

        Exception :
        une sécurité commencée à 21h30 doit continuer
        à 22h00 avec le même type de sécurité.
        """

        security_tasks = (
            "Sécu Pente",
            "Sécu Escalier",
            "Sécu Trottoir",
        )

        # Vérification de tous les créneaux consécutifs.
        for i in range(len(self.slots) - 1):
            before = self.slots[i]
            after = self.slots[i + 1]

            # Exception métier : 21h30 -> 22h00.
            exception = before == "21:30-22:00" and after == "22:00-22:30"

            for p in self.participants:
                person = p["nom"]

                for task_before in security_tasks:
                    a = self.x(person, before, task_before)

                    if a is None:
                        continue

                    for task_after in security_tasks:
                        b = self.x(person, after, task_after)

                        if b is None:
                            continue

                        # Exception : même sécurité autorisée.
                        if exception and task_before == task_after:
                            continue

                        # Interdit deux sécurités consécutives.
                        self.solver.add_clause([-a, -b])

        # Obligation de continuité à 21h30 :
        # même type de sécurité à 22h00.
        before = "21:30-22:00"
        after = "22:00-22:30"

        for p in self.participants:
            for task in ("Sécu Pente", "Sécu Escalier"):
                a = self.x(p["nom"], before, task)
                b = self.x(p["nom"], after, task)

                if a is not None:
                    if b is not None:
                        self.solver.add_clause([-a, b])
                    else:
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
                        if task != "Ménage" and self.x(person, slot, task) is not None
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


def main():
    """Protocole d'intégration PHP -> Python : JSON stdin, JSON stdout."""
    try:
        request = json.load(__import__("sys").stdin)

        jour = request.get("jour")
        participants = request.get("participants", [])
        modifications = request.get("modifications", [])

        if not isinstance(jour, str):
            raise ValueError("Le champ 'jour' est obligatoire.")
        if not isinstance(participants, list):
            raise ValueError("Le champ 'participants' doit être un tableau.")
        if not isinstance(modifications, list):
            raise ValueError("Le champ 'modifications' doit être un tableau.")

        # Le service PHP accepte historiquement debut/fin ; le moteur SAT
        # travaille avec heure_debut/heure_fin.
        normalized = []
        for participant in participants:
            p = dict(participant)
            if "heure_debut" not in p and "debut" in p:
                p["heure_debut"] = p["debut"]
            if "heure_fin" not in p and "fin" in p:
                p["heure_fin"] = p["fin"]
            if "nom" not in p or "heure_debut" not in p or "heure_fin" not in p:
                raise ValueError(
                    "Chaque participant doit contenir nom, debut/heure_debut et fin/heure_fin."
                )
            normalized.append(p)

        with PLANNING_FILE.open(encoding="utf-8") as f:
            planning = json.load(f)

        if jour not in planning["templates"]:
            raise ValueError(f"Jour invalide : {jour}")

        model = PlanningSAT(planning, normalized, jour, modifications)

        if not model.solve():
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": "UNSAT",
                        "message": "Aucune affectation ne satisfait les contraintes demandées.",
                    },
                    ensure_ascii=False,
                )
            )
            return 2

        print(json.dumps({"ok": True, "planning": model.decode()}, ensure_ascii=False))
        return 0

    except json.JSONDecodeError as exc:
        print(
            json.dumps(
                {"ok": False, "error": "INVALID_JSON", "message": str(exc)},
                ensure_ascii=False,
            )
        )
        return 3
    except Exception as exc:
        print(
            json.dumps(
                {"ok": False, "error": "ERROR", "message": str(exc)}, ensure_ascii=False
            )
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
