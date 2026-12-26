# contes : piloter les « contes du jour » (Shorts) depuis une page web

`https://contes.lan.example.com` (LAN et WireGuard, pas d'authentification, comme planning). La page est la **source des
réglages** des contes du soir. Deux façons de les écrire, au choix sur la page (« Qui écrit les contes du soir ») :

- **Le Mac (par défaut depuis le 1er nov. 2026)** : la tâche planifiée « Contes du soir » de l'app Claude sur le Mac de David
  (`~/.claude/scheduled-tasks/contes-du-soir/SKILL.md`) tourne à 19 h 30, lit `/config`, `/prompt` et `/heroes`, écrit les contes
  dans la session (forfait Claude, pas de crédits API), les fait vérifier par `POST /check`, puis `POST /import` : le site vérifie
  à nouveau, n8n ajoute les lignes Grist (webhook `contes-importer`) et envoie le bilan ntfy. Mac éteint ou hors réseau à 19 h 30 :
  la tâche part à l'ouverture suivante de l'app ; passé 23 h, les contes attendent la nuit suivante. Secours : bouton « Lancer ».
- **forge + API Claude** : n8n à 20 h (`GET http://contes:8000/config`, ne part que si `source = api`) appelle le runner
  (`shorts/README.md`, section « Contes du jour par l'API Claude »). Crédits API : 0,7 à 1,5 $ par lot de 5.

Ce qu'on y fait :
- **Pause / reprise** (interrupteur Actif), **source** (Mac ou API), **thème**, **nombre de contes par soir**, **modèle** et **effort**
  (API seulement : Opus 5.5 par défaut, Sonnet 5.5 moins cher ; high par défaut, medium moins cher), notes.
- **Lancer un lot maintenant** : appelle le webhook n8n `contes-lancer` (header `X-Contes-Token`) ; n8n fait exactement comme à 20 h
  (titres Grist exclus, runner, lignes Grist, ntfy). Marche même en pause et quelle que soit la source : c'est le secours par l'API.
- **Essai d'un conte (sans Grist)** : appelle le runner directement (`POST /tales`, 1 conte, héros exclus = storyboards écrits à la main
  + contes déjà produits) ; le résultat s'affiche dans « Lots » puis dans « Contes produits ». Sert à juger un prompt ou un thème.
- **Prompt** : édition de `/srv/stack/shorts/contes/prompt.md` (celui que lit `contes_api.py`), une sauvegarde par enregistrement
  dans `data/prompt-backups/`, « Remettre l'original » (`data/prompt-original.md`, copié au premier enregistrement). Les marqueurs
  `{{N}}`, `{{THEME}}`, `{{EXCLUS}}` sont obligatoires.
- **Lots** : les travaux `tales` du runner (statut, titres, rejets et leurs raisons, tours, minutes, coût) et les imports du Mac
  (`data/runs.json`, kind `mac`), rafraîchis toutes les 20 s tant qu'un lot tourne. **Contes produits** : l'archive
  `/srv/data/shorts/contes/<date>/` (API et Mac), texte FR/EN, sujet, plans. **Héros déjà faits** : lignes Grist (lecture directe
  du fichier `.grist` en SQLite, monté en lecture seule) + storyboards écrits à la main + archive.

```
19:30  Mac : tâche « Contes du soir » ── GET /config /prompt /heroes ──► écrit N contes ──► POST /check (boucle) ──► POST /import
                                        contes vérifie (contes_api.check) ──► POST http://n8n:5678/webhook/contes-importer ──► Grist lignes ──► ntfy
20:00  n8n « Shorts : contes du jour » ── GET /config ──► contes ─(actif et source = api ?)─► Grist titres ──► shorts-runner POST /tales ──► Grist lignes ──► ntfy
page   « Lancer »  ── POST /run ──► contes ── POST http://n8n:5678/webhook/contes-lancer (X-Contes-Token) ──► même chaîne (secours)
page   « Essai »   ── POST /try ──► contes ── POST shorts-runner:8000/tales ──► archive seulement
```

`POST /check` et `POST /import` prennent `{"tales": [...], "source": "mac", "note": ""}` et répondent `{ok, accepted, rejected[{title, issues}]}`.
`/import` n'enregistre rien si n8n refuse (renvoyer le lot) ; un lot accepté ne doit pas être renvoyé (slugs et héros alors pris).

## La page par projet (9 nov. 2026)

La page `/` est refaite sur le modèle de clips : **un lot de contes = un projet**. L'ancienne page reste sur `/ancien`
(`app/static/ancien.html`). Tout le neuf est dans `app/projets.py` ; `api.py` garde ses routes (la tâche du Mac et n8n ne voient
aucune différence : `/config`, `/prompt`, `/heroes`, `/check`, `/import`, `/run`, `/try`, `/jobs`, `/examples`).

- **D'où viennent les projets** : rien n'est stocké en double, ils sont recalculés à partir de `data/runs.json` (imports du Mac),
  des travaux `tales` du runner (écriture par l'API), de l'archive (texte des contes), de la table Grist `Shorts` lue dans le
  fichier `.grist` (Statut, Fichier, Publie) et de `/srv/data/shorts` (vidéos, miniatures). Un fil recalcule tout toutes les 20 s.
- **Cinq étapes** : Écriture, Vérification, Relecture, Rendu, Publication. Colonne de gauche : En cours, À relire, En attente,
  Programmé (le projet du soir à venir, d'après les réglages), Terminés.
- **Créer un projet** (colonne de gauche) : un thème, un nombre, « Cette nuit » (= l'ancien « Lancer un lot » : n8n, API, Grist,
  rendu la nuit) ou « Essai » (= l'ancien essai : runner direct, rien dans Grist). Toujours écrit par l'API (crédits).
- **Garder / Jeter** un conte tant qu'il n'est pas parti au rendu (clavier : flèches, Entrée, G, J). Jeter écrit Statut « jeté »
  dans Grist, que « Shorts de la nuit » ignore ; garder à nouveau remet un Statut vide. Un conte non trié part quand même au
  rendu. Un conte d'**essai** gardé est envoyé à Grist par le webhook `contes-importer` (source `manuel`). Un essai jamais trié
  est classé « jeté » au bout de deux jours.
- **Relancer** : réécrire les contes rejetés, ou tout le projet (les contes pas encore rendus sont alors jetés), par l'API avec
  Opus ou Sonnet ; les contes valides d'une réécriture rejoignent Grist seuls (sauf pour un essai). Remettre en file les rendus en
  échec (Statut « échec » → vide).
- **Télécharger** : zip des vidéos en français, en anglais, de tout le projet, ou des textes (storyboards JSON).
- **Supprimer** : le projet disparaît de la page, ses contes pas encore rendus reçoivent Statut « jeté ». Rien n'est effacé (ni
  vidéo, ni ligne Grist, ni archive, ni YouTube). Pour le revoir : retirer son identifiant de `hidden` dans `data/projets.json`.
- **Journal** : tiroir à droite, fenêtre à part (`/?vue=journal`), notifications de la page et du navigateur. Il est écrit à partir
  de ce qui change (écriture finie, rendu commencé / terminé / en échec, publication) et des gestes faits sur la page.
- **Réglages, prompt, héros** : en fenêtres (icônes en haut à droite), mêmes routes qu'avant.

Routes ajoutées : `GET /projects`, `GET /projects/{id}`, `POST /projects`, `POST /tales/{slug}/decision`, `GET /tales/{slug}`,
`POST /projects/{id}/keep-all`, `/rewrite`, `/requeue`, `DELETE /projects/{id}`, `GET /projects/{id}/zip?what=fr|en|tout|textes`,
`GET /journal`, `GET /thumb/{slug}.jpg` (miniature réduite, gardée dans `data/thumbs/`), `/media/…` (vidéos, lecture seule).

Ce qui a changé dans la stack : `compose.yaml` monte `/srv/data/shorts` en lecture seule et lit `GRIST_API_KEY` dans
`../clips/.env` (la clé de la stack clips, même document Grist) ; `requirements.txt` ajoute Pillow. Sans cette clé, la page
affiche « Grist en lecture seule » et garder / jeter répond 503.

Pas fait : écriture à la demande par le Mac (seule l'API écrit sur commande), arrêt d'une écriture ou d'un rendu depuis la page,
réglage « attendre que je garde » (aujourd'hui un conte non trié part toujours). Le Statut « jeté » n'est pas dans la liste de
choix de la colonne Grist : il s'affiche comme une valeur hors liste, sans gêner.

Retour arrière : `~/sauvegardes-contes/*.avant-projets-20261109` (api.py, index.html, compose.yaml, requirements.txt, README.md),
retirer `app/projets.py`, puis `docker compose up -d --build`.

## Fichiers

| Fichier | Rôle |
|---|---|
| `compose.yaml` | service `contes` (Python 3.12, FastAPI, httpx), réseaux `tools_default` (runner, n8n) et `proxy` (Caddy) ; monte `./data`, `shorts/contes` (prompt.md) et `/srv/data/shorts/contes` (archive) en lecture-écriture, `shorts/storyboards`, `shorts/bin` (vérificateur) et `tools/grist/docs` (.grist) en lecture seule |
| `app/api.py` | routes `/config`, `/prompt`, `/prompt/restore`, `/run`, `/try`, `/check`, `/import`, `/jobs`, `/examples`, `/heroes`, `/health` ; doc sur `/docs` |
| `app/projets.py` | la vue par projet : routes `/projects`, `/tales`, `/journal`, `/thumb`, `/media`, fil de veille (branché à la fin de `api.py`) |
| `app/static/index.html` | la page par projet (HTML + JS sans dépendance) ; `ancien.html` = la page d'avant, sur `/ancien` |
| `n8n/shorts-contes-du-jour.json` | lot API de 20 h (réglages sur le site, ne part que si `source = api`) + webhook `contes-lancer` |
| `n8n/shorts-contes-importer.json` | webhook `contes-importer` : contes déjà vérifiés par le site → lignes Grist → ntfy ; `n8n/import.sh` injecte le jeton dans les deux, importe, publie, redémarre n8n |
| `n8n/shorts-supprimer-table-contes.json` | ponctuel : retire la table Grist `Contes` (ancienne source des réglages, 31 oct. 2026) |
| `data/config.json`, `data/runs.json` | réglages et lots lancés depuis la page (hors Git, sauvegardés par Backrest avec `/srv/stack`) |
| `data/projets.json`, `data/journal.json`, `data/vu.json`, `data/thumbs/` | décisions garder / jeter, projets masqués, réécritures ; journal ; dernier état vu (pour le journal) ; miniatures réduites |

## Installation

1. `cp .env.example .env`, mettre `CONTES_TOKEN` (`openssl rand -hex 16`).
2. `docker compose up -d --build`, puis `import svc contes contes:8000` dans `/srv/stack/forge/Caddyfile` et `caddy reload`
   (fichier réécrit en place : `sed -i` change l'inode et le reload ne voit rien).
3. `n8n/import.sh` hors des heures de rendu (voir l'avertissement en tête du script).

## Dépannage

- « Runner injoignable » sur la page : `docker ps | grep shorts-runner`, `docker logs tools-shorts-runner-1`.
- « CONTES_TOKEN absent » au lancement : `.env` puis `docker compose up -d`, et `n8n/import.sh` si le jeton a changé.
- Lancement sans effet : jeton différent entre `.env` et le workflow (`import.sh`), ou webhook non publié (n8n redémarré ?).
- La tâche du Mac n'a rien envoyé : ouvrir l'app Claude sur le Mac, section « Scheduled », tâche « Contes du soir », lire le dernier run
  (elle s'arrête d'elle-même si le site est injoignable, en pause, `source = api` ou `today_done`). Secours : bouton « Lancer ».
- `/import` répond 503 « vérificateur indisponible » : `shorts/bin` n'est pas monté ou `contes_api.py` ne s'importe plus (`docker logs contes-contes-1`).
- Le coût affiché vient du runner (tokens × tarif Opus/Sonnet) ; un lot de 5 coûte 0,7 à 1,5 $ selon les tours de correction.
