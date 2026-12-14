#!/usr/bin/env python3
"""Prototype CP-SAT du planning des permanences."""

import json
import sys
from datetime import datetime
from pathlib import Path

from ortools.sat.python import cp_model


BASE_DIR = Path(__file__).resolve().parent
PLANNING_FILE = BASE_DIR / "planning.json"


def minutes(hhmm):
    """Convertit HH:MM en minutes depuis minuit."""
    parsed = datetime.strptime(hhmm, "%H:%M")
    return parsed.hour * 60 + parsed.minute


def slot_bounds(slot):
    start, end = slot.split("-", 1)
    return minutes(start), minutes(end)


def available(participant, slot):
    """La plage du participant doit couvrir tout le créneau."""
    p_start = minutes(participant["heure_debut"])
    p_end = minutes(participant["heure_fin"])
    h_start, h_end = slot_bounds(slot)
    return p_start <= h_start and p_end >= h_end


class PlanningCPSAT:
    """Modèle de planning avec contraintes dures et objectifs d'équilibrage."""

    SECURITY_TASKS = ("Sécu Pente", "Sécu Escalier", "Sécu Trottoir")
    CONTINUITY_TASKS = ("Sécu Pente", "Sécu Escalier")

    def __init__(
        self,
        planning,
        participants,
        template_name,
        modifications=None,
        time_limit_seconds=30,
        num_workers=8,
    ):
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

        self.model = cp_model.CpModel()
        self.solver = cp_model.CpSolver()
        self.solver.parameters.max_time_in_seconds = float(time_limit_seconds)
        self.solver.parameters.num_search_workers = int(num_workers)

        self.var = {}  # (person_name, slot, task) -> BoolVar
        self.loads = {}
        self.task_loads = {}
        self.load_spread = None
        self.diversity_objective = None
        self.status = None

        self.create_variables()
        self.add_hard_constraints()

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
        """Crée une variable booléenne uniquement pour les affectations possibles."""
        for participant in self.participants:
            person = participant["nom"]
            for slot in self.slots:
                if not available(participant, slot):
                    continue
                for task in self.allowed_tasks(slot):
                    if task in self.tasks:
                        self.var[(person, slot, task)] = self.model.NewBoolVar(
                            f"x_{person}_{slot}_{task}"
                        )

    def x(self, person, slot, task):
        return self.var.get((person, slot, task))

    def add_hard_constraints(self):
        self.add_one_task_per_slot()
        self.add_staffing()
        self.add_security_continuity()
        self.add_menage_rules()

    def add_one_task_per_slot(self):
        """Chaque participant fait au plus une tâche par créneau."""
        for participant in self.participants:
            person = participant["nom"]
            for slot in self.slots:
                lits = [
                    self.x(person, slot, task)
                    for task in self.tasks
                    if self.x(person, slot, task) is not None
                ]
                if lits:
                    self.model.Add(sum(lits) <= 1)

    def add_staffing(self):
        """
        Pour chaque tâche entière explicitement présente dans le template :
        somme_p X[p,h,t] == besoin.
        """
        for slot, requirements in self.template.items():
            for task, requirement in requirements.items():
                if not isinstance(requirement, int) or isinstance(requirement, bool):
                    continue
                if requirement < 0:
                    raise ValueError(
                        f"Effectif négatif pour {task} sur {slot}: {requirement}"
                    )

                lits = [
                    self.x(participant["nom"], slot, task)
                    for participant in self.participants
                    if self.x(participant["nom"], slot, task) is not None
                ]

                # CP-SAT accepte aussi sum([]) == 0 ; un besoin positif
                # sans variable rend le modèle infeasible.
                self.model.Add(sum(lits) == requirement)

    def add_security_continuity(self):
        """
        Interdit deux créneaux de sécurité consécutifs, quel que soit le type.
        Exception 21:30 -> 22:00 : le même type Sécu Pente/Escalier peut continuer,
        et une sécurité commencée sur ces tâches doit continuer à l'identique.
        """
        for i in range(len(self.slots) - 1):
            before = self.slots[i]
            after = self.slots[i + 1]
            exception = before == "21:30-22:00" and after == "22:00-22:30"

            for participant in self.participants:
                person = participant["nom"]
                for task_before in self.SECURITY_TASKS:
                    a = self.x(person, before, task_before)
                    if a is None:
                        continue
                    for task_after in self.SECURITY_TASKS:
                        b = self.x(person, after, task_after)
                        if b is None:
                            continue
                        if exception and task_before == task_after:
                            continue
                        self.model.Add(a + b <= 1)

        # Continuité stricte 21:30 -> 22:00 :
        # les personnes affectées à Pente/Escalier continuent,
        # et aucune nouvelle personne ne peut démarrer ces tâches à 22:00.

        before = "21:30-22:00"
        after = "22:00-22:30"

        for participant in self.participants:
            person = participant["nom"]

            for task in self.CONTINUITY_TASKS:
                a = self.x(person, before, task)
                b = self.x(person, after, task)

                if a is not None and b is not None:
                    self.model.Add(a == b)

                elif a is not None:
                    self.model.Add(a == 0)

                elif b is not None:
                    self.model.Add(b == 0)

    def add_menage_rules(self):
        """Encode Ménage=rest et Ménage=all."""
        for slot, requirements in self.template.items():
            mode = requirements.get("Ménage")
            if mode not in ("rest", "all"):
                continue

            for participant in self.participants:
                person = participant["nom"]
                menage = self.x(person, slot, "Ménage")
                if menage is None:
                    continue

                if mode == "all":
                    # Toute personne disponible doit être au ménage.
                    self.model.Add(menage == 1)
                else:  # rest
                    # Disponible => (une autre tâche OU ménage).
                    other = [
                        self.x(person, slot, task)
                        for task in self.tasks
                        if task != "Ménage" and self.x(person, slot, task) is not None
                    ]
                    self.model.Add(sum(other) + menage >= 1)

    def add_load_balancing_objective(self):
        """Minimise l'écart de charge totale entre les participants."""
        if not self.participants:
            self.load_spread = self.model.NewIntVar(0, 0, "load_spread")
            return self.load_spread

        upper_bound = len(self.slots)
        loads = []
        for participant in self.participants:
            person = participant["nom"]
            load = self.model.NewIntVar(0, upper_bound, f"load_{person}")
            assigned = [
                self.x(person, slot, task)
                for slot in self.slots
                for task in self.tasks
                if self.x(person, slot, task) is not None
            ]
            self.model.Add(load == sum(assigned))
            self.loads[person] = load
            loads.append(load)

        max_load = self.model.NewIntVar(0, upper_bound, "max_load")
        min_load = self.model.NewIntVar(0, upper_bound, "min_load")
        self.model.AddMaxEquality(max_load, loads)
        self.model.AddMinEquality(min_load, loads)

        self.load_spread = self.model.NewIntVar(0, upper_bound, "load_spread")
        self.model.Add(self.load_spread == max_load - min_load)
        return self.load_spread

    def add_task_diversity_objective(self):
        """
        Minimise, tâche par tâche, l'écart entre les charges des personnes
        éligibles à cette tâche au moins sur un créneau.
        """
        spreads = []
        upper_bound = len(self.slots)

        for task in self.tasks:
            eligible_people = [
                participant["nom"]
                for participant in self.participants
                if any(
                    self.x(participant["nom"], slot, task) is not None
                    for slot in self.slots
                )
            ]
            if len(eligible_people) < 2:
                continue

            task_loads = []
            for person in eligible_people:
                count = self.model.NewIntVar(
                    0, upper_bound, f"task_load_{person}_{task}"
                )
                assigned = [
                    self.x(person, slot, task)
                    for slot in self.slots
                    if self.x(person, slot, task) is not None
                ]
                self.model.Add(count == sum(assigned))
                self.task_loads[(person, task)] = count
                task_loads.append(count)

            max_task_load = self.model.NewIntVar(
                0, upper_bound, f"max_task_load_{task}"
            )
            min_task_load = self.model.NewIntVar(
                0, upper_bound, f"min_task_load_{task}"
            )
            self.model.AddMaxEquality(max_task_load, task_loads)
            self.model.AddMinEquality(min_task_load, task_loads)

            spread = self.model.NewIntVar(0, upper_bound, f"task_spread_{task}")
            self.model.Add(spread == max_task_load - min_task_load)
            spreads.append(spread)

        if spreads:
            self.diversity_objective = sum(spreads)
        else:
            self.diversity_objective = 0
        return self.diversity_objective

    def solve(self):
        """
        Optimisation en une passe :
        priorité à l'équilibrage des charges,
        puis à la diversité des tâches.
        """
        load_spread = self.add_load_balancing_objective()
        diversity = self.add_task_diversity_objective()

        # Borne supérieure de la diversité :
        # au maximum len(tasks) écarts, chacun <= len(slots).
        max_diversity = len(self.tasks) * len(self.slots)

        # La charge totale est prioritaire sur la diversité.
        weight = max_diversity + 1

        self.model.Minimize(load_spread * weight + diversity)

        self.status = self.solver.Solve(self.model)
        return self.status

    def decode(self):
        """Décode la solution déjà calculée."""

        if self.status not in (
            cp_model.OPTIMAL,
            cp_model.FEASIBLE,
        ):
            raise RuntimeError("Aucune solution CP-SAT à décoder.")

        assigned = {
            (slot, person): task
            for (person, slot, task), variable in self.var.items()
            if self.solver.Value(variable) == 1
        }

        result = {slot: [] for slot in self.slots}

        for slot in self.slots:
            for participant in self.participants:
                person = participant["nom"]

                if not available(participant, slot):
                    continue

                task = assigned.get((slot, person))

                result[slot].append((task if task is not None else "Pause", person))

            result[slot].sort(
                key=lambda item: (
                    item[0] == "Pause",
                    item[0],
                    item[1],
                )
            )

        return result

    def metrics(self):
        """Retourne des métriques d'équilibrage si une solution existe."""
        if self.status not in (
            cp_model.OPTIMAL,
            cp_model.FEASIBLE,
        ):
            return {}
        return {
            "status": self.solver.status_name(self.status),
            "objective_value": self.solver.ObjectiveValue(),
            "best_bound": self.solver.BestObjectiveBound(),
            "load_spread": (
                self.solver.Value(self.load_spread)
                if self.load_spread is not None
                else None
            ),
        }


def main():
    """Protocole PHP -> Python : JSON stdin, JSON stdout."""
    try:
        request = json.load(sys.stdin)

        jour = request.get("jour")
        participants = request.get("participants", [])
        modifications = request.get("modifications", [])

        if not isinstance(jour, str):
            raise ValueError("Le champ 'jour' est obligatoire.")
        if not isinstance(participants, list):
            raise ValueError("Le champ 'participants' doit être un tableau.")
        if not isinstance(modifications, list):
            raise ValueError("Le champ 'modifications' doit être un tableau.")

        # Le service PHP accepte historiquement debut/fin.
        normalized = []
        for participant in participants:
            p = dict(participant)
            if "heure_debut" not in p and "debut" in p:
                p["heure_debut"] = p["debut"]
            if "heure_fin" not in p and "fin" in p:
                p["heure_fin"] = p["fin"]
            if "nom" not in p or "heure_debut" not in p or "heure_fin" not in p:
                raise ValueError(
                    "Chaque participant doit contenir nom, debut/heure_debut "
                    "et fin/heure_fin."
                )
            # Valide le format horaire dès l'entrée.
            minutes(p["heure_debut"])
            minutes(p["heure_fin"])
            normalized.append(p)

        with PLANNING_FILE.open(encoding="utf-8") as file:
            planning = json.load(file)

        if jour not in planning["templates"]:
            raise ValueError(f"Jour invalide : {jour}")

        model = PlanningCPSAT(planning, normalized, jour, modifications)
        status = model.solve()

        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            status_name = model.solver.StatusName(status)
            error = "INFEASIBLE" if status == cp_model.INFEASIBLE else status_name
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": error,
                        "message": "Aucune affectation ne satisfait les contraintes demandées.",
                        "status": status_name,
                    },
                    ensure_ascii=False,
                )
            )
            return 2

        print(
            json.dumps(
                {
                    "ok": True,
                    "planning": model.decode(),
                    "status": model.solver.StatusName(status),
                    "metrics": model.metrics(),
                },
                ensure_ascii=False,
            )
        )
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
                {"ok": False, "error": "ERROR", "message": str(exc)},
                ensure_ascii=False,
            )
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
