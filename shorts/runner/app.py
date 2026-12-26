"""shorts-runner : petite API HTTP pour n8n (réseau tools, port 8000, pas de Caddy).

  GET  /health                 état, encodeur vidéo, dossiers
  POST /assemble               montage seul : {"out": "slug", "voice": "...", "srt": "...", "clips": ["clip01.mp4:3.5", ...]}
                               -> appelle bin/assemble.sh ; chemins absolus sous /srv/ai/shorts, /srv/ai/output, /srv/data/shorts
                                  ou relatifs à /srv/ai/shorts. Synchrone (quelques secondes à une minute).
  POST /short                  pipeline complet : {"title": "...", "script": "texte", "style": "cartoon-pastel", "subject": "...", ...}
                               -> {"job": id, "slug": ...} ; lance bin/make_short.py en file d'attente (un seul Short à la fois,
                               le GPU est partagé). style inconnu -> 400 avant la mise en file.
                               Mode storyboard : {"storyboard": {...JSON...} ou "texte JSON", "pass": "keyframes"|"render"|"all"}
                               (title/script facultatifs, pris dans le storyboard) ; "render" et "all" acceptent aussi
                               {"slug": "...", "pass": "render"} seul si /srv/ai/shorts/<slug>/storyboard.json existe déjà.
                               keyframes -> planche-contact (report.sheet) ; render -> clips + montage (report.output).
                               "lang": "en" ou "fr,en" : montage dans ces langues (sorties <slug>.<lang>.mp4) ; "pass": "lang"
                               ne refait que les passes manquantes (rien si les clips existent) puis monte chaque langue.
                               "no_subs": true -> sans sous-titres incrustés ; "no_extend": true -> jamais de prolongation Wan.
  GET  /file?path=...          télécharge une sortie sous /srv/data/shorts (vidéo, .srt) : n8n n'a pas ce dossier.
  GET  /styles                 styles disponibles (fichiers de styles/), avec description.
  POST /tales                  contes par l'API Claude : {"theme": "Noël", "count": 5, "exclude_titles": [...], "exclude_slugs": [...]}
                               -> {"job": id} ; lance bin/contes_api.py dans son propre fil (pas de GPU) ; GET /jobs/{id} donne
                               result = {tales: [storyboards valides], rejected: [...], usage, cost_usd}. Un seul lot à la fois.
                               Exige ANTHROPIC_API_KEY (env_file ../shorts/.env dans tools/compose.yaml).
  GET  /jobs, GET /jobs/{id}   suivi : status (queued|waiting|running|done|failed), journal, rapport.

  Jours EJP (4 nov. 2026) : avant chaque rendu GPU (/short), le worker demande au service ejp (http://ejp:8000/pointe,
  stack /srv/stack/ejp) si une pointe EJP est en cours (7 h -> 1 h d'un jour EJP). Si oui, le job passe en "waiting"
  (n8n continue d'attendre, status ni done ni failed) et reprend a 1 h ; une seule notification ntfy par pointe.
  ejp injoignable -> on rend quand meme. {"ejp": false} dans POST /short force le rendu ; EJP_URL="" desactive tout.
"""
import json, os, re, subprocess, sys, threading, queue, time, urllib.request, uuid
from typing import Optional, Union, List, Dict, Any
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # /app = /srv/stack/shorts
BIN = os.path.join(APP, "bin")
WORK = os.environ.get("SHORTS_WORK", "/srv/ai/shorts")
OUT = os.environ.get("SHORTS_OUT", "/srv/data/shorts")
ALLOWED = tuple(p.rstrip("/") + "/" for p in (WORK, OUT, "/srv/ai/output", "/srv/ai/input"))
JOBS_FILE = os.path.join(WORK, ".runner-jobs.json")
EJP_URL = os.environ.get("EJP_URL", "http://ejp:8000").rstrip("/")   # service ejp (réseau tools) ; "" = pas de garde-fou EJP
EJP_POLL = int(os.environ.get("EJP_POLL", "600"))                      # secondes entre deux vérifications pendant l'attente
NTFY_URL, NTFY_TOKEN = os.environ.get("NTFY_URL", ""), os.environ.get("NTFY_TOKEN", "")   # topic journal (même réglage que make_short.py)
sys.path.insert(0, BIN)
from make_short import slugify  # noqa: E402
import styles                   # noqa: E402
import storyboard               # noqa: E402

app = FastAPI(title="shorts-runner", version="1.0")

# ---------- outils ----------
def ffdur(path):
    return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path]).decode().strip())

def resolve(path, must_exist=True):
    p = path if path.startswith("/") else os.path.join(WORK, path)
    p = os.path.normpath(p)
    if not p.startswith(ALLOWED):
        raise HTTPException(400, "chemin hors des dossiers montés (%s) : %s" % (", ".join(ALLOWED), path))
    if must_exist and not os.path.isfile(p):
        raise HTTPException(404, "fichier introuvable : " + p)
    return p

def encoder():
    enc = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    return "h264_nvenc" if "h264_nvenc" in enc else "libx264"

# ---------- jours EJP : pas de rendu GPU pendant la pointe (7 h -> 1 h), voir /srv/stack/ejp ----------
EJP_NOTIFIED = None   # fin de la pointe déjà annoncée sur ntfy : une notification par pointe, pas une par Short

def ejp_pointe():
    """Réponse de GET ejp/pointe ({"pointe": bool, "jour", "fin", ...}) ; None si le garde-fou est désactivé ou ejp injoignable."""
    if not EJP_URL: return None
    try:
        with urllib.request.urlopen(EJP_URL + "/pointe", timeout=10) as r: return json.load(r)
    except Exception as e:
        print("ejp injoignable (%s) : rendu sans garde-fou EJP" % e, flush=True); return None

def ntfy(title, message, tags="zap"):
    """Notification sur le topic de NTFY_URL (journal). Titre en ASCII : les en-têtes HTTP n'aiment pas les accents."""
    if not NTFY_URL: return
    headers = {"Title": title, "Tags": tags, "Priority": "3", "Content-Type": "text/plain; charset=utf-8"}
    if NTFY_TOKEN: headers["Authorization"] = "Bearer " + NTFY_TOKEN
    try:
        urllib.request.urlopen(urllib.request.Request(NTFY_URL, data=message.encode("utf-8"), headers=headers), timeout=20).read()
    except Exception as e:
        print("ntfy : %s" % e, flush=True)

def attendre_pointe(j):
    """Bloque le worker tant qu'une pointe EJP est en cours : le job passe en « waiting » (n8n continue d'attendre),
    le rendu part à la fin de la pointe (1 h). Vérifie toutes les EJP_POLL secondes. Un job déjà lancé n'est jamais interrompu."""
    global EJP_NOTIFIED
    while True:
        p = ejp_pointe()
        if not p or not p.get("pointe"):
            if j["status"] == "waiting":
                j["ejp"]["reprise"] = time.strftime("%Y-%m-%d %H:%M:%S")
                print("fin de la pointe EJP : rendu de %s" % j["slug"], flush=True)
            return
        if j["status"] != "waiting":
            j["status"], j["ejp"] = "waiting", {"jour": p.get("jour"), "fin": p.get("fin"), "depuis": time.strftime("%Y-%m-%d %H:%M:%S")}
            save_jobs()
            print("pointe EJP (jour %s) : %s attend jusqu'à %s" % (p.get("jour"), j["slug"], p.get("fin")), flush=True)
            if EJP_NOTIFIED != p.get("fin"):
                EJP_NOTIFIED = p.get("fin")
                ntfy("Jour EJP : rendus Shorts en attente",
                     "« %s » attend la fin de la pointe EJP (%s). Les Shorts suivants attendront aussi, puis tout repart seul ; "
                     "rien à faire. Pour forcer : POST /short avec \"ejp\": false." % (j.get("title") or j["slug"], p.get("fin")))
        time.sleep(EJP_POLL)

# ---------- /health ----------
@app.get("/health")
def health():
    return {"ok": True, "encoder": encoder(), "work": WORK, "out": OUT, "jobs": len(JOBS),
            "running": [j["id"] for j in JOBS.values() if j["status"] == "running"],
            "waiting": [j["id"] for j in JOBS.values() if j["status"] == "waiting"],
            "ejp": ejp_pointe() if EJP_URL else "désactivé"}

# ---------- /file ----------
@app.get("/file")
def file(path: str):
    p = resolve(path)
    if not p.startswith(OUT.rstrip("/") + "/"): raise HTTPException(400, "lecture limitée à " + OUT)
    return FileResponse(p)

# ---------- /assemble ----------
class Clip(BaseModel):
    file: str
    span: Optional[float] = None   # place du plan dans le montage (s) ; défaut : durée du clip

class AssembleIn(BaseModel):
    out: str                       # slug, nom.mp4 ou chemin sous /srv/data/shorts
    voice: str
    clips: List[Union[str, Clip]]  # "chemin[:span]" ou {"file", "span"}
    srt: Optional[str] = None
    fade: float = 0.3

@app.post("/assemble")
def assemble(a: AssembleIn):
    out = a.out if a.out.startswith("/") else os.path.join(OUT, a.out)
    if not out.endswith(".mp4"): out += ".mp4"
    out = os.path.normpath(out)
    if not out.startswith(OUT.rstrip("/") + "/"): raise HTTPException(400, "la sortie doit être sous " + OUT)
    cmd = [os.path.join(BIN, "assemble.sh"), "--out", out, "--voice", resolve(a.voice)]
    srt = resolve(a.srt) if a.srt else None
    if srt: cmd += ["--srt", srt]
    for c in a.clips:
        if isinstance(c, str):
            m = re.match(r"^(.*?\.mp4)(?::([0-9.]+))?$", c)
            if not m: raise HTTPException(400, "clip attendu sous la forme chemin.mp4[:span] : " + c)
            c = Clip(file=m.group(1), span=float(m.group(2)) if m.group(2) else None)
        cmd += ["--clip", resolve(c.file) + (":%s" % c.span if c.span is not None else "")]
    t = time.time()
    r = subprocess.run(cmd, capture_output=True, text=True, env={**os.environ, "FADE": str(a.fade)})
    if r.returncode != 0:
        raise HTTPException(500, "assemble.sh a échoué : " + r.stderr.strip()[-1500:])
    if srt:
        import shutil; shutil.copy(srt, out[:-4] + ".srt")
    summary = r.stderr.strip().splitlines()[-1] if r.stderr.strip() else ""
    return {"output": out, "duration": round(ffdur(out), 2), "size_mb": round(os.path.getsize(out) / 1e6, 1),
            "seconds": round(time.time() - t, 1), "encoder": "h264_nvenc" if "h264_nvenc" in summary and "échoué" not in r.stderr else "libx264",
            "summary": summary}

# ---------- /short : file d'attente make_short.py ----------
class ShortIn(BaseModel):
    title: str = ""
    script: str = ""               # texte du script (ou chemin d'un .txt sous /srv/ai/shorts) ; facultatif en mode storyboard
    storyboard: Optional[Union[Dict[str, Any], str]] = None   # mode storyboard : objet JSON ou texte JSON
    pass_: str = Field("keyframes", alias="pass")             # keyframes | render | all | lang (render = clips + montage)
    lang: Optional[str] = None     # "en", "fr,en" : langues du montage (storyboard)
    no_subs: bool = False          # montage sans sous-titres incrustés (le .srt est écrit quand même)
    no_extend: bool = False        # montage adaptatif sans prolongation Wan
    max_sec: Optional[float] = None  # None = video.frames du style (ou max_sec du storyboard)
    draft: bool = False            # storyboard : 12 pas sans agrandissement
    style: str = ""                # nom d'un fichier de styles/ ; "" = style du storyboard, sinon default
    subject: str = ""              # sujet récurrent mis en tête des prompts
    slug: Optional[str] = None
    steps: Optional[int] = None    # None = video.steps du style
    max_words: int = 5
    seed: int = 1000
    model: str = "gemma3:4b"
    plans: Optional[str] = None    # plans.json corrigé à la main (chemin)
    no_llm: bool = False
    notify: bool = True
    ejp: bool = True               # false = rendre même pendant une pointe EJP (voir en tête)

JOBS, Q, LOCK = {}, queue.Queue(), threading.Lock()

def save_jobs():
    try:
        with LOCK: json.dump(JOBS, open(JOBS_FILE, "w"), indent=1, ensure_ascii=False)
    except OSError:
        pass

def load_jobs():
    global JOBS
    if os.path.exists(JOBS_FILE):
        try: JOBS = json.load(open(JOBS_FILE))
        except ValueError: JOBS = {}
    for j in sorted(JOBS.values(), key=lambda j: j["id"]):   # un redémarrage du conteneur interrompt le travail en cours…
        if j["status"] == "running": j["status"], j["error"] = "failed", "runner redémarré pendant le travail"
        elif j["status"] in ("queued", "waiting"):             # …mais ce qui n'a pas commencé est simplement remis en file (4 nov. 2026)
            j["status"] = "queued"; Q.put(j["id"])
    save_jobs()

def worker():
    while True:
        jid = Q.get(); j = JOBS[jid]
        if j.get("ejp_guard", True): attendre_pointe(j)       # jour EJP : on attend 1 h avant d'occuper le GPU
        j["status"], j["started"] = "running", time.strftime("%Y-%m-%d %H:%M:%S"); save_jobs()
        work = os.path.join(WORK, j["slug"]); os.makedirs(work, exist_ok=True)
        log = os.path.join(work, "runner.log")
        try:
            with open(log, "a") as lf:
                p = subprocess.run(j["cmd"], stdout=lf, stderr=subprocess.STDOUT, text=True)
            j["status"] = "done" if p.returncode == 0 else "failed"
            if p.returncode != 0: j["error"] = "make_short.py : code %d (voir %s)" % (p.returncode, log)
        except Exception as e:
            j["status"], j["error"] = "failed", str(e)
        j["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
        rep = os.path.join(work, "report.json")
        if j["status"] == "done" and os.path.exists(rep):
            j["report"] = json.load(open(rep))
            sheet = j["report"].get("passes", {}).get("keyframes", {}).get("sheet")
            j["output"] = sheet if j.get("pass") == "keyframes" else (j["report"].get("output") or sheet)
            if j.get("pass") != "keyframes" and j["report"].get("outputs"): j["outputs"] = j["report"]["outputs"]   # une sortie par langue
        save_jobs()

@app.on_event("startup")
def startup():
    load_jobs()
    threading.Thread(target=worker, daemon=True).start()

@app.get("/styles")
def list_styles():
    return [{"name": n, "description": d} for n, d in styles.list_styles()]

@app.post("/short")
def short(s: ShortIn):
    if s.storyboard is not None or s.pass_ != "keyframes" or (s.slug and not s.title):
        return short_storyboard(s)
    if not s.title or not s.script: raise HTTPException(400, "title et script sont obligatoires (ou storyboard)")
    style = (s.style or "default").strip()
    try:
        styles.load(style)
    except styles.StyleError as e:
        raise HTTPException(400, "style : %s" % e)
    slug = slugify(s.slug or s.title)
    if any(j["status"] in ("queued", "running") and j["slug"] == slug for j in JOBS.values()):
        raise HTTPException(409, "un travail est déjà en cours pour le slug " + slug)
    work = os.path.join(WORK, slug); os.makedirs(work, exist_ok=True)
    script = s.script
    if script.endswith(".txt") and "\n" not in script:
        script = open(resolve(script)).read()
    script_path = os.path.join(work, "script.txt"); open(script_path, "w").write(script.strip() + "\n")
    cmd = [sys.executable, os.path.join(BIN, "make_short.py"), "--title", s.title, "--script", script_path, "--slug", slug,
           "--style", style, "--max-words", str(s.max_words), "--seed", str(s.seed), "--model", s.model]
    if s.subject.strip(): cmd += ["--subject", s.subject.strip()]
    if s.steps is not None: cmd += ["--steps", str(s.steps)]
    if s.max_sec is not None: cmd += ["--max-sec", str(s.max_sec)]
    if s.plans: cmd += ["--plans", resolve(s.plans)]
    if s.no_llm: cmd.append("--no-llm")
    if not s.notify: cmd.append("--no-notify")
    jid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    JOBS[jid] = {"id": jid, "slug": slug, "title": s.title, "style": style, "subject": s.subject.strip(), "status": "queued", "queued": time.strftime("%Y-%m-%d %H:%M:%S"),
                 "cmd": cmd, "words": len(script.split()), "expected_output": os.path.join(OUT, slug + ".mp4"), "ejp_guard": s.ejp}
    save_jobs(); Q.put(jid)
    return {"job": jid, "slug": slug, "status": "queued", "position": Q.qsize(), "poll": "/jobs/" + jid}

def short_storyboard(s: ShortIn):
    """Mode storyboard : écrit storyboard.json dans le dossier de travail (ou réutilise celui du slug), valide, met en file."""
    if s.pass_ not in ("keyframes", "render", "all", "lang"): raise HTTPException(400, "pass doit valoir keyframes, render, all ou lang")
    if s.pass_ == "lang" and not (s.lang or "").strip(): raise HTTPException(400, "pass lang : indiquer lang (ex. \"en\" ou \"fr,en\")")
    if s.storyboard is not None:
        sb = s.storyboard
        if isinstance(sb, str):
            try: sb = json.loads(sb)
            except ValueError as e: raise HTTPException(400, "storyboard : JSON invalide (%s)" % e)
        tmp = os.path.join(WORK, ".storyboard-%s.json" % uuid.uuid4().hex[:8]); json.dump(sb, open(tmp, "w"), ensure_ascii=False)
        try:
            d = storyboard.load(tmp)
        except storyboard.StoryboardError as e:
            os.remove(tmp); raise HTTPException(400, "storyboard : %s" % e)
        slug = slugify(s.slug or d["slug"]); work = os.path.join(WORK, slug); os.makedirs(work, exist_ok=True)
        path = os.path.join(work, "storyboard.json"); os.replace(tmp, path)
    else:
        if not s.slug: raise HTTPException(400, "pass render/all/lang sans storyboard : indiquer le slug d'un storyboard déjà produit")
        slug = slugify(s.slug); work = os.path.join(WORK, slug); path = os.path.join(work, "storyboard.json")
        if not os.path.isfile(path): raise HTTPException(404, "aucun storyboard pour le slug " + slug)
        try: d = storyboard.load(path)
        except storyboard.StoryboardError as e: raise HTTPException(400, "storyboard : %s" % e)
    langs = [x.strip() for x in (s.lang or "").split(",") if x.strip()]
    bad = [l for l in langs if l not in d["langs"]]
    if bad: raise HTTPException(400, "lang : %s absent du storyboard (narration en %s)" % (", ".join(bad), ", ".join(d["langs"])))
    style = (s.style or d["style"] or "default").strip()
    try: styles.load(style)
    except styles.StyleError as e: raise HTTPException(400, "style : %s" % e)
    if any(j["status"] in ("queued", "running") and j["slug"] == slug for j in JOBS.values()):
        raise HTTPException(409, "un travail est déjà en cours pour le slug " + slug)
    cmd = [sys.executable, os.path.join(BIN, "make_short.py"), "--storyboard", path, "--slug", slug, "--style", style, "--max-words", str(s.max_words), "--seed", str(s.seed)]
    cmd += {"keyframes": ["--keyframes"], "render": ["--render", "--assemble"], "all": ["--keyframes", "--render", "--assemble"], "lang": []}[s.pass_]
    if langs: cmd += ["--lang", ",".join(langs)]
    if s.no_subs: cmd.append("--no-subs")
    if s.no_extend: cmd.append("--no-extend")
    if s.subject.strip(): cmd += ["--subject", s.subject.strip()]
    if s.steps is not None: cmd += ["--steps", str(s.steps)]
    if s.max_sec is not None: cmd += ["--max-sec", str(s.max_sec)]
    if s.draft: cmd.append("--draft")
    if not s.notify: cmd.append("--no-notify")
    if s.pass_ == "keyframes": expected = os.path.join(OUT, slug, "keyframes.png")
    elif langs or d["multilang"]: expected = os.path.join(OUT, slug, "%s.%s.mp4" % (slug, (langs or [d["lang"]])[-1]))   # sorties nommées par langue
    else: expected = os.path.join(OUT, slug, slug + ".mp4")
    jid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    JOBS[jid] = {"id": jid, "slug": slug, "title": d["title"], "style": style, "subject": (s.subject or d["subject"]).strip(), "mode": "storyboard", "pass": s.pass_,
                 "status": "queued", "queued": time.strftime("%Y-%m-%d %H:%M:%S"), "cmd": cmd, "shots": len(d["shots"]),
                 "langs": langs or None, "ejp_guard": s.ejp,
                 "expected_output": expected}
    save_jobs(); Q.put(jid)
    return {"job": jid, "slug": slug, "status": "queued", "pass": s.pass_, "langs": langs or None, "position": Q.qsize(), "poll": "/jobs/" + jid}

# ---------- /tales : contes écrits par l'API Claude (contes_api.py), sans GPU ----------
class TalesIn(BaseModel):
    theme: str
    count: int = 5
    exclude_titles: List[str] = []   # titres déjà faits (colonne Titre de Grist)
    exclude_slugs: List[str] = []    # slugs déjà pris
    model: Optional[str] = None      # défaut : celui de contes_api.py (claude-opus-5-5)
    effort: Optional[str] = None     # low | medium | high | xhigh

def tales_worker(jid, cmd, exfile):
    j = JOBS[jid]
    j["status"], j["started"] = "running", time.strftime("%Y-%m-%d %H:%M:%S"); save_jobs()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True)
        try: res = json.loads(p.stdout) if p.stdout.strip() else {}
        except ValueError: res = {}
        j["log_tail"] = p.stderr.strip().splitlines()[-5:]
        if p.returncode == 0 and res.get("tales"):
            j["status"], j["result"] = "done", res
        else:
            j["status"], j["error"] = "failed", (p.stderr.strip()[-1500:] or "contes_api.py : code %d" % p.returncode)
            if res: j["result"] = res
    except Exception as e:
        j["status"], j["error"] = "failed", str(e)
    finally:
        try: os.remove(exfile)
        except OSError: pass
    j["finished"] = time.strftime("%Y-%m-%d %H:%M:%S"); save_jobs()

@app.post("/tales")
def tales(t: TalesIn):
    if not os.environ.get("ANTHROPIC_API_KEY"): raise HTTPException(500, "ANTHROPIC_API_KEY absente de l'environnement du runner")
    if not t.theme.strip(): raise HTTPException(400, "theme obligatoire")
    if not 1 <= t.count <= 10: raise HTTPException(400, "count : 1 à 10")
    if any(j["status"] in ("queued", "running") and j.get("mode") == "tales" for j in JOBS.values()):
        raise HTTPException(409, "un lot de contes est déjà en cours")
    day = time.strftime("%Y-%m-%d"); out = os.path.join(OUT, "contes", day)
    exfile = os.path.join(WORK, ".contes-exclus-%s.json" % uuid.uuid4().hex[:8])
    json.dump({"titles": t.exclude_titles, "slugs": t.exclude_slugs}, open(exfile, "w"), ensure_ascii=False)
    cmd = [sys.executable, os.path.join(BIN, "contes_api.py"), "--theme", t.theme.strip(), "--count", str(t.count), "--out", out, "--exclude-file", exfile]
    if t.model: cmd += ["--model", t.model]
    if t.effort: cmd += ["--effort", t.effort]
    jid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    JOBS[jid] = {"id": jid, "slug": "contes-" + day, "title": "%d conte(s) : %s" % (t.count, t.theme.strip()), "mode": "tales", "status": "queued",
                 "queued": time.strftime("%Y-%m-%d %H:%M:%S"), "cmd": cmd, "count": t.count, "expected_output": out}
    save_jobs(); threading.Thread(target=tales_worker, args=(jid, cmd, exfile), daemon=True).start()
    return {"job": jid, "status": "queued", "poll": "/jobs/" + jid}

def job_view(j, tail=5):
    v = {k: j[k] for k in j if k != "cmd"}
    log = os.path.join(WORK, j["slug"], "make_short.log")
    if os.path.exists(log):
        lines = open(log).read().strip().splitlines()
        v["log_tail"] = lines[-tail:]
    return v

@app.get("/jobs")
def jobs():
    return [job_view(j, 1) for j in sorted(JOBS.values(), key=lambda j: j["id"], reverse=True)]

@app.get("/jobs/{jid}")
def job(jid: str):
    if jid not in JOBS: raise HTTPException(404, "travail inconnu : " + jid)
    return job_view(JOBS[jid])
