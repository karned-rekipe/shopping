# Quickstart

## Prérequis

- Python 3.13
- [uv](https://docs.astral.sh/uv/) installé (`pip install uv` ou `curl -LsSf https://astral.sh/uv/install.sh | sh`)

## Installation

### 1. Créer ton projet depuis le template

Ce dépôt est un **template GitHub**. Ne le clone pas directement.

Sur GitHub, clique sur **"Use this template"** → **"Create a new repository"**, choisis ton nom de projet, puis clone ton nouveau dépôt :

```bash
git clone <url-de-ton-repo> mon-projet
cd mon-projet
```

### 2. Installer les dépendances

```bash
uv sync
```

`uv sync` crée automatiquement le `.venv` et installe toutes les dépendances déclarées dans `pyproject.toml`, dont `arclith` depuis PyPI.

## Lancer l'application

### API (FastAPI)

```bash
MEAL_PLANNER_MCP_URL=http://127.0.0.1:8011/mcp uv run python main_api.py
```

### MCP — SSE

```bash
MEAL_PLANNER_MCP_URL=http://127.0.0.1:8011/mcp uv run python main_mcp_sse.py
```

Depuis la migration multitenant, l'intégration Planning passe exclusivement par
MCP. Remplacer l'ancienne variable `MEAL_PLANNER_BASE_URL` par
`MEAL_PLANNER_MCP_URL`, avec l'URL complète du endpoint MCP. Sans cette variable,
Shopping démarre volontairement avec le client statique et les générations
depuis un plan ou une période sont indisponibles.

## Secrets et Vault

Par défaut les secrets (URI MongoDB, clé API LM…) sont lus depuis `secrets.yaml` (fichier local gitignored).
Pour utiliser HashiCorp Vault en dev ou en production : → [Configurer Vault et les secrets](vault.md)



