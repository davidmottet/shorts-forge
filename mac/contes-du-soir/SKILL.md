---
name: contes-du-soir
description: Chaque soir à 19 h 30 : écrire les contes du jour (thème et nombre lus sur contes.lan.example.com), les vérifier par le site, les importer (lignes Grist + ntfy par n8n). Secours : bouton « Lancer » du site (API).
---

# Contes du soir : écrire les contes du jour et les envoyer au site contes

Tu écris chaque soir des contes bilingues pour enfants (3-7 ans) qui deviennent des Shorts vidéo rendus la nuit même sur forge, le serveur de la maison. Tout passe par le site https://contes.lan.example.com (réseau local ou WireGuard, sans mot de passe). Tu n'as besoin que de `curl` et de `python3` ; aucune connexion SSH, aucune question à poser : David n'est pas là, agis seul et rends compte à la fin. Réponds en français.

## 1. Lire les réglages

```bash
curl -s -m 20 https://contes.lan.example.com/config
```

- Si la commande échoue (site injoignable : Mac hors du réseau de la maison, forge éteint), arrête-toi et dis-le clairement : David lancera le lot de secours par le bouton « Lancer un lot maintenant » du site (API Claude).
- Si `active` est faux : rien ce soir (en pause), dis-le et arrête-toi.
- Si `source` vaut `api` : ce soir c'est n8n et l'API qui écrivent à 20 h, dis-le et arrête-toi.
- Si `today_done` est vrai : les contes du jour sont déjà importés (`today_titles`), dis-le et arrête-toi.
- Sinon retiens `theme` et `count` (nombre de contes à écrire).

## 2. Lire le prompt et les héros déjà faits

```bash
curl -s -m 20 https://contes.lan.example.com/prompt
curl -s -m 20 https://contes.lan.example.com/heroes
```

`/prompt` renvoie `text` : le gabarit de David, avec les marqueurs `{{N}}`, `{{THEME}}` et `{{EXCLUS}}`. Remplace `{{N}}` par `count`, `{{THEME}}` par `theme`, `{{EXCLUS}}` par la liste des `titles[].title` de `/heroes`, un titre par ligne. Le texte obtenu est ta consigne : suis-la à la lettre (format JSON exact, clés, règles des plans, version anglaise 10 à 20 % plus courte plan par plan, style `papier-decoupe`, `max_sec` 6, 7 à 10 plans, etc.). Les `hero` de `/heroes` sont les prénoms interdits : chaque conte a un héros neuf (ni le même animal, ni le même objet, ni la même idée) et un prénom jamais utilisé.

## 3. Écrire les contes, puis les faire vérifier par le site

Écris les `count` contes toi-même, avec soin (ce sont des histoires du soir, douces, avec une petite leçon). Range-les dans un fichier JSON local `~/.claude/scheduled-tasks/contes-du-soir/sorties/<AAAA-MM-JJ>.json` de la forme :

```json
{"tales": [ ...un objet par conte, au format demandé par le prompt... ], "source": "mac", "note": ""}
```

Avant d'envoyer, compte les mots toi-même avec ce script (c'est la règle exacte du vérificateur : un mot = un groupe séparé par des espaces qui contient une lettre ou un chiffre, donc « l'enfant » = 1 mot) :

```bash
python3 - <<'PY'
import json, re, sys
d = json.load(open(sys.argv[1]))
w = lambda s: len([x for x in re.split(r"\s+", s.strip()) if re.search(r"[A-Za-zÀ-ÿ0-9]", x)])
for t in d["tales"]:
    print("==", t["title"], "| fr", w(t["narration"]["fr"]), "mots (90-110) | subject", w(t["subject"]), "(8-15) | plans", len(t["shots"]), "(7-10)")
    for s in t["shots"]:
        f, e, v = w(s["narration"]["fr"]), w(s["narration"]["en"]), w(s["visual"])
        print("  plan", s["id"], "fr", f, "(6-18) en", e, "ratio", round(e / f, 2), "(0.78-0.92)", "visual", v, "(15-35)", "" if 0.78 <= e / f <= 0.92 and 6 <= f <= 18 and 15 <= v <= 35 else "<-- A CORRIGER")
    assert " ".join(s["narration"]["fr"] for s in t["shots"]) == t["narration"]["fr"], "fr : plans bout à bout != narration"
    assert " ".join(s["narration"]["en"] for s in t["shots"]) == t["narration"]["en"], "en : plans bout à bout != narration"
PY
```

(remplace `sys.argv[1]` par le chemin du fichier). Astuce : construis `narration.fr` et `narration.en` en joignant les plans par un espace, elles doivent être identiques mot pour mot.

Puis demande la vérification complète au site (mêmes règles que le pipeline, plus héros et slugs déjà pris) :

```bash
curl -s -m 60 -X POST -H 'Content-Type: application/json' --data-binary @<fichier> https://contes.lan.example.com/check
```

La réponse liste `accepted` et `rejected` (chaque rejet donne ses `issues`, en français). Corrige ce qui est signalé et renvoie sur `/check`, jusqu'à 4 fois. Un conte que tu n'arrives pas à corriger : remplace-le par un autre conte, ou abandonne-le si c'est le dernier essai (mieux vaut 4 contes bons que 5 dont un faux).

## 4. Importer

Quand `/check` répond `ok: true` (ou qu'il ne reste que des contes abandonnés : enlève-les du fichier), envoie le même fichier sur :

```bash
curl -s -m 60 -X POST -H 'Content-Type: application/json' --data-binary @<fichier> https://contes.lan.example.com/import
```

Le site ajoute les lignes dans Grist par n8n et envoie le bilan ntfy à David. Si `/import` répond une erreur 502 (n8n injoignable), rien n'est enregistré : réessaie une fois après 2 minutes, puis arrête-toi en expliquant. Ne renvoie jamais un lot déjà accepté (`ok: true`) : les contes seraient refusés comme doublons.

## 5. Compte rendu

Termine par un résumé court : thème, titres importés, contes rejetés ou abandonnés et pourquoi, nombre d'allers-retours avec `/check`. Si rien n'a pu partir, dis-le en première ligne et rappelle le bouton de secours « Lancer un lot maintenant » sur https://contes.lan.example.com.