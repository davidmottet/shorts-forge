# Installation, arrêt et reprise

Comment remonter la chaîne sur une machine neuve. Ce guide a été écrit à partir de l'installation d'origine et de ses
journaux ; **il n'a pas été rejoué de zéro depuis ce dépôt**. Les chemins sont ceux de la machine d'origine : le plus
simple est de les garder.

## Ce qu'il faut

- Un PC Linux avec une carte NVIDIA de 12 Go, 32 Go de RAM, environ 60 Go de disque pour les modèles.
- Docker, Docker Compose et le NVIDIA Container Toolkit ; ffmpeg avec `h264_nvenc`.
- Un proxy HTTPS interne (Caddy ici) et un nom de domaine pour les services, par exemple `*.lan.example.com`.
- Déjà en place sur le même réseau Docker que le runner : [n8n](https://n8n.io) (2.x), [Grist](https://www.getgrist.com),
  [ntfy](https://ntfy.sh) et [Ollama](https://ollama.com) (premier mode seulement).
- Pour publier : une application OAuth Google avec l'API YouTube Data v3, et une chaîne par langue.
- Pour écrire les contes : une clé d'API Anthropic, ou l'application Claude avec ses tâches planifiées.

Arborescence attendue :

| Chemin | Contenu |
|---|---|
| `/srv/stack/shorts`, `/srv/stack/contes` | ce dépôt (`shorts/` et `contes/`) |
| `/srv/ai/models`, `/srv/ai/custom_nodes` | modèles et nœuds ComfyUI |
| `/srv/ai/input`, `/srv/ai/output` | entrées et sorties de ComfyUI |
| `/srv/ai/shorts/<slug>/` | dossier de travail d'un Short (voix, mots, clips) |
| `/srv/ai/voices` | voix figées de Qwen3-TTS |
| `/srv/data/shorts/<slug>/` | Shorts finis |

## Valeurs à remplacer

Chercher ces chaînes dans le dépôt et mettre les vôtres :

| Chaîne | À remplacer par |
|---|---|
| `lan.example.com` | votre domaine interne |
| `GRIST_DOC_ID` | l'identifiant du document Grist « Shorts » (créé à l'étape 5) |
| `CRED_GRIST`, `CRED_NTFY`, `CRED_YOUTUBE_FR`, `CRED_YOUTUBE_EN` | les identifiants de vos credentials n8n |
| `VOTRE_PROJET_GCP` | votre projet Google Cloud |

```bash
grep -rlE "lan\.example\.com|GRIST_DOC_ID|CRED_(GRIST|NTFY|YOUTUBE)" shorts contes mac
```

## 1. Les services de génération

Les définitions sont dans [deploy/compose.extraits.yaml](../deploy/compose.extraits.yaml), à reprendre dans vos
propres fichiers Compose : ComfyUI (image construite avec [deploy/comfyui/Dockerfile](../deploy/comfyui/Dockerfile)),
Kokoro, Whisper et qwen-tts. [deploy/Caddyfile.extrait](../deploy/Caddyfile.extrait) montre comment chacun reçoit son
nom `https://<service>.lan.example.com`.

Nœuds ComfyUI à cloner dans `/srv/ai/custom_nodes` : ComfyUI-GGUF (city96) et ComfyUI-VideoHelperSuite. Si ComfyUI
refuse le chargement des GGUF avec une erreur sur `input_act`, appliquer `shorts/patches/comfyui-gguf-input_act.patch`
dans le dossier de ComfyUI-GGUF.

## 2. Les modèles

```bash
cp shorts/bin/download_models.py /srv/ai/user/          # monté dans le conteneur sous /opt/ComfyUI/user
docker exec -d forge-comfyui-1 python /opt/ComfyUI/user/download_models.py
```

Le script télécharge les modèles et vérifie leurs sommes SHA-256. La liste complète, avec dépôts, tailles et
licences, est dans la section « Modèles » de [shorts/README.md](../shorts/README.md) : Flux.1-schnell Q8, Wan 2.2
TI2V-5B Q8, leurs encodeurs de texte et VAE, Wan 2.1 VACE 1.3B et son VAE, Real-ESRGAN x2, et les deux modèles
Qwen3-TTS (dans `/srv/ai/models/qwen-tts`).

## 3. Un premier Short à la main

```bash
cd /srv/stack/shorts
bin/make_short.py --list-styles
bin/make_short.py --title "Essai" --script essai.txt --style papier-decoupe --no-notify
bin/make_short.py --storyboard storyboards/flo-le-flocon.json --keyframes      # planche-contact
bin/make_short.py --storyboard storyboards/flo-le-flocon.json --render --assemble
```

La première commande de rendu valide toute la chaîne (voix, Whisper, Flux, Wan, montage). Les adresses des services
se règlent par variables d'environnement (`COMFY_URL`, `KOKORO_URL`, `QWEN_URL`, `WHISPER_URL`, `OLLAMA_URL`, `NTFY_URL`).

## 4. Le runner

Service `shorts-runner` de `deploy/compose.extraits.yaml`, sur le même réseau Docker que n8n. Créer
`/srv/stack/shorts/.env` à partir de `.env.example` :

- `NTFY_TOKEN` : jeton ntfy pour les notifications ;
- `ANTHROPIC_API_KEY` : seulement pour l'écriture des contes par l'API (`POST /tales`).

Vérifier depuis le conteneur n8n : `GET http://shorts-runner:8000/health`, puis `GET /styles`.

`EJP_URL` (attente pendant les heures de pointe d'un tarif électrique) et le volume `/srv/data/publier` (dépôt pour
un outil de publication) renvoient à des services qui ne sont pas dans ce dépôt : laisser `EJP_URL` vide et retirer
le volume, ou lancer `make_short.py` avec `--no-depot`.

## 5. Grist et n8n

Dans n8n, créer quatre credentials et noter leurs identifiants :

| Nom | Type | Sert à |
|---|---|---|
| `Grist` | Header Auth (`Authorization: Bearer <clé d'API Grist>`) | lire et écrire la table |
| `Header Auth account` | Header Auth (`Authorization: Bearer <jeton ntfy>`) | notifications |
| `YouTube`, `YouTube FR` | YouTube OAuth2 | une chaîne par langue |

Importer un workflow (les JSON doivent être dans un dossier monté dans le conteneur n8n) :

```bash
docker exec tools-n8n-1 n8n import:workflow --input=/chemin/monte/<fichier>.json
docker exec tools-n8n-1 n8n publish:workflow --id=<id>
docker compose restart n8n
```

Ordre conseillé :

1. `erreur-n8n-ntfy` (workflow d'erreur commun).
2. Les installateurs, à exécuter une fois chacun (`n8n execute --id=<id>`) : `shorts-installer-grist` (crée le
   document et la table ; relever alors `GRIST_DOC_ID`), puis `-storyboard`, `-langues`, `-journal-yt`.
3. `short-depuis-un-script` et `short-rendre-storyboard` (formulaire et bouton « Rendre »).
4. `shorts-de-la-nuit` (23 h).
5. `shorts-publier-en` et `shorts-publier-fr` (10 h et 10 h 30). Pour les régénérer avec vos identifiants :
   `shorts/n8n/generateurs/n8n_youtube.py <id credential YouTube> 0 en|fr`.

Pièges rencontrés avec n8n 2.x :

- un `id` de workflow est obligatoire dans le JSON, ainsi qu'un `webhookId` sur le Form Trigger ;
- importer un workflow le désactive : il faut le republier, puis redémarrer n8n ;
- les commandes `n8n` lancées dans le conteneur pendant que n8n tourne demandent un autre port pour le courtier des
  tâches : `docker exec -e N8N_RUNNERS_BROKER_PORT=5680 …` ;
- « Test manuel » de « Shorts de la nuit » traite **toutes** les lignes éligibles : mettre les autres en « brouillon »
  pour n'en tester qu'une ;
- ne jamais redémarrer n8n pendant un rendu de nuit ni pendant la publication : l'exécution en cours est perdue.

## 6. La publication YouTube

- Créer l'application OAuth (écran de consentement, pages de confidentialité et de conditions), puis connecter
  chaque credential n8n à la bonne chaîne. `shorts-quelle-chaine` affiche la chaîne de chaque credential : à lancer
  avant de publier quoi que ce soit.
- Google peut verrouiller en privé les vidéos envoyées par une application qui n'a pas passé l'audit de l'API. Ici
  elles sont sorties publiques, et l'audit a été demandé en même temps que la hausse de quota.
- Le quota est compté par jour ; chaque appel est journalisé dans la table `JournalYouTube`.
- La table est la seule source de vérité : une vidéo publiée à la main sans cocher la colonne `Publié` sera envoyée
  une seconde fois.

## 7. Les voix

Créer les voix figées une fois (deux à trois minutes chacune), puis les nommer dans les styles :

```bash
curl -s https://qwen.lan.example.com/v1/voices/design -H 'Content-Type: application/json' -d '{"name": "claire-fr",
  "language": "fr", "seed": 1234, "instruct": "A clear, cheerful female voice. Native French speaker.",
  "text": "Ce soir, je vais te raconter une histoire."}'
```

Les styles livrés attendent `claire-fr` et `conteuse-en`. Sans voix Qwen, retirer la clé `voice` du style : Kokoro
prend le relais. Détail dans la section « Voix » de `shorts/README.md`.

## 8. Les contes du soir

1. Site de pilotage : dans `contes/`, `cp .env.example .env`, y mettre un `CONTES_TOKEN` (`openssl rand -hex 16`),
   puis `docker compose up -d --build`. Le fichier Compose lit aussi une clé `GRIST_API_KEY` dans un `.env` voisin :
   la mettre dans `contes/.env` et corriger la ligne `env_file`.
2. `contes/n8n/import.sh` injecte le jeton dans les deux workflows (`shorts-contes-du-jour`, `shorts-contes-importer`),
   les importe, les publie et redémarre n8n. Il refuse de tourner pendant un rendu.
3. Choisir qui écrit :
   - **l'API** : régler la source sur « API » dans la page ; le workflow de 20 h appelle `POST /tales` du runner ;
   - **l'application Claude** : créer une tâche planifiée avec `mac/contes-du-soir/SKILL.md` (19 h 30). La machine
     doit joindre le site. Au premier passage, l'application demande d'approuver `curl` et `python3`.

Le gabarit des contes est `shorts/contes/prompt.md`, modifiable depuis la page.

## Arrêter la chaîne sans rien supprimer

C'est l'état dans lequel le projet a été laissé le 26 décembre 2026.

```bash
for id in ShortsDeLaNuit ShortsPublierEn ShortsPublierFr ShortsContesDuJour; do
  docker exec -e N8N_RUNNERS_BROKER_PORT=5680 tools-n8n-1 n8n unpublish:workflow --id=$id
done
docker compose restart n8n        # la dépublication ne prend effet qu'après redémarrage
```

Puis mettre en pause la tâche planifiée des contes. Vérifier qu'aucun rendu ne tourne avant de redémarrer n8n
(`GET /jobs` du runner). Les workflows à déclenchement manuel (formulaire, bouton « Rendre », webhook d'import)
peuvent rester publiés : ils ne partent jamais seuls.

## Reprendre

```bash
for id in ShortsDeLaNuit ShortsPublierEn ShortsPublierFr ShortsContesDuJour; do
  docker exec -e N8N_RUNNERS_BROKER_PORT=5680 tools-n8n-1 n8n publish:workflow --id=$id
done
docker compose restart n8n
```

Avant de republier, regarder la table : les lignes au statut vide partiront au rendu dès 23 h, et tout ce qui est
« fait » sans être coché dans `Publié` partira sur YouTube le lendemain matin.

## Dépannage

| Symptôme | Où regarder |
|---|---|
| Rien n'est parti à 23 h | une ligne « en cours » dans la table bloque la file : la remettre à vide |
| Un Short en échec | colonne `Erreur` de la table, puis `GET /jobs/<id>` du runner (`log_tail`) |
| Échecs en série en quelques minutes | le réseau ou le DNS : le client ComfyUI réessaie une dizaine de minutes |
| Mémoire vidéo saturée | un modèle resté chargé : `POST /free` de ComfyUI, `POST /v1/unload` de qwen-tts |
| Vidéo envoyée en double | la colonne `Publié` n'était pas à jour |
| Vidéos qui restent privées | l'application OAuth n'a pas passé l'audit de l'API YouTube |
| Un conte rejeté | la notification nomme l'écart ; le vérificateur est `check()` dans `shorts/bin/contes_api.py` |
