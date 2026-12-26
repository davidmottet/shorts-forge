# shorts-forge

Une chaîne complète, sur un seul PC à la maison, qui transforme une idée de conte pour enfants en Short vertical
publié sur YouTube en français et en anglais, sans service payant de génération : le texte, les images, les clips,
la voix, les sous-titres et le montage sont produits en local, la nuit, sur une carte graphique de 12 Go.

Le projet a tourné du 12 octobre au 26 décembre 2026, puis a été mis à l'arrêt. Ce dépôt en garde la trace :
la démarche, le code tel qu'il tournait, et de quoi le remonter.

> **État : archive.** Rien ici n'est maintenu. Le code est celui de la machine de production, avec ses chemins en dur
> (`/srv/stack`, `/srv/ai`, `/srv/data`) et ses commentaires en français. Les valeurs privées ont été remplacées par
> des valeurs fictives (voir « Ce qui a été remplacé »).

## Ce que fait la chaîne

```
 19 h 30  écriture      Claude écrit N contes bilingues + leur storyboard (JSON), un vérificateur strict les accepte ou les renvoie
              │
              ▼
          Grist         une ligne par conte (table « Shorts ») : c'est la file d'attente et le tableau de bord
              │
 23 h     rendu         pour chaque ligne, sur le GPU :
              │           voix (Qwen3-TTS ou Kokoro) → mots horodatés (Whisper) → durée de chaque plan
              │           une image-clé par plan (Flux.1-schnell) → un clip par plan (Wan 2.2, ou Wan 2.1 VACE)
              │           agrandissement x2 (Real-ESRGAN) → montage calé sur la voix, sous-titres, miniature (ffmpeg)
              │           puis la version anglaise, remontée sur les mêmes clips avec sa propre voix
              ▼
 10 h     publication   n8n envoie chaque vidéo et ses sous-titres sur la chaîne YouTube de sa langue, journalise chaque appel
              │
              ▼
          ntfy          un bilan par étape sur le téléphone
```

Tout est piloté par [n8n](https://n8n.io) (les horaires), [Grist](https://www.getgrist.com) (les données) et un petit
service FastAPI, le *runner*, qui exécute les scripts un Short à la fois.

## En chiffres

| | |
|---|---|
| Durée du projet | 12 octobre → 26 décembre 2026 |
| Shorts produits et publiés | 315, chacun en français et en anglais (630 vidéos) |
| Temps de rendu d'un Short | environ 1 h pour 30 à 40 s de vidéo (9 plans, 20 pas, agrandissement x2), dont 58 min de clips |
| Cadence | 5 contes par nuit, sans intervention |
| Mémoire vidéo | 11,9 Go en pointe sur 12 |
| Coût de l'écriture | 0,7 à 1,5 $ par lot de 5 contes par l'API, ou rien de plus avec une tâche planifiée sur un forfait |
| Coût de la génération | l'électricité (250 à 300 W pendant le rendu) |

## Matériel et briques

Un PC sous Ubuntu Server : Intel i5-12600KF, 32 Go de RAM, RTX 4070 12 Go. Tout tourne dans Docker.

| Brique | Rôle | Licence |
|---|---|---|
| ComfyUI + ComfyUI-GGUF | exécute les modèles d'image et de vidéo | GPL-3.0 / Apache 2.0 |
| Flux.1-schnell (GGUF Q8) | une image-clé par plan | Apache 2.0 |
| Wan 2.2 TI2V-5B (GGUF Q8) | un clip par plan, à partir de l'image-clé | Apache 2.0 |
| Wan 2.1 VACE 1.3B | plans « début → fin » (transformation d'une scène) | Apache 2.0 |
| Real-ESRGAN x2 | agrandissement des clips | BSD-3-Clause |
| Qwen3-TTS, Kokoro | voix (une par langue) | Apache 2.0 |
| faster-whisper large-v3-turbo | horodatage mot à mot, sous-titres | MIT |
| Ollama (gemma3:4b) | prompts du premier mode, sans storyboard | licence Gemma |
| ffmpeg (h264_nvenc) | montage | LGPL / GPL |
| n8n, Grist, ntfy, Caddy | horaires, données, notifications, HTTPS interne | diverses, libres |
| Claude (API ou app) | écriture des contes et des storyboards | service payant, seul de la chaîne |

Règle tenue tout du long : uniquement des modèles dont la licence autorise l'usage commercial. Flux.1-dev et
HunyuanVideo ont été écartés pour cette raison, et aucune voix n'a été clonée sans enregistrement consenti.

## Contenu du dépôt

```
README.md                 cette page
docs/demarche.md          l'histoire du projet : étapes, choix, impasses, incidents
docs/installation.md      remonter la chaîne de zéro, l'arrêter, la reprendre
deploy/                   extraits des fichiers Compose, Dockerfile de ComfyUI, extrait du Caddyfile
shorts/                   le pipeline
  README.md               la référence technique complète (formats, commandes, mesures)
  bin/                    les scripts : make_short.py (orchestrateur), storyboard.py, styles.py, voice.py, contes_api.py…
  runner/                 le service FastAPI qui met les rendus en file
  qwen-tts/               le service de voix
  styles/                 un YAML par style visuel, la police des sous-titres
  workflows/              les workflows ComfyUI au format API
  storyboards/            82 storyboards de contes, dont flo-le-flocon.json, l'exemple de référence
  contes/prompt.md        le gabarit de prompt des contes
  n8n/                    les workflows n8n : permanents, d'installation et ponctuels, et leur générateur
  patches/                correctif local de ComfyUI-GGUF
contes/                   le site de pilotage des contes du soir (FastAPI + page sans dépendance)
mac/contes-du-soir/       la tâche planifiée qui écrit les contes chaque soir
```

Les workflows n8n se rangent en trois familles, reconnaissables à leur nom :

- **permanents** : `shorts-de-la-nuit`, `shorts-publier-en`, `shorts-publier-fr`, `shorts-contes-du-jour`,
  `shorts-contes-importer`, `short-depuis-un-script`, `short-rendre-storyboard`, `erreur-n8n-ntfy` ;
- **d'installation** (`shorts-installer-*`) : créent le document Grist et ses colonnes, à exécuter une fois ;
- **ponctuels** (dates ou numéros de ligne dans le nom) : des retouches de la table faites un jour donné, gardées
  comme exemples de la recette « écrire dans Grist par un workflow jetable ».

## Par où commencer

1. [docs/demarche.md](docs/demarche.md) pour comprendre pourquoi la chaîne a cette forme.
2. [shorts/README.md](shorts/README.md) pour le détail technique : c'est le document de travail d'origine, le plus complet.
3. [docs/installation.md](docs/installation.md) pour la remonter.
4. [shorts/storyboards/flo-le-flocon.json](shorts/storyboards/flo-le-flocon.json) pour voir un storyboard bilingue complet.

## Ce qui a été remplacé

Le dépôt d'origine est privé et décrit tout un serveur. Pour cette version publique :

| Dans les fichiers | Remplace |
|---|---|
| `*.lan.example.com`, `example.com` | le domaine interne et le site personnel |
| `GRIST_DOC_ID` | l'identifiant du document Grist |
| `CRED_GRIST`, `CRED_NTFY`, `CRED_YOUTUBE_FR`, `CRED_YOUTUBE_EN` | les identifiants des credentials n8n |
| `VOTRE_PROJET_GCP` | le projet Google Cloud de l'application OAuth |
| `__CONTES_TOKEN__`, `CHANGE_ME` | les jetons, qui n'ont jamais été dans le dépôt (fichiers `.env`) |
| `00000000-0000-4000-8000-00000000000x` | les identifiants de webhook n8n |

Les noms des chaînes YouTube ont été retirés. Ne sont pas dans le dépôt : les vidéos, les modèles, les voix, la base
Grist et les fichiers `.env`. L'historique git d'origine n'a pas été repris.

Certains fichiers renvoient à des parties du serveur qui ne sont pas publiées ici (stacks `publier`, `clips`, `ejp`,
`planning`) : ce sont des dépendances facultatives, signalées dans [docs/installation.md](docs/installation.md).

## Ce que j'en retiens

- **Séparer ce qu'on dit de ce qu'on voit.** Le premier mode déduisait les plans phrase par phrase et montait des
  images sans rapport. Le storyboard, avec la continuité décidée plan par plan, a tout changé.
- **La voix commande.** On ne change jamais sa vitesse : ce sont les plans qui se coupent, ralentissent ou se
  prolongent. C'est ce qui a permis une version anglaise sur les mêmes clips.
- **Vérifier par du code ce qu'écrit un modèle de langage.** Chaque conte passe un contrôle strict (nombre de mots
  par plan, narration reconstituée bout à bout, héros jamais vu) avant d'entrer dans la file ; ce qui échoue est
  renvoyé avec ses écarts, puis rejeté.
- **Une table comme file d'attente.** Grist sert à la fois de file, de journal et d'interface : on corrige un titre
  ou on met une ligne en pause sans toucher au code.
- **12 Go suffisent, à condition de ne charger qu'un modèle à la fois** et de faire rendre la mémoire entre deux
  étapes (ComfyUI `/free`, service de voix qui se termine au repos).

## Licence

Code et contes : [PolyForm Noncommercial 1.0.0](LICENSE.md), usage non commercial seulement.
La police Nunito (`shorts/styles/fonts/`) est sous SIL OFL 1.1 (`shorts/styles/OFL-Nunito.txt`). Le correctif
`shorts/patches/` modifie ComfyUI-GGUF (city96, Apache 2.0) et reste sous cette licence.
