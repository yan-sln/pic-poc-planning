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
uv run --with python-sat python -m poc.planning_test
uv run --with python-sat python -m poc.planning_test --template jeudi
```

### Installation sur Debian server :

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip
```

moteur Python dans un répertoire applicatif dédié, par exemple :

```bash
sudo mkdir -p /opt/planning-sat
sudo chown -R "$USER":"$USER" /opt/planning-sat
```

Puis :

```bash
cd /opt/planning-sat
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

qui retourne quelque chose comme :

```bash
/opt/planning-sat/.venv/bin/python
```

### Installer les dépendances

Dans le venv :

```bash
python -m pip install --upgrade pip
python -m pip install python-sat
```

Puis test :

```bash
python -c "from pysat.solvers import Glucose4; print('PySAT OK')"
```

### Tester le moteur

Une fois `planning_sat.py` installé :

```bash
cd /opt/planning-sat

./.venv/bin/python planning_sat.py < requete.json
```

Cela permet ensuite de configurer notre adaptateur PHP avec :

```PHP
PLANNING_PYTHON=/opt/planning-sat/.venv/bin/python
PLANNING_SOLVER=/opt/planning-sat/planning_sat.py
```