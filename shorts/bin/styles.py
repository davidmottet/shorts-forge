"""Préréglages de style du pipeline Shorts : un fichier YAML par style dans styles/.

  load("cartoon-pastel")  -> dict complet (valeurs du YAML + défauts du pipeline pour ce qui manque)
  list_styles()           -> [(nom, description)] triés
  image_prompt(style, subject, text), video_prompt(style, subject, text), libass_style(style["subtitles"])

Clés acceptées (toutes optionnelles sauf name) : name, description, alias, image_suffix, video_suffix, negative,
ollama_guidance, image{steps,width,height}, video{frames,steps,fps,width,height,camera},
subtitles{font,size,color,outline,box_opacity} ou subtitles: none (pas d'incrustation, le .srt est écrit quand même),
voice{<langue>: {engine, voice, reference, reference_text, instruct, seed, speed}} (voir voice.py ; sans réglage pour une
langue : Kokoro comme avant). Une clé inconnue, un type faux ou un style absent = StyleError.
`alias: autre-style` fait pointer un fichier sur un autre (default.yaml -> realiste).
video.frames est un plafond par clip (la longueur réelle suit la durée de la phrase, voir make_short.py) ;
subtitles.size est en pixels sur la hauteur 1920 du Short.
"""
import os, re
import voice as voice_mod
try:
    import yaml
except ImportError:  # message clair plutôt qu'une pile Python
    yaml = None

STYLES_DIR = os.environ.get("SHORTS_STYLES", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "styles"))
FONTS_DIR = os.path.join(STYLES_DIR, "fonts")

# Comportement du pipeline avant les styles (= style "realiste") : tout ce qui manque dans un YAML prend ces valeurs.
DEFAULTS = {
    "description": "",
    "image_suffix": "cinematic, photorealistic, natural light, shallow depth of field, vertical 9:16 composition, no text, no letters, no watermark",
    "video_suffix": "",
    "negative": None,            # None = le négatif déjà présent dans le workflow Wan (officiel, en chinois)
    "ollama_guidance": "",
    "image": {"steps": 4, "width": 768, "height": 1344},
    "video": {"frames": 145, "steps": 12, "fps": 24, "width": 704, "height": 1280, "camera": ""},   # 145 = 6 s à 24 i/s
    "subtitles": {"font": "DejaVu Sans", "size": 113, "color": "#FFFFFF", "outline": "#000000", "box_opacity": 0.6},
}
SCHEMA = {  # clé -> type attendu (ou dict de sous-clés)
    "name": str, "description": str, "alias": str, "image_suffix": str, "video_suffix": str, "negative": str, "ollama_guidance": str,
    "image": {"steps": int, "width": int, "height": int},
    "video": {"frames": int, "steps": int, "fps": int, "width": int, "height": int, "camera": str},
    "subtitles": {"font": str, "size": int, "color": str, "outline": str, "box_opacity": float},
    "voice": "voice",            # {langue: réglage}, vérifié par voice.check
}

class StyleError(Exception):
    pass

def _path(name):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name or ""):
        raise StyleError("nom de style invalide : %r (minuscules, chiffres, - et _)" % name)
    return os.path.join(STYLES_DIR, name + ".yaml")

def _check(section, data, schema, name):
    if not isinstance(data, dict):
        raise StyleError("%s : %s doit être un bloc clé: valeur" % (name, section or "le fichier"))
    for k, v in data.items():
        if k not in schema:
            raise StyleError("%s : clé inconnue %s (attendues : %s)" % (name, (section + "." if section else "") + str(k), ", ".join(schema)))
        want = schema[k]
        if k == "subtitles" and not section and v == "none":
            continue
        if want == "voice":
            if not isinstance(v, dict): raise StyleError("%s : voice doit être un bloc par langue (fr:, en:)" % name)
            for lang, cfg in v.items():
                if not re.fullmatch(r"[a-z]{2}", str(lang)): raise StyleError("%s : voice.%s : code de langue à deux lettres attendu" % (name, lang))
                try: voice_mod.check(lang, cfg, name)
                except voice_mod.VoiceError as e: raise StyleError(str(e))
            continue
        if isinstance(want, dict):
            _check(k, v, want, name)
        elif want is float and isinstance(v, int) and not isinstance(v, bool):
            pass
        elif not isinstance(v, want) or isinstance(v, bool):
            raise StyleError("%s : %s doit être %s, reçu %r" % (name, (section + "." if section else "") + k, want.__name__, v))

def _validate(s):
    n = s["name"]
    for key in ("width", "height"):
        for sec in ("image", "video"):
            if s[sec][key] % 16: raise StyleError("%s : %s.%s doit être un multiple de 16" % (n, sec, key))
    if s["video"]["frames"] % 4 != 1: raise StyleError("%s : video.frames doit valoir 4k+1 (81, 121, 145...)" % n)
    if not 1 <= s["video"]["fps"] <= 60: raise StyleError("%s : video.fps hors de 1..60" % n)
    for sec in ("image", "video"):
        if not 1 <= s[sec]["steps"] <= 100: raise StyleError("%s : %s.steps hors de 1..100" % (n, sec))
    sub = s["subtitles"]
    for key in ("color", "outline"):
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", sub[key]): raise StyleError("%s : subtitles.%s doit être #RRGGBB" % (n, key))
    if not 0 <= sub["box_opacity"] <= 1: raise StyleError("%s : subtitles.box_opacity hors de 0..1" % n)
    if not 8 <= sub["size"] <= 400: raise StyleError("%s : subtitles.size (pixels sur 1920) hors de 8..400" % n)

def load(name, _seen=()):
    """Charge un style par nom ; les clés absentes prennent les valeurs de DEFAULTS."""
    if yaml is None: raise StyleError("PyYAML manque (pip install pyyaml / python3-yaml)")
    path = _path(name)
    if not os.path.isfile(path):
        raise StyleError("style introuvable : %s (attendu %s ; --list-styles pour la liste)" % (name, path))
    try:
        raw = yaml.safe_load(open(path, encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise StyleError("%s : YAML invalide : %s" % (path, e))
    _check("", raw, SCHEMA, name)
    if raw.get("name") is None: raise StyleError("%s : la clé name est obligatoire" % path)
    if "alias" in raw:
        if name in _seen or len(_seen) > 5: raise StyleError("alias en boucle : %s" % " -> ".join(_seen + (name,)))
        s = load(raw["alias"], _seen + (name,))
        s["alias_of"] = raw["alias"]; s["name"] = raw["name"]
        if raw.get("description"): s["description"] = raw["description"]
        return s
    s = {"name": raw["name"], "file": path}
    burn = raw.get("subtitles") != "none"
    if not burn: raw = {**raw, "subtitles": {}}
    for k, d in DEFAULTS.items():
        if isinstance(d, dict):
            s[k] = {**d, **(raw.get(k) or {})}
        else:
            s[k] = raw.get(k, d)
    s["subtitles"]["burn"] = burn          # False : subtitles: none, montage sans incrustation
    s["voice"] = raw.get("voice") or {}
    _validate(s)
    return s

def list_styles():
    out = []
    if os.path.isdir(STYLES_DIR):
        for f in sorted(os.listdir(STYLES_DIR)):
            if not f.endswith(".yaml"): continue
            name = f[:-5]
            try:
                s = load(name)
                desc = s["description"] + (" (alias de %s)" % s["alias_of"] if "alias_of" in s else "")
            except StyleError as e:
                desc = "ERREUR : %s" % e
            out.append((name, desc))
    return out

# ---------- assemblage des prompts et du style de sous-titres ----------
def _join(*parts):
    return ", ".join(p.strip().rstrip(".,; ") for p in parts if p and p.strip())

def image_prompt(style, subject, text):
    return _join(subject, text, style["image_suffix"])

def video_prompt(style, subject, text):
    return _join(subject, text, style["video"]["camera"], style["video_suffix"])

def _ass_color(hex_rgb, alpha=0):
    r, g, b = hex_rgb[1:3], hex_rgb[3:5], hex_rgb[5:7]
    return "&H%02X%s%s%s" % (alpha, b.upper(), g.upper(), r.upper())

def libass_style(sub, font_name=None):
    """Chaîne force_style pour le filtre subtitles de ffmpeg. size en pixels sur 1920 -> unités libass (PlayResY 288)."""
    size = max(1, round(sub["size"] * 288 / 1920))
    box_alpha = round((1 - sub["box_opacity"]) * 255)
    return ("FontName=%s,FontSize=%d,Bold=1,PrimaryColour=%s,OutlineColour=%s,Outline=1,Shadow=0,BorderStyle=4,BackColour=%s,"
            "Alignment=2,MarginV=45,MarginL=30,MarginR=30") % (font_name or sub["font"], size, _ass_color(sub["color"]),
                                                               _ass_color(sub["outline"]), _ass_color(sub["outline"], box_alpha))

def resolve_font(name):
    """Cherche la police dans styles/fonts (fc-scan : famille, nom complet, nom PostScript) puis dans fontconfig.
    Retourne (nom de famille à donner à libass, origine) ou (None, None) si introuvable."""
    import subprocess
    def run(cmd):
        try: return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout
        except Exception: return ""
    key = name.strip().lower()
    if os.path.isdir(FONTS_DIR):
        for f in sorted(os.listdir(FONTS_DIR)):
            if not f.lower().endswith((".ttf", ".otf")): continue
            out = run(["fc-scan", "--format", "%{family}|%{fullname}|%{postscriptname}", os.path.join(FONTS_DIR, f)])
            names = [n.strip().lower() for part in out.split("|") for n in part.split(",")]
            if key in names:
                return out.split("|")[0].split(",")[0].strip(), os.path.join(FONTS_DIR, f)
    for line in run(["fc-list", ":", "family"]).splitlines():
        fams = [x.strip() for x in line.split(",")]
        if key in [x.lower() for x in fams]:
            return fams[0], "fontconfig"
    return None, None

if __name__ == "__main__":
    import json, sys
    for n, d in list_styles(): print("%-16s %s" % (n, d))
    if len(sys.argv) > 1: print(json.dumps(load(sys.argv[1]), ensure_ascii=False, indent=1))
