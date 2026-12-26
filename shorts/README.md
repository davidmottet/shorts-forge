# Pipeline Shorts sur forge

Du texte à la vidéo verticale (1080×1920, 30 à 60 s) en local : voix Kokoro ou Qwen3-TTS (une voix par langue, voir « Voix »), découpage en plans, image Flux.1-schnell
par plan, clip Wan 2.2 par plan, sous-titres Whisper incrustés, montage ffmpeg, notification ntfy. Aucun service payant.
Tous les modèles sont sous licence commerciale (Apache 2.0, MIT, BSD) ; jamais Flux.1-dev ni HunyuanVideo.

Deux modes : la **chaîne d'origine** (une phrase → un prompt par Ollama → un clip, montage en fondus) décrite ci-dessous, et
depuis le 18 oct. 2026 le **mode storyboard** (plans écrits à l'avance, continuité décidée, trois passes avec relecture d'une
planche-contact avant la partie chère), voir « Mode storyboard ». Le premier reste le mode par défaut partout.

## Chaîne

```
script.txt ──Kokoro (ff_siwis)──▶ voice.wav ──Whisper (mots horodatés)──▶ words.json ──make_srt.py──▶ subs.srt
                                     │
                                     └─▶ split_plans (phrases, 3 à 7 s) ──Ollama gemma3:4b + consigne du style──▶ plans.json (scène + mouvement, prompts finaux)
                                                                              │
                 pour chaque plan : Flux schnell (taille, pas du style) ──▶ imgNN.png ──Wan 2.2 TI2V-5B I2V (taille, pas, fps, négatif du style)──▶ clipNN.mp4
                                                                              │
                                        assemble.sh (xfade 0,3 s, sous-titres libass : police et couleurs du style, h264_nvenc) ──▶ /srv/data/shorts/<slug>.mp4 + .srt ──▶ ntfy
```

Le **style** (`styles/<nom>.yaml`, voir « Styles ») et le **sujet récurrent** (`--subject`) traversent toute la chaîne ; sans
style, `default` = `realiste` = le comportement d'origine.

Dossiers : scripts et workflows ici (`/srv/stack/shorts`, versionné) ; rushes dans `/srv/ai/shorts/<slug>/` ; images d'entrée
ComfyUI dans `/srv/ai/input/<slug>/` ; sorties ComfyUI dans `/srv/ai/output/shorts/<slug>/` ; Shorts finis dans
`/srv/data/shorts/` (sauvegardé par Backrest, visible du Mac par Samba).

## Trois façons de lancer

| Quoi | Commande ou adresse |
|---|---|
| Formulaire n8n (le plus simple) | `https://n8n.lan.example.com/form/short` : titre, script, style (menu), sujet récurrent, puis notification ntfy « Short pret » |
| Plusieurs Shorts la nuit | lignes « à faire » dans la table Grist `Shorts`, traitées une par une à 23 h, bilan ntfy au matin (voir « Shorts de la nuit ») |
| Commande unique sur forge | `bin/make_short.py --title "Titre" --script fichier.txt [--style cartoon-pastel] [--subject "..."] [--steps 20] [--plans plans.json] [--no-llm]` ; `--list-styles` |
| Storyboard en trois passes | `bin/make_short.py --storyboard conte.json --keyframes` (planche-contact), `--keyframes --regen 3,8`, `--render`, `--assemble` (voir « Mode storyboard ») |
| API du runner (depuis le réseau `tools`) | `POST http://shorts-runner:8000/short` `{"title","script","style","subject"}` ou `{"storyboard": {...}, "pass": "keyframes"\|"render"\|"all"\|"lang", "lang": "fr,en", "no_subs", "no_extend"}` (`pass: "lang"` : seulement le montage dans ces langues, en ne refaisant que les passes manquantes) → `GET /jobs/<id>` (`outputs` : une sortie par langue) ; `GET /styles` ; `POST /assemble` pour le montage seul ; `GET /file?path=…` rend un fichier sous `/srv/data/shorts` (n8n n'a pas ce dossier : sert à l'envoi YouTube) |

Import d'un workflow n8n depuis ce dépôt : copier le JSON dans `/srv/ai/shorts/` (monté dans n8n), puis
`docker exec tools-n8n-1 n8n import:workflow --input=/srv/ai/shorts/<fichier>.json`, `n8n publish:workflow --id=<id>` et
`docker compose restart n8n`. Pièges n8n 2.x : `id` de workflow obligatoire, `webhookId` sur le Form Trigger, chemin du formulaire
dans `options.path`.

Reprise : relancer la même commande réutilise les images et clips déjà présents ; pour refaire un plan, supprimer son
`clipNN.mp4` (ou son `imgNN.png` dans `/srv/ai/input/<slug>/`). `plans.json` contient les prompts : on peut les corriger à la
main et relancer avec `--plans`.

## Fichiers

| Fichier | Rôle |
|---|---|
| `bin/make_short.py` | orchestrateur complet (voix → sous-titres → plans → prompts → images → clips → montage → ntfy), journal et `report.json` dans le dossier de travail ; `--style`, `--subject`, `--list-styles` |
| `bin/storyboard.py` | mode storyboard, fonctions pures : validation du JSON, alignement des plans sur les mots Whisper, planche-contact (Pillow), montage à coupes franches, miniatures, `meta.txt` ; l'orchestration des trois passes est `run_storyboard()` dans `make_short.py` |
| `storyboards/` | storyboards versionnés, dont `flo-le-flocon.json`, l'exemple de référence et le modèle à imiter |
| `bin/styles.py` | chargement et validation des styles (`styles/*.yaml`), défauts du pipeline, assemblage des prompts, conversion des sous-titres en style libass, résolution de police |
| `styles/` | un YAML par style (`realiste`, `default` → alias, `cartoon-pastel`, `papier-decoupe`), `fonts/*.ttf` (Nunito Bold, OFL), `FONTS.md` |
| `bin/comfy_run.py` | envoie un workflow API à ComfyUI, remplace `PROMPT`/`INPUT_IMAGE` (`END_IMAGE`, `REF_IMAGE`, `INPUT_VIDEO` : `--end-image`, `--ref-image`, `--video`), taille, pas, longueur (y compris les jalons `LENGTH_MINUS_2` du workflow VACE), fps, négatif Wan (`--negative`, retrouvé même derrière un nœud VACE), attend, imprime chemins, durée et VRAM de pointe (`--json`) ; `--dump` pour vérifier sans lancer |
| `bin/voice.py` | voix par langue : lit la clé `voice` du style, appelle Kokoro ou qwen-tts (ComfyUI libéré avant Qwen, Qwen déchargé après), empreinte du réglage ; en ligne de commande `bin/voice.py [--style s] [--lang en] "texte" sortie.wav` |
| `bin/tts.sh`, `bin/subs.sh` | voix et SRT Whisper en une commande : `tts.sh` seul = Kokoro `ff_siwis` comme avant, `tts.sh --style papier-decoupe --lang en …` passe par `voice.py` ; `subs.sh voix.wav sortie.srt en` |
| `qwen-tts/` | service `qwen-tts` (stack `forge`, `https://qwen.lan.example.com`) : `app.py` (FastAPI, voir « Voix »), `Dockerfile` (image `local/qwen-tts:0.1.1`) |
| `bin/make_srt.py` | SRT lisible depuis les mots Whisper (5 mots max, coupe aux phrases, filtre le segment fantôme « Sous-titrage ST' 501 ») |
| `bin/run_clips.py` | clips Wan pour une liste de plans (utilisé à l'étape 5, avant make_short.py) |
| `bin/assemble.sh` | montage : clips enchaînés en fondu, dernier plan étiré jusqu'à la fin de la voix, sous-titres, nvenc ou libx264 |
| `bin/download_models.py` | téléchargement des modèles dans le conteneur ComfyUI avec vérification SHA-256 |
| `workflows/*.json` | workflows ComfyUI au format API, un par usage : `flux_schnell_t2i`, `wan22_5b_i2v`, `wan22_5b_t2v`, `wan21_vace_flf` (plans `flf` : image de début, image de fin, référence sujet, 480×832 à 16 i/s), `upscale_x2` (Real-ESRGAN x2 sur un clip) |
| `runner/` | service `shorts-runner` (stack `tools`) : FastAPI, `POST /assemble`, `POST /short`, `GET /jobs` ; garde-fou jours EJP (voir « Jours EJP ») |
| `n8n/short-depuis-un-script.json` | workflow n8n « Short depuis un script » : formulaire → runner → attente 2 min / état → ntfy (succès ou échec du Short) |
| `n8n/erreur-n8n-ntfy.json` | workflow d'erreur « Erreur n8n → ntfy » : déclaré comme workflow d'erreur du précédent, notifie toute panne d'un nœud (runner injoignable, etc.) ; réutilisable par les autres workflows |
| `n8n/shorts-de-la-nuit.json` | workflow « Shorts de la nuit » : table Grist `Shorts` → runner, un Short après l'autre à 23 h, bilan ntfy (voir « Shorts de la nuit ») |
| `n8n/shorts-installer-grist.json` | workflow à usage unique qui crée le document Grist `Shorts` et sa table typée (à exécuter à la main dans n8n) |
| `n8n/short-rendre-storyboard.json` | workflow « Short : rendre un storyboard » : webhook `GET /webhook/short-render?slug=…` appelé par le bouton « Rendre » de la notification « planche-contact prête » → clips + montage → ntfy |
| `n8n/shorts-installer-storyboard.json` | ajoute à la table Grist les colonnes `Storyboard` et `Approuvé` et le choix « planche prête » (idempotent, `n8n execute --id=ShortsInstallerStoryboard`) |
| `n8n/shorts-publie-langues.json` | colonnes `Publié`, `YouTube en – titre/description/tags`, `Publier le (en)` ; 45 lignes « publié » → « fait » + `Publié` = fr (ponctuel, exécuté le 21 oct. 2026) |
| `n8n/shorts-traduire-en.json` | 45 lignes passées en « traduire » / `Langues` = en avec leur storyboard bilingue (ponctuel, exécuté le 21 oct. 2026) |
| `n8n/shorts-publier-en.json` | workflow « Shorts : publier en anglais sur YouTube » (actif, 10 h), voir « Publication YouTube » |
| `n8n/shorts-quelle-chaine.json` | ponctuel : affiche la chaîne YouTube de chaque credential (`channels.list mine=true`, 1 unité), à relancer après une reconnexion |
| `n8n/shorts-installer-langues.json` | ajoute la colonne `Langues` et les choix « traduire », « traduit » (idempotent, `N8N_RUNNERS_BROKER_PORT=5680 n8n execute --id=ShortsInstallerLangues`, exécuté le 21 oct. 2026) |
| `patches/comfyui-gguf-input_act.patch` | correctif local de ComfyUI-GGUF pour ComfyUI 0.39 (`input_act`), appliqué dans `/srv/ai/custom_nodes/ComfyUI-GGUF` |
| `.env.example` | `NTFY_TOKEN` pour la notification de `make_short.py` (le workflow n8n utilise sa propre credential) |

## Styles

Un style, c'est un fichier YAML dans `styles/` qui pilote tout le pipeline : suffixes ajoutés aux prompts d'image et de vidéo,
consigne donnée à Ollama, négatif Wan, taille et pas de Flux et de Wan, longueur maximale des clips, police et couleurs des
sous-titres. `make_short.py --style <nom>` le charge par nom ; `--list-styles` liste ceux présents ; un nom absent ou une clé
inconnue arrête le pipeline avant la voix. Sans `--style`, c'est `default.yaml`, un alias de `realiste` : rien ne change pour
un Short lancé comme avant. `--subject "..."` (optionnel) met une description courte du personnage ou du décor récurrent en
tête de chaque prompt, pour garder le même sujet d'un plan à l'autre.

### Structure d'un style

```yaml
name: cartoon-pastel                       # obligatoire ; les autres clés sont optionnelles
description: 3D cartoon doux, couleurs pastel, caméra lente
image_suffix: "3D cartoon style, soft lighting, pastel colors, clean shapes, high detail, no text, no letters, no watermark"
video_suffix: "3D cartoon style, soft lighting, pastel colors, slow camera movement, smooth motion"
negative: "text, watermark, blurry, deformed, extra limbs, flicker"
ollama_guidance: >
  Décris seulement le sujet et l'action du plan. Ne décris ni le style, ni l'éclairage,
  ni les couleurs : ils sont ajoutés automatiquement.
image:    { steps: 4, width: 768, height: 1344 }
video:    { frames: 121, steps: 12, fps: 24, width: 704, height: 1280, camera: "slow dolly in" }
subtitles: { font: "Nunito-Bold", size: 96, color: "#FFFFFF", outline: "#1E1E2E", box_opacity: 0.35 }   # ou subtitles: none
voice:                                     # une voix par langue ; une langue absente = Kokoro (ff_siwis en fr, af_heart en en)
  fr: { engine: qwen, voice: claire-fr }
  en: { engine: qwen, voice: conteuse-en }
```

| Clé | Ce qu'elle change | Défaut (= `realiste`) |
|---|---|---|
| `image_suffix` | ajouté à la fin du prompt Flux : `[subject], <scène Ollama>, <image_suffix>` | « cinematic, photorealistic, natural light… » |
| `video_suffix` | ajouté à la fin du prompt Wan : `[subject], <mouvement Ollama>, <camera>, <video_suffix>` | vide |
| `video.camera` | mouvement de caméra inséré avant `video_suffix` s'il est défini | vide |
| `negative` | remplace le négatif du workflow Wan (Flux schnell n'a pas de négatif : ignoré avec un avertissement) | négatif officiel Wan (chinois) |
| `ollama_guidance` | ajouté au system prompt d'Ollama ; sert à lui interdire de décrire le style (il l'est déjà par les suffixes) | « Photorealistic. Include the setting, the lighting and the framing. » |
| `image.steps`, `width`, `height` | KSampler et latent de `flux_schnell_t2i.json` (multiples de 16) | 4, 768, 1344 |
| `video.frames` | **plafond** d'images par clip (4k+1) ; la longueur réelle suit la durée de la phrase + 0,3 s de fondu. `--max-sec` prime s'il est donné | 145 (6 s à 24 i/s) |
| `video.steps`, `fps`, `width`, `height` | KSampler, CreateVideo et latent de `wan22_5b_i2v.json` ; `--steps` prime. Wan 2.2 5B est entraîné à 24 i/s | 12, 24, 704, 1280 |
| `subtitles.font` | nom de famille, nom complet ou nom PostScript ; cherché dans `styles/fonts/*.ttf` puis dans fontconfig ; introuvable → DejaVu Sans et une ligne dans le journal | DejaVu Sans |
| `subtitles.size` | hauteur en pixels sur la hauteur 1920 du Short (converti en unités libass) | 113 |
| `subtitles.color`, `outline`, `box_opacity` | couleur du texte, du contour et du fond, opacité du fond de 0 à 1 | #FFFFFF, #000000, 0,6 |
| `subtitles: none` | montage sans sous-titres incrustés (comme `--no-subs` à l'appel) ; le `.srt` est écrit quand même à côté du `.mp4`, pour YouTube Studio | incrustés |
| `voice.<langue>` | voix de cette langue (`bin/voice.py`) : `engine` = `kokoro` (`voice` = nom ou mélange Kokoro, ex. `"ff_siwis(2)+af_nicole(1)"`) ou `qwen` (`voice` = voix figée de `/srv/ai/voices`, ou `reference` = extrait audio + `reference_text`, ou `instruct` = description lue directement, moins stable) ; `seed` (Qwen, 1234) ; `speed` (1.0, laissé à 1 : c'est le montage qui suit la voix). Whisper reçoit la même langue. Une voix déjà rendue est refaite à la passe 1 si son réglage ou son texte change (empreinte dans `voice.json`) | Kokoro `ff_siwis` 1.0 en français, à l'identique d'avant |

Le texte brut d'Ollama est gardé dans `plans.json` (`scene`, `motion`) à côté des prompts finaux (`image`, `video`) : on peut
corriger les uns ou les autres et relancer avec `--plans`. Ollama reçoit aussi la liste des scènes déjà écrites pour les plans
précédents, avec consigne de ne pas les répéter.

### Créer un style

1. Copier `styles/realiste.yaml` sous un nouveau nom (minuscules, chiffres, `-`), ne garder que les clés à changer.
2. `bin/make_short.py --list-styles` : le style apparaît, ou une ligne `ERREUR` explique ce qui cloche.
3. Une police nouvelle : un `.ttf` dans `styles/fonts/` (seulement des polices dans ce dossier, libass tente d'ouvrir tout ce
   qui s'y trouve), licence et origine notées dans `styles/FONTS.md`.
4. L'ajouter à la liste du champ « Style » du formulaire n8n (`n8n/short-depuis-un-script.json`, réimporter) et aux choix de la
   colonne Style de la table Grist `Shorts` : ces deux listes sont tenues à la main, le Form Trigger ne peut pas lire `GET /styles`.
5. Un essai sur un script court (`--no-notify`), lire les prompts de `plans.json`, regarder `imgNN.png` avant d'attendre les clips.

### Les trois styles livrés (script « Pourquoi le ciel est bleu », 115 mots, 8 plans, sujet commun « a curious little girl with a red scarf »)

| Style | Rendu | Temps total | VRAM de pointe | Fichier |
|---|---|---|---|---|
| `realiste` | photo crédible, lumière naturelle, fillette bien rendue ; grain sur les textures fines | 44 min | 11,9 Go | `/srv/data/shorts/ciel-bleu-realiste.mp4` |
| `cartoon-pastel` | personnage 3D façon film d'animation, couleurs douces, décors propres ; un mot parasite dans un clip (d'où « no text » ajouté au suffixe) | 42 min | 11,9 Go | `/srv/data/shorts/ciel-bleu-cartoon-pastel.mp4` |
| `papier-decoupe` | silhouettes en papier sur fonds unis, le plus lisible sur petit écran, une main de stop-motion apparaît parfois ; deux scènes de champ de blé répétées par Ollama | 42 min | 11,9 Go | `/srv/data/shorts/ciel-bleu-papier-decoupe.mp4` |

Un style ne coûte rien de plus en calcul : à taille et pas égaux, Flux et Wan prennent le même temps quel que soit le suffixe.
Ce qui compte, c'est `video.frames` (121 au lieu de 145 : clips de 5 s max au lieu de 6 s) et `video.steps`.

### Piste LoRA (non installée)

Un LoRA de style sur Flux schnell donnerait une identité plus stable qu'un suffixe de prompt (traits, palette, matière identiques
d'un plan à l'autre). Contrainte : presque tous les LoRA de style publics sont entraînés sur Flux.1-dev, dont la licence interdit
l'usage commercial, et un LoRA hérite de la licence de sa base. Candidat retenu : un LoRA entraîné soi-même sur Flux.1-schnell
ou sur OpenFLUX.1 (ostris, Apache 2.0, schnell dé-distillé fait pour l'entraînement) avec ai-toolkit (ostris, MIT), à partir de
20 à 40 images du style voulu produites ou achetées avec droits. Avant d'en prendre un tout fait sur Hugging Face ou Civitai :
vérifier le champ `base_model` (schnell, pas dev) et la licence du fichier. ComfyUI-GGUF charge les LoRA sur un UNet GGUF
(nœud LoraLoaderModelOnly), donc pas de changement d'image à prévoir.

Limite connue : la liste des scènes déjà écrites, passée à Ollama, réduit les répétitions (huit scènes distinctes en `realiste`
et `cartoon-pastel`) mais gemma3:4b en refait encore parfois une (deux « petite silhouette dans un champ de blé » en
`papier-decoupe`). Relire `plans.json` reste utile pour un Short final ; un modèle plus gros (`--model gemma3:12b`) suivrait mieux.


## Voix (mission du 21 oct. 2026)

Une voix par langue, choisie dans le style (`voice.<langue>`, voir « Structure d'un style »). Sans réglage : Kokoro, exactement
comme avant (`ff_siwis` en français, `af_heart` en anglais). Licences commerciales seulement.

### Moteurs essayés

| Moteur | Licence | Où il tourne | Essai | Verdict |
|---|---|---|---|---|
| Kokoro 82M (`kokoro-fastapi-cpu`, déjà là) | Apache 2.0 | CPU, 0 VRAM, 7 à 9 s pour 100 mots | `ff_siwis` à 1,0 et 0,9, mélanges `ff_siwis(2)+af_nicole(1)` et `+af_emma(1)` ; anglais `af_heart`, `bf_emma` à 0,9 et 1,0 (`/srv/data/shorts/voix/fr-01..04`, `en-01..04`) | gardé comme défaut et en secours ; une seule voix française, plate, les mélanges ne l'adoucissent guère |
| Qwen3-TTS 12Hz (1.7B VoiceDesign + 0.6B Base) | Apache 2.0 | GPU : 4,0 Go chargé (4,5 en pointe) pour créer une voix, 2,1 Go pour lire ; déchargé au repos | voix créées par description (`conteuse-fr`, `conteur-fr`, `claire-fr`, `conteuse-en`, `calme-en`, `calme2-en`), puis figées (`fr-05..07`, `en-08..10`) ; Flo lu en ~25 s | **retenu** : `claire-fr` (claire, enjouée) et `conteuse-en` (douce, conte du soir), choisies à l'écoute par David |
| Chatterbox (clonage d'un enregistrement) | MIT | — | sauté : il faut un enregistrement de David ou d'une personne consentante ; aucune voix clonée sans ce droit | non installé ; à reprendre si un enregistrement arrive |

Pourquoi Qwen : seul moteur libre essayé qui donne une voix française douce et naturelle, et une voix anglaise de conteuse ; une
voix « figée » est reproductible à l'octet (même extrait, même graine) ; le GPU n'est pris que pendant la lecture (~25 s par Short).
Les voix non retenues sont rangées dans `/srv/ai/voices/essais/` (le service ne les liste plus) ; les échantillons d'écoute
restent dans `/srv/data/shorts/voix/`.

### Le service qwen-tts

Stack `forge` (`/srv/stack/forge/compose.yaml`, service `qwen-tts`, `import svc qwen qwen-tts:8000` dans le Caddyfile →
`https://qwen.lan.example.com`), image `local/qwen-tts:0.1.1` (11,5 Go : PyTorch 2.8 cu126, qwen-tts 0.1.1, sdpa),
modèles en lecture seule dans `/srv/ai/models/qwen-tts/` (4,3 + 2,4 Go), voix dans `/srv/ai/voices/`.

- `POST /v1/audio/speech` `{"input", "language": "fr"|"en", "voice": "claire-fr"}` (même forme que Kokoro) → wav ; aussi
  `"reference"` (+ `"reference_text"`) ou `"instruct"` (lecture directe par VoiceDesign, moins stable), `"seed"` (1234).
- `POST /v1/voices/design` `{"name", "instruct", "text", "language", "seed"}` crée une voix figée ; `GET /v1/audio/voices`.
- **Libère la VRAM comme Ollama** : après `IDLE_SEC` (300 s) sans requête, ou sur `POST /v1/unload`, le processus se termine et
  Docker le relance à vide (seul moyen de rendre aussi le contexte CUDA, ~530 Mio) ; il répond 503 pendant la sortie,
  `voice.py` attend et réessaie. Il refuse de charger s'il reste moins de `MIN_FREE_MIB` (4 500) libres. `voice.py` demande à
  ComfyUI de vider sa VRAM (`/free`) avant, et décharge Qwen après : au repos le GPU revient à ~300 Mio.
- Lecture par paquets de phrases (25 mots, pause 0,35 s) : d'un seul tenant le modèle débordait (47 s de texte, 327 s de son).
  Un paquet trop long est refait avec la graine suivante (3 essais) ; graines employées dans l'en-tête `X-Seed`.

### Ajouter une voix

1. La décrire et la figer (2 à 3 min, le modèle VoiceDesign se charge) :
   ```
   curl -s https://qwen.lan.example.com/v1/voices/design -H 'Content-Type: application/json' -d '{"name": "douce-fr",
     "language": "fr", "seed": 1234, "instruct": "A soft, warm female voice ... Native French speaker.",
     "text": "Ce soir, je vais te raconter une histoire. Installe-toi bien sous ta couverture, ferme les yeux, et écoute."}'
   ```
   L'extrait (`/srv/ai/voices/douce-fr.wav`) est la référence ; son `.json` garde description, texte et graine.
2. L'écouter sur un vrai conte : `bin/voice.py --lang fr "texte" /srv/data/shorts/voix/essai.wav` avec un style qui la nomme,
   ou `curl … /v1/audio/speech -d '{"input": "…", "language": "fr", "voice": "douce-fr"}' -o essai.wav`.
3. La mettre dans un style : `voice: { fr: { engine: qwen, voice: douce-fr } }`. Les Shorts déjà faits ne changent pas ; une
   ligne repassée en « traduire » refait sa voix (l'empreinte du réglage a changé).
- Cloner une vraie voix (`reference` + `reference_text`) seulement avec un enregistrement fourni par David : sa voix ou celle
  d'une personne qui a donné son accord.

### Ajouter une langue (ex. espagnol)

1. Storyboard : ajouter `"es"` à `narration`, à chaque `shots[].narration` et à `youtube` (le format accepte tout code à deux
   lettres ; le gabarit de prompt se recopie en remplaçant l'anglais).
2. Voix : Kokoro a des voix espagnoles (`ef_dora`…) ; pour Qwen (qui parle aussi es, de, it, pt, ja, ko, zh, ru), ajouter la
   langue à `LANGS` dans `qwen-tts/app.py`, puis `docker compose build qwen-tts && docker compose up -d qwen-tts` dans
   `/srv/stack/forge`, créer une voix (ci-dessus) et la déclarer dans le style (`voice.es`). Sans réglage, `voice.py` prend
   `af_heart` : à éviter pour une autre langue que l'anglais.
3. Montage : `make_short.py --storyboard conte.json --lang es` ou, dans Grist, `Statut` « traduire » + `Langues` = `es` sur une
   ligne dont le storyboard contient l'espagnol. Whisper et les sous-titres suivent la langue.
4. Grist et YouTube : ajouter `es` aux choix de `Publié` ; pour un envoi automatique, des colonnes `YT_*_es` et une chaîne,
   comme pour l'anglais (voir « Publication YouTube »).

### Montage adaptatif et sous-titres

La voix commande : on ne touche jamais à sa vitesse (`speed` reste 1) ; ce sont les plans qui s'ajustent à chaque langue
(coupe, ralenti ≤ ×1,25, zoom lent, prolongation Wan au-delà de 2,5 s), voir « Montage par langue » plus bas.

Sous-titres : toujours dans la langue de la voix (Whisper reçoit la langue, `<slug>.<lang>.srt`). Jamais dans les clips : ils
ne sont ajoutés qu'au montage, donc on peut remonter sans eux (`subtitles: none` dans le style, `--no-subs`, ou `no_subs` au
runner) sans rien regénérer. Le `.srt` est toujours écrit à côté de la vidéo ; l'envoi YouTube le pose en sous-titres
désactivables.

## Mode storyboard (18 oct. 2026)

Le problème de la chaîne d'origine : les plans sont déduits phrase par phrase par Ollama, chaque clip est généré seul et le
montage enchaîne par fondus des images sans rapport. Le mode storyboard sépare la **narration** (ce que la voix dit) du
**storyboard** (ce qu'on voit, plan par plan, avec la continuité décidée), et travaille en trois passes : les images-clés
d'abord, relues sur une planche-contact, puis seulement les clips (la partie chère), puis le montage.

### Le format JSON

Exemple complet, en français et en anglais : `storyboards/flo-le-flocon.json` ; les autres storyboards du dossier sont à
l'ancien format (français seul), toujours accepté tel quel. Les clés :

| Clé | Rôle |
|---|---|
| `title`, `slug` | titre du Short ; `slug` = nom des dossiers (`/srv/ai/shorts/<slug>/`, `/srv/data/shorts/<slug>/`), déduit du titre s'il manque |
| `style`, `subject` | style (`styles/*.yaml`) et sujet récurrent, comme `--style`/`--subject` qui priment s'ils sont donnés |
| `narration` | le texte complet lu par la voix : texte simple (= français, ancien format) ou objet par langue `{"fr": "…", "en": "…"}`. Les langues de la narration complète sont les langues du Short ; `fr` est la langue principale si elle est là |
| `max_sec` | optionnel, 2 à 8 : durée maximale d'un clip, prime sur `video.frames` du style (`--max-sec` prime sur les deux). 6 = 145 images, mesuré sans débordement |
| `shots[]` | les plans, `id` = 1..n dans l'ordre ; `narration` = des phrases entières de la narration (texte simple ou objet par langue, comme la narration complète : chaque plan a toutes les langues du Short, et dans chaque langue les plans mis bout à bout redonnent le texte complet), dans l'ordre, sans trou ni chevauchement (vérifié) ; `visual` = ce qu'on voit, en anglais, sans le style ni le sujet (ajoutés par le pipeline) ; `camera` (optionnel, remplace `video.camera` du style) ; `continuity` = `cut`, `chain` ou `flf` ; `end_visual` obligatoire pour `flf` |
| `youtube` | `thumbnail_shot` (id du plan dont l'image-clé sert de miniature, commun à toutes les langues) et, à plat (ancien format, = français) ou par langue (`"fr": {…}, "en": {…}`) : `title`, `description`, `tags[]` → `meta.txt` et miniatures. Une langue sans bloc `youtube` reprend le titre du Short, sans description ni étiquettes |

La durée de chaque plan vient des horodatages mot à mot de Whisper : les mots de la narration du plan sont alignés sur
les mots reconnus (`difflib`, accents et apostrophes neutralisés, 97 % de mots retrouvés sur Flo), le plan commence au
premier mot de sa narration et finit au premier mot du plan suivant. Le nombre d'images d'un clip = durée du plan + 0,25 s,
arrondi au 4k+1 supérieur, plafonné par `max_sec`. Un plan plus long que le plafond est signalé sur la planche et dans le
journal ; au montage le clip est ralenti au plus de ×1,25 puis figé sur sa dernière image : mieux vaut découper le plan.

### Les trois modes de continuité

| `continuity` | Ce que fait le pipeline | Quand l'utiliser |
|---|---|---|
| `cut` | image Flux du plan → Wan 2.2 5B I2V ; coupe franche au montage, fondu de 0,25 s seulement si le plan précédent est aussi `cut` et que les deux images diffèrent nettement (écart moyen > 0,20) | par défaut : changement de lieu, d'échelle, de moment |
| `chain` | la dernière image du clip précédent (extraite par ffmpeg) sert d'image de départ ; l'image Flux du plan n'est qu'un aperçu sur la planche | plans qui se suivent dans la même scène, le sujet continue son mouvement ; jamais le plan 1, jamais plus de deux à la suite (vérifié). Écrire le `visual` comme une **continuation** du plan précédent : le modèle ne peut pas faire apparaître une composition nouvelle depuis une image qui ne la contient pas |
| `flf` | deux images Flux (début, `end_visual`) et la référence sujet → Wan 2.1 VACE 1.3B, 480×832 à 16 i/s, agrandi ensuite | une **transformation** de la même scène : le temps qui passe, la météo, un décor qui se remplit ou se vide. Pas pour un mouvement de caméra entre deux cadrages : VACE fige le début, fond vers la fin et fige (essai sur un push-in, `test-vace-plan3.png`). Sur une transformation (plan 8 de Flo, `test-vace-plan8.png`) il fait une vraie évolution continue, avec un saut dans la première demi-seconde |

Si `workflows/wan21_vace_flf.json` est absent, les plans `flf` sont rendus comme `chain` (comme `cut` pour le plan 1).

### Les trois passes

| Passe | Commande | Fait quoi | Produit |
|---|---|---|---|
| 1 | `bin/make_short.py --storyboard conte.json --keyframes` | voix, Whisper, alignement, une image Flux par plan (graine = `--seed` + id), une image de fin pour `flf` (graine + 500), une image « référence sujet », planche-contact numérotée (narration, durée, continuité, caméra, avertissements), ntfy « planche-contact prête » | `/srv/ai/input/<slug>/key01.png`, `key03_end.png`, `subject.png` ; `/srv/data/shorts/<slug>/keyframes.png` (à regarder par Samba) ; `shots.json` dans le dossier de travail |
| 1 bis | `… --keyframes --regen 3,8` | regénère seulement ces plans avec une autre graine (+ 10 000 par essai, compté dans `shots.json`), efface leurs clips et ceux des plans `chain` qui en dépendent, refait la planche. Le reste ne bouge pas (vérifié par somme md5) | idem |
| 2 | `… --render` [`--draft`] [`--steps N`] [`--max-sec 6`] [`--no-upscale`] | refuse s'il manque une image-clé ; un clip par plan selon sa continuité, **20 pas** par défaut (12 avec `--draft`), puis Real-ESRGAN x2 sur chaque clip (`clipNN_x2.mp4`, sauté avec `--draft`/`--no-upscale`) ; chaque clip présent est repris | `/srv/ai/shorts/<slug>/clipNN.mp4`, `clipNN_x2.mp4` |
| 3 | `… --assemble` | coupes franches au premier mot de chaque plan, fondu seulement entre deux `cut` très différents, sous-titres du style, miniatures, `meta.txt`, ntfy « Short prêt » | `/srv/data/shorts/<slug>/<slug>.mp4` + `.srt`, `thumbnail.png` (1080×1920), `thumbnail_1280x720.png` (image centrée sur fond flouté), `meta.txt` (titre, description, tags prêts pour YouTube Studio), `report.json` (temps par passe, `seconds_total` cumule les reprises) |

Les passes se combinent (`--render --assemble`) et se relancent : les fichiers présents sont réutilisés, supprimer un
`clipNN.mp4` pour le refaire. Changer la `narration` d'un plan dans le JSON réinitialise son état ; changer `visual` ne refait
pas l'image tant que `keyNN.png` existe (`--regen N`). Sans `--storyboard`, rien ne change dans `make_short.py`.

### Montage par langue : la voix commande (21 oct. 2026)

Un storyboard au nouveau format (narration par langue) ou `--lang <code>` passe au montage adaptatif ; l'ancien format sans
`--lang` garde le montage d'avant à l'image près (vérifié sur Pilou). `make_short.py --storyboard flo.json --assemble --lang en` :

1. voix de la langue (clé `voice` du style), Whisper dans cette langue, sous-titres : `voice.en.wav`, `words.en.json`,
   `subs.en.srt` dans le dossier de travail (le français garde `voice.wav`, `words.json`, `subs.srt`), refaits si le réglage
   de voix ou le texte change ;
2. les plans sont réalignés sur les mots de cette voix (`timing.en.json`) : chaque plan dure exactement le temps de sa phrase
   dans cette langue ; on ne touche jamais à la vitesse de la voix ;
3. chaque clip est ajusté à son plan (`seg_en/segNN.mp4`), avec une ligne de journal par plan :
   - plus long que la phrase : coupé ;
   - plus court : ralenti jusqu'à ×1,25, puis la dernière image est tenue avec un zoom lent (6 % sur la durée tenue) ;
   - s'il resterait plus de 2,5 s à tenir : le clip est d'abord prolongé par Wan 2.2 depuis sa dernière image
     (`clipNN_ext.mp4`, agrandi x2 comme le clip, gardé pour les fois suivantes) ; `--no-extend` s'en passe ;
4. sorties dans `/srv/data/shorts/<slug>/` : `<slug>.<lang>.mp4`, `<slug>.<lang>.srt`, `meta.<lang>.txt` (titre,
   description et étiquettes de cette langue) ; miniatures communes à toutes les langues (pas de texte dessus).

Mesures sur Flo, clips d'origine calés sur l'ancienne voix française (31 s) : anglais `conteuse-en` 48,7 s, montage 9 min dont
6 min 30 de prolongation Wan pour le plan 1 (phrase de 7,9 s pour un clip de 4 s ; 101 images, VRAM 11,5 Go) et 1 min 25
d'agrandissement ; les autres plans : ralenti ou ralenti + zoom de 0,1 à 1,7 s. Français `claire-fr` 36,0 s : 15 s, ralenti
×1,01 à ×1,18 seulement.

### Temps mesurés : le conte de Flo, deux fois (31 s de voix, style papier-decoupe, même sujet)

| | A, chaîne d'origine (6 plans par Ollama, 12 pas, sans agrandissement) | B, storyboard (9 plans, 20 pas, Real-ESRGAN x2) |
|---|---|---|
| Voix, Whisper, prompts ou alignement | 24 s | 17 s |
| Images Flux | 117 s (6) | 140 s (12 : 9 plans + 2 fins + référence) ; regen de 2 plans : 43 s |
| Clips Wan | 2 771 s | 2 876 s, dont VACE 415 s (89 images) ; 115 s (37 images) à 601 s (145 images) par clip Wan 2.2 |
| Agrandissement x2 | — | 596 s (30 à 120 s par clip, VRAM 2,6 Go) |
| Montage | 4 s | 9 s |
| **Total** | **49 min** | **61 min** : passe 1 = 2 min 42 s, passe 2 = 58 min, passe 3 = 9 s |
| VRAM de pointe | 11,9 Go | 11,9 Go |

Fichiers : `/srv/data/shorts/flo-A-ancienne-chaine.mp4`, `flo-B-storyboard.mp4`, dossier `flo-le-flocon/`. À 20 pas un clip
Wan 2.2 5B coûte 1,6 fois le temps de 12 pas ; un rendu `--draft` reviendrait à environ 35 min. Ce que le storyboard change :
les coupes tombent sur le premier mot de chaque plan au lieu du milieu des phrases ; les chaînes (1→2, 4→5→6) sont sans
couture ; plus de plans répétés par Ollama. Ses limites : un plan `chain` hérite de la composition du précédent, et une
image-clé ratée (fond orange du plan 3) se voit d'autant plus que la coupe est franche, d'où la relecture de la planche.

### Gabarit de prompt (conte + storyboard en une demande à Claude)

À coller tel quel, en remplaçant les crochets. Le conte sort en français et en anglais, plan par plan ; pour un Short en
français seul, supprimer les consignes anglaises et écrire `narration` en texte simple (ancien format).

```
Écris un conte pour enfants de 3 à 7 ans sur [THÈME], en français, 90 à 110 mots, phrases courtes (lu à voix haute en 30 à 35 s),
puis sa version anglaise, puis son storyboard pour un Short vertical 9:16. Réponds UNIQUEMENT par un objet JSON valide, sans texte
autour ni markdown, avec exactement ces clés :
- "title" (titre court, en français), "slug" (minuscules, chiffres, tirets, 40 caractères max), "style": "[papier-decoupe | cartoon-pastel | realiste]",
- "subject" : le personnage récurrent en anglais, 8 à 15 mots, apparence seulement, sans style ni décor,
- "narration" : {"fr": le conte complet en français, "en": le conte complet en anglais},
- "max_sec": 6,
- "shots" : 7 à 10 plans, dans l'ordre, chacun avec "id" (1, 2, 3…), "narration" ({"fr": …, "en": …}), "visual", "camera", "continuity", et "end_visual" seulement si continuity vaut "flf",
- "youtube" : "thumbnail_shot" (id du plan le plus parlant en plan large), puis "fr" et "en", chacun avec "title" (avec un emoji), "description" (2 ou 3 phrases puis une ligne de hashtags commençant par #shorts) et "tags" (5 à 8), écrits pour le public de cette langue.
La version anglaise :
- s'écrit comme un conte lu à voix haute à des enfants anglophones le soir, pas comme une traduction mot à mot : tournures naturelles, rythme doux, mots simples, les noms des personnages gardés ;
- suit le même découpage : pour chaque plan, "en" raconte le même moment que "fr", en phrases entières, et peut être un peu plus court ou plus long (le montage suit la voix de chaque langue).
Règles des plans :
- Dans chaque langue, les "narration" des plans, mises bout à bout dans l'ordre, redonnent exactement la narration complète de cette langue : des phrases entières, aucun mot oublié ni répété. Chaque plan couvre 2 à 6 s de lecture (6 à 18 mots).
- "visual" en anglais, 15 à 35 mots : cadrage (wide shot, medium shot, close-up), sujet, action, décor, lumière. Ne décris ni le style graphique ni l'apparence du personnage : ils sont ajoutés automatiquement. Pas de texte ni de lettres dans l'image.
- "camera" parmi : static camera, slow push in, slow pull back, slow pan left, slow pan right, slow tilt down, slow tilt up, slow drift left, slow drift right.
- "continuity" : "cut" par défaut (nouveau lieu, nouvelle échelle, nouveau moment). "chain" seulement si le plan continue la même scène juste après le précédent et peut être atteint depuis sa dernière image (écris alors "visual" comme la suite du plan précédent) ; jamais le plan 1, jamais plus de deux "chain" à la suite. "flf" seulement pour une transformation de la même scène (le temps qui passe, la météo, un décor qui se remplit ou se vide) : "end_visual" décrit l'image finale ; jamais pour un simple mouvement de caméra.
- Le plan 1 est un plan large qui pose le lieu ; le dernier plan est calme et conclusif.
```

## Shorts de la nuit (Grist + n8n)

Pour enchaîner plusieurs Shorts sans surveillance : une ligne par Short dans la table `Shorts` du document Grist du même nom
(`https://grist.lan.example.com/o/docs/GRIST_DOC_ID/Shorts`) avec `Titre`, `Script`, `Style` (liste), `Sujet
récurrent` et `Pas Wan` (optionnels), `Statut` = « à faire ». Le workflow n8n « Shorts de la nuit » (`n8n/shorts-de-la-nuit.json`,
actif) passe chaque nuit à 23 h, ou à la demande par « Test manuel » dans n8n : il prend les lignes « à faire » dans l'ordre de la
table, les envoie **une par une** au runner (un seul Short à la fois sur le GPU, compter 45 min chacun, donc 8 à 10 par nuit),
attend la fin de chacune par pas de 2 min, remplit `Statut` (« fait » ou « échec »), `Fichier`, `Minutes`, `Plans`, `VRAM (Go)`,
`Erreur`, `Fait le`, puis envoie une seule notification ntfy `journal` au matin avec le bilan et un clic vers la table. Table vide :
rien ne part. Un refus du runner (style inconnu, même titre déjà en cours) met la ligne en échec et passe à la suivante.
Si n8n ou le runner tombe pendant la nuit, le workflow d'erreur prévient et les lignes restent « en cours » : les remettre « à faire ».
Deux lignes de même titre donnent le même slug : la seconde réutilise les images et clips de la première (reprise), changer le titre.

**Avec un storyboard** (sans relecture depuis le 18 oct. 2026 au soir) : coller le JSON dans la colonne `Storyboard` (le titre, le
style et le sujet viennent du JSON ; `Style` et `Sujet récurrent` de la ligne priment s'ils sont remplis). Une ligne au `Statut` vide
ou « à faire » passe les trois passes d'un coup (planche, clips 20 pas + Real-ESRGAN x2, montage, compter 1 h), puis `Statut` « fait »
et `Fichier` = `/srv/data/shorts/<slug>/<slug>.mp4`, à côté de `thumbnail.png`, `thumbnail_1280x720.png` et `meta.txt` (prêt pour
YouTube Studio). Une ligne « planche prête » part en clips + montage, `Approuvé` coché ou non. Pas de notification par planche, un
seul bilan à la fin. **Garde-fou** : si une ligne est « en cours », l'exécution ne lance rien (30 Shorts ≈ 30 h débordent sur la nuit
suivante) ; après une panne, remettre cette ligne à vide pour débloquer. Pour revenir à la relecture : dans le nœud Code « Un Short
par item », `pass = 'keyframes'` au lieu de `'all'` et la condition `f.Approuve === true` pour `render` (version du commit 05aa071). Les
colonnes `Storyboard` et `Approuvé` ont été ajoutées par « Shorts : colonnes storyboard dans Grist » (`n8n/shorts-installer-storyboard.json`).
Depuis le **formulaire**, la notification « planche-contact prête » porte un bouton « Rendre » (workflow « Short : rendre un
storyboard », webhook `short-render?slug=…`) qui lance clips et montage sans passer par Grist ; en ligne de commande,
`--render --assemble`. Testé le 18 oct. 2026 sur une vraie ligne (Pilou : planche en 2 min 03, notifications « planche prête » et bilan reçues). Le même jour, les 30 lignes de la table ont reçu un storyboard (`storyboards/*.json`, slugs neufs pour ne pas reprendre les anciens rushes de `/srv/ai/shorts/`), écrit par un workflow n8n ponctuel et inactif, « Shorts : storyboards dans Grist (ponctuel) » (id `ShortsRemplirStoryboards`).

**Langues** (depuis le 21 oct. 2026) : colonne `Langues` (ex. `fr,en`), vide = comme avant ; un storyboard bilingue sans `Langues`
monte toutes ses langues. `Statut` « traduire » + `Langues` (ex. `en`) : seulement le montage dans ces langues, en réutilisant
images et clips existants (voix, Whisper, montage adaptatif, prolongation Wan si une phrase dépasse beaucoup son clip), puis
`Statut` « traduit » et `Fichier` = une ligne par langue. Le `Storyboard` de la ligne doit contenir la narration de ces langues.
`Statut` ne dit que l'état de fabrication ; la publication se suit par langue dans `Publié` (choix multiples `fr`, `en`, à cocher
quand la version est en ligne). Après une version anglaise, `YouTube en – titre`, `– description`, `– tags` sont remplis depuis le
bloc `youtube.en` du storyboard ; `Publier le (en)` est à la main. Colonnes ajoutées et 45 lignes « publié » passées en « fait » +
`Publié` = fr le 21 oct. 2026 par le workflow ponctuel « Shorts : publication par langue dans Grist » (`n8n/shorts-publie-langues.json`,
id `ShortsPublieLangues`, sauvegarde `~/grist-shorts-avant-publie-langues-20261021.grist`).

Le document et la table ont été créés par le workflow « Shorts : installer la table Grist » (`n8n/shorts-installer-grist.json`,
importé, inactif, à exécuter à la main) avec la credential Grist de n8n ; il ne crée rien si un document `Shorts` existe déjà.
Nouveau style : l'ajouter aux choix de la colonne `Style` (clic droit sur la colonne, « Options de colonne »).

## Jours EJP : pas de rendu GPU pendant la pointe (4 nov. 2026)

Le compteur EDF est en option EJP : 22 jours par saison (1er nov. → 31 mars), de **7 h à 1 h le lendemain**, le kWh coûte
plusieurs fois son prix. Un rendu occupe la RTX 4070 à 250-300 W pendant une heure par Short : les jours EJP, le runner
**attend la fin de la pointe** au lieu de rendre. Le reste de forge ne change pas (quelques dizaines de watts au repos).

- Avant chaque job de `POST /short`, le worker demande `GET http://ejp:8000/pointe` au service `ejp` (`/srv/stack/ejp`,
  même réseau `tools_default`, réglage `EJP_URL` dans `tools/compose.yaml`). Pointe en cours → le job passe en `status`
  **`waiting`** (champ `ejp` : jour, fin, depuis) et le worker revérifie toutes les 10 min (`EJP_POLL`) ; il repart **à 1 h**,
  puis enchaîne la file normalement. Un job déjà lancé n'est jamais interrompu (un Short commencé à 6 h 50 finit vers 8 h).
- n8n ne voit rien de spécial : « Shorts de la nuit », le formulaire et le bouton « Rendre » bouclent sur `GET /jobs/<id>` tant que
  le statut n'est ni `done` ni `failed`, donc ils attendent avec le runner. La ligne Grist reste « en cours » pendant l'attente :
  si une nuit déborde sur un jour EJP (rendu arrêté à 7 h, reprise à 1 h), l'exécution suivante de 23 h ne lance rien (garde-fou
  « en cours ») et la file reprend d'elle-même à 1 h ; les lignes non traitées partent la nuit d'après. Les publications YouTube
  de 10 h / 10 h 30 ne sont pas concernées (pas de GPU) ; elles envoient ce qui est « fait ».
- Une **notification ntfy** `journal` par pointe (pas une par Short) : « Jour EJP : rendus Shorts en attente ». Rien à faire.
- Forcer malgré tout : `{"ejp": false}` dans `POST /short` (ou `EJP_URL=""` pour désactiver le garde-fou). Service ejp
  injoignable → le runner rend quand même (le garde-fou n'est qu'une économie, pas une sécurité). `GET /health` montre `waiting`
  et la réponse `ejp` du moment ; `POST /tales` (contes par l'API, sans GPU) n'est pas concerné.
- Au redémarrage du conteneur, les jobs `queued`/`waiting` sont **remis en file** (avant, ils passaient en échec) ; seul le job
  `running` est perdu.

Test du 4 nov. 2026 : `state.json` d'ejp modifié pour déclarer le jour EJP, `POST /short` `{"slug": "flo-le-flocon", "pass": "lang",
"lang": "fr"}` → `waiting`, notification reçue, état restauré → rendu parti au contrôle suivant.

## Contes du jour par l'API Claude (31 oct. 2026)

Plus rien à coller : chaque soir à 20 h, le workflow n8n « Shorts : contes du jour (API Claude) » (`n8n/shorts-contes-du-jour.json`,
id `ShortsContesDuJour`, actif, ou « Test manuel ») écrit les contes de la nuit avec l'API Claude, puis « Shorts de la nuit » les rend à 23 h
et les workflows YouTube les publient le lendemain à 10 h et 10 h 30.

Chaîne : table Grist `Contes` (première ligne **Actif** cochée : `Thème`, `Nombre` de contes, `Modèle` et `Effort` facultatifs) → tous les
`Titre` et slugs de la table `Shorts` (liste des « déjà faits », construite automatiquement) → `POST shorts-runner:8000/tales`
→ `bin/contes_api.py` → une ligne `Shorts` par conte valide (Titre + Storyboard, Statut/Langues/Style vides) → ntfy « Contes du jour : n ajouté(s) »
(titres, rejets, tours, minutes, coût en $). Les JSON produits sont aussi rangés dans `/srv/data/shorts/contes/<date>/` (archive, pas la source :
la source est la cellule Storyboard de Grist ; les storyboards écrits à la main restent dans `storyboards/`).

`bin/contes_api.py --theme "Noël" --count 5 --out DIR [--exclude-file exclus.json] [--model claude-opus-5-5] [--effort high] [--rounds 2]` :
- gabarit `contes/prompt.md` (`{{N}}`, `{{THEME}}`, `{{EXCLUS}}`) : le prompt de David, à modifier là ;
- SDK `anthropic` (image du runner), modèle `claude-opus-5-5`, réflexion adaptative, **sortie structurée** (schéma JSON `{"contes": [...]}`
  imposé à l'API, donc jamais de JSON invalide), réponse en flux, `max_tokens` 64 000 (la réflexion compte dedans : 32 000 a coupé un lot de 5) ;
- vérifications = celles faites à la main : `storyboard.load` (plans bout à bout = narration, ids, continuity, flf…), français 90 à 110 mots,
  6 à 18 mots par plan, anglais 78 à 92 % du français plan par plan, visual 15 à 35 mots, subject 8 à 15 mots, caméra de la liste, slug neuf
  et unique, pas de « text/letters » dans les visuels, 5 à 8 tags, `#shorts` ;
- les écarts sont renvoyés au modèle (au plus 2 tours de correction, tout le lot est renvoyé à chaque tour) ; ce qui reste faux est **rejeté**
  (jamais mis dans Grist) et nommé dans le ntfy ;
- clé : `ANTHROPIC_API_KEY` dans `/srv/stack/shorts/.env`, chargé par `env_file` dans `tools/compose.yaml` (le runner la voit, pas n8n).

Mesures (31 oct. 2026) : lot de 2 contes, 3 tours, 4 min, 28 k tokens entrée / 30 k sortie, 0,71 $ ; compter 1 à 2 $ par lot de 5 à l'effort
`high`. Pour payer moins : `Effort` = `medium` ou `Modèle` = `claude-sonnet-5-5` dans la table `Contes` (sans toucher au code).

Dépannage : `GET shorts-runner:8000/jobs` (mode `tales`, `error`, `log_tail` = tours et écarts) ; relancer à la main = « Test manuel » du workflow,
ou `n8n execute --id=ShortsContesDuJour` ; `stop_reason=max_tokens` = réponse coupée (augmenter `max_tokens`) ; `refusal` = refus de l'API
(thème à reformuler). Un seul lot à la fois (409 sinon). Pas de GPU : le lot peut tourner pendant un rendu.
Installation de la table : workflow ponctuel `ShortsInstallerContes` (`n8n/shorts-installer-contes.json`, déjà exécuté).

## Publication YouTube (22 oct. 2026)

Workflow n8n « Shorts : publier en anglais sur YouTube » (`n8n/shorts-publier-en.json`, id `ShortsPublierEn`, actif, chaque
jour à 10 h, ou « Lancer à la main ») : il lit toute la table Grist et prend, dans l'ordre de la table, les lignes qui ont une
vidéo `.en.mp4` dans `Fichier`, un `YouTube en – titre`, et pas `en` dans `Publié`. Pour chacune : la vidéo est téléchargée
depuis le runner (`GET /file`), envoyée par le nœud YouTube (titre, description et tags anglais, langue `en`, « conçu pour les
enfants », catégorie Film et animation, publique, ou programmée à 16 h UTC le jour de `Publier le (en)` s'il est dans le futur),
`en` est ajouté à `Publié`, puis le `.srt` anglais est posé en sous-titres (`captions.insert`, un échec n'arrête rien). Bilan ntfy
`journal` avec les liens.

- **Quota** : hausse demandée le 22 oct. 2026 (formulaire d'audit, justificatifs dans `~/Desktop/audit-youtube/` du Mac).
  Le 23 oct., Google annonce un nouveau calcul (1 unité par appel, 100 par jour) ; réponse envoyée : 20 appels par jour visés,
  30 demandés par point d'accès. **Depuis le 23 oct., plus de plafond par passage** : tout ce qui attend part à 10 h.
- **Journal** : chaque appel (`videos.insert`, `captions.insert`) ajoute une ligne à la table Grist `JournalYouTube` (heure UTC,
  jour de quota en heure du Pacifique, résultat, code HTTP, raison et message de Google, réponse brute, id de vidéo, exécution
  n8n), à garder comme preuve (n8n efface ses exécutions après 7 jours). Un envoi de vidéo en échec arrête le lot et envoie une
  alerte ntfy `journal` en priorité haute (« YouTube : quota atteint » ou « envoi en échec ») ; le reste part au passage suivant.
  Table créée par le workflow ponctuel `ShortsInstallerJournalYT`.
- **Compte** : appli OAuth « Forge Shorts » (projet Google Cloud `VOTRE_PROJET_GCP`, en production, non validée : l'écran de
  consentement affiche « example.com », passer par « Paramètres avancés »). Pages exigées : `https://example.com/confidentialite`
  et `/conditions`. Credentials n8n : `YouTube` = chaîne anglaise, `YouTube FR` = chaîne française (vérifié par `n8n/shorts-quelle-chaine.json`). **Depuis le 23 oct., le français part aussi** :
  workflow `ShortsPublierFr` (même chaîne de nœuds, credential `YouTube FR`, chaque jour à 10 h 30), lignes avec `.fr.mp4` dans
  `Fichier`, `YouTube – titre` rempli et pas `fr` dans `Publié` ; `Publier le` pour la programmation. « Shorts de la nuit »
  remplit `YT_Titre`, `YT_Description`, `YT_Tags` depuis `youtube.fr` du storyboard s'ils sont vides. Plus de publication à la main.
- **Publié à la main** : cocher la langue dans `Publié` tout de suite, sinon le workflow l'envoie une seconde fois (arrivé le
  22 oct. au « Vieux phare »). Pour rattraper à la main sans se croiser avec l'API, partir du bas de la table.
- Régénérer le workflow : `~/voix-essais/n8n_youtube.py <id credential YouTube> [plafond par passage, 0 = aucun] [en|fr]` (fr : `CRED_YOUTUBE_FR`) sur forge, puis import et
  `publish:workflow` comme plus haut.

## Modèles (tous dans `/srv/ai/models`, SHA-256 vérifiés)

| Fichier | Dépôt | Taille | Licence |
|---|---|---|---|
| `diffusion_models/flux1-schnell-Q8_0.gguf` | city96/FLUX.1-schnell-gguf | 12,7 Go | Apache 2.0 |
| `diffusion_models/Wan2.2-TI2V-5B-Q8_0.gguf` | QuantStack/Wan2.2-TI2V-5B-GGUF | 5,4 Go | Apache 2.0 |
| `text_encoders/t5xxl_fp8_e4m3fn.safetensors`, `clip_l.safetensors` | comfyanonymous/flux_text_encoders | 4,9 + 0,25 Go | Apache 2.0 |
| `text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors` | Comfy-Org/Wan_2.2_ComfyUI_Repackaged | 6,7 Go | Apache 2.0 |
| `vae/ae.safetensors` (Flux) | Comfy-Org/Lumina_Image_2.0_Repackaged (copie identique de BFL) | 0,34 Go | Apache 2.0 |
| `vae/wan2.2_vae.safetensors` | Comfy-Org/Wan_2.2_ComfyUI_Repackaged | 1,4 Go | Apache 2.0 |
| `diffusion_models/wan2.1_vace_1.3B_fp16.safetensors` (plans `flf`) | Comfy-Org/Wan_2.1_ComfyUI_repackaged | 4,3 Go | Apache 2.0 |
| `vae/wan_2.1_vae.safetensors` (obligatoire avec VACE, le VAE 2.2 est incompatible) | Comfy-Org/Wan_2.1_ComfyUI_repackaged | 0,25 Go | Apache 2.0 |
| `qwen-tts/Qwen3-TTS-12Hz-1.7B-VoiceDesign` (création de voix) | Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign | 4,3 Go | Apache 2.0 |
| `qwen-tts/Qwen3-TTS-12Hz-0.6B-Base` (lecture avec une voix figée) | Qwen/Qwen3-TTS-12Hz-0.6B-Base | 2,4 Go | Apache 2.0 |
| `upscale_models/RealESRGAN_x2plus.pth` | github.com/xinntao/Real-ESRGAN, release v0.2.1 (pas de SHA publiée ; relevée au téléchargement : `49fafd45f8fd7aa8d31ab2a22d14d91b536c34494a5cfe31eb5d89c2fa266abb`) | 67 Mo | BSD-3-Clause |

Voix : Kokoro 82M (Apache 2.0, `ff_siwis` par défaut) et Qwen3-TTS (Apache 2.0, voix figées `claire-fr`, `conteuse-en`). Sous-titres : faster-whisper large-v3-turbo (MIT) sur CPU. Prompts : Ollama gemma3:4b
(licence Gemma : usage commercial autorisé sous conditions ; ne sert qu'à écrire des prompts, aucun contenu Gemma ne sort dans la vidéo).
Nœuds ComfyUI : ComfyUI-GGUF (city96, Apache 2.0) + patch local, ComfyUI-VideoHelperSuite.

## Temps et VRAM mesurés (RTX 4070 12 Go)

| Étape | Temps | VRAM de pointe |
|---|---|---|
| Voix Kokoro, 100 mots | 8 s (≈ 3,3 mots/s, 30 s de parole) | — |
| Voix Qwen figée (Base 0.6B), conte de 100 mots | ≈ 25 s, chargement compris | 2,1 Go (rendue après) |
| Montage d'une langue sur des clips existants | 15 à 65 s ; + 6 min environ par plan à prolonger par Wan | 11,5 Go pendant une prolongation |
| Whisper large-v3-turbo (CPU), 30 s | 6 s | — |
| Prompts Ollama, 6 plans | 4 à 6 s | ~4 Go (libérée après 5 min) |
| Image Flux schnell 768×1344, 4 pas | 12 à 14 s (40 s au premier chargement) | 11,0 Go |
| Clip Wan 2.2 5B I2V 704×1280, 24 i/s, 12 pas, 3,5 à 6 s | 240 à 365 s | 11,8 Go |
| Même clip à 20 pas | 380 s (qualité proche, un peu moins de grain) | 11,8 Go |
| Montage, 30 s | 5 s en nvenc (≈ 40 s en libx264) | — |
| **Short de 100 mots (6 plans)** | **≈ 35 min** | **11,8 Go** |
| **Short de 115 mots (8 plans), chaque style** | **42 à 44 min** (le style ne change pas le temps ; `video.frames` 121 au lieu de 145 gagne 2 min) | **11,9 Go** |
| Clip Wan 2.2 5B à 20 pas (mode storyboard) | 115 s (37 images) à 601 s (145 images), ≈ 1,6 × le temps de 12 pas | 11,9 Go |
| Clip Wan 2.1 VACE 1.3B, 480×832, 89 images, 20 pas | 415 s | 11,7 Go |
| Real-ESRGAN x2 sur un clip 704×1280 | 30 à 120 s (≈ 0,8 s par image) | 2,6 Go |
| Planche-contact (9 plans, 12 images Flux) | 2 min 42 s | 11,3 Go |
| **Short storyboard de 31 s (9 plans, 20 pas, x2)** | **61 min** (dont 58 de passe 2) | **11,9 Go** |

ComfyUI 0.39 (PyTorch 2.14, cu126) déborde en RAM par offload partiel quand il le faut : pas d'OOM observé avec Q8 + fp8.

## Ce qui marche, ce qui est faible

Marche : chaîne entièrement locale et sans surveillance (deux Shorts complets, puis un troisième par le formulaire n8n) ;
sous-titres synchronisés mot à mot ; reprise après interruption ; nvenc dans le conteneur du runner.

Faible :
- 704p remonté en 1080p : image un peu douce ; 12 pas laissent du grain sur l'eau et les embruns.
- Mouvements de caméra timides, artefacts sur les vagues qui déferlent (éviter « crashing waves » dans les prompts).
- Voix `ff_siwis` plate (encore celle des styles `cartoon-pastel` et `realiste` en français) ; pas de musique.
- Ollama reçoit la liste des scènes déjà écrites, ce qui limite les répétitions, mais gemma3:4b en refait encore une de temps
  en temps ; les prompts relus à la main restent meilleurs.
- ffmpeg 7.1 (Debian, runner) exige `fps=` après `setpts` pour xfade ; ffmpeg 8 (hôte) non. assemble.sh le fait pour les deux.
- Mode storyboard : `chain` ne peut pas introduire une composition absente de l'image précédente ; VACE 1.3B ne fait pas de
  mouvement de caméra entre deux cadrages et quitte vite l'image de début ; mélanger `concat` et `xfade` dans un même graphe
  ffmpeg exige `settb=AVTB` sur chaque branche (fait dans `storyboard.montage`).

## Idées pour la suite

- Un plan « établissant » imposé en ouverture ; `--model gemma3:12b` pour des scènes mieux variées.
- LoRA de style (voir « Piste LoRA »), musique libre (CC0/Pixabay) mixée à −18 dB sous la voix.
- Voix Qwen en français pour `cartoon-pastel` et `realiste` ; Chatterbox si un enregistrement consenti arrive.
- Envoi YouTube du français et file nocturne de 4 à 5 contes bilingues, quand la hausse de quota sera accordée.
- Wan 2.2 14B en GGUF Q4 si l'on accepte 2 à 3× le temps ; ou 720×1280 à 20 pas pour les Shorts « finaux ».
- OpenMontage (étape 6 de la mission) : non évalué, voir « Laissé pour plus tard ».
- Storyboard : ancrer VACE sur deux images de début au lieu d'une (masque) pour supprimer le saut initial ; un `--regen`
  depuis la table Grist (colonne « À refaire ») ; agrandir aussi l'image-clé de la miniature ; `--draft` pour relire les
  mouvements avant le rendu final.

## À faire à la main

- Créer `/srv/stack/shorts/.env` avec `NTFY_TOKEN=` (jeton ntfy) pour la notification de `make_short.py` lancé en ligne de commande
  (le workflow n8n notifie déjà via sa credential « Header Auth account »).
- Publier en français sur YouTube depuis le Mac (`/srv/data/shorts/` par Samba), puis cocher `fr` dans `Publié` ;
  l'anglais part tout seul (voir « Publication YouTube »).
- Relire `plans.json` avant un Short « final » et corriger les prompts.
- Regarder chaque Short fini (`/srv/data/shorts/<slug>/`) avant de le publier ; la planche `keyframes.png` est à côté.

## Laissé pour plus tard

- OpenMontage (étape 6) : pas essayé, la chaîne maison suffit pour l'instant.
- Musique ; LoRA de style ; clonage de voix (Chatterbox) faute d'enregistrement consenti.
- Mettre à jour PyTorch vers cu130 dans l'image ComfyUI (avertissement au démarrage, sans effet).
- Le ComfyUI-GGUF patché localement : à retirer quand l'upstream gère `input_act`.

### Contes écrits sur le Mac (forfait) au lieu de l'API (1er nov. 2026)

Depuis le 1er nov. 2026, les contes du soir sont écrits par défaut par la tâche planifiée « Contes du soir » de l'app Claude sur
le Mac de David (19 h 30, forfait Claude, pas de crédits API) : elle lit le thème, le prompt et les héros déjà faits sur le site
contes, écrit les contes, les fait vérifier (`POST /check`, mêmes règles que `contes_api.check`) et les importe (`POST /import`) ;
n8n (`ShortsContesImporter`, webhook `contes-importer`) ajoute les lignes Grist et envoie le bilan ntfy. Le lot API de 20 h
(`ShortsContesDuJour`) ne part que si la page contes est réglée sur « forge + API » ; le bouton « Lancer un lot maintenant »
reste le secours par l'API. Détails : `contes/README.md`.

## Dépôt pour l'outil de publication (9 nov. 2026)

À la fin de chaque montage en mode storyboard (une fois par langue), `make_short.py` appelle `bin/depot.py` : le Short fini est
copié dans `/srv/data/publier/contes-<langue>/` (`<slug>.mp4`, `<slug>.srt`, `<slug>.jpg`) et sa fiche `<slug>.json` (titre,
description, tags du bloc `youtube` de la langue) est écrite en dernier. C'est le contrat de dépôt de la stack `publier`
(`https://publier.lan.example.com`, voir `publier/README.md`), qui lit ce dossier et ne déclenche jamais de rendu.

- Le pipeline ne sait rien de la publication : il dépose, c'est tout. Un échec du dépôt est journalisé et n'arrête pas le rendu.
- `--no-depot` : ne pas déposer (essais à la main, brouillons). Le mode sans storyboard ne dépose rien (pas de bloc `youtube`).
- Un Short déjà rangé dans `publie/` n'est pas redéposé ; un nouveau montage d'un Short pas encore publié remplace le dépôt.
- Variables : `SHORTS_DEPOT` (défaut `/srv/data/publier`), `SHORTS_DEPOT_PREFIX` (défaut `contes`). Si le dossier racine n'est pas
  monté, rien n'est déposé. Volume ajouté au service `shorts-runner` dans `tools/compose.yaml`.
- Tant que les workflows `ShortsPublierEn` / `ShortsPublierFr` publient depuis Grist, les dépôts s'accumulent « en attente » dans
  les projets `contes-fr` / `contes-en` de publier (en pause, envoi réel coupé). À la bascule, marquer publiés ceux déjà envoyés.
- Sauvegardes : `~/sauvegardes-shorts/make_short.py.avant-depot-20261109`, `tools-compose.yaml.avant-depot-20261109`.
