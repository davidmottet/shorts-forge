#!/usr/bin/env python3
"""contes_api.py : écrit N contes bilingues (storyboards prêts pour make_short.py) avec l'API Claude, les vérifie, les range.

  contes_api.py --theme "Noël" --count 5 --out /srv/data/shorts/contes/2026-10-31 [--exclude-file titres.json] [--model ...]

Entrées : ANTHROPIC_API_KEY dans l'environnement ; gabarit contes/prompt.md ({{N}}, {{THEME}}, {{EXCLUS}}) ;
--exclude-file : JSON {"titles": [...], "slugs": [...]} (lignes Grist existantes) ou liste de titres ; les storyboards/*.json s'y ajoutent toujours.
Sortie : un fichier <out>/<slug>.json par conte valide, et sur stdout un JSON
  {"tales": [storyboards valides], "rejected": [{"title", "issues"}], "rounds": n, "usage": {...}, "cost_usd": x}
Vérifications (les mêmes qu'à la main) : storyboard.load (plans bout à bout = narration, ids, continuity…), français 90-110 mots,
6-18 mots par plan, anglais 78-92 % du français plan par plan, visual 15-35 mots, subject 8-15 mots, caméra dans la liste,
slug neuf, prénom de héros jamais utilisé (premier mot des titres existants). Les écarts sont renvoyés au modèle (2 tours de correction au plus) ; ce qui reste faux est rejeté, jamais rangé.
"""
import argparse, json, os, re, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import storyboard  # noqa: E402

PROMPT_FILE = os.path.join(os.path.dirname(HERE), "contes", "prompt.md")
MODEL = "claude-opus-5-5"
PRICE = {"claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0)}   # $ / MTok entrée, sortie
CAMERAS = ["static camera", "slow push in", "slow pull back", "slow pan left", "slow pan right",
           "slow tilt down", "slow tilt up", "slow drift left", "slow drift right"]

LANG = {"type": "object", "additionalProperties": False, "required": ["fr", "en"],
        "properties": {"fr": {"type": "string"}, "en": {"type": "string"}}}
YT = {"type": "object", "additionalProperties": False, "required": ["title", "description", "tags"],
      "properties": {"title": {"type": "string"}, "description": {"type": "string"},
                     "tags": {"type": "array", "items": {"type": "string"}}}}
SHOT = {"type": "object", "additionalProperties": False,
        "required": ["id", "narration", "visual", "camera", "continuity", "end_visual"],
        "properties": {"id": {"type": "integer"}, "narration": LANG, "visual": {"type": "string"},
                       "camera": {"type": "string", "enum": CAMERAS},
                       "continuity": {"type": "string", "enum": ["cut", "chain", "flf"]},
                       "end_visual": {"type": "string"}}}
TALE = {"type": "object", "additionalProperties": False,
        "required": ["title", "slug", "style", "subject", "narration", "max_sec", "shots", "youtube"],
        "properties": {"title": {"type": "string"}, "slug": {"type": "string"}, "style": {"type": "string"},
                       "subject": {"type": "string"}, "narration": LANG, "max_sec": {"type": "integer"},
                       "shots": {"type": "array", "items": SHOT},
                       "youtube": {"type": "object", "additionalProperties": False, "required": ["thumbnail_shot", "fr", "en"],
                                   "properties": {"thumbnail_shot": {"type": "integer"}, "fr": YT, "en": YT}}}}
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["contes"],
          "properties": {"contes": {"type": "array", "items": TALE}}}

def words(s):
    return len([t for t in re.split(r"\s+", s.strip()) if re.search(r"[A-Za-zÀ-ÿ0-9]", t)])

STOP = {"le", "la", "les", "l", "un", "une", "petit", "petite", "vieux", "vieille", "grand", "grande", "mon", "ma", "et", "de", "du"}

def hero(title):
    """Prénom (ou nom) du héros = premier mot utile du titre : « Nouk, le pingouin » -> nouk, « Le petit sapin » -> sapin."""
    import unicodedata
    s = unicodedata.normalize("NFKD", (title or "").lower()).encode("ascii", "ignore").decode()
    for w in re.findall(r"[a-z0-9]+", s):
        if w not in STOP: return w
    return ""

def check(tale, taken_slugs, taken_heroes=()):
    """Liste des écarts d'un conte (vide = bon). Nettoie end_visual vide et valide par storyboard.load."""
    issues = []
    h = hero(tale.get("title", ""))
    if h and h in taken_heroes: issues.append("héros « %s » déjà utilisé par un conte existant : choisis un autre personnage et un autre prénom" % tale.get("title", "").split(",")[0].strip())
    for s in tale.get("shots", []):
        if s.get("continuity") != "flf" and "end_visual" in s and not s["end_visual"].strip(): del s["end_visual"]
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump(tale, f, ensure_ascii=False); tmp = f.name
    try:
        storyboard.load(tmp)
    except storyboard.StoryboardError as e:
        issues.append("storyboard : %s" % e)
    finally:
        os.remove(tmp)
    slug = tale.get("slug", "")
    if not re.fullmatch(r"[a-z0-9-]{1,40}", slug): issues.append("slug : minuscules, chiffres, tirets, 40 caractères max (reçu %r)" % slug)
    elif slug in taken_slugs: issues.append("slug %s déjà pris : choisis-en un autre" % slug)
    if not 8 <= words(tale.get("subject", "")) <= 15: issues.append("subject : 8 à 15 mots (reçu %d)" % words(tale.get("subject", "")))
    nar = tale.get("narration", {})
    fr, en = words(nar.get("fr", "")), words(nar.get("en", ""))
    if not 90 <= fr <= 110: issues.append("narration fr : 90 à 110 mots (reçu %d)" % fr)
    shots = tale.get("shots", [])
    if not 7 <= len(shots) <= 10: issues.append("shots : 7 à 10 plans (reçu %d)" % len(shots))
    for s in shots:
        i = s.get("id"); n = s.get("narration", {})
        f, e, v = words(n.get("fr", "")), words(n.get("en", "")), words(s.get("visual", ""))
        if not 6 <= f <= 18: issues.append("plan %s : narration fr de 6 à 18 mots (reçu %d)" % (i, f))
        if f and not 0.78 <= e / f <= 0.92: issues.append("plan %s : narration en = 80 à 90 %% des mots du fr (fr %d, en %d) : réécris ce plan en anglais" % (i, f, e))
        if not 15 <= v <= 35: issues.append("plan %s : visual de 15 à 35 mots (reçu %d)" % (i, v))
        if re.search(r"\b(text|letters?|words?|sign|title)\b", s.get("visual", ""), re.I): issues.append("plan %s : pas de texte ni de lettres dans l'image" % i)
    yt = tale.get("youtube", {})
    for lang in ("fr", "en"):
        y = yt.get(lang, {})
        if not 5 <= len(y.get("tags", [])) <= 8: issues.append("youtube.%s.tags : 5 à 8 tags" % lang)
        if "#shorts" not in y.get("description", ""): issues.append("youtube.%s.description : ligne de hashtags commençant par #shorts" % lang)
    if tale.get("style") != "papier-decoupe": issues.append("style : papier-decoupe")
    return issues

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--theme", required=True); ap.add_argument("--count", type=int, default=5)
    ap.add_argument("--out", required=True, help="dossier des storyboards produits")
    ap.add_argument("--exclude-file", help="JSON : {\"titles\": [...], \"slugs\": [...]} ou liste de titres")
    ap.add_argument("--model", default=MODEL); ap.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh"])
    ap.add_argument("--rounds", type=int, default=2, help="tours de correction au plus")
    ap.add_argument("--prompt", default=PROMPT_FILE)
    a = ap.parse_args()
    import anthropic
    titles, slugs = [], set()
    if a.exclude_file:
        ex = json.load(open(a.exclude_file, encoding="utf-8"))
        if isinstance(ex, list): titles = ex
        else: titles, slugs = list(ex.get("titles", [])), set(ex.get("slugs", []))
    import glob                                  # + les storyboards écrits à la main (certains n'ont jamais été dans Grist, ex. Nouk)
    for f in sorted(glob.glob(os.path.join(os.path.dirname(HERE), "storyboards", "*.json"))):
        try: d = json.load(open(f, encoding="utf-8"))
        except ValueError: continue
        if d.get("title") and d["title"] not in titles: titles.append(d["title"])
        slugs.add(d.get("slug") or os.path.basename(f)[:-5])
    tpl = open(a.prompt, encoding="utf-8").read()
    prompt = tpl.replace("{{N}}", str(a.count)).replace("{{THEME}}", a.theme).replace("{{EXCLUS}}", "\n".join("- " + t for t in titles) or "- (aucun)")
    client = anthropic.Anthropic()
    messages = [{"role": "user", "content": prompt}]
    usage = {"input": 0, "output": 0}
    t0 = time.time(); good, rejected = [], []
    for rnd in range(1, a.rounds + 2):
        with client.messages.stream(model=a.model, max_tokens=64000, output_config={"effort": a.effort, "format": {"type": "json_schema", "schema": SCHEMA}},
                                    messages=messages) as stream:
            resp = stream.get_final_message()
        usage["input"] += resp.usage.input_tokens; usage["output"] += resp.usage.output_tokens
        if resp.stop_reason == "refusal":
            print("refus de l'API (%s)" % (resp.stop_details.category if resp.stop_details else "?"), file=sys.stderr); sys.exit(2)
        if resp.stop_reason != "end_turn":
            print("réponse incomplète : stop_reason=%s" % resp.stop_reason, file=sys.stderr); sys.exit(2)
        text = next(b.text for b in resp.content if b.type == "text")
        tales = json.loads(text)["contes"]
        taken = set(slugs)                     # slugs de Grist + ceux des contes précédents du même lot (jamais ceux du tour d'avant)
        heroes = {hero(x) for x in titles if hero(x)}
        good, bad = [], []
        for t in tales:
            iss = check(t, taken, heroes); taken.add(t.get("slug", "")); heroes.add(hero(t.get("title", "")))
            if iss: bad.append((t, iss))
            else: good.append(t)
        print("tour %d : %d bon(s), %d à corriger (%ds)" % (rnd, len(good), len(bad), time.time() - t0), file=sys.stderr)
        for t, iss in bad: print("  « %s » : %s" % (t.get("title", "?"), " | ".join(iss)), file=sys.stderr)
        if not bad or rnd > a.rounds:
            rejected = [{"title": t.get("title", "?"), "issues": iss} for t, iss in bad]
            break
        fb = ["Voici les écarts constatés par le vérificateur. Renvoie les %d contes complets (tous, y compris ceux sans écart, inchangés), avec ces corrections :" % len(tales)]
        for t, iss in bad:
            fb.append("\n« %s » :" % t.get("title", "?")); fb += ["- " + x for x in iss]
        messages += [{"role": "assistant", "content": text}, {"role": "user", "content": "\n".join(fb)}]
    os.makedirs(a.out, exist_ok=True)
    for t in good:
        json.dump(t, open(os.path.join(a.out, t["slug"] + ".json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    pin, pout = PRICE.get(a.model, (5.0, 25.0))
    out = {"tales": good, "rejected": rejected, "rounds": rnd, "model": a.model, "seconds": round(time.time() - t0),
           "usage": usage, "cost_usd": round((usage["input"] * pin + usage["output"] * pout) / 1e6, 3), "out": a.out}
    json.dump(out, sys.stdout, ensure_ascii=False, indent=1); print()
    sys.exit(0 if good else 1)

if __name__ == "__main__":
    main()
