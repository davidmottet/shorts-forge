"""Mode storyboard du pipeline Shorts : fonctions pures (format, alignement, planche-contact, montage, miniatures).

Un storyboard est un JSON : title, slug, style, subject, narration (texte complet dit par la voix), shots (plans) et
youtube (titre, description, tags, thumbnail_shot). narration (du Short et de chaque plan) et youtube s'écrivent en texte
simple (= français, ancien format) ou par langue : {"fr": "…", "en": "…"}, youtube {"thumbnail_shot": 2, "fr": {…}, "en": {…}}. Chaque plan : id (1..n dans l'ordre), narration (phrases entières de
la narration, dans l'ordre, sans trou ni chevauchement), visual (ce qu'on voit, sans le style ni le sujet récurrent),
camera (optionnel), continuity = cut | chain | flf, end_visual (obligatoire pour flf). max_sec (optionnel, 2..8) : durée
maximale d'un clip, prime sur video.frames du style (--max-sec prime sur les deux).

  load(path)                      -> dict validé (StoryboardError sinon, message en français), vu dans sa langue principale
  localize(sb, lang)              -> le même storyboard vu dans une autre langue de sa narration
  align(shots, words, voice_dur)  -> remplit start/end/span de chaque plan d'après les mots horodatés de Whisper
  n_frames(span, fps)             -> nombre d'images Wan (4k+1) couvrant span + une marge
  contact_sheet(...)              -> planche-contact PNG (Pillow, importé seulement ici)
  montage(...)                    -> montage ffmpeg à coupes franches (fondu seulement entre deux cut très différents)
  plan_fit(...), fit_segment(...) -> montage adaptatif : un plan ajusté à la durée de sa phrase (coupe, ralenti, zoom)
  thumbnails(...), meta_txt(...)  -> miniatures 1080x1920 et 1280x720, meta.txt pour YouTube Studio

Ce module ne dépend pas de make_short.py : l'orchestration des trois passes est dans make_short.run_storyboard().
"""
import difflib, json, math, os, re, subprocess, textwrap, time, unicodedata

CONTINUITY = ("cut", "chain", "flf")
MARGIN = 0.25          # s ajoutées à la durée de la narration d'un plan pour la longueur de son clip
MAX_SLOWDOWN = 1.25    # un clip plus court que son plan est ralenti au plus de ce facteur, puis figé
FADE = 0.25            # durée du fondu entre deux plans "cut" très différents
FADE_THRESHOLD = 0.20  # écart moyen (0..1) entre la dernière image d'un clip et la première du suivant au-delà duquel on fond
HOLD_ZOOM = 0.06       # montage adaptatif : zoom total (6 %) sur la dernière image tenue, réparti sur toute la durée tenue
EXTEND_AFTER = 2.5     # montage adaptatif : au-delà de ce manque (s) après ralenti, le clip est prolongé par Wan

class StoryboardError(Exception):
    pass

def slugify(s):   # identique à make_short.slugify
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:40] or "short"

def _text(s):
    return re.sub(r"\s+", " ", str(s).replace("’", "'").replace("‘", "'")).strip()

# ---------- format ----------
LANG_RE = re.compile(r"[a-z]{2}")
DEFAULT_LANG = "fr"   # langue d'une narration écrite en simple texte (ancien format)

def _by_lang(v, where):
    """Texte simple (= français, ancien format) ou objet {"fr": "…", "en": "…"} -> {langue: texte}."""
    if isinstance(v, str):
        return {DEFAULT_LANG: _text(v)} if _text(v) else {}
    if isinstance(v, dict):
        out = {}
        for k, x in v.items():
            if not LANG_RE.fullmatch(str(k)) or not isinstance(x, str):
                raise StoryboardError("%s : objet par langue attendu, {\"fr\": \"…\", \"en\": \"…\"} (codes à deux lettres), reçu la clé %r" % (where, k))
            if _text(x): out[k] = _text(x)
        return out
    raise StoryboardError("%s : texte, ou objet par langue {\"fr\": \"…\", \"en\": \"…\"}" % where)

def _check_follow(full_text, shots, lang):
    """La narration des plans dans cette langue, bout à bout, doit redonner la narration complète."""
    full = _tokens(full_text); pos = 0
    for s in shots:
        toks = _tokens(s["narrations"][lang])
        if [t for t, _ in full[pos:pos + len(toks)]] != [t for t, _ in toks]:
            exp = " ".join(t for t, _ in full[pos:pos + 8])
            raise StoryboardError("plan %d (%s) : la narration ne suit pas le texte complet. Attendu vers « %s… », reçu « %s… »"
                                  % (s["id"], lang, exp, s["narrations"][lang][:60]))
        pos += len(toks)
    if pos != len(full):
        raise StoryboardError("narration %s : le texte complet continue après le dernier plan : « %s… »" % (lang, " ".join(t for t, _ in full[pos:pos + 8])))

def _youtube(yt, n_shots, title, langs):
    """youtube à plat (ancien format, = français) ou par langue {"thumbnail_shot": 2, "fr": {...}, "en": {...}}."""
    if not isinstance(yt, dict): raise StoryboardError("youtube doit être un objet")
    ts = yt.get("thumbnail_shot", 1)
    if not isinstance(ts, int) or not 1 <= ts <= n_shots: raise StoryboardError("youtube.thumbnail_shot doit être un id de plan (1..%d)" % n_shots)
    per = {k: v for k, v in yt.items() if LANG_RE.fullmatch(k)}
    flat = {k: yt[k] for k in ("title", "description", "tags") if k in yt}
    if per and flat: raise StoryboardError("youtube : soit à plat (title, description, tags), soit par langue (\"fr\": {...}), pas les deux")
    if not per: per = {DEFAULT_LANG: flat}
    out = {}
    for lang in langs:
        v = per.get(lang, {})
        if not isinstance(v, dict): raise StoryboardError("youtube.%s doit être un objet (title, description, tags)" % lang)
        tags = v.get("tags", [])
        if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags): raise StoryboardError("youtube.%s.tags doit être une liste de textes" % lang)
        out[lang] = {"title": _text(v.get("title") or title), "description": str(v.get("description", "")).strip(),
                     "tags": [t.strip() for t in tags if t.strip()], "thumbnail_shot": ts}
    return out

def load(path):
    """Storyboard validé. narration (Short et plans) et youtube peuvent être donnés par langue ; d["langs"] = langues de la
    narration complète, d["lang"] = langue principale (fr si présente). Les champs narration / youtube du résultat sont ceux
    de la langue principale, comme avant ; d["narrations"], s["narrations"], d["youtubes"] gardent toutes les langues
    (localize() donne le storyboard vu dans une autre langue)."""
    try:
        d = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise StoryboardError("%s : %s" % (path, e))
    if not isinstance(d, dict): raise StoryboardError("le storyboard doit être un objet JSON")
    for k in ("title", "narration", "shots"):
        if not d.get(k): raise StoryboardError("clé obligatoire absente ou vide : %s" % k)
    d["multilang"] = isinstance(d["narration"], dict)   # nouveau format : sorties nommées par langue (<slug>.fr.srt…)
    d["narrations"] = _by_lang(d["narration"], "narration")
    if not d["narrations"]: raise StoryboardError("clé obligatoire absente ou vide : narration")
    langs = list(d["narrations"])
    shots = d["shots"]
    if not isinstance(shots, list): raise StoryboardError("shots doit être une liste")
    for i, s in enumerate(shots, 1):
        if not isinstance(s, dict): raise StoryboardError("plan %d : doit être un objet" % i)
        if s.get("id") != i: raise StoryboardError("plan %d : id attendu %d, reçu %r (ids = 1..n dans l'ordre)" % (i, i, s.get("id")))
        s["narrations"] = _by_lang(s.get("narration", ""), "plan %d : narration" % i)
        for lang in langs:
            if lang not in s["narrations"]: raise StoryboardError("plan %d : narration %s manquante (la narration complète existe en %s)" % (i, lang, ", ".join(langs)))
        extra = [l for l in s["narrations"] if l not in langs]
        if extra: raise StoryboardError("plan %d : narration en %s, absente de la narration complète" % (i, ", ".join(extra)))
        if not _text(s.get("visual", "")): raise StoryboardError("plan %d : visual manquant" % i)
        c = s.get("continuity", "cut")
        if c not in CONTINUITY: raise StoryboardError("plan %d : continuity doit valoir %s, reçu %r" % (i, "/".join(CONTINUITY), c))
        s["continuity"] = c
        s["camera"] = _text(s.get("camera", "") or "")
        s["visual"] = _text(s["visual"])
        s["end_visual"] = _text(s.get("end_visual", "") or "")
        if c == "flf" and not s["end_visual"]: raise StoryboardError("plan %d : continuity flf exige end_visual" % i)
        if c == "chain" and i == 1: raise StoryboardError("plan 1 : ne peut pas être chain (pas de plan précédent)")
        if c == "chain" and i >= 3 and shots[i - 2]["continuity"] == "chain" and shots[i - 3]["continuity"] == "chain":
            raise StoryboardError("plan %d : trois chain à la suite (deux au plus)" % i)
    for lang in langs:
        _check_follow(d["narrations"][lang], shots, lang)
    d["langs"] = langs; d["lang"] = DEFAULT_LANG if DEFAULT_LANG in langs else langs[0]
    d["title"] = _text(d["title"])
    d["slug"] = slugify(d.get("slug") or d["title"])
    d["style"] = d.get("style") or "default"; d["subject"] = _text(d.get("subject", "") or "")
    ms = d.get("max_sec")
    if ms is not None and (isinstance(ms, bool) or not isinstance(ms, (int, float)) or not 2 <= ms <= 8):
        raise StoryboardError("max_sec doit être un nombre de secondes entre 2 et 8 (durée max d'un clip), reçu %r" % ms)
    d["max_sec"] = ms
    d["youtubes"] = _youtube(d.get("youtube") or {}, len(shots), d["title"], langs)
    return localize(d, d["lang"])

def localize(sb, lang):
    """Le storyboard vu dans la langue lang : narration, narration de chaque plan et youtube pris dans cette langue."""
    if lang not in sb["langs"]:
        raise StoryboardError("langue %s absente du storyboard (narration en %s)" % (lang, ", ".join(sb["langs"])))
    sb["narration"] = sb["narrations"][lang]; sb["youtube"] = sb["youtubes"][lang]; sb["lang"] = lang
    for s in sb["shots"]:
        s["narration"] = s["narrations"][lang]
    return sb

# ---------- alignement sur les mots Whisper ----------
def _norm(w):
    w = unicodedata.normalize("NFKD", w.replace("’", "'").lower()).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9']", "", w)

def _tokens(text):
    """[(jeton normalisé, index du mot d'origine)] ; "s'approcha" donne deux jetons pour tolérer les coupes de Whisper."""
    out = []
    for i, w in enumerate(text.split()):
        for t in _norm(w).split("'"):
            if t: out.append((t, i))
    return out

def align(shots, words, voice_dur):
    """words = make_short.clean_words(...) : [{"word","start","end"}]. Début d'un plan = horodatage de son premier mot
    (plan 1 : 0), fin = début du plan suivant (dernier : fin de la voix). Un mot que Whisper n'a pas rendu est interpolé.
    Retourne le taux de mots reconnus (0..1) pour le journal."""
    script, owner = [], []
    for s in shots:
        toks = _tokens(s["narration"])
        script += [t for t, _ in toks]; owner += [s["id"]] * len(toks)
    wtok, wtime = [], []
    for w in words:
        for t in _norm(w["word"]).split("'"):
            if t: wtok.append(t); wtime.append(w["start"])
    match = [None] * len(script)
    for a, b, n in difflib.SequenceMatcher(None, script, wtok, autojunk=False).get_matching_blocks():
        for k in range(n): match[a + k] = wtime[b + k]
    # interpolation des trous
    known = [i for i, t in enumerate(match) if t is not None]
    if not known: raise StoryboardError("aucun mot de la narration reconnu dans la transcription Whisper")
    times = list(match)
    for i in range(len(times)):
        if times[i] is None:
            prev = max([k for k in known if k < i], default=None); nxt = min([k for k in known if k > i], default=None)
            if prev is None: times[i] = max(0.0, times[nxt] - 0.3 * (nxt - i))
            elif nxt is None: times[i] = min(voice_dur, times[prev] + 0.3 * (i - prev))
            else: times[i] = times[prev] + (times[nxt] - times[prev]) * (i - prev) / (nxt - prev)
    starts = {}
    for i, sid in enumerate(owner):
        starts.setdefault(sid, times[i])
    for n, s in enumerate(shots):
        s["start"] = 0.0 if n == 0 else round(max(starts[s["id"]], shots[n - 1]["start"] + 0.5), 3)
    for n, s in enumerate(shots):   # end du plan n = start du plan n+1 une fois tous les starts fixés
        s["end"] = shots[n + 1]["start"] if n + 1 < len(shots) else round(voice_dur, 3)
        s["span"] = round(s["end"] - s["start"], 3)
    return len(known) / len(script)

def n_frames(span, fps, margin=MARGIN):
    """Images Wan (4k+1) couvrant span + margin, arrondi au-dessus."""
    return 4 * math.ceil(((span + margin) * fps - 1) / 4) + 1

# ---------- planche-contact ----------
def _font(path, size):
    from PIL import ImageFont
    try: return ImageFont.truetype(path, size)
    except OSError: return ImageFont.load_default(size)

def _wrap(draw, text, font, width):
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if draw.textlength(t, font=font) <= width: cur = t
        else:
            if cur: lines.append(cur)
            cur = w
    if cur: lines.append(cur)
    return lines

def contact_sheet(sb, shots, out_png, font_path, images, subject_png=None, cols=3, tw=360, th=640, max_sec=None):
    """images : {id: chemin de l'image-clé} ; images[(id, "end")] pour l'image de fin des plans flf.
    Une vignette par plan (plus une « fin » pour flf, plus la référence sujet), numérotée, légende = narration, durée,
    continuité, caméra ; avertissement si le plan est plus long que le plafond du style (max_sec)."""
    from PIL import Image, ImageDraw
    tiles = []
    for s in shots:
        warn = ""
        if max_sec and s.get("span") and s["span"] > max_sec + 0.05:
            warn = "%.1f s > %.0f s : découper le plan ou --max-sec" % (s["span"], max_sec)
        head = "#%d · %s" % (s["id"], s["continuity"]) + (" · %s" % s["camera"] if s["camera"] else "") + (" · %.1f s" % s["span"] if s.get("span") is not None else "")
        note = "part de la dernière image du plan %d" % (s["id"] - 1) if s["continuity"] == "chain" else ""
        tiles.append((images.get(s["id"]), head, s["narration"], note, warn))
        if s["continuity"] == "flf":
            tiles.append((images.get((s["id"], "end")), "#%d · image de fin" % s["id"], s["end_visual"], "", ""))
    if subject_png: tiles.append((subject_png, "Référence sujet", sb["subject"], "image de référence pour les plans flf", ""))
    pad, cap_h, header_h = 24, 230, 120
    rows = math.ceil(len(tiles) / cols)
    W = pad + cols * (tw + pad); H = header_h + rows * (th + cap_h + pad)
    im = Image.new("RGB", (W, H), (28, 28, 34)); d = ImageDraw.Draw(im)
    f_title, f_head, f_txt, f_small = _font(font_path, 34), _font(font_path, 22), _font(font_path, 20), _font(font_path, 17)
    d.text((pad, 22), sb["title"], font=f_title, fill=(255, 255, 255))
    total = shots[-1]["end"] if shots and shots[-1].get("end") else 0
    d.text((pad, 70), "style %s · %d plans · %.0f s · %s · cut = indépendant, chain = enchaîné, flf = début puis fin" % (
        sb["style"], len(shots), total, time.strftime("%d/%m/%Y %H:%M")), font=f_small, fill=(180, 180, 190))
    for n, (path, head, text, note, warn) in enumerate(tiles):
        x = pad + (n % cols) * (tw + pad); y = header_h + (n // cols) * (th + cap_h + pad)
        if path and os.path.exists(path):
            t = Image.open(path).convert("RGB"); t.thumbnail((tw, th)); im.paste(t, (x + (tw - t.width) // 2, y))
        else:
            d.rectangle([x, y, x + tw, y + th], outline=(90, 90, 100), width=2); d.text((x + 20, y + th // 2), "(pas d'image)", font=f_txt, fill=(150, 150, 160))
        d.rectangle([x, y, x + 54, y + 36], fill=(255, 200, 60)); d.text((x + 8, y + 4), head.split(" ·")[0], font=f_head, fill=(20, 20, 20))
        yy = y + th + 8
        d.text((x, yy), head, font=f_head, fill=(255, 220, 120)); yy += 30
        for line in _wrap(d, text, f_txt, tw)[:6]:
            d.text((x, yy), line, font=f_txt, fill=(235, 235, 240)); yy += 25
        if note: d.text((x, yy), note, font=f_small, fill=(150, 190, 255)); yy += 22
        if warn: d.text((x, yy), "! " + warn, font=f_small, fill=(255, 110, 110))
    os.makedirs(os.path.dirname(out_png), exist_ok=True)
    im.save(out_png, optimize=True)
    return out_png

# ---------- montage ----------
def ffdur(path):
    return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path]).decode().strip())

def frame_count(path):
    out = subprocess.check_output(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", path]).decode().strip()
    return int(out)

def extract_frame(video, out_png, last=True):
    """Dernière (ou première) image d'un clip, en PNG sans perte."""
    if last:
        vf = "select=eq(n\\,%d)" % (frame_count(video) - 1)
        cmd = ["ffmpeg", "-v", "error", "-y", "-i", video, "-vf", vf, "-vsync", "0", "-frames:v", "1", out_png]
    else:
        cmd = ["ffmpeg", "-v", "error", "-y", "-i", video, "-frames:v", "1", out_png]
    subprocess.check_call(cmd)
    return out_png

def image_diff(a, b, size=(36, 64)):
    """Écart moyen 0..1 entre deux images (niveaux de gris, réduites) : ~0 identiques, > 0,2 scènes très différentes."""
    from PIL import Image
    ia = Image.open(a).convert("L").resize(size); ib = Image.open(b).convert("L").resize(size)
    pa, pb = ia.tobytes(), ib.tobytes()
    return sum(abs(x - y) for x, y in zip(pa, pb)) / (255.0 * len(pa))

def montage(segments, voice, srt, out_mp4, sub_style, fonts_dir, fps=30, log=print):
    """segments : [{"file", "span", "fade_before": bool}] dans l'ordre. Chaque segment occupe exactement span secondes
    (coupe franche au début) ; un clip plus court est ralenti (≤ MAX_SLOWDOWN) puis figé ; le dernier s'étire jusqu'à la fin
    de la voix. fade_before : fondu FADE s avec le segment précédent (sinon coupe)."""
    vdur = ffdur(voice); n = len(segments)
    total = sum(s["span"] for s in segments); target = max(total, vdur + 0.4)
    spans = [s["span"] for s in segments]; spans[-1] = round(spans[-1] + target - total, 3)
    inputs, flt = [], ""
    for i, s in enumerate(segments):
        inputs += ["-i", s["file"]]
        need = spans[i] + (FADE if i + 1 < n and segments[i + 1]["fade_before"] else 0)
        cdur = ffdur(s["file"]); slow = min(MAX_SLOWDOWN, max(1.0, need / cdur)) if cdur > 0 else 1.0
        if slow > 1.02: log("montage : plan %d ralenti ×%.2f (%.1f s de clip pour %.1f s)" % (i + 1, slow, cdur, need))   # en deçà : arrondi à l'image
        flt += ("[%d:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,setpts=%.4f*PTS,fps=%d,"
                "tpad=stop_mode=clone:stop_duration=60,trim=duration=%.3f,setpts=PTS-STARTPTS,fps=%d,format=yuv420p,settb=AVTB[v%d];") % (i, slow, fps, need, fps, i)
    cur, length = "v0", spans[0] + (FADE if n > 1 and segments[1]["fade_before"] else 0)
    for i in range(1, n):
        nxt = "x%d" % i if i + 1 < n else "xv"
        if segments[i]["fade_before"]:
            flt += "[%s][v%d]xfade=transition=fade:duration=%.3f:offset=%.3f,settb=AVTB[%s];" % (cur, i, FADE, length - FADE, nxt)
            length = length - FADE
        else:
            flt += "[%s][v%d]concat=n=2:v=1:a=0,settb=AVTB[%s];" % (cur, i, nxt)   # settb : concat et xfade exigent la même base de temps
        length += spans[i] + (FADE if i + 1 < n and segments[i + 1]["fade_before"] else 0)
        cur = nxt
    if n == 1: flt += "[v0]null[xv];"
    if srt: flt += "[xv]subtitles='%s':force_style='%s'%s[vout]" % (srt, sub_style, ":fontsdir='%s'" % fonts_dir if fonts_dir else "")
    else: flt += "[xv]null[vout]"
    enc = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    codecs = [["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "23", "-b:v", "0", "-maxrate", "12M", "-bufsize", "24M"]] if "h264_nvenc" in enc else []
    codecs.append(["-c:v", "libx264", "-preset", "medium", "-crf", "20"])
    os.makedirs(os.path.dirname(out_mp4), exist_ok=True)
    for vc in codecs:
        cmd = ["ffmpeg", "-v", "error", "-y"] + inputs + ["-i", voice, "-filter_complex", flt, "-map", "[vout]", "-map", "%d:a" % n] + vc + \
              ["-pix_fmt", "yuv420p", "-r", str(fps), "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-t", "%.3f" % target, "-movflags", "+faststart", out_mp4]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode == 0: return out_mp4, vc[1]
        log("montage : %s a échoué : %s" % (vc[1], r.stderr.strip()[-1500:]))
    raise RuntimeError("montage impossible")

# ---------- montage adaptatif (la voix commande) ----------
def plan_fit(need, avail):
    """Ce qu'il faut faire d'un plan de need secondes avec avail secondes d'images : (action, ralenti, tenue en s)."""
    if avail >= need - 0.02: return ("coupé" if avail - need > 0.05 else "juste"), 1.0, 0.0
    slow = min(MAX_SLOWDOWN, need / avail)
    hold = max(0.0, need - avail * slow)
    return ("ralenti ×%.2f" % slow + (" + zoom %.1f s" % hold if hold > 0.04 else "")), slow, (hold if hold > 0.04 else 0.0)

def fit_segment(files, need, out_mp4, fps=30, tmp_dir=None):
    """Un plan de durée exacte need (s), en 1080x1920, à partir de ses clips (le clip, puis sa prolongation Wan qui part de
    sa dernière image : la première image de la prolongation est sautée). Trop long : coupé. Trop court : ralenti jusqu'à
    MAX_SLOWDOWN, puis la dernière image est tenue avec un zoom lent (HOLD_ZOOM) au lieu d'être figée.
    Retourne (action, ralenti, tenue) ; fichier intermédiaire presque sans perte (x264 crf 12), réencodé au montage."""
    avail = sum(ffdur(f) for f in files) - (len(files) - 1) / 24.0
    action, slow, hold = plan_fit(need, avail)
    tmp_dir = tmp_dir or os.path.dirname(out_mp4)
    base = os.path.join(tmp_dir, os.path.basename(out_mp4)[:-4] + "_base.mp4") if hold else out_mp4
    inputs, flt = [], ""
    for i, f in enumerate(files):
        inputs += ["-i", f]
        flt += "[%d:v]%sscale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,fps=%d,format=yuv420p,settb=AVTB[c%d];" % (
            i, "trim=start_frame=1,setpts=PTS-STARTPTS," if i else "", fps, i)
    flt += "".join("[c%d]" % i for i in range(len(files))) + "concat=n=%d:v=1:a=0,setpts=%.4f*PTS,fps=%d,trim=duration=%.3f,setpts=PTS-STARTPTS[v]" % (
        len(files), slow, fps, need - hold)
    enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "12", "-pix_fmt", "yuv420p", "-r", str(fps)]
    subprocess.run(["ffmpeg", "-v", "error", "-y"] + inputs + ["-filter_complex", flt, "-map", "[v]", "-an"] + enc + [base], check=True)
    if hold:
        last = base[:-4] + "_last.png"; extract_frame(base, last, last=True)
        n = max(1, round(hold * fps)); hold_mp4 = base[:-4] + "_hold.mp4"
        # image agrandie x2 avant zoompan : sans cela le zoom avance par pixels entiers et tremble
        zoom = ("scale=2160:3840:flags=lanczos,zoompan=z='1+%.4f*on/%d':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s=1080x1920:fps=%d,"
                "format=yuv420p") % (HOLD_ZOOM, n, fps)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-loop", "1", "-framerate", str(fps), "-i", last, "-vf", zoom, "-frames:v", str(n)] + enc + [hold_mp4], check=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", base, "-i", hold_mp4, "-filter_complex",
                        "[0:v]settb=AVTB[a];[1:v]settb=AVTB[b];[a][b]concat=n=2:v=1:a=0[v]", "-map", "[v]"] + enc + [out_mp4], check=True)
        for f in (base, hold_mp4, last): os.remove(f)
    return action, slow, hold

# ---------- miniatures et métadonnées ----------
def thumbnails(key_png, out_vertical, out_wide):
    """1080x1920 (recadrage 9:16 + Lanczos) et 1280x720 (image centrée sur fond flouté) depuis l'image-clé."""
    from PIL import Image, ImageFilter, ImageEnhance
    im = Image.open(key_png).convert("RGB")
    w, h = im.size
    if w / h > 9 / 16: nw = int(h * 9 / 16); im = im.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
    else: nh = int(w * 16 / 9); im = im.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))
    im.resize((1080, 1920), Image.LANCZOS).save(out_vertical, optimize=True)
    bg = im.resize((1280, int(1280 * im.height / im.width)), Image.LANCZOS)
    bg = bg.crop((0, (bg.height - 720) // 2, 1280, (bg.height - 720) // 2 + 720)).filter(ImageFilter.GaussianBlur(28))
    bg = ImageEnhance.Brightness(bg).enhance(0.6)
    fg = im.resize((405, 720), Image.LANCZOS); bg.paste(fg, ((1280 - 405) // 2, 0))
    bg.save(out_wide, optimize=True)
    return out_vertical, out_wide

def meta_txt(sb, out_path, mp4=None):
    yt = sb["youtube"]
    lines = ["TITRE", yt["title"], "", "DESCRIPTION", yt["description"], "", "TAGS (à coller dans le champ Balises)", ", ".join(yt["tags"]), ""]
    if mp4: lines += ["FICHIER", mp4, ""]
    lines += ["Miniature : thumbnail.png (1080x1920) ou thumbnail_1280x720.png (16:9, fond flouté), plan %d (la même pour toutes les langues)." % yt["thumbnail_shot"]]
    open(out_path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    return out_path
