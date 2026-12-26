#!/usr/bin/env python3
"""Voix des Shorts : un moteur et une voix par langue, d'après la clé voice du style.

  config(style, lang)               -> réglage de voix de cette langue (style, sinon défaut)
  speak(text, out_wav, cfg, lang)   -> écrit le wav, retourne sa durée (s)
  signature(cfg, lang, text)        -> empreinte (moteur, voix, texte) pour savoir si une voix déjà rendue est à refaire

Clé voice d'un style (voir styles.py) : voice: {fr: {engine: qwen, voice: claire-fr}, en: {...}} ; par langue :
  engine     kokoro | qwen | chatterbox (chatterbox : non installé)
  voice      kokoro : nom ou mélange Kokoro (ff_siwis, "ff_siwis(2)+af_nicole(1)") ; qwen : voix figée de /srv/ai/voices
  reference  qwen : fichier audio sous /srv/ai/voices, à la place de voice (+ reference_text, transcription de l'extrait)
  instruct   qwen : description de la voix, lecture directe par VoiceDesign (moins stable d'un Short à l'autre qu'une voix figée)
  seed       qwen : graine (1234 par défaut)
  speed      1.0 par défaut
Sans réglage pour la langue : Kokoro ff_siwis en français (variables KOKORO_VOICE, KOKORO_SPEED, comme avant), Kokoro
af_heart en anglais. Avant Qwen, ComfyUI est prié de libérer la VRAM ; après, Qwen est déchargé (son processus se termine).

  voice.py [--style papier-decoupe] [--lang en] "texte"|fichier.txt sortie.wav
"""
import hashlib, json, os, subprocess, sys, time, urllib.error, urllib.request

KOKORO = os.environ.get("KOKORO_URL", "https://kokoro.lan.example.com")
QWEN = os.environ.get("QWEN_URL", "https://qwen.lan.example.com")
COMFY = os.environ.get("COMFY_URL", "https://comfy.lan.example.com")
ENGINES = ("kokoro", "qwen", "chatterbox")
KEYS = {"engine": str, "voice": str, "reference": str, "reference_text": str, "instruct": str, "seed": int, "speed": float}
KOKORO_DEFAULT = {"fr": "ff_siwis", "en": "af_heart"}
KOKORO_LANG = {"fr": "f", "es": "e", "it": "i", "pt": "p", "hi": "h", "ja": "j", "zh": "z"}   # en : a (américain) ou b (britannique)

class VoiceError(Exception):
    pass

def check(lang, cfg, where):
    """Validation d'un réglage de voix (appelée par styles.py)."""
    if not isinstance(cfg, dict): raise VoiceError("%s : voice.%s doit être un bloc clé: valeur" % (where, lang))
    for k, v in cfg.items():
        if k not in KEYS: raise VoiceError("%s : clé inconnue voice.%s.%s (attendues : %s)" % (where, lang, k, ", ".join(KEYS)))
        want = KEYS[k]
        ok = isinstance(v, (int, float)) and not isinstance(v, bool) if want is float else isinstance(v, want) and not isinstance(v, bool)
        if not ok: raise VoiceError("%s : voice.%s.%s doit être %s, reçu %r" % (where, lang, k, want.__name__, v))
    eng = cfg.get("engine", "kokoro")
    if eng not in ENGINES: raise VoiceError("%s : voice.%s.engine doit valoir %s, reçu %r" % (where, lang, "/".join(ENGINES), eng))
    if eng == "qwen" and sum(k in cfg for k in ("voice", "reference", "instruct")) != 1:
        raise VoiceError("%s : voice.%s (qwen) : donner exactement un de voice, reference, instruct" % (where, lang))
    if eng == "chatterbox" and "reference" not in cfg:
        raise VoiceError("%s : voice.%s (chatterbox) : reference obligatoire" % (where, lang))
    if not 0.5 <= float(cfg.get("speed", 1.0)) <= 2.0: raise VoiceError("%s : voice.%s.speed hors de 0.5..2.0" % (where, lang))

def config(style, lang):
    cfg = dict((style or {}).get("voice", {}).get(lang) or {})
    if not cfg:
        if lang == "fr":   # comportement d'avant les voix par langue, à l'octet près
            return {"engine": "kokoro", "voice": os.environ.get("KOKORO_VOICE", "ff_siwis"), "speed": float(os.environ.get("KOKORO_SPEED", "1.0")), "default": True}
        cfg = {"engine": "kokoro", "voice": KOKORO_DEFAULT.get(lang, "af_heart"), "default": True}
    cfg.setdefault("engine", "kokoro"); cfg.setdefault("speed", 1.0)
    if cfg["engine"] == "kokoro": cfg.setdefault("voice", KOKORO_DEFAULT.get(lang, "af_heart"))
    if cfg["engine"] == "qwen": cfg.setdefault("seed", 1234)
    return cfg

def describe(cfg):
    who = cfg.get("voice") or cfg.get("reference") or "description « %s… »" % cfg.get("instruct", "")[:40]
    return "%s %s%s" % (cfg["engine"], who, "" if float(cfg.get("speed", 1.0)) == 1.0 else ", vitesse %s" % cfg["speed"])

def signature(cfg, lang, text):
    keep = {k: cfg[k] for k in sorted(cfg) if k != "default"}
    return hashlib.sha1(json.dumps([keep, lang, text], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]

def _post(url, body, timeout=900):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()

def wait_ready(url, log, limit=120):
    """Après un déchargement, le service Qwen redémarre (quelques secondes) : on attend qu'il réponde."""
    t = time.time()
    while True:
        try:
            with urllib.request.urlopen(url + "/health", timeout=10) as r:
                if r.status == 200: return
        except Exception:
            pass
        if time.time() - t > limit: raise VoiceError("service de voix %s injoignable depuis %d s" % (url, limit))
        time.sleep(2)

def ffdur(path):
    return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path]).decode().strip())

def speak(text, out, cfg, lang, log=print):
    eng = cfg["engine"]
    if eng == "kokoro":
        lc = KOKORO_LANG.get(lang) or ("b" if cfg["voice"].startswith("b") else "a")
        body = {"model": "kokoro", "input": text, "voice": cfg["voice"], "speed": float(cfg["speed"]), "response_format": "wav", "lang_code": lc}
        open(out, "wb").write(_post(KOKORO + "/v1/audio/speech", body, timeout=600))
    elif eng == "qwen":
        try:   # ComfyUI garde ses modèles en VRAM entre deux rendus : on la lui fait rendre avant de charger Qwen
            _post(COMFY + "/free", {"unload_models": True, "free_memory": True}, timeout=60)
        except Exception as e:
            log("voix : ComfyUI n'a pas libéré la VRAM (%s), on tente quand même" % e)
        body = {"input": text, "language": lang, "seed": cfg["seed"], "speed": float(cfg["speed"])}
        for k in ("voice", "reference", "reference_text", "instruct"):
            if k in cfg: body[k] = cfg[k]
        try:
            for attempt in range(3):   # 502/503 : le service redémarre entre deux voix, on attend qu'il revienne
                try:
                    wait_ready(QWEN, log); open(out, "wb").write(_post(QWEN + "/v1/audio/speech", body)); break
                except urllib.error.HTTPError as e:
                    if e.code not in (502, 503) or attempt == 2: raise
                    time.sleep(3)
        finally:
            try: _post(QWEN + "/v1/unload", {}, timeout=30)
            except Exception as e: log("voix : déchargement de Qwen impossible (%s)" % e)
    else:
        raise VoiceError("moteur %s non installé sur forge" % eng)
    return ffdur(out)

if __name__ == "__main__":
    import argparse
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import styles
    ap = argparse.ArgumentParser(); ap.add_argument("--style"); ap.add_argument("--lang", default="fr")
    ap.add_argument("text"); ap.add_argument("out")
    a = ap.parse_args()
    text = open(a.text).read().strip() if os.path.isfile(a.text) else a.text
    try:
        cfg = config(styles.load(a.style) if a.style else None, a.lang)
        dur = speak(text, a.out, cfg, a.lang, log=lambda m: print(m, file=sys.stderr))
    except (styles.StyleError, VoiceError) as e:
        sys.exit(str(e))
    print("%s : %d s pour %d mots (%s, %s)" % (a.out, dur, len(text.split()), a.lang, describe(cfg)), file=sys.stderr)
    print(dur)
