# Procédure de sauvegarde et de restauration — IAI-Togo Élections

Livrable prévu au cahier des charges (§19, §22). Le test de restauration est un critère de réception (§18, §23) :
il doit être fait **avant l'ouverture du scrutin** et consigné.

Responsable : l'administrateur technique (développeur), sous le contrôle de la CEEI.

---

## 1. Ce qu'il faut protéger

La base Neon contient : les étudiants (données personnelles), les invitations (empreintes des liens, jamais les
liens eux-mêmes), le registre de participation, l'urne anonyme (bulletins sans lien avec les électeurs), les
candidatures, le compte administrateur (mot de passe haché) et le journal d'audit.

Une sauvegarde contient donc des **données personnelles** : elle est soumise aux mêmes règles que la base
(chiffrement, accès restreint, durées de conservation — voir §6).

Le secret du vote est préservé dans la sauvegarde comme dans la base : les bulletins n'y portent ni identité, ni
jeton, ni heure.

## 2. Deux mécanismes complémentaires

| | A. Branches et historique Neon | B. Fichier de sauvegarde chiffré |
|---|---|---|
| Où | Chez Neon (console.neon.tech) | Sur des supports de la CEEI |
| Rapidité | Immédiat, en quelques clics | Quelques secondes à quelques minutes |
| Protège contre | Erreur de manipulation, donnée effacée | Perte du compte Neon, incident chez Neon |
| Limite | Durée d'historique selon l'offre Neon | Doit être fait régulièrement, à la main |

Les deux sont utilisés : A pour revenir en arrière rapidement, B pour avoir une copie hors de Neon.

## 3. Mécanisme A — branches Neon

**Avant chaque moment clé** (import des étudiants, envoi des invitations, ouverture du vote, clôture, publication) :

1. Ouvrir <https://console.neon.tech>, projet de l'élection, menu **Branches**.
2. **Create branch** depuis `main`, nom explicite : `avant-ouverture-tour1-2027-03-10`.
3. Noter la création dans le journal de bord de la CEEI.

La branche est une copie complète de la base à cet instant. Pour revenir à cet état : voir §5.2.

L'historique de Neon (« point-in-time restore ») permet aussi de revenir à un instant précis dans la limite de la
durée prévue par l'offre souscrite (visible dans **Settings → Storage / History retention**). Vérifier cette durée
avant le scrutin.

## 4. Mécanisme B — fichier de sauvegarde chiffré

### 4.1 Faire une sauvegarde

Depuis le dossier `backend`, sur le poste de l'administrateur technique (fichier `.env` pointant vers Neon) :

```powershell
python -m app.manage sauvegarder
```

La commande demande une **phrase de passe** (12 caractères minimum, non affichée) puis écrit
`sauvegardes/iai-elections-AAAAMMJJ-HHMMSS.iaibak` et affiche le nombre de lignes de chaque table.

- Chiffrement : Fernet (AES-128 + HMAC-SHA256), clé dérivée de la phrase par PBKDF2-SHA256 (600 000 itérations).
- Sans la phrase de passe, le fichier est illisible, y compris pour l'administrateur technique.
- Les sauvegardes de plus de 90 jours du dossier sont supprimées à chaque nouvelle sauvegarde.
- Le dossier `sauvegardes/` est exclu de Git et de Vercel.

### 4.2 Calendrier

| Moment | Sauvegarde |
|---|---|
| Après l'import et la validation de la liste électorale | oui |
| Juste avant l'ouverture de chaque tour | oui (+ branche Neon) |
| Chaque soir pendant le vote | oui |
| Après la clôture, avant la publication | oui (+ branche Neon) |
| Après les résultats définitifs | oui (dernière sauvegarde complète) |

### 4.3 Où la conserver

- **Deux copies à deux endroits** : par exemple une clé USB chiffrée gardée par la CEEI et un espace de stockage
  personnel de l'administrateur technique.
- La **phrase de passe** est conservée séparément (gestionnaire de mots de passe), jamais avec le fichier, jamais
  envoyée par e-mail ou messagerie instantanée.
- Ne jamais déposer une sauvegarde dans un dépôt Git, un drive partagé ou une pièce jointe.

## 5. Restaurer

### 5.1 Restauration de contrôle (test obligatoire avant le scrutin)

```powershell
python -m app.manage restaurer --fichier sauvegardes\iai-elections-AAAAMMJJ-HHMMSS.iaibak
```

La sauvegarde est restaurée dans une base de contrôle locale (`sauvegardes/controle-restauration.db`), **jamais
dans Neon**, puis chaque table est comparée :

```
  OK  students                 412 ->    412
  OK  voting_tokens            412 ->    412
  ...
Restauration vérifiée : toutes les tables ont le même nombre de lignes que la sauvegarde.
```

Consigner le résultat (date, fichier, résultat « vérifiée ») dans le procès-verbal de préparation, puis supprimer
`sauvegardes/controle-restauration.db`.

> Essai réalisé le 12/11/2026 sur la base Neon (alors vide d'étudiants) : sauvegarde de 2 Ko, restauration de
> contrôle vérifiée table par table, phrase de passe incorrecte refusée. À refaire avec les vraies données.

### 5.2 Restauration réelle après un incident

Décision de la CEEI, inscrite au journal. Pendant le scrutin, **suspendre d'abord le vote** (espace CEEI → Élection et
candidats → Incidents).

**Cas 1 — revenir à une branche ou à un instant Neon** (le plus simple) :
dans la console Neon, *Branches → (branche choisie) → Restore* (ou restauration à un instant donné). Vérifier
ensuite `https://iai-togo-elections-api.vercel.app/api/sante` et les chiffres du tableau de bord.

**Cas 2 — depuis un fichier chiffré** (si Neon est inutilisable) :
1. Créer une base PostgreSQL **vide** (nouveau projet ou nouvelle base Neon).
2. Restaurer :
   ```powershell
   python -m app.manage restaurer --fichier <sauvegarde.iaibak> --vers "postgresql://…/base_vide?sslmode=require" --confirmer
   ```
   La commande refuse une base qui contient déjà des données.
3. Remplacer `DATABASE_URL` dans le projet Vercel `iai-togo-elections-api` par l'adresse de la nouvelle base,
   redéployer l'API (`npx vercel deploy --prod` depuis `backend/`), vérifier `/api/sante`.
4. Reprendre le scrutin (prolongation d'une durée équivalente à l'interruption si nécessaire).

Les bulletins déposés après la sauvegarde utilisée sont perdus : c'est pourquoi les branches Neon et les sauvegardes
sont faites aux moments clés et chaque soir.

## 6. Conservation des sauvegardes

Les sauvegardes suivent les durées de la page « Données personnelles » :

- après la **suppression des données personnelles** (espace CEEI, ou automatiquement 3 mois après les résultats
  définitifs), **supprimer toutes les sauvegardes et branches Neon antérieures**, qui contiennent encore les
  étudiants ;
- garder, si besoin, une dernière sauvegarde faite **après** cette suppression (bulletins anonymes et résultats).
