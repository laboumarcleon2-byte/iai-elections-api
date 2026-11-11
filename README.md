# IAI-Togo Élections — API (backend)

FastAPI · SQLAlchemy 2 · Alembic · PostgreSQL **Neon** · Python 3.12.

## Installation

```bash
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
copy .env.example .env      # puis renseigner l'adresse Neon et SESSION_SECRET
```

`requirements.lock` fige les versions exactes installées.

## Base de données (Neon)

Dans le tableau de bord Neon → *Connect* :

- **Pooled connection** (adresse avec `-pooler`) → `DATABASE_URL`, utilisée par l'API ;
- **Direct connection** → `DATABASE_URL_DIRECT`, utilisée par les migrations.

Toujours avec `?sslmode=require`. Le fichier `.env` n'est **jamais** commité.

```bash
.venv\Scripts\alembic upgrade head      # crée / met à jour les tables
```

Sans `.env`, l'API utilise une base SQLite locale (`dev.db`) : pratique pour essayer sans Neon.

## Lancer l'API

```bash
.venv\Scripts\uvicorn app.main:app --reload --port 8000
```

- Santé : http://localhost:8000/api/sante
- Documentation interactive (hors production) : http://localhost:8000/api/docs

## Import des étudiants (cahier des charges §4)

Placer les fichiers Excel remplis par les étudiants dans `donnees/` (dossier **exclu de Git** : données personnelles).

```bash
# 1. Contrôle seulement : rien n'est écrit
.venv\Scripts\python -m app.importer donnees/ --membres-ceei donnees/membres-ceei.txt
# 2. Après vérification du compte rendu : écriture en base
.venv\Scripts\python -m app.importer donnees/ --membres-ceei donnees/membres-ceei.txt --appliquer
```

- Colonnes reconnues quelle que soit leur écriture : Nom, Prénoms, Contact/Téléphone, E-mail, Filière, Niveau/Classe.
  Une ligne de titre au-dessus du tableau est tolérée. Une colonne d'identifiant est ignorée (UUID générés par la base).
- Normalisation : noms en majuscules, prénoms capitalisés, téléphone au format `+228XXXXXXXX`,
  filière en code (`TC`, `GLSI`, `ASR`), niveau en `Licence 1/2/3`.
- Rejets : champ manquant, e-mail ou téléphone invalide, filière/niveau inconnu ou impossible
  (TC en L1-L2 seulement, GLSI et ASR en L3 seulement), e-mail en double (dans les fichiers ou déjà en base).
- Avertissements : homonymes avec e-mails différents, membre de la CEEI introuvable.
- Le détail est écrit en CSV dans `rapports/` (exclu de Git). L'écriture est faite en une seule transaction.
- `membres-ceei.txt` : une adresse e-mail par ligne ; ces étudiants n'auront pas de droit de vote (§4.5).

Pour tester sans les vrais fichiers : `.venv\Scripts\python scripts/generer_exemple.py donnees/exemple`.

## Secret du vote (§9)

Trois registres séparés : électeurs (`students`, `voting_tokens` avec jetons **hachés**),
participation (`participations` : qui a voté, sans heure) et urne (`ballots`, `ballot_choices` :
aucune colonne vers un étudiant, un jeton ou une heure). `tests/test_secret_du_vote.py` vérifie
automatiquement cette séparation.

## Tests

```bash
.venv\Scripts\python -m pytest
```

Les tests utilisent une base SQLite en mémoire : ils ne touchent jamais Neon.

## Reste à faire

Authentification de l'administrateur (Argon2, TOTP, cookie signé, CSRF), routes de vote
(transaction jeton + bulletin), routes CEEI alignées sur `frontend/src/lib/types-ceei.ts`,
second tour, envoi des invitations par e-mail, branchement du frontend (`API_URL`).
