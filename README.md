### Local
```bash
uv venv
source .venv/bin/activate
uv add python-sat

uv run ruff check .
uv run ruff format --check .
```

```bash
uv pip install pre-commit
uv run pre-commit run --all-files
```

```bash
uv run --with python-sat python -m test.planning_test
uv run --with python-sat python -m test.planning_test --template jeudi
```

### Installation sur Debian server :

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip
```

moteur Python dans un répertoire applicatif dédié, par exemple :

```bash
sudo mkdir -p /planning-sat
sudo chown -R "$USER":"$USER" /planning-sat
```

Puis :

```bash
cd /planning-sat
python3 -m venv .venv
```

Activation :

```bash
source .venv/bin/activate
```

On devrait alors avoir :

```bash
which python
```

qui retourne quelque chose comme `/planning-sat/.venv/bin/python`

#### Installer les dépendances

Dans le venv :

```bash
python -m pip install --upgrade pip
python -m pip install python-sat
```

Puis test :

```bash
python -c "from pysat.solvers import Glucose4; print('PySAT OK')"
```

#### Tester le moteur

Une fois `planning_sat.py` installé :

```bash
cd /planning-sat

./.venv/bin/python planning_sat.py < requete.json
```

Cela permet ensuite de configurer notre adaptateur PHP avec :

```PHP
PLANNING_PYTHON=/planning-sat/.venv/bin/python
PLANNING_SOLVER=/planning-sat/planning_sat.py
```