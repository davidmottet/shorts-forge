#!/usr/bin/env python3
"""Un Short complet en une commande : texte -> voix -> sous-titres -> plans -> images -> clips -> montage -> ntfy.

  make_short.py --title "Les phares" --script script.txt [--style cartoon-pastel] [--subject "..."] [--slug phares]
                [--steps 12] [--max-sec 6] [--plans plans.json] [--no-llm] [--no-notify] [--max-words 5]
  make_short.py --list-styles
  make_short.py --storyboard flo.json --keyframes [--regen 3,8]      (passe 1 : images-clés + planche-contact)
  make_short.py --storyboard flo.json --render [--draft] [--steps N]  (passe 2 : clips, 20 pas + Real-ESRGAN x2 par défaut)
  make_short.py --storyboard flo.json --assemble                     (passe 3 : montage à coupes franches, miniatures, meta.txt)
  make_short.py --storyboard flo.json --lang fr,en                    (chaque langue ; passes 1 et 2 sautées si les clips existent)
  --no-subs : montage sans sous-titres incrustés (le .srt est écrit quand même) ; la voix de chaque langue vient de la
  clé voice du style (bin/voice.py), Kokoro ff_siwis sans réglage.

Mode storyboard (voir bin/storyboard.py et le README) : le JSON décrit titre, narration, plans (visuel, caméra, continuité
cut/chain/flf) et métadonnées YouTube ; les trois passes se relancent à volonté (reprise par fichiers existants), le
résultat va dans /srv/data/shorts/<slug>/ (keyframes.png, <slug>.mp4, thumbnail*.png, meta.txt). Sans --storyboard,
rien ne change : c'est la chaîne d'origine ci-dessous.

Style : un YAML de styles/ (voir bin/styles.py) ; sans --style, le style "default" (alias de "realiste", comportement
d'origine). --steps et --max-sec, s'ils sont donnés, priment sur le style. --subject : sujet récurrent ajouté en tête
de chaque prompt d'image et de vidéo.

Dossier de travail : /srv/ai/shorts/<slug>/ (voice.wav, words.json, subs.srt, plans.json, clips.json, make_short.log).
Résultat : /srv/data/shorts/<slug>.mp4 (+ .srt). Reprise : les images et clips déjà présents sont réutilisés ;
pour refaire un plan, supprimer son image ou son clip. --plans réutilise un plans.json corrigé à la main.
Services (variables d environnement) : COMFY_URL, KOKORO_URL, WHISPER_URL, OLLAMA_URL (défaut : IP du conteneur
tools-ollama-1), NTFY_URL, NTFY_TOKEN (ou fichier /srv/stack/shorts/.env, ligne NTFY_TOKEN=...).
"""
import argparse, copy, json, os, re, shutil, subprocess, sys, time, unicodedata, urllib.request
import styles, storyboard, voice as voices, depot

BIN = os.path.dirname(os.path.abspath(__file__))
WORK_ROOT = os.environ.get("SHORTS_WORK", "/srv/ai/shorts")
OUT_ROOT = os.environ.get("SHORTS_OUT", "/srv/data/shorts")
COMFY_INPUT = os.environ.get("COMFY_INPUT", "/srv/ai/input")
COMFY_OUTPUT = os.environ.get("COMFY_OUTPUT", "/srv/ai/output")
KOKORO = os.environ.get("KOKORO_URL", "https://kokoro.lan.example.com")
WHISPER = os.environ.get("WHISPER_URL", "https://whisper.lan.example.com")
NTFY = os.environ.get("NTFY_URL", "https://ntfy.lan.example.com/journal")
FADE = 0.3

def log(msg):
    line = time.strftime("%H:%M:%S ") + msg
    print(line, flush=True)
    with open(LOG, "a") as f: f.write(line + "\n")

def slugify(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:40] or "short"

def http(url, data=None, headers=None, raw=False, timeout=600):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read() if raw else json.load(r)

def ffdur(path):
    return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path]).decode().strip())

def ollama_url():
    if os.environ.get("OLLAMA_URL"): return os.environ["OLLAMA_URL"]
    try:
        ip = subprocess.check_output(["docker", "inspect", "tools-ollama-1", "--format", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}"]).decode().strip()
        return "http://%s:11434" % ip
    except Exception:
        return "http://ollama:11434"

def ntfy_token():
    if os.environ.get("NTFY_TOKEN"): return os.environ["NTFY_TOKEN"]
    env = os.path.join(os.path.dirname(BIN), ".env")
    if os.path.exists(env):
        for line in open(env):
            if line.startswith("NTFY_TOKEN="): return line.split("=", 1)[1].strip()
    return None

# ---------- 1. voix ----------
def tts(text, out, cfg=None, lang="fr"):
    """cfg = voices.config(style, lang) ; sans cfg : Kokoro ff_siwis, la voix d'origine."""
    return voices.speak(text, out, cfg or voices.config(None, lang), lang, log=log)

def voice_state(work, lang, cfg, text, name="voice"):
    """Fichiers de voix d'une langue (fr : voice.wav, words.json, subs.srt comme avant ; autre : voice.en.wav…) et
    s'ils sont à refaire : réglage de voix ou texte changés depuis le dernier rendu (empreinte dans voice[.lang].json)."""
    sfx = "" if lang == "fr" else "." + lang
    f = {"voice": os.path.join(work, name + sfx + ".wav"), "words": os.path.join(work, "words%s.json" % sfx),
         "srt": os.path.join(work, "subs%s.srt" % sfx), "sig": os.path.join(work, name + sfx + ".json")}
    sig = voices.signature(cfg, lang, text)
    if not os.path.exists(f["voice"]): stale = False
    elif os.path.exists(f["sig"]): stale = json.load(open(f["sig"])).get("signature") != sig
    else: stale = not cfg.get("default")   # voix rendue avant les réglages par langue : Kokoro ff_siwis
    return f, sig, stale

# ---------- 2. mots ----------
def segment_words(d):
    """Whisper v2 renvoie les mots horodatés dans d["words"] (racine) ; la v1 les rangeait dans chaque
    segment. Ramène la réponse à la forme v1 (segments[].words, mot précédé d'une espace). Sans effet sur une réponse v1."""
    segs = d.get("segments") or []
    if not segs or not d.get("words") or any(s.get("words") for s in segs):
        return d
    for s in segs:
        s["words"] = []
    for w in d["words"]:
        mid = (w["start"] + w["end"]) / 2
        s = next((s for s in segs if s["start"] <= mid <= s["end"]), None) \
            or min(segs, key=lambda s: abs((s["start"] + s["end"]) / 2 - mid))
        s["words"].append(dict(w, word=" " + w["word"].lstrip()))
    return d

def whisper_words(wav, out, lang="fr"):
    boundary = "----shorts%d" % int(time.time())
    data = ("--%s\r\nContent-Disposition: form-data; name=\"audio_file\"; filename=\"voice.wav\"\r\nContent-Type: audio/wav\r\n\r\n" % boundary).encode() \
        + open(wav, "rb").read() + ("\r\n--%s--\r\n" % boundary).encode()
    res = http(WHISPER + "/asr?output=json&language=%s&task=transcribe&word_timestamps=true" % lang, data,
               {"Content-Type": "multipart/form-data; boundary=" + boundary})
    res = segment_words(res)
    json.dump(res, open(out, "w"), ensure_ascii=False)
    return res

# ---------- 3. plans ----------
def clean_words(words_json):
    words = []
    for s in words_json["segments"]:
        if s["end"] - s["start"] < 0.3 or re.search(r"sous-?titr|amara\.org", s["text"], re.I): continue
        for w in s.get("words", []):
            tok = w["word"].strip()
            if not tok: continue
            if words and tok[0] in "-'’" and words[-1]["word"][-1].isalpha():
                words[-1] = {"word": words[-1]["word"] + tok, "start": words[-1]["start"], "end": w["end"]}
            else:
                words.append({"word": tok, "start": w["start"], "end": w["end"]})
    return words

def split_plans(words, voice_dur, min_sec=3.0, max_sec=7.0):
    """Unités = phrases (fin . ! ?) ; une phrase trop longue est coupée à la virgule la plus centrale ;
    les unités courtes sont fusionnées jusqu'à min_sec. Chaque plan court jusqu'au début du suivant."""
    units, cur = [], []
    for w in words:
        cur.append(w)
        if re.search(r"[.!?]$", w["word"]): units.append(cur); cur = []
    if cur: units.append(cur)
    def dur(u): return u[-1]["end"] - u[0]["start"]
    split = []
    for u in units:
        while dur(u) > max_sec:
            commas = [i for i, w in enumerate(u[:-1]) if w["word"].endswith(",")]
            if not commas: break
            mid = min(commas, key=lambda i: abs(u[i]["end"] - u[0]["start"] - dur(u) / 2))
            split.append(u[:mid + 1]); u = u[mid + 1:]
        split.append(u)
    plans = []
    for u in split:
        # une unité courte est fusionnée avec la précédente seulement si le total reste sous max_sec
        if plans and (dur(plans[-1]) < min_sec or dur(u) < min_sec) and dur(plans[-1] + u) <= max_sec:
            plans[-1] = plans[-1] + u
        else:
            plans.append(u)
    out = []
    for i, u in enumerate(plans):
        start = u[0]["start"] if i else 0.0
        end = plans[i + 1][0]["start"] if i + 1 < len(plans) else voice_dur
        out.append({"id": i + 1, "start": round(start, 3), "end": round(end, 3), "text": " ".join(w["word"] for w in u)})
    return out

PROMPT_SYS = """You write prompts for an AI image generator and an AI video generator, for a short French documentary video shown vertically on a phone.
Given the video title, the whole script, the scenes already written for the previous sentences, and ONE sentence to illustrate, answer with JSON only: {"image": "...", "motion": "..."}.
- "image": one English sentence, 25 to 45 words, describing a single concrete scene that illustrates the sentence: subject, setting, framing for a vertical 9:16 frame. Stay faithful to the sentence; do not invent objects, people or text that it does not imply. No words, letters or signs in the image.
- "motion": one English sentence, 15 to 25 words, describing subtle natural motion in the scene and one slow camera move (push-in, pan, tilt or drift).
- The scene must be clearly different from the scenes already written: change the subject, the place or the scale. Never repeat a previous scene.
No markdown, no explanation."""

def llm_prompts(title, script, plan, url, model="gemma3:4b", guidance="", subject="", previous=()):
    sys_prompt = PROMPT_SYS + ("\n" + guidance.strip() if guidance.strip() else "")
    if subject:
        sys_prompt += "\nThe recurring subject of this video is: %s. Scenes may feature it, but do not describe its appearance: it is added automatically." % subject
    user = "Title: %s\n\nScript:\n%s\n\n" % (title, script)
    if previous:
        user += "Scenes already written (do not repeat them):\n" + "\n".join("%d. %s" % (i + 1, s) for i, s in enumerate(previous)) + "\n\n"
    user += "Sentence to illustrate:\n" + plan["text"]
    body = {"model": model, "stream": False, "format": "json", "options": {"temperature": 0.4},
            "messages": [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user}]}
    res = http(url + "/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"}, timeout=300)
    d = json.loads(res["message"]["content"])
    img = re.sub(r"\s+", " ", str(d.get("image", ""))).strip()
    mot = re.sub(r"\s+", " ", str(d.get("motion", ""))).strip()
    if len(img.split()) < 8: raise ValueError("prompt image trop court : %r" % img)
    return img, mot or "Subtle natural motion in the scene, slow camera push-in"

def fallback_prompts(plan):
    return ("A vertical scene illustrating: %s" % plan["text"],
            "Subtle natural motion in the scene, slow camera push-in")

# ---------- 4-5. ComfyUI ----------
def comfy(workflow, **kw):
    cmd = [sys.executable, os.path.join(BIN, "comfy_run.py"), os.path.join(os.path.dirname(BIN), "workflows", workflow), "--json"]
    for k, v in kw.items():
        if v is not None: cmd += ["--" + k.replace("_", "-"), str(v)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0: raise RuntimeError(r.stderr.strip()[-800:])
    return json.loads(r.stdout.strip().splitlines()[-1])

def notify(title, body, tags="clapper"):
    tok = ntfy_token()
    if not tok:
        log("ntfy : pas de jeton (NTFY_TOKEN ou /srv/stack/shorts/.env), notification sautée"); return
    try:
        http(NTFY, body.encode("utf-8"), {"Title": title, "Authorization": "Bearer " + tok, "Tags": tags}, raw=True, timeout=30)
        log("ntfy envoyé")
    except Exception as e:
        log("ntfy : échec %s" % e)

def pil_font_path(style):
    """Un fichier .ttf pour Pillow (planche-contact) : la police du style si elle est dans styles/fonts, sinon Nunito, sinon DejaVu."""
    _, src = styles.resolve_font(style["subtitles"]["font"])
    for cand in (src, os.path.join(styles.FONTS_DIR, "Nunito-Bold.ttf"), "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
        if cand and cand.lower().endswith((".ttf", ".otf")) and os.path.exists(cand): return cand
    return None

# ---------- mode storyboard : trois passes ----------
WORKFLOWS = os.path.join(os.path.dirname(BIN), "workflows")
VACE = {"width": 480, "height": 832, "fps": 16}   # Wan 2.1 VACE 1.3B : entraîné en 480p à 16 i/s ; le clip est agrandi ensuite

def run_storyboard(a, sb, style):
    """Passe 1 (--keyframes) : voix, Whisper, alignement des plans, images-clés Flux, planche-contact.
    Passe 2 (--render) : un clip par plan (cut : I2V depuis l'image-clé ; chain : depuis la dernière image du clip précédent ;
    flf : VACE début+fin), puis Real-ESRGAN x2. Passe 3 (--assemble) : montage à coupes franches, miniatures, meta.txt."""
    global LOG
    if a.regen: a.keyframes = True
    if not (a.keyframes or a.render or a.assemble or a.lang):
        sys.exit("mode storyboard : indiquer --keyframes, --render, --assemble et/ou --lang")
    langs = [x.strip() for x in a.lang.split(",") if x.strip()] if a.lang else None
    if langs:
        bad = [l for l in langs if l not in sb["langs"]]
        if bad: sys.exit("--lang : %s absent du storyboard (narration en %s)" % (", ".join(bad), ", ".join(sb["langs"])))
    elif sb["multilang"] and a.assemble:
        langs = sb["langs"]   # storyboard bilingue sans --lang : toutes ses langues (formulaire n8n, bouton ntfy « Rendre »)
    subject = a.subject or sb["subject"]; slug = a.slug or sb["slug"]
    work = os.path.join(WORK_ROOT, slug); out_dir = os.path.join(OUT_ROOT, slug); in_dir = os.path.join(COMFY_INPUT, slug)
    for d in (work, out_dir, in_dir): os.makedirs(d, exist_ok=True)
    LOG = os.path.join(work, "make_short.log")
    if os.path.abspath(a.storyboard) != os.path.join(work, "storyboard.json"): shutil.copy(a.storyboard, os.path.join(work, "storyboard.json"))
    state_path, report_path = os.path.join(work, "shots.json"), os.path.join(work, "report.json")
    old = {s["id"]: s for s in json.load(open(state_path))} if os.path.exists(state_path) else {}
    shots = []
    for s in sb["shots"]:   # état par plan : graine (bump), horodatages, prompts, fichiers ; refait si la narration a changé
        o = old.get(s["id"], {}); o = o if o.get("narration") == s["narration"] else {}
        shots.append({**{k: o[k] for k in ("bump", "start", "end", "span", "frames", "mode") if k in o}, **s, "bump": o.get("bump", 0)})
    report = json.load(open(report_path)) if os.path.exists(report_path) and "passes" in json.load(open(report_path)) else {"passes": {}}
    report.update({"title": sb["title"], "slug": slug, "style": style["name"], "subject": subject, "mode": "storyboard", "shots": len(shots)})
    def save():
        json.dump(shots, open(state_path, "w"), ensure_ascii=False, indent=1); json.dump(report, open(report_path, "w"), ensure_ascii=False, indent=1)
    def record(name, total, **data):   # seconds = cette exécution, seconds_total = cumul des exécutions de la passe (reprises comprises)
        prev = report["passes"].get(name, {})
        report["passes"][name] = {"date": time.strftime("%Y-%m-%d %H:%M"), "seconds": round(total), "seconds_total": prev.get("seconds_total", 0) + round(total),
                                  "runs": prev.get("runs", 0) + 1, **data}
    fps = style["video"]["fps"]
    cap_sec = a.max_sec if a.max_sec is not None else sb.get("max_sec")   # --max-sec, sinon max_sec du storyboard, sinon le style
    max_frames = 4 * round((cap_sec * fps - 1) / 4) + 1 if cap_sec is not None else style["video"]["frames"]
    max_sec = (max_frames - 1) / fps
    def key(s, end=False): return os.path.join(in_dir, "key%02d%s.png" % (s["id"], "_end" if end else ""))
    def clip(s, x2=False): return os.path.join(work, "clip%02d%s.mp4" % (s["id"], "_x2" if x2 else ""))
    def seed(s, extra=0): return a.seed + s["id"] + extra + 10000 * s["bump"]
    def rel(path): return os.path.relpath(path, COMFY_INPUT)   # chemin tel que ComfyUI le lit dans son dossier input
    vram = [0]
    def flux(prompt, sd, name, dest):
        r = comfy("flux_schnell_t2i.json", prompt=prompt, seed=sd, prefix="shorts/%s/%s" % (slug, name),
                  width=style["image"]["width"], height=style["image"]["height"], steps=style["image"]["steps"])
        shutil.copy(r["files"][0].replace("/opt/ComfyUI/output", COMFY_OUTPUT), dest); vram[0] = max(vram[0], r["vram_peak_mib"]); return r
    if langs and not (a.keyframes or a.render or a.assemble):   # --lang seul : ne refaire que ce qui manque, puis monter chaque langue
        has_keys = all("span" in s and os.path.exists(key(s)) and (s["continuity"] != "flf" or os.path.exists(key(s, True))) for s in shots)
        has_clips = has_keys and all(os.path.exists(clip(s)) for s in shots)
        a.keyframes, a.render, a.assemble = not has_keys, not has_clips, True
    log("== %s (%s) : storyboard %d plans, style %s%s%s" % (sb["title"], slug, len(shots), style["name"],
        ", sujet : %s" % subject if subject else "", " ; passes : " + " ".join(p for p, f in (("keyframes", a.keyframes), ("render", a.render), ("assemble", a.assemble)) if f)
        + (" ; langues : %s" % ",".join(langs) if langs else "")))
    lang = sb["lang"]; vcfg = voices.config(style, lang)
    vf, vsig, vstale = voice_state(work, lang, vcfg, sb["narration"])
    voice, words_path, srt = vf["voice"], vf["words"], vf["srt"]
    subject_png = os.path.join(in_dir, "subject.png") if subject else None
    sheet = os.path.join(out_dir, "keyframes.png")

    # ----- passe 1 -----
    if a.keyframes:
        t_pass = time.time(); tm = {}
        if vstale:
            log("voix : réglage ou texte changé (%s, %s) : voix, mots et sous-titres refaits" % (lang, voices.describe(vcfg)))
            for f in (voice, words_path, srt): os.path.exists(f) and os.remove(f)
        if not os.path.exists(voice):
            t = time.time(); vdur = tts(sb["narration"], voice, vcfg, lang); tm["voix"] = time.time() - t
            json.dump({"signature": vsig, "lang": lang, "voice": voices.describe(vcfg)}, open(vf["sig"], "w"), ensure_ascii=False)
            vstale = False
            log("voix : %.1f s de parole (%.0f s, %s, %s)" % (vdur, tm["voix"], lang, voices.describe(vcfg)))
        else:
            vdur = ffdur(voice)
        if not os.path.exists(words_path):
            t = time.time(); wj = whisper_words(voice, words_path, lang); tm["whisper"] = time.time() - t
            subprocess.check_call([sys.executable, os.path.join(BIN, "make_srt.py"), words_path, srt, "--max-words", str(a.max_words)], stdout=subprocess.DEVNULL)
            log("whisper : %d mots, SRT %d lignes (%.0f s)" % (len(clean_words(wj)), open(srt).read().count("-->"), tm["whisper"]))
        words = clean_words(json.load(open(words_path)))
        try:
            rate = storyboard.align(shots, words, vdur)
        except storyboard.StoryboardError as e:
            sys.exit("alignement : %s" % e)
        log("alignement : %.0f %% des mots retrouvés par Whisper ; plans : %s" % (100 * rate, ", ".join("%d=%.1fs" % (s["id"], s["span"]) for s in shots)))
        for s in shots:
            if s["span"] > max_sec + 0.05: log("plan %d : %.1f s de narration > %.1f s de clip max (video.frames du style ou --max-sec)" % (s["id"], s["span"], max_sec))
        if a.regen:
            try:
                ids = sorted({int(x) for x in a.regen.split(",") if x.strip()})
            except ValueError:
                sys.exit("--regen attend des numéros de plans séparés par des virgules (ex. 3,8)")
            bad = [i for i in ids if not 1 <= i <= len(shots)]
            if bad: sys.exit("--regen : plans inconnus %s (1..%d)" % (bad, len(shots)))
            for i in ids:
                s = shots[i - 1]; s["bump"] += 1
                gone = [key(s), key(s, True), clip(s), clip(s, True)]
                for j in range(i, len(shots)):   # les plans chain qui suivent partaient de ce clip : à refaire aussi
                    if shots[j]["continuity"] != "chain": break
                    gone += [clip(shots[j]), clip(shots[j], True)]
                for g in gone:
                    if os.path.exists(g): os.remove(g)
                log("regen plan %d : graine %d (essai %d), image et clip effacés" % (i, seed(s), s["bump"]))
        t = time.time(); n_img = 0
        if subject_png and not os.path.exists(subject_png):
            r = flux(styles.image_prompt(style, "", subject + ", centered, full view, simple plain background"), a.seed, "subject", subject_png); n_img += 1
            log("référence sujet : %.0f s, VRAM %d MiB" % (r["seconds"], r["vram_peak_mib"]))
        for s in shots:
            s["image_prompt"] = styles.image_prompt(style, subject, s["visual"])
            if not os.path.exists(key(s)):
                r = flux(s["image_prompt"], seed(s), "key%02d" % s["id"], key(s)); n_img += 1
                log("image %d : graine %d, %.0f s, VRAM %d MiB" % (s["id"], seed(s), r["seconds"], r["vram_peak_mib"]))
            if s["continuity"] == "flf":
                s["end_prompt"] = styles.image_prompt(style, subject, s["end_visual"])
                if not os.path.exists(key(s, True)):
                    r = flux(s["end_prompt"], seed(s, 500), "key%02d_end" % s["id"], key(s, True)); n_img += 1
                    log("image %d (fin) : graine %d, %.0f s, VRAM %d MiB" % (s["id"], seed(s, 500), r["seconds"], r["vram_peak_mib"]))
        tm["images"] = time.time() - t
        images = {s["id"]: key(s) for s in shots}; images.update({(s["id"], "end"): key(s, True) for s in shots if s["continuity"] == "flf"})
        storyboard.contact_sheet(sb, shots, sheet, pil_font_path(style), images, subject_png, max_sec=max_sec)
        total = time.time() - t_pass
        record("keyframes", total, images=n_img, timings={k: round(v) for k, v in tm.items()}, vram_peak_mib=vram[0], sheet=sheet)
        save()
        log("planche-contact : %s (%d images en %.0f s, VRAM max %d MiB)" % (sheet, n_img, tm["images"], vram[0]))
        if not a.no_notify:
            notify("Planche-contact prete : " + slug, "Planche-contact prête : %s\n%s\nRelire par Samba, puis --render (ou Approuvé dans Grist)." % (sb["title"], sheet), "frame_with_picture")

    # ----- passe 2 -----
    if a.render:
        missing = [s["id"] for s in shots if "span" not in s or not os.path.exists(key(s)) or (s["continuity"] == "flf" and not os.path.exists(key(s, True)))]
        if missing: sys.exit("render : images-clés ou horodatages absents pour les plans %s : lancer d'abord --keyframes" % missing)
        t_pass = time.time(); vid = style["video"]
        vsteps = a.steps if a.steps is not None else (12 if a.draft else 20)
        flf_ok = os.path.exists(os.path.join(WORKFLOWS, "wan21_vace_flf.json"))
        up_ok = not a.draft and not a.no_upscale and os.path.exists(os.path.join(WORKFLOWS, "upscale_x2.json"))
        log("rendu : %dx%d, %d pas, %d i/s, %d images max par clip ; flf : %s ; agrandissement x2 : %s" % (
            vid["width"], vid["height"], vsteps, fps, max_frames, "VACE" if flf_ok else "indisponible (repli chain)", "oui" if up_ok else "non"))
        cam_style = dict(style)
        t_clips = 0; t_up = 0
        for n, s in enumerate(shots):
            mode = s["continuity"]
            if mode == "flf" and not flf_ok: mode = "chain" if n else "cut"
            sfps = VACE["fps"] if mode == "flf" else fps
            frames = min(storyboard.n_frames(s["span"], sfps), 4 * round((max_sec * sfps - 1) / 4) + 1)
            if mode == "chain" and not os.path.exists(clip(shots[n - 1])): sys.exit("plan %d : chain mais le clip du plan %d manque" % (s["id"], s["id"] - 1))
            cam_style["video"] = {**style["video"], "camera": s["camera"] or style["video"]["camera"]}
            text = s["visual"] + (", then " + s["end_visual"] if mode == "flf" else "")
            s["video_prompt"] = styles.video_prompt(cam_style, subject, text); s["frames"] = frames; s["mode"] = mode; s["steps"] = vsteps
            if os.path.exists(clip(s)):
                log("clip %d : déjà là" % s["id"])
            else:
                t = time.time()
                if mode == "chain":
                    start = os.path.join(in_dir, "chain%02d.png" % s["id"]); storyboard.extract_frame(clip(shots[n - 1]), start, last=True)
                else:
                    start = key(s)
                common = dict(prompt=s["video_prompt"], seed=seed(s), image=rel(start), length=frames, steps=vsteps, fps=sfps,
                              width=vid["width"], height=vid["height"], negative=style["negative"], prefix="shorts/%s/clip%02d" % (slug, s["id"]))
                if mode == "flf":
                    common.update(width=VACE["width"], height=VACE["height"])
                    r = comfy("wan21_vace_flf.json", end_image=rel(key(s, True)), ref_image=rel(subject_png or key(s)), **common)
                else:
                    r = comfy("wan22_5b_i2v.json", **common)
                shutil.copy(r["files"][0].replace("/opt/ComfyUI/output", COMFY_OUTPUT), clip(s)); vram[0] = max(vram[0], r["vram_peak_mib"])
                t_clips += time.time() - t
                log("clip %d (%s) : %d images, %.0f s, VRAM %d MiB" % (s["id"], mode, frames, r["seconds"], r["vram_peak_mib"]))
                save()
            if up_ok and not os.path.exists(clip(s, True)):
                t = time.time(); src = os.path.join(in_dir, "clip%02d.mp4" % s["id"]); shutil.copy(clip(s), src)
                r = comfy("upscale_x2.json", video=rel(src), prefix="shorts/%s/clip%02d_x2" % (slug, s["id"]))
                shutil.copy(r["files"][0].replace("/opt/ComfyUI/output", COMFY_OUTPUT), clip(s, True)); vram[0] = max(vram[0], r["vram_peak_mib"])
                t_up += time.time() - t
                log("clip %d x2 : %.0f s, VRAM %d MiB" % (s["id"], r["seconds"], r["vram_peak_mib"]))
        total = time.time() - t_pass
        record("render", total, steps=vsteps, upscale=up_ok, timings={"clips": round(t_clips), "upscale": round(t_up)}, vram_peak_mib=vram[0])
        save()
        log("rendu terminé en %.0f min (clips %.0f s, agrandissement %.0f s), VRAM max %d MiB" % (total / 60, t_clips, t_up, vram[0]))

    # ----- passe 3 ----- (une fois par langue demandée)
    for a.lang in (langs or [None]) if a.assemble else []:
        missing = [s["id"] for s in shots if "span" not in s or not os.path.exists(clip(s))]
        if missing: sys.exit("assemble : clips absents pour les plans %s : lancer d'abord --render" % missing)
        t_pass = time.time()
        fades = []
        for n, s in enumerate(shots):
            fade = False
            if n and s["continuity"] == "cut" and shots[n - 1]["continuity"] == "cut":
                a_png, b_png = os.path.join(work, "last%02d.png" % shots[n - 1]["id"]), os.path.join(work, "first%02d.png" % s["id"])
                storyboard.extract_frame(clip(shots[n - 1]), a_png, last=True); storyboard.extract_frame(clip(s), b_png, last=False)
                diff = storyboard.image_diff(a_png, b_png); fade = diff > storyboard.FADE_THRESHOLD
                log("raccord %d→%d : écart %.2f, %s" % (s["id"] - 1, s["id"], diff, "fondu" if fade else "coupe"))
            fades.append(fade); s["fade_before"] = fade
        font, src = styles.resolve_font(style["subtitles"]["font"])
        if not font: font = "DejaVu Sans"; log("sous-titres : police %s introuvable, repli sur %s" % (style["subtitles"]["font"], font))
        burn = style["subtitles"]["burn"] and not a.no_subs
        if not burn: log("sous-titres : non incrustés (%s), .srt écrit à côté" % ("--no-subs" if a.no_subs else "subtitles: none dans le style"))
        # Ancien format sans --lang : montage d'avant, à l'identique (plans calés sur la voix de la passe 1, ralenti puis figé).
        # Nouveau format ou --lang : montage adaptatif dans la langue demandée, la voix commande (voir assemble_lang).
        if sb["multilang"] or a.lang:
            out, enc, alang, nshots = assemble_lang(a, sb, style, shots, fades, burn, font, work, out_dir, in_dir, slug, subject, clip, key, seed, rel, record, vram)
        else:
            if vstale: log("attention : la voix %s ne correspond plus au style ou au texte (%s) ; relancer --keyframes pour la refaire" % (lang, voices.describe(vcfg)))
            segments = [{"file": clip(s, True) if os.path.exists(clip(s, True)) else clip(s), "span": s["span"], "fade_before": f} for s, f in zip(shots, fades)]
            out = os.path.join(out_dir, slug + ".mp4")
            out, enc = storyboard.montage(segments, voice, srt if burn and os.path.exists(srt) else None, out, styles.libass_style(style["subtitles"], font), styles.FONTS_DIR, log=log)
            if os.path.exists(srt): shutil.copy(srt, os.path.join(out_dir, slug + ".srt"))
            storyboard.meta_txt(sb, os.path.join(out_dir, "meta.txt"), out)
            alang = None
        ts = shots[sb["youtube"]["thumbnail_shot"] - 1]
        storyboard.thumbnails(key(ts), os.path.join(out_dir, "thumbnail.png"), os.path.join(out_dir, "thumbnail_1280x720.png"))
        total = time.time() - t_pass; size = os.path.getsize(out) / 1e6
        record("assemble" + ("." + alang if alang else ""), total, encoder=enc)
        report.update({"output": out, "seconds": sum(p.get("seconds_total", 0) for p in report["passes"].values()), "size_mb": round(size, 1),
                       "vram_peak_mib": max(p.get("vram_peak_mib", 0) for p in report["passes"].values())})
        if alang: report.setdefault("outputs", {})[alang] = out
        save()
        if not a.no_depot:      # dépôt pour l'outil de publication (publier.lan) ; ne doit jamais faire échouer un rendu
            try:
                dlang = alang or sb.get("lang") or "fr"
                depot.deposit(slug, dlang, out, (sb.get("youtubes") or {}).get(dlang) or sb["youtube"], title=sb["title"],
                              srt=os.path.join(out_dir, "%s%s.srt" % (slug, "." + alang if alang else "")),
                              thumbnail=os.path.join(out_dir, "thumbnail.png"), log=log)
            except Exception as e:
                log("dépôt : non fait, sans gravité pour le rendu (%s)" % e)
        log("Short prêt : %s (%.1f s, %.0f Mo, %s) en %.0f s ; miniatures et meta dans %s" % (out, ffdur(out), size, enc, total, out_dir))
        if not a.no_notify:
            notify("Short pret : " + slug + (" (%s)" % alang if alang else ""), "Short prêt : %s%s\n%s (%d plans, storyboard)" % (
                sb["title"], " [%s]" % alang if alang else "", out, len(shots)))
        print(out)

def assemble_lang(a, sb, style, shots, fades, burn, font, work, out_dir, in_dir, slug, subject, clip, key, seed, rel, record, vram):
    """Montage adaptatif dans une langue : la voix de cette langue commande. Voix, Whisper et sous-titres de la langue
    (refaits si absents ou si le réglage a changé), plans réalignés sur ses mots ; chaque plan est ajusté à la durée de sa
    phrase : coupé, ralenti jusqu'à ×1,25, puis dernière image tenue avec un zoom lent ; au-delà de EXTEND_AFTER s de tenue,
    le clip est d'abord prolongé par Wan depuis sa dernière image (clipNN_ext[_x2].mp4, réutilisé ensuite, --no-extend
    pour s'en passer). Sorties : <slug>.<lang>.mp4, <slug>.<lang>.srt, meta.<lang>.txt ; une ligne de journal par plan."""
    lang = a.lang or sb["lang"]
    try:
        lsb = storyboard.localize(copy.deepcopy(sb), lang)
    except storyboard.StoryboardError as e:
        sys.exit("assemble : %s" % e)
    cfg = voices.config(style, lang)
    vf, sig, stale = voice_state(work, lang, cfg, lsb["narration"])
    if stale:
        log("voix %s : réglage ou texte changé (%s) : voix, mots et sous-titres refaits" % (lang, voices.describe(cfg)))
        for f in (vf["voice"], vf["words"], vf["srt"]): os.path.exists(f) and os.remove(f)
    if not os.path.exists(vf["voice"]):
        t = time.time(); d = tts(lsb["narration"], vf["voice"], cfg, lang)
        json.dump({"signature": sig, "lang": lang, "voice": voices.describe(cfg)}, open(vf["sig"], "w"), ensure_ascii=False)
        log("voix %s : %.1f s de parole (%.0f s, %s)" % (lang, d, time.time() - t, voices.describe(cfg)))
    if not os.path.exists(vf["words"]) or not os.path.exists(vf["srt"]):
        wj = whisper_words(vf["voice"], vf["words"], lang)
        subprocess.check_call([sys.executable, os.path.join(BIN, "make_srt.py"), vf["words"], vf["srt"], "--max-words", str(a.max_words)], stdout=subprocess.DEVNULL)
    vdur = ffdur(vf["voice"])
    lshots = [{"id": s["id"], "narration": s["narrations"][lang]} for s in shots]
    rate = storyboard.align(lshots, clean_words(json.load(open(vf["words"]))), vdur)
    log("montage %s : voix %.1f s, %.0f %% des mots retrouvés par Whisper" % (lang, vdur, 100 * rate))
    vid = style["video"]; fps = vid["fps"]; up_ok = os.path.exists(os.path.join(WORKFLOWS, "upscale_x2.json"))

    def extend(s, sec):
        """Prolonge le clip d'un plan par Wan 2.2 depuis sa dernière image (comme un plan chain), agrandi x2 comme le clip."""
        ext, ext2 = os.path.join(work, "clip%02d_ext.mp4" % s["id"]), os.path.join(work, "clip%02d_ext_x2.mp4" % s["id"])
        big = os.path.exists(clip(s, True))
        if os.path.exists(ext2 if big else ext): return ext2 if big else ext
        cap = (style["video"]["frames"] - 1) / fps
        frames = storyboard.n_frames(min(sec, cap), fps, margin=0)
        start = os.path.join(in_dir, "ext%02d.png" % s["id"]); storyboard.extract_frame(clip(s), start, last=True)
        prompt = s.get("video_prompt") or styles.video_prompt(style, subject, s["visual"])
        t = time.time()
        r = comfy("wan22_5b_i2v.json", prompt=prompt, seed=seed(s, 700), image=rel(start), length=frames, steps=a.steps or 20, fps=fps,
                  width=vid["width"], height=vid["height"], negative=style["negative"], prefix="shorts/%s/clip%02d_ext" % (slug, s["id"]))
        shutil.copy(r["files"][0].replace("/opt/ComfyUI/output", COMFY_OUTPUT), ext); vram[0] = max(vram[0], r["vram_peak_mib"])
        log("plan %d : prolongation Wan de %d images (%.1f s), %.0f s, VRAM %d MiB" % (s["id"], frames, (frames - 1) / fps, time.time() - t, r["vram_peak_mib"]))
        if big and up_ok:
            src = os.path.join(in_dir, "clip%02d_ext.mp4" % s["id"]); shutil.copy(ext, src)
            r = comfy("upscale_x2.json", video=rel(src), prefix="shorts/%s/clip%02d_ext_x2" % (slug, s["id"]))
            shutil.copy(r["files"][0].replace("/opt/ComfyUI/output", COMFY_OUTPUT), ext2); return ext2
        return ext

    seg_dir = os.path.join(work, "seg_" + lang); os.makedirs(seg_dir, exist_ok=True)
    segments, n_last = [], len(shots) - 1
    for n, (s, ls) in enumerate(zip(shots, lshots)):
        # durée à produire : la phrase, plus le fondu partagé avec le suivant, plus 0,4 s de respiration après le dernier mot
        need = ls["span"] + (storyboard.FADE if n < n_last and fades[n + 1] else 0) + (0.4 if n == n_last else 0)
        files = [clip(s, True) if os.path.exists(clip(s, True)) else clip(s)]
        avail = ffdur(files[0])
        _, _, hold = storyboard.plan_fit(need, avail)
        if hold > storyboard.EXTEND_AFTER:
            if a.no_extend: log("plan %d : %.1f s à tenir, prolongation Wan sautée (--no-extend)" % (s["id"], hold))
            else: files.append(extend(s, need - avail + 0.25))
        seg = os.path.join(seg_dir, "seg%02d.mp4" % s["id"])
        action, slow, hold = storyboard.fit_segment(files, need, seg, fps=30)
        ls.update(action=action, need=round(need, 3), clip_sec=round(avail, 3), extended=len(files) > 1)
        log("plan %d (%s) : phrase %.1f s, clip %.1f s%s → %s" % (s["id"], lang, ls["span"], avail, " + prolongation" if len(files) > 1 else "", action))
        segments.append({"file": seg, "span": ls["span"], "fade_before": fades[n]})
    json.dump(lshots, open(os.path.join(work, "timing.%s.json" % lang), "w"), ensure_ascii=False, indent=1)
    out = os.path.join(out_dir, "%s.%s.mp4" % (slug, lang))
    out, enc = storyboard.montage(segments, vf["voice"], vf["srt"] if burn else None, out, styles.libass_style(style["subtitles"], font), styles.FONTS_DIR, log=log)
    shutil.copy(vf["srt"], os.path.join(out_dir, "%s.%s.srt" % (slug, lang)))
    if not lsb["youtube"]["description"]: log("attention : pas de bloc youtube en %s dans le storyboard : meta.%s.txt reprend le titre seul" % (lang, lang))
    storyboard.meta_txt(lsb, os.path.join(out_dir, "meta.%s.txt" % lang), out)
    return out, enc, lang, lshots

def main():
    global LOG
    ap = argparse.ArgumentParser()
    ap.add_argument("--list-styles", action="store_true", help="liste les styles de styles/ et sort")
    ap.add_argument("--style", help="nom d'un fichier de styles/ (défaut : default -> realiste ; en mode storyboard : le style du JSON)")
    ap.add_argument("--subject", default="", help="sujet récurrent (personnage, décor) mis en tête de chaque prompt")
    ap.add_argument("--title"); ap.add_argument("--script")
    ap.add_argument("--slug"); ap.add_argument("--steps", type=int, help="pas Wan (défaut : video.steps du style)")
    ap.add_argument("--max-sec", type=float, help="durée max d'un clip (défaut : video.frames du style)")
    ap.add_argument("--plans", help="plans.json déjà rédigé (prompts corrigés à la main)")
    ap.add_argument("--no-llm", action="store_true", help="prompts de secours sans Ollama")
    ap.add_argument("--no-notify", action="store_true"); ap.add_argument("--max-words", type=int, default=5)
    ap.add_argument("--no-subs", action="store_true", help="montage sans sous-titres incrustés (le .srt est écrit quand même)")
    ap.add_argument("--no-depot", action="store_true", help="ne pas déposer le Short fini dans /srv/data/publier (outil de publication)")
    ap.add_argument("--lang", help="langue(s) du montage, ex. en ou fr,en : montage adaptatif, sorties <slug>.<lang>.mp4/.srt, meta.<lang>.txt ; "
                    "sans --keyframes/--render/--assemble, ne refait que les passes qui manquent puis monte chaque langue")
    ap.add_argument("--no-extend", action="store_true", help="montage adaptatif : jamais de prolongation Wan, ralenti et zoom seulement")
    ap.add_argument("--seed", type=int, default=1000); ap.add_argument("--model", default="gemma3:4b")
    sb_group = ap.add_argument_group("mode storyboard")
    sb_group.add_argument("--storyboard", help="storyboard JSON : active le mode en trois passes")
    sb_group.add_argument("--keyframes", action="store_true", help="passe 1 : voix, alignement, images-clés Flux, planche-contact")
    sb_group.add_argument("--regen", help="avec --keyframes : regénère seulement ces plans (ex. 3,8) avec une autre graine")
    sb_group.add_argument("--render", action="store_true", help="passe 2 : clips Wan (cut/chain : 2.2 5B, flf : VACE) sur les images-clés présentes")
    sb_group.add_argument("--draft", action="store_true", help="passe 2 rapide : 12 pas, pas d'agrandissement")
    sb_group.add_argument("--no-upscale", action="store_true", help="passe 2 : pas de Real-ESRGAN x2")
    sb_group.add_argument("--assemble", action="store_true", help="passe 3 : montage, miniatures, meta.txt")
    a = ap.parse_args()
    if a.list_styles:
        for name, desc in styles.list_styles(): print("%-16s %s" % (name, desc))
        return
    if a.storyboard:
        try:
            sb = storyboard.load(a.storyboard)
            style = styles.load(a.style or sb["style"])
        except storyboard.StoryboardError as e:
            sys.exit("storyboard : %s" % e)
        except voices.VoiceError as e:
            sys.exit("voix : %s" % e)
        except styles.StyleError as e:
            sys.exit("style : %s" % e)
        return run_storyboard(a, sb, style)
    if not a.title or not a.script: ap.error("--title et --script sont obligatoires")
    try:
        style = styles.load(a.style or "default")
    except styles.StyleError as e:
        sys.exit("style : %s" % e)
    slug = a.slug or slugify(a.title)
    work = os.path.join(WORK_ROOT, slug); os.makedirs(work, exist_ok=True)
    LOG = os.path.join(work, "make_short.log")
    script = open(a.script).read().strip() if os.path.exists(a.script) else a.script
    open(os.path.join(work, "script.txt"), "w").write(script + "\n")
    t_all = time.time(); timings = {}
    log("== %s (%s) : %d mots, style %s%s" % (a.title, slug, len(script.split()), style["name"],
        " (alias de %s)" % style["alias_of"] if "alias_of" in style else "") + (", sujet : %s" % a.subject if a.subject else ""))

    voice = os.path.join(work, "voice.wav"); t = time.time(); vcfg = voices.config(style, "fr")
    vdur = tts(script, voice, vcfg, "fr"); timings["voix"] = time.time() - t
    log("voix : %.1f s de parole (%.0f s, %s)" % (vdur, timings["voix"], voices.describe(vcfg)))

    words_path = os.path.join(work, "words.json"); t = time.time()
    wj = whisper_words(voice, words_path); timings["whisper"] = time.time() - t
    srt = os.path.join(work, "subs.srt")
    subprocess.check_call([sys.executable, os.path.join(BIN, "make_srt.py"), words_path, srt, "--max-words", str(a.max_words)], stdout=subprocess.DEVNULL)
    log("whisper : %d mots, SRT %d lignes (%.0f s)" % (len(clean_words(wj)), open(srt).read().count("-->"), timings["whisper"]))

    plans_path = os.path.join(work, "plans.json")
    if a.plans:
        plans = json.load(open(a.plans)); log("plans : %d repris de %s" % (len(plans), a.plans))
        for p in plans:   # plans.json d'avant les styles : pas de prompt vidéo final
            if "video" not in p: p["video"] = styles.video_prompt(style, a.subject, p["motion"])
    else:
        plans = split_plans(clean_words(wj), vdur)
        t = time.time(); url = ollama_url(); done = []
        for p in plans:
            if a.no_llm:
                p["scene"], p["motion"] = fallback_prompts(p)
            else:
                for attempt in range(2):
                    try:
                        p["scene"], p["motion"] = llm_prompts(a.title, script, p, url, a.model, style["ollama_guidance"], a.subject, done); break
                    except Exception as e:
                        log("ollama plan %d, essai %d : %s" % (p["id"], attempt + 1, str(e)[:200]))
                else:
                    p["scene"], p["motion"] = fallback_prompts(p)
            done.append(p["scene"])
            # scene/motion = texte brut d'Ollama ; image/video = prompts finaux envoyés à Flux et Wan
            p["image"] = styles.image_prompt(style, a.subject, p["scene"])
            p["video"] = styles.video_prompt(style, a.subject, p["motion"])
        timings["prompts"] = time.time() - t
        log("plans : %d (%s), prompts en %.0f s" % (len(plans), ", ".join("%.1fs" % (p["end"] - p["start"]) for p in plans), timings["prompts"]))
    json.dump(plans, open(plans_path, "w"), ensure_ascii=False, indent=1)

    in_dir = os.path.join(COMFY_INPUT, slug); os.makedirs(in_dir, exist_ok=True)
    t = time.time(); vram = 0
    for p in plans:
        img = os.path.join(in_dir, "img%02d.png" % p["id"])
        if os.path.exists(img): log("image %d : déjà là" % p["id"]); continue
        r = comfy("flux_schnell_t2i.json", prompt=p["image"], seed=a.seed + p["id"], prefix="shorts/%s/img%02d" % (slug, p["id"]),
                  width=style["image"]["width"], height=style["image"]["height"], steps=style["image"]["steps"])
        shutil.copy(r["files"][0].replace("/opt/ComfyUI/output", COMFY_OUTPUT), img); vram = max(vram, r["vram_peak_mib"])
        log("image %d : %.0f s, VRAM %d MiB" % (p["id"], r["seconds"], r["vram_peak_mib"]))
    timings["images"] = time.time() - t

    t = time.time(); clips = []; vid = style["video"]; fps = vid["fps"]
    def n_frames(sec): return 4 * round((sec * fps - 1) / 4) + 1   # Wan exige 4k+1 images
    max_frames = n_frames(a.max_sec) if a.max_sec is not None else vid["frames"]
    vsteps = a.steps if a.steps is not None else vid["steps"]
    log("vidéo : %dx%d, %d pas, %d i/s, %d images max par clip%s" % (vid["width"], vid["height"], vsteps, fps, max_frames,
        ", négatif du style" if style["negative"] else ""))
    for p in plans:
        span = p["end"] - p["start"]
        frames = min(n_frames(span + FADE), max_frames)
        clip = os.path.join(work, "clip%02d.mp4" % p["id"])
        if not os.path.exists(clip):
            r = comfy("wan22_5b_i2v.json", prompt=p["video"], seed=a.seed + p["id"], image="%s/img%02d.png" % (slug, p["id"]),
                      length=frames, steps=vsteps, fps=fps, width=vid["width"], height=vid["height"], negative=style["negative"],
                      prefix="shorts/%s/clip%02d" % (slug, p["id"]))
            shutil.copy(r["files"][0].replace("/opt/ComfyUI/output", COMFY_OUTPUT), clip); vram = max(vram, r["vram_peak_mib"])
            log("clip %d : %d images, %.0f s, VRAM %d MiB" % (p["id"], frames, r["seconds"], r["vram_peak_mib"]))
        else:
            log("clip %d : déjà là" % p["id"])
        clips.append({"id": p["id"], "file": clip, "span": round(span, 3), "frames": frames})
    timings["clips"] = time.time() - t
    json.dump(clips, open(os.path.join(work, "clips.json"), "w"), indent=1)

    out = os.path.join(OUT_ROOT, slug + ".mp4"); t = time.time()
    font, src = styles.resolve_font(style["subtitles"]["font"])
    if font:
        log("sous-titres : police %s (%s)" % (font, src))
    else:
        font = "DejaVu Sans"; log("sous-titres : police %s introuvable (styles/fonts, fontconfig), repli sur %s" % (style["subtitles"]["font"], font))
    env = {**os.environ, "SUB_STYLE": styles.libass_style(style["subtitles"], font), "FONTS_DIR": styles.FONTS_DIR}
    cmd = [os.path.join(BIN, "assemble.sh"), "--out", out, "--voice", voice]
    if style["subtitles"]["burn"] and not a.no_subs: cmd += ["--srt", srt]
    else: log("sous-titres : non incrustés, .srt écrit à côté")
    for c in clips: cmd += ["--clip", "%s:%s" % (c["file"], c["span"])]
    subprocess.check_call(cmd, stdout=subprocess.DEVNULL, env=env)
    shutil.copy(srt, os.path.join(OUT_ROOT, slug + ".srt")); timings["montage"] = time.time() - t
    total = time.time() - t_all; size = os.path.getsize(out) / 1e6
    log("Short prêt : %s (%.1f s, %.0f Mo) en %.0f min ; VRAM max %d MiB ; %s" % (
        out, ffdur(out), size, total / 60, vram, ", ".join("%s %.0fs" % kv for kv in timings.items())))
    json.dump({"title": a.title, "slug": slug, "style": style["name"], "subject": a.subject, "output": out, "seconds": round(total),
               "timings": {k: round(v) for k, v in timings.items()}, "vram_peak_mib": vram, "plans": len(plans), "size_mb": round(size, 1)},
              open(os.path.join(work, "report.json"), "w"), indent=1)

    if not a.no_notify:
        tok = ntfy_token()
        if tok:
            try:
                http(NTFY, ("Short prêt : %s\n%s (%d plans, %.0f min)" % (a.title, out, len(plans), total / 60)).encode("utf-8"),
                     {"Title": "Short pret : " + slugify(a.title), "Authorization": "Bearer " + tok, "Tags": "clapper"}, raw=True, timeout=30)
                log("ntfy envoyé")
            except Exception as e:
                log("ntfy : échec %s" % e)
        else:
            log("ntfy : pas de jeton (NTFY_TOKEN ou /srv/stack/shorts/.env), notification sautée")
    print(out)

if __name__ == "__main__":
    main()
