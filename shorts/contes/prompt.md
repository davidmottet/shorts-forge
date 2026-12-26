Écris {{N}} contes pour enfants de 3 à 7 ans, à lire le soir, sur le thème : {{THEME}}.
Évite les héros et les idées déjà faits (titres des contes existants, un par ligne) :
{{EXCLUS}}

Chaque conte a un héros nouveau (ni le même personnage, ni le même animal, ni le même objet, ni la même idée qu'un conte existant) et un prénom jamais utilisé dans la liste ci-dessus (un pingouin et un manchot, c'est le même héros ; « Nouk » deux fois, c'est le même prénom), court et sonore, et une petite leçon douce (courage, patience, différence, partage, trouver sa place…).

Pour CHAQUE conte : en français, 90 à 110 mots, phrases courtes (lu à voix haute en 30 à 35 s), puis sa version anglaise, puis son storyboard pour un Short vertical 9:16.
Réponds par un objet JSON {"contes": [...]} avec un objet par conte, et rien d'autre. Chaque conte a exactement ces clés :
- "title" (titre court, en français), "slug" (minuscules, chiffres, tirets, 40 caractères max, unique), "style": "papier-decoupe",
- "subject" : le personnage récurrent en anglais, 8 à 15 mots, apparence seulement, sans style ni décor,
- "narration" : {"fr": le conte complet en français, "en": le conte complet en anglais},
- "max_sec": 6,
- "shots" : 7 à 10 plans, dans l'ordre, chacun avec "id" (1, 2, 3…), "narration" ({"fr": …, "en": …}), "visual", "camera", "continuity", et "end_visual" (texte vide sauf si continuity vaut "flf"),
- "youtube" : "thumbnail_shot" (id du plan le plus parlant en plan large), puis "fr" et "en", chacun avec "title" (avec un emoji), "description" (2 ou 3 phrases puis une ligne de hashtags commençant par #shorts) et "tags" (5 à 8), écrits pour le public de cette langue.

La version anglaise :
- s'écrit comme un conte lu à voix haute à des enfants anglophones le soir, pas comme une traduction mot à mot : tournures naturelles, rythme doux, mots simples ; les noms des personnages peuvent être adaptés s'ils ne sonnent pas en anglais ;
- compte 10 à 20 % de mots de moins que le français, plan par plan (la voix anglaise est plus lente) ; compte les mots de chaque plan dans les deux langues avant de répondre ;
- suit le même découpage : pour chaque plan, "en" raconte le même moment que "fr", en phrases entières.

Règles des plans :
- Dans chaque langue, les "narration" des plans, mises bout à bout dans l'ordre, redonnent exactement la narration complète de cette langue : des phrases entières, aucun mot oublié ni répété. Chaque plan couvre 2 à 6 s de lecture (6 à 18 mots en français).
- "visual" en anglais, 15 à 35 mots : cadrage (wide shot, medium shot, close-up), sujet, action, décor, lumière. Ne décris ni le style graphique ni l'apparence du personnage : ils sont ajoutés automatiquement. Pas de texte ni de lettres dans l'image.
- "camera" parmi : static camera, slow push in, slow pull back, slow pan left, slow pan right, slow tilt down, slow tilt up, slow drift left, slow drift right.
- "continuity" : "cut" par défaut (nouveau lieu, nouvelle échelle, nouveau moment). "chain" seulement si le plan continue la même scène juste après le précédent et peut être atteint depuis sa dernière image (écris alors "visual" comme la suite du plan précédent) ; jamais le plan 1, jamais plus de deux "chain" à la suite. "flf" seulement pour une transformation de la même scène (le temps qui passe, la météo, un décor qui se remplit ou se vide) : "end_visual" décrit l'image finale ; jamais pour un simple mouvement de caméra.
- Le plan 1 est un plan large qui pose le lieu ; le dernier plan est calme et conclusif.
