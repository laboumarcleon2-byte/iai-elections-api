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

## Mise en route d'une élection

```bash
.venv\Scripts\python -m app.manage init-election --annee 2027 --ouverture 2027-03-10T08:00 --cloture 2027-03-12T18:00
.venv\Scripts\python -m app.manage creer-admin --email admin@... --prenom Prénom --nom NOM
.venv\Scripts\python -m app.manage invitations --base-url https://iai-togo-elections.vercel.app
```

- `creer-admin` demande le mot de passe au clavier (12 caractères minimum, jamais affiché) et affiche
  **une seule fois** la clé de double authentification à ajouter dans une application (Google Authenticator, Aegis…).
- `invitations` crée un jeton par électeur (membres de la CEEI exclus) et écrit les liens dans
  `rapports/liens-invitation.csv` (sensible, exclu de Git) en attendant l'envoi par e-mail.

## Routes disponibles

| Route | Rôle |
|---|---|
| `GET /api/election` | Élection, tour en cours, postes, candidats |
| `GET /api/results?tour=` | Résultats, seulement après publication |
| `POST /api/vote/session` | Vérifie un lien d'invitation **sans consommer le jeton** |
| `POST /api/vote/ballot` | Enregistre participation + bulletin anonyme en une transaction |
| `POST /api/ceei/login`, `/2fa`, `/logout`, `GET /api/ceei/me` | Connexion de l'administrateur |
| `GET /api/ceei/dashboard` | Inscrits, invitations, votants, taux (§10.1) |
| `GET /api/ceei/scores` | Scores agrégés : une photo par quart d'heure stockée en base, masqués sous 30 bulletins (§10.2) |
| `GET /api/ceei/invitations`, `POST /api/ceei/reissue` | Suivi des invitations ; réémission après vérification d'identité (§6.3) |
| `GET /api/ceei/election`, `POST /api/ceei/candidates`, `/candidates/withdraw` | Candidatures et photos, modifiables seulement avant l'ouverture (§5.3) |
| `GET /api/ceei/results?tour=`, `POST /api/ceei/approve` | Dépouillement, publication, résultats définitifs, second tour (§8, §11) |
| `GET /api/ceei/audit` | Journal d'audit |

Chaque route CEEI exige une session valide et la permission correspondante (`403 interdit` sinon).
Après l'organisation d'un second tour, relancer `python -m app.manage invitations` : tous les électeurs
éligibles reçoivent un nouveau jeton, qu'ils aient voté ou non au 1er tour (§8.2).

Mêmes formats (camelCase) et mêmes codes d'erreur que le faux backend du frontend :
`401 jeton_invalide`, `409 deja_vote`, `423 scrutin_ferme`, `422 bulletin_invalide`, `429 trop_de_tentatives`.
Protection CSRF des routes CEEI : JSON obligatoire et origine vérifiée ; cookies `httpOnly`, `SameSite=Strict`,
`Secure` en production.

## Secret du vote (§9)

Trois registres séparés : électeurs (`students`, `voting_tokens` avec jetons **hachés**),
participation (`participations` : qui a voté, sans heure) et urne (`ballots`, `ballot_choices` :
aucune colonne vers un étudiant, un jeton ou une heure). `tests/test_secret_du_vote.py` vérifie
automatiquement cette séparation.

### Limite connue

PostgreSQL attribue un numéro de transaction (`xmin`) à chaque ligne écrite. La participation et le bulletin
étant enregistrés dans la même transaction (pour empêcher tout double vote, §7.4), une personne ayant un
accès **direct** à la base pourrait les rapprocher. L'application n'expose jamais ces numéros. À prévoir
avant le scrutin (§9, audit) : un rôle de base de données sans droits d'administration pour l'API, l'accès
direct à Neon réservé et tracé, et l'étude d'un dépôt différé des bulletins.

## Tests

```bash
.venv\Scripts\python -m pytest
```

Les tests utilisent une base SQLite en mémoire : ils ne touchent jamais Neon.

## Tester en local avec le frontend (sans toucher à Neon)

```bash
python scripts/local.py preparer --ouvert   # base SQLite dev-local.db, données FICTIVES, compte admin de test
python scripts/local.py serveur             # API sur http://127.0.0.1:8000
```

Côté frontend, le fichier `frontend/.env.development.local` contient `API_URL=http://127.0.0.1:8000/api` :
le navigateur appelle `/api/backend/…` et Next relaie vers FastAPI (cookies de session CEEI « same-site »).
Supprimer ce fichier pour revenir au mode simulé. Les liens de vote fictifs et l'identifiant de test
sont dans `rapports/` (exclu de Git). L'envoi d'e-mails est coupé dans cet environnement.

## Hébergement

### Railway (cible)

Projet Railway `skillful-embrace` (compte `laboumarcleon2-byte`), décrit en code dans [`.railway/railway.ts`](.railway/railway.ts) (Infrastructure
as Code ; `railway.json` est déprécié et ignoré par les nouveaux services). Déploiement depuis le dépôt GitHub
`laboumarcleon2-byte/iai-elections-api`, branche `main`, région `europe-west4` (près de Neon).

| Service | Rôle |
|---|---|
| `iai-elections-api` | migrations (`alembic upgrade head`) puis `uvicorn` sur `$PORT`, contrôle de santé `/api/sante`. Domaine : `iai-elections-api-production.up.railway.app` |
| `cron-relance` | chaque jour 7 h UTC : `/api/taches/relance-invitations` |
| `cron-conservation` | chaque jour 3 h UTC : `/api/taches/conservation` |

Modifier l'infrastructure : éditer `.railway/railway.ts`, puis `railway config plan` (aperçu) et
`railway config apply`. Première fois : `npm install` dans `.railway/` (SDK `railway`). Sous Git Bash, lancer la CLI
avec `_="<chemin de railway.exe>"` : le SDK vérifie la version de la CLI via cette variable.

Variables du service `api` : `ENVIRONMENT`, `FRONTEND_URL` et `CORS_ORIGINS` sont dans `railway.ts`. Les **secrets**
n'y sont jamais écrits (`preserve()`) : ils se saisissent avec `railway variables --service iai-elections-api --set "NOM=valeur"`.
`DATABASE_URL` (Neon, adresse « pooled »), `DATABASE_URL_DIRECT` (Neon, adresse directe, pour les migrations),
`SESSION_SECRET`, `BREVO_API_KEY` (envoi des e-mails : Railway bloque le SMTP hors offre Pro), `MAIL_FROM` (expéditeur validé dans Brevo), `SMTP_*` (local seulement), `CRON_SECRET`, `RELAY_SECRET`
(32 caractères minimum ; l'API refuse de démarrer en production sans lui, hors Vercel).
Les services cron reçoivent `CRON_SECRET` et `API_PUBLIC_URL` (domaine de l'API) par référence au service `api`.

Côté frontend (Vercel), mettre `API_URL=https://iai-elections-api-production.up.railway.app/api` et **le même**
`RELAY_SECRET` que l'API, puis redéployer.

Adresse IP des visiteurs (limitation anti-abus) : le relais Next.js (`frontend/src/proxy.ts`) joint à chaque appel
`/api/backend/*` l'adresse du visiteur (`x-client-ip`) et `RELAY_SECRET` (`x-relais-secret`). L'API ne croit
`x-client-ip` que si le secret est bon ; sinon elle lit `x-real-ip`, posé par Railway. `x-forwarded-for` n'est
jamais lu et `uvicorn` est lancé avec `--no-proxy-headers` : un appel direct ne peut pas choisir son adresse.
Après la mise en ligne, ouvrir `https://<site>/api/backend/sante` : `votre_ip` doit être votre propre adresse.

### Vercel (ancien hébergement)

- API : https://iai-togo-elections-api.vercel.app (Vercel, région Londres, près de Neon). Variables dans le projet
  Vercel : DATABASE_URL, SESSION_SECRET, SMTP_*, MAIL_FROM, FRONTEND_URL, CORS_ORIGINS, ENVIRONMENT=production,
  CRON_SECRET (tâches planifiées). Déploiement : `npx vercel deploy --prod` depuis `backend/` (`.vercelignore`
  exclut `.env` et les données d'étudiants). Migrations : `alembic upgrade head` depuis un poste avec `.env`.
- Tâche quotidienne (vercel.json) : `/api/taches/relance-invitations` vers 7 h UTC, relance les invitations « en erreur ».

## Sauvegarde et restauration

`python -m app.manage sauvegarder` (fichier chiffré dans `sauvegardes/`) et `python -m app.manage restaurer --fichier …`
(restauration de contrôle comparée table par table). Procédure complète : [docs/SAUVEGARDE-RESTAURATION.md](docs/SAUVEGARDE-RESTAURATION.md).
Outils locaux : `pip install -r requirements-dev.txt` (bibliothèque `cryptography`).

## Reste à faire

Organisation d'un nouveau scrutin après l'annulation d'un tour, import des vraies listes Excel, test de restauration
avec les vraies données avant le scrutin.
