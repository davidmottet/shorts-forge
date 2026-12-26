# La démarche

Comment le projet est passé, en onze semaines, d'une première image générée à 315 Shorts publiés en deux langues,
puis à l'arrêt. Les étapes sont dans l'ordre où elles ont été faites, avec ce qui a marché, ce qui a été abandonné
et les incidents. Le détail technique de chaque brique est dans [shorts/README.md](../shorts/README.md).

Tout a été construit en binôme avec Claude Code, une étape à la fois : annoncer, exécuter, montrer, vérifier,
consigner dans un journal. Deux règles n'ont pas bougé : aucun secret dans le dépôt ni dans la conversation, et
uniquement des modèles dont la licence autorise l'usage commercial.

## 1. Le socle : du texte à la vidéo (12 et 13 octobre)

Point de départ : un serveur maison qui faisait déjà tourner ComfyUI, Kokoro (voix) et Whisper (transcription)
derrière un proxy HTTPS interne.

- **Modèles.** Flux.1-schnell pour les images, Wan 2.2 TI2V-5B pour la vidéo, tous deux en GGUF Q8 pour tenir dans
  12 Go. Avant chaque téléchargement : nom, dépôt, taille, licence, somme SHA-256 vérifiée. ComfyUI-GGUF a dû être
  corrigé localement pour ComfyUI 0.39 (`shorts/patches/`).
- **Premier Short à la main**, puis `bin/make_short.py` : une commande qui enchaîne voix, sous-titres, découpage en
  plans, prompts (écrits par un petit modèle local via Ollama), images, clips et montage, et qui reprend là où elle
  s'est arrêtée grâce aux fichiers déjà produits.
- **Le runner.** Un service FastAPI qui met les demandes en file et n'en traite qu'une à la fois : le GPU ne peut
  pas faire deux Shorts en parallèle. C'est lui que n8n appelle.
- **Premier workflow n8n** : un formulaire (titre, script) → runner → notification sur le téléphone.

Mesure de référence : 35 à 45 minutes pour un Short de 30 s, dont plus de 90 % dans les clips vidéo.

## 2. Les styles et la file de nuit (13 octobre)

- **Styles.** Un fichier YAML par style (`shorts/styles/`) pilote tout : suffixes de prompt, négatif, tailles, pas,
  police et couleurs des sous-titres. Trois styles livrés ; `papier-decoupe` est devenu celui des contes, parce
  qu'il reste lisible sur un petit écran et qu'il pardonne les défauts de la vidéo générée.
- **Shorts de la nuit.** Une table Grist sert de file d'attente : une ligne par Short, un statut, et un workflow
  qui passe à 23 h, traite les lignes une par une et envoie un seul bilan au matin.

Faiblesse constatée à ce stade : les plans, déduits phrase par phrase, se répètent et s'enchaînent sans logique.

## 3. Le mode storyboard (18 octobre)

Le changement qui a fait la qualité. On sépare la **narration** (ce que dit la voix) du **storyboard** (ce qu'on
voit, plan par plan), et on décide la continuité à l'avance : `cut` (nouvelle image), `chain` (le plan repart de la
dernière image du précédent), `flf` (une image de début et une image de fin, rendues par Wan 2.1 VACE).

Le rendu se fait en trois passes : les images-clés d'abord, réunies sur une planche-contact qu'on relit en deux
minutes, puis seulement les clips (la partie chère), puis le montage. La durée de chaque plan vient des mots
horodatés par Whisper, donc les coupes tombent sur le premier mot de chaque plan.

Ce qui a été appris :

- VACE est bon pour une transformation de scène (le temps qui passe, un décor qui se remplit) et mauvais pour un
  mouvement de caméra entre deux cadrages : il fige, fond, fige.
- Un plan `chain` ne peut pas faire apparaître une composition absente de l'image précédente : il faut l'écrire
  comme une continuation.
- Vingt pas au lieu de douze et un agrandissement Real-ESRGAN x2 donnent une image nettement plus propre, pour une
  heure de rendu au lieu de quarante-cinq minutes.

Le même soir, les trente lignes de la table ont reçu un storyboard, et la relecture de la planche a été retirée du
circuit de nuit : trente Shorts ont été rendus d'une traite en une trentaine d'heures.

## 4. Premier incident, première parade (20 octobre)

Quatre Shorts ont échoué en douze minutes sur une coupure du DNS de la maison. Le client ComfyUI réessaie désormais
pendant une dizaine de minutes avant d'abandonner. Leçon générale : sur une chaîne qui tourne la nuit, chaque appel
réseau doit survivre à une coupure courte.

## 5. La voix et la deuxième langue (21 et 22 octobre)

- **Une voix par langue.** Kokoro, sur CPU, restait plat en français. Qwen3-TTS permet de décrire une voix, de la
  figer (un extrait et une graine la rendent reproductible à l'octet) et de la relire ensuite avec un petit modèle.
  Deux voix ont été retenues à l'écoute. Le service se termine quand il est au repos : c'est le seul moyen de rendre
  toute la mémoire vidéo.
- **Clonage refusé.** L'idée de reprendre la voix d'un doublage existant a été écartée : pas de clonage sans
  enregistrement consenti.
- **L'anglais sur les mêmes clips.** Plutôt que de regénérer la vidéo, le montage devient adaptatif : chaque plan
  est coupé, ralenti (au plus ×1,25), tenu avec un zoom lent, ou prolongé par Wan quand la phrase anglaise dépasse
  beaucoup le clip. La vitesse de la voix ne change jamais. Une version anglaise coûte de 15 secondes à une dizaine
  de minutes, au lieu d'une heure.
- La version anglaise n'est pas une traduction mot à mot : elle est écrite comme un conte lu à des enfants
  anglophones, sur le même découpage.

## 6. La publication automatique (22 au 24 octobre)

Deux workflows n8n, un par chaîne et par langue, passent le matin : vidéo, titre, description, tags, puis
sous-titres. Ils sont produits par un générateur (`shorts/n8n/generateurs/n8n_youtube.py`) pour rester identiques.

- **Quota.** L'API YouTube impose un quota quotidien ; une hausse a été demandée, avec un journal de chaque appel
  tenu dans une table Grist pour servir de preuve (n8n efface ses exécutions au bout d'une semaine).
- **Doublon.** Un Short publié à la main sans être coché dans la table a été envoyé une seconde fois. Depuis, plus
  aucune publication à la main : la table est la seule source de vérité.
- **Fausse panne.** Les Shorts finis à 6 h ne partent qu'à 10 h ; l'attente a d'abord été prise pour une panne.
  Un horaire qui n'est écrit nulle part finit par surprendre.
- **Bilan faux.** Un nœud qui s'exécutait une fois par ligne annonçait « 25 faits » pour 5. Corrigé par
  `executeOnce`.

## 7. Écrire les contes sans personne (27 au 31 octobre)

Au début, les contes et leurs storyboards étaient demandés à Claude en collant chaque jour le même long prompt, puis
vérifiés et versés dans Grist à la main. Trois automatisations successives :

1. **Un générateur de fichiers et un workflow jetable par fournée**, pour ne plus rien coller dans Grist.
2. **L'API** (`shorts/bin/contes_api.py`) : sortie structurée imposée par un schéma JSON, puis les mêmes contrôles
   qu'à la main, exécutés par du code. Les écarts sont renvoyés au modèle pour deux tours de correction au plus ; ce
   qui reste faux est rejeté et nommé dans la notification. Un contrôle des prénoms a été ajouté après qu'un héros a
   été réutilisé.
3. **Un site de pilotage** (`contes/`) : thème, nombre de contes, pause, édition du prompt avec sauvegardes, essai
   d'un conte sans rien écrire dans Grist.

Incident du 31 octobre : n8n a été redémarré pendant le rendu de nuit, et l'exécution en cours a été perdue. Règle
depuis : ne jamais redémarrer n8n entre 23 h et la fin des rendus, ni pendant la publication du matin.

## 8. Du crédit API au forfait (1er novembre)

L'écriture par l'API coûtait de 0,7 à 1,5 $ par lot. Elle a été remplacée par une tâche planifiée de l'application
Claude sur un Mac (`mac/contes-du-soir/SKILL.md`) : la tâche lit les réglages et les héros déjà faits sur le site,
écrit les contes, les soumet au vérificateur en boucle, puis les importe. Le site refait la vérification de son
côté : on ne fait pas confiance à l'appelant. L'API est restée en secours, derrière un bouton.

## 9. Les garde-fous de l'exploitation (novembre)

- **Tarif de pointe.** Certains jours, l'électricité coûte plusieurs fois son prix entre 7 h et 1 h. Le runner
  interroge un petit service qui connaît ces jours et attend la fin de la pointe avant de lancer un rendu.
- **Une ligne « en cours » bloque la file** : après une panne, rien ne repart tant qu'on n'a pas regardé.
- **Une page par projet** sur le site des contes : un lot du soir devient un projet qu'on suit de l'écriture à la
  publication, où l'on peut garder ou jeter un conte avant son rendu.
- **Dépôt pour la publication.** Le pipeline dépose chaque Short fini dans un dossier, avec sa fiche ; un outil
  de publication séparé devait prendre le relais des workflows YouTube. La bascule n'a pas été faite.

## 10. L'arrêt (26 décembre)

La chaîne a tourné seule pendant près de deux mois. Elle a été arrêtée sans rien supprimer : la tâche planifiée est
en pause et les quatre workflows planifiés sont dépubliés. À l'arrêt, la table comptait 320 lignes, dont 315 publiées
dans les deux langues ; les cinq contes du dernier soir n'ont pas été rendus.

## Ce qui n'a jamais été fait

- La musique (une piste libre mixée sous la voix).
- Un LoRA de style, pour une identité visuelle plus stable qu'un suffixe de prompt. La contrainte de licence
  imposait de l'entraîner soi-même sur Flux.1-schnell.
- OpenMontage, prévu à l'origine, jamais essayé : la chaîne maison suffisait.
- Le remplacement des workflows YouTube par l'outil de publication.
