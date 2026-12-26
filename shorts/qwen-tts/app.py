"""qwen-tts : Qwen3-TTS derrière une API de la même forme que Kokoro (POST /v1/audio/speech), sur GPU, déchargé au repos.

Deux modèles, un seul chargé à la fois :
  - VoiceDesign 1.7B : crée une voix d'après une description (instruct) ; sert à fabriquer une voix de référence.
  - Base 0.6B : lit un texte avec une voix de référence (clonage) ; c'est lui qui lit les Shorts.

Une voix figée = /voices/<nom>.wav + <nom>.json (texte de l'extrait, description, langue, graine, date). Elle se crée par
POST /v1/voices/design et s'emploie ensuite par "voice": "<nom>" ; elle ne bouge plus, quelles que soient les versions.

POST /v1/audio/speech  {"input", "language": "fr"|"en", "voice": nom figé | "reference": chemin sous /voices (+ "reference_text"),
                        ou "instruct" (+ "seed") pour une lecture directe par VoiceDesign, "speed" (1.0), "seed"}
POST /v1/voices/design {"name", "instruct", "text", "language", "seed"}
POST /v1/unload (rend toute la VRAM), GET /v1/audio/voices, GET /health
Avec une voix figée, le texte est lu par paquets de phrases (25 mots au plus, pause de 0,35 s entre deux) : d'un seul tenant,
le modèle déborde et improvise après la fin. Un paquet qui atteint le plafond de longueur est refait avec la graine suivante,
au plus 3 fois ; les graines réellement employées sont renvoyées dans l'en-tête X-Seed.
Variables : IDLE_SEC (300 ; après ce délai sans requête, ou sur /v1/unload, le processus se termine et Docker le relance :
seul moyen de rendre aussi le contexte CUDA), MIN_FREE_MIB (4500, VRAM libre exigée pour charger).
"""
import io, json, os, re, subprocess, threading, time

import numpy as np
import soundfile as sf
import torch
from fastapi import FastAPI, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel
from qwen_tts import Qwen3TTSModel

MODELS = {"design": "/models/Qwen3-TTS-12Hz-1.7B-VoiceDesign", "clone": "/models/Qwen3-TTS-12Hz-0.6B-Base"}
VOICES = "/voices"
LANGS = {"fr": "French", "en": "English", "auto": "Auto"}
IDLE_SEC = int(os.environ.get("IDLE_SEC", "300"))
MIN_FREE_MIB = int(os.environ.get("MIN_FREE_MIB", "4500"))
RETRIES = 3
CHUNK_WORDS = 25
PAUSE_SEC = 0.35

app = FastAPI(title="qwen-tts")
lock = threading.Lock()
state = {"kind": None, "model": None, "last": 0.0, "prompts": {}, "quitting": False}

def log(msg):
    print(time.strftime("%H:%M:%S ") + msg, flush=True)

def gpu_mib():
    """(utilisée, totale) en Mio d'après nvidia-smi : n'ouvre pas de contexte CUDA dans ce processus."""
    out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True).stdout.split("\n")[0]
    used, total = (int(x) for x in out.split(","))
    return used, total

def unload():
    """Décharge le modèle de l'autre type. Le contexte CUDA (~530 Mio) ne se libère qu'à la fin du processus : voir quit_soon()."""
    if state["model"] is not None:
        log("déchargement de %s" % state["kind"])
    state.update(kind=None, model=None, prompts={})
    torch.cuda.empty_cache()

def quit_soon(why):
    """Rend toute la VRAM : le processus se termine et Docker (restart: unless-stopped) le relance à vide en quelques secondes."""
    log("%s : sortie du processus pour rendre toute la VRAM" % why)
    state["quitting"] = True   # dès maintenant /health et les requêtes répondent 503 : le client attend la relance
    threading.Timer(0.5, lambda: os._exit(0)).start()

def get_model(kind):
    """Charge le modèle demandé (et décharge l'autre). Refuse si la VRAM libre ne suffit pas (ComfyUI en plein rendu)."""
    if state["kind"] == kind:
        return state["model"]
    unload()
    used, total = gpu_mib(); free = total - used
    if free < MIN_FREE_MIB:
        raise HTTPException(503, "VRAM libre %d Mio < %d Mio : GPU occupé (ComfyUI ?), réessayer plus tard" % (free, MIN_FREE_MIB))
    t = time.time()
    m = Qwen3TTSModel.from_pretrained(MODELS[kind], device_map="cuda:0", dtype=torch.bfloat16, attn_implementation="sdpa")
    state.update(kind=kind, model=m)
    log("%s chargé en %.0f s, VRAM %d Mio" % (kind, time.time() - t, torch.cuda.memory_allocated() // 2**20))
    return m

def reaper():
    while True:
        time.sleep(15)
        with lock:
            if state["model"] is not None and time.time() - state["last"] > IDLE_SEC:
                quit_soon("%d s sans requête" % IDLE_SEC); return

threading.Thread(target=reaper, daemon=True).start()

def seed_all(seed):
    torch.manual_seed(seed); torch.cuda.manual_seed_all(seed); np.random.seed(seed % 2**32)

def voice_path(name):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,60}", name or ""):
        raise HTTPException(400, "nom de voix invalide (minuscules, chiffres, - et _) : %r" % name)
    return os.path.join(VOICES, name)

def wav_bytes(wav, sr, speed=1.0):
    buf = io.BytesIO(); sf.write(buf, wav, sr, format="WAV", subtype="PCM_16"); data = buf.getvalue()
    if abs(speed - 1.0) > 1e-3:   # même sens que Kokoro : 0.9 = plus lent ; atempo garde la hauteur de la voix
        data = subprocess.run(["ffmpeg", "-v", "error", "-i", "pipe:0", "-filter:a", "atempo=%.4f" % speed, "-f", "wav", "pipe:1"],
                              input=data, capture_output=True, check=True).stdout
    return data

class Speech(BaseModel):
    input: str
    language: str = "fr"
    voice: str | None = None
    reference: str | None = None
    reference_text: str | None = None
    instruct: str | None = None
    seed: int = 1234
    speed: float = 1.0
    model: str | None = None            # ignorés, pour la compatibilité avec les appels faits à Kokoro
    response_format: str = "wav"
    lang_code: str | None = None

class Design(BaseModel):
    name: str
    instruct: str
    text: str
    language: str = "fr"
    seed: int = 1234

def lang(code):
    if code not in LANGS: raise HTTPException(400, "langue %r inconnue (%s)" % (code, ", ".join(LANGS)))
    return LANGS[code]

def max_tokens(text):
    """Plafond de jetons audio (12 par seconde) : 1,7 mot/s au plus lent + 3 s (un conte lent tourne à 1,85 mot/s, un rendu qui déraille vers 1,5)."""
    return min(4096, int(12 * (len(text.split()) / 1.7 + 3)))

def chunks(text, max_words=CHUNK_WORDS):
    """Phrases regroupées par paquets d'au plus max_words mots : le clonage lit paquet par paquet (un texte long le fait
    déborder et improviser après la fin)."""
    sents = [x for x in re.split(r"(?<=[.!?…»\"])\s+", text.strip()) if x]
    out, cur = [], []
    for x in sents:
        if cur and len(" ".join(cur + [x]).split()) > max_words: out.append(" ".join(cur)); cur = []
        cur.append(x)
    if cur: out.append(" ".join(cur))
    return out

def clone_prompt(m, ref, ref_text):
    key = (ref, os.path.getmtime(ref), ref_text)
    if key not in state["prompts"]:
        state["prompts"][key] = m.create_voice_clone_prompt(ref_audio=ref, ref_text=ref_text, x_vector_only_mode=not ref_text)
    return state["prompts"][key]

def not_quitting():
    if state["quitting"]: raise HTTPException(503, "redémarrage en cours pour rendre la VRAM, réessayer dans quelques secondes")

@app.get("/health")
def health():
    not_quitting()
    used, total = gpu_mib()
    return {"loaded": state["kind"], "idle_sec": round(time.time() - state["last"]) if state["last"] else None,
            "vram_free_mib": total - used, "vram_total_mib": total}

@app.post("/v1/unload")
def unload_now():
    """Appelé par le pipeline juste après la voix, avant que ComfyUI reprenne le GPU."""
    with lock:
        if state["model"] is None: return {"unloaded": False, "reason": "rien de chargé"}
        state.update(kind=None, model=None, prompts={})
        quit_soon("demande de déchargement")
    return {"unloaded": True}

@app.get("/v1/audio/voices")
def voices():
    out = []
    for f in sorted(os.listdir(VOICES)):
        if f.endswith(".json"):
            out.append({"id": f[:-5], **json.load(open(os.path.join(VOICES, f)))})
    return {"voices": out}

@app.post("/v1/audio/speech")
def speech(r: Speech):
    not_quitting()
    language = lang(r.language)
    if not r.input.strip(): raise HTTPException(400, "input vide")
    if sum(x is not None for x in (r.voice, r.reference, r.instruct)) != 1:
        raise HTTPException(400, "donner exactement un de : voice (voix figée), reference (fichier audio), instruct (description)")
    if not r.instruct:
        if r.voice:
            p = voice_path(r.voice); ref = p + ".wav"
            if not os.path.exists(ref): raise HTTPException(404, "voix figée inconnue : %s" % r.voice)
            ref_text = json.load(open(p + ".json"))["text"]
        else:
            ref = os.path.normpath(os.path.join(VOICES, r.reference))
            if not ref.startswith(VOICES + "/") or not os.path.exists(ref): raise HTTPException(404, "référence introuvable sous /voices : %s" % r.reference)
            ref_text = r.reference_text
    with lock:
        state["last"] = time.time(); t = time.time()
        if r.instruct:   # lecture directe par la description : d'un seul tenant (par morceaux, la voix changerait d'un morceau à l'autre)
            m = get_model("design"); cap = max_tokens(r.input)
            for seed in range(r.seed, r.seed + RETRIES):
                seed_all(seed)
                wavs, sr = m.generate_voice_design(text=r.input, language=language, instruct=r.instruct, max_new_tokens=cap)
                if len(wavs[0]) / sr < cap / 12 - 0.5: break
                log("speech design graine %d : plafond atteint, graine suivante" % seed)
            else:
                raise HTTPException(500, "rendu au plafond de longueur avec %d graines de suite à partir de %d" % (RETRIES, r.seed))
            wav, how = wavs[0], "design graine %d" % seed; seeds = [seed]
        else:
            m = get_model("clone"); prompt = clone_prompt(m, ref, ref_text); parts, seeds = [], []
            for n, txt in enumerate(chunks(r.input)):
                cap = max_tokens(txt)
                for seed in range(r.seed + 100 * n, r.seed + 100 * n + RETRIES):   # graine propre à chaque morceau, reproductible
                    seed_all(seed)
                    wavs, sr = m.generate_voice_clone(text=txt, language=language, voice_clone_prompt=prompt, max_new_tokens=cap)
                    if len(wavs[0]) / sr < cap / 12 - 0.5: break
                    log("speech morceau %d graine %d : plafond atteint (%.0f s), graine suivante" % (n + 1, seed, len(wavs[0]) / sr))
                else:
                    raise HTTPException(500, "morceau %d au plafond de longueur avec %d graines de suite : « %s »" % (n + 1, RETRIES, txt[:60]))
                parts += [wavs[0], np.zeros(int(PAUSE_SEC * sr), dtype=wavs[0].dtype)]; seeds.append(seed)
            wav = np.concatenate(parts[:-1]); how = "clone %s, %d morceaux, graines %s" % (os.path.basename(ref), len(seeds), seeds)
        wavs = [wav]
        data = wav_bytes(wavs[0], sr, r.speed)
        log("speech %s %s : %.1f s d'audio en %.1f s, VRAM max %d Mio" % (r.language, how, len(wavs[0]) / sr, time.time() - t,
                                                                         torch.cuda.max_memory_allocated() // 2**20))
        state["last"] = time.time()
    return Response(data, media_type="audio/wav", headers={"X-Seed": ",".join(map(str, seeds))})

@app.post("/v1/voices/design")
def design(r: Design):
    """Fabrique une voix figée : extrait de référence par VoiceDesign (graine fixée), enregistré avec son texte et sa recette."""
    not_quitting()
    p = voice_path(r.name)
    with lock:
        state["last"] = time.time(); t = time.time()
        m = get_model("design"); seed_all(r.seed)
        wavs, sr = m.generate_voice_design(text=r.text, language=lang(r.language), instruct=r.instruct, max_new_tokens=max_tokens(r.text))
        sf.write(p + ".wav", wavs[0], sr)
        json.dump({"text": r.text, "instruct": r.instruct, "language": r.language, "seed": r.seed,
                   "model": os.path.basename(MODELS["design"]), "date": time.strftime("%Y-%m-%d %H:%M")},
                  open(p + ".json", "w"), ensure_ascii=False, indent=1)
        log("voix %s figée : %.1f s d'extrait en %.1f s" % (r.name, len(wavs[0]) / sr, time.time() - t))
        state["last"] = time.time()
    return {"voice": r.name, "seconds": round(len(wavs[0]) / sr, 1)}
