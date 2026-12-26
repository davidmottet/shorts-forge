"""API HTTP du site contes (http://contes:8000, page sur /, documentation sur /docs).

Source des réglages des « contes du jour » : n8n lit GET /config chaque soir à 20 h. La page édite le prompt
(prompt.md, lu par contes_api.py dans le runner), met en pause, lance un lot (webhook n8n) ou un essai (runner direct,
sans Grist), et montre les lots et les contes produits.
"""
from __future__ import annotations

import json, logging, os, re, shutil, sqlite3, sys, threading, time, unicodedata
from pathlib import Path
from typing import Any, Optional

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s : %(message)s")
log = logging.getLogger("contes.api")

DATA = Path(os.environ.get("DATA_DIR", "/app/data"))
PROMPT = Path(os.environ.get("PROMPT_PATH", "/app/shorts-contes/prompt.md"))
STORYBOARDS = Path(os.environ.get("STORYBOARDS_DIR", "/app/storyboards"))
ARCHIVE = Path(os.environ.get("ARCHIVE_DIR", "/app/archive"))
RUNNER = os.environ.get("RUNNER_URL", "http://shorts-runner:8000").rstrip("/")
N8N_WEBHOOK = os.environ.get("N8N_WEBHOOK_URL", "http://n8n:5678/webhook/contes-lancer")
N8N_IMPORT = os.environ.get("N8N_IMPORT_WEBHOOK_URL", "http://n8n:5678/webhook/contes-importer")
GRIST_DB = Path(os.environ.get("GRIST_DB", "/app/grist/GRIST_DOC_ID.grist"))
BIN = Path(os.environ.get("SHORTS_BIN", "/app/shorts-bin"))
TOKEN = os.environ.get("CONTES_TOKEN", "")
GRIST_SHORTS_URL = os.environ.get("GRIST_SHORTS_URL", "")
STATIC = Path(__file__).resolve().parent / "static"
MODELS = ["", "claude-opus-5-5", "claude-sonnet-5-5"]
EFFORTS = ["", "low", "medium", "high", "xhigh"]
STOP = {"le", "la", "les", "l", "un", "une", "petit", "petite", "vieux", "vieille", "grand", "grande", "mon", "ma", "et", "de", "du"}

DATA.mkdir(parents=True, exist_ok=True)
(DATA / "prompt-backups").mkdir(exist_ok=True)
lock = threading.Lock()
SOURCES = ["mac", "api"]   # qui écrit les contes du soir : la tâche planifiée du Mac (forfait Claude) ou n8n + API (crédits)

sys.path.insert(0, str(BIN))
try:
    import contes_api as capi   # check(), hero() : les mêmes vérifications que le runner (shorts/bin, monté en lecture seule)
except Exception as e:          # noqa: BLE001
    capi = None
    logging.getLogger("contes.api").warning("contes_api introuvable dans %s (%s) : POST /import indisponible", BIN, e)
app = FastAPI(title="contes", version="1.0.0", docs_url="/docs")


# ------------------------------------------------------------------ état sur disque
def read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default

def write_json(path: Path, data: Any) -> None:
    tmp = path.with_suffix(".tmp"); tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8"); tmp.replace(path)

DEFAULT_CONFIG = {"theme": "Noël", "count": 5, "active": True, "source": "mac", "model": "", "effort": "", "notes": ""}

def get_config() -> dict:
    return {**DEFAULT_CONFIG, **read_json(DATA / "config.json", {})}

def runs() -> list:
    return read_json(DATA / "runs.json", [])

def add_run(entry: dict) -> None:
    with lock:
        r = runs(); r.insert(0, entry); write_json(DATA / "runs.json", r[:200])

def hero(title: str) -> str:
    s = unicodedata.normalize("NFKD", (title or "").lower()).encode("ascii", "ignore").decode()
    for w in re.findall(r"[a-z0-9]+", s):
        if w not in STOP: return w
    return ""


# ------------------------------------------------------------------ modèles
class Config(BaseModel):
    theme: str = Field(min_length=1, max_length=200)
    count: int = Field(ge=1, le=10)
    active: bool = True
    source: str = "mac"
    model: str = ""
    effort: str = ""
    notes: str = ""

class PromptIn(BaseModel):
    text: str = Field(min_length=50)

class RestoreIn(BaseModel):
    name: str

class RunIn(BaseModel):
    theme: Optional[str] = None
    count: Optional[int] = Field(default=None, ge=1, le=10)

class ImportIn(BaseModel):
    tales: list = Field(min_length=1, max_length=10)
    source: str = "mac"
    note: str = Field(default="", max_length=300)


# ------------------------------------------------------------------ page, santé, config
@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

@app.get("/health")
def health():
    return {"ok": True, "prompt": PROMPT.exists(), "token": bool(TOKEN), "archive": ARCHIVE.exists()}

def today_imports() -> list:
    today = time.strftime("%Y-%m-%d")
    return [x for x in runs() if x.get("kind") == "mac" and x.get("ok") and str(x.get("when", "")).startswith(today)]

@app.get("/config")
def config_get():
    c = get_config()
    done = today_imports()
    return {**c, "schedule": "20:00", "schedule_mac": "19:30", "models": MODELS, "efforts": EFFORTS, "sources": SOURCES, "grist": GRIST_SHORTS_URL,
            "today": time.strftime("%Y-%m-%d"), "today_done": bool(done), "today_titles": [t for x in done for t in x.get("titles", [])],
            "import_ready": capi is not None}

@app.put("/config")
def config_put(c: Config):
    if c.source not in SOURCES: raise HTTPException(422, "source inconnue : " + c.source)
    if c.model not in MODELS: raise HTTPException(422, "modèle inconnu : " + c.model)
    if c.effort not in EFFORTS: raise HTTPException(422, "effort inconnu : " + c.effort)
    data = c.model_dump(); data["theme"] = data["theme"].strip()
    with lock: write_json(DATA / "config.json", data)
    log.info("config : %s", data)
    return config_get()


# ------------------------------------------------------------------ prompt
def prompt_backups() -> list:
    out = []
    for p in sorted((DATA / "prompt-backups").glob("*.md"), reverse=True):
        out.append({"name": p.name, "size": p.stat().st_size, "when": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(p.stat().st_mtime))})
    return out

@app.get("/prompt")
def prompt_get():
    if not PROMPT.exists(): raise HTTPException(503, "prompt.md introuvable : " + str(PROMPT))
    st = PROMPT.stat()
    return {"text": PROMPT.read_text(encoding="utf-8"), "path": str(PROMPT), "modified": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)),
            "backups": prompt_backups(), "placeholders": ["{{N}}", "{{THEME}}", "{{EXCLUS}}"]}

@app.put("/prompt")
def prompt_put(p: PromptIn):
    missing = [k for k in ("{{N}}", "{{THEME}}", "{{EXCLUS}}") if k not in p.text]
    if missing: raise HTTPException(422, "le prompt doit garder les marqueurs " + ", ".join(missing))
    with lock:
        if PROMPT.exists():
            if not (DATA / "prompt-original.md").exists(): shutil.copy(PROMPT, DATA / "prompt-original.md")
            shutil.copy(PROMPT, DATA / "prompt-backups" / time.strftime("%Y%m%d-%H%M%S.md"))
        PROMPT.write_text(p.text.rstrip() + "\n", encoding="utf-8")
    log.info("prompt.md enregistré (%d caractères)", len(p.text))
    return prompt_get()

@app.post("/prompt/restore")
def prompt_restore(r: RestoreIn):
    src = (DATA / "prompt-original.md") if r.name == "original" else (DATA / "prompt-backups" / Path(r.name).name)
    if not src.exists(): raise HTTPException(404, "sauvegarde inconnue : " + r.name)
    return prompt_put(PromptIn(text=src.read_text(encoding="utf-8")))


# ------------------------------------------------------------------ héros déjà faits : Grist (lecture directe du .grist) + storyboards à la main + archive
def grist_titles() -> list:
    """Titre et slug (du JSON Storyboard) de chaque ligne de la table Shorts, lus dans le SQLite de Grist en lecture seule."""
    if not GRIST_DB.exists(): return []
    out = []
    try:
        con = sqlite3.connect("file:%s?mode=ro" % GRIST_DB, uri=True, timeout=5)
        try:
            for rid, titre, sb in con.execute("SELECT id, Titre, Storyboard FROM Shorts ORDER BY id"):
                slug = ""
                if sb:
                    try: slug = (json.loads(sb) or {}).get("slug", "")
                    except ValueError: slug = ""
                if titre: out.append({"title": titre, "slug": slug or "", "source": "Grist %d" % rid})
        finally:
            con.close()
    except sqlite3.Error as e:
        log.warning("Grist illisible : %s", e)
    return out

def known_titles() -> list:
    titles = {}
    for x in grist_titles():
        titles.setdefault(x["title"], x)
    for p in sorted(STORYBOARDS.glob("*.json")):
        d = read_json(p, {})
        if d.get("title"): titles.setdefault(d["title"], {"title": d["title"], "slug": d.get("slug", p.stem), "source": "storyboards/"})
    for p in sorted(ARCHIVE.glob("*/*.json")):
        d = read_json(p, {})
        if d.get("title"): titles.setdefault(d["title"], {"title": d["title"], "slug": d.get("slug", p.stem), "source": p.parent.name})
    return list(titles.values())

@app.get("/heroes")
def heroes():
    t = known_titles()
    return {"count": len(t), "titles": [{**x, "hero": hero(x["title"])} for x in t],
            "note": "Lignes Grist (Shorts), storyboards écrits à la main et contes produits (API ou Mac)."}


# ------------------------------------------------------------------ import : contes écrits ailleurs (tâche planifiée du Mac), vérifiés ici, lignes Grist par n8n
def validate(tales: list):
    """Même contrôle que /import, sans rien enregistrer : (bons, rejetés)."""
    known = known_titles()
    taken_slugs = {x["slug"] for x in known if x["slug"]}
    taken_heroes = {capi.hero(x["title"]) for x in known} - {""}
    good, rejected = [], []
    for t in tales:
        if not isinstance(t, dict): rejected.append({"title": str(t)[:60], "issues": ["un conte doit être un objet JSON"]}); continue
        issues = capi.check(t, taken_slugs, taken_heroes)
        if issues: rejected.append({"title": t.get("title", "?"), "issues": issues}); continue
        good.append(t); taken_slugs.add(t["slug"]); taken_heroes.add(capi.hero(t["title"]))
    return good, rejected

@app.post("/check")
def check_tales(body: ImportIn):
    """Vérifie sans importer : pour corriger un lot avant POST /import (la tâche du Mac boucle dessus)."""
    if capi is None: raise HTTPException(503, "vérificateur indisponible (shorts/bin non monté)")
    good, rejected = validate(body.tales)
    return {"ok": not rejected, "accepted": [{"title": t["title"], "slug": t["slug"]} for t in good], "rejected": rejected,
            "message": "tout est bon : envoie le lot sur POST /import" if not rejected else "%d conte(s) à corriger" % len(rejected)}

@app.post("/import")
def import_tales(body: ImportIn):
    """Vérifie chaque conte (mêmes règles que le runner), puis n8n ajoute les lignes Grist et envoie le bilan ntfy.
    Rien n'est écrit si n8n refuse : on peut renvoyer le même lot corrigé."""
    if capi is None: raise HTTPException(503, "vérificateur indisponible (shorts/bin non monté)")
    if not TOKEN or TOKEN == "CHANGE_ME": raise HTTPException(503, "CONTES_TOKEN absent de .env (voir README)")
    if body.source not in ("mac", "manuel"): raise HTTPException(422, "source : mac ou manuel")
    good, rejected = validate(body.tales)
    when = time.strftime("%Y-%m-%d %H:%M:%S")
    if not good:
        add_run({"kind": body.source, "when": when, "ok": False, "titles": [], "rejected": rejected, "note": body.note, "theme": get_config()["theme"]})
        return {"ok": False, "accepted": [], "rejected": rejected, "message": "aucun conte valide : corrige et renvoie"}
    payload = {"source": body.source, "note": body.note, "tales": good, "rejected": rejected}
    try:
        resp = httpx.post(N8N_IMPORT, json=payload, headers={"X-Contes-Token": TOKEN}, timeout=30)
    except httpx.HTTPError as e:
        raise HTTPException(502, "n8n injoignable : %s (rien n'est enregistré, renvoie le lot)" % e)
    if resp.status_code >= 400:
        raise HTTPException(502, "n8n a répondu %d : %s (rien n'est enregistré, renvoie le lot)" % (resp.status_code, resp.text[:300]))
    day = ARCHIVE / time.strftime("%Y-%m-%d")
    try:
        day.mkdir(parents=True, exist_ok=True)
        for t in good: write_json(day / (t["slug"] + ".json"), t)
    except OSError as e:
        log.warning("archive non écrite : %s", e)
    add_run({"kind": body.source, "when": when, "ok": True, "titles": [t["title"] for t in good], "slugs": [t["slug"] for t in good], "rejected": rejected, "note": body.note, "theme": get_config()["theme"]})
    log.info("import %s : %d accepté(s), %d rejeté(s)", body.source, len(good), len(rejected))
    return {"ok": True, "accepted": [{"title": t["title"], "slug": t["slug"]} for t in good], "rejected": rejected,
            "message": "%d conte(s) transmis à n8n (lignes Grist + bilan ntfy)%s" % (len(good), ", %d rejeté(s)" % len(rejected) if rejected else "")}


# ------------------------------------------------------------------ lancer : lot (n8n) ou essai (runner direct)
@app.post("/run")
def run(r: RunIn):
    if not TOKEN or TOKEN == "CHANGE_ME": raise HTTPException(503, "CONTES_TOKEN absent de .env (voir README)")
    body = {k: v for k, v in r.model_dump().items() if v not in (None, "")}
    try:
        resp = httpx.post(N8N_WEBHOOK, json=body, headers={"X-Contes-Token": TOKEN}, timeout=30)
    except httpx.HTTPError as e:
        raise HTTPException(502, "n8n injoignable : %s" % e)
    if resp.status_code >= 400:
        raise HTTPException(502, "n8n a répondu %d : %s" % (resp.status_code, resp.text[:300]))
    cfg = get_config()
    entry = {"kind": "manuel", "when": time.strftime("%Y-%m-%d %H:%M:%S"), "theme": body.get("theme") or cfg["theme"], "count": body.get("count") or cfg["count"]}
    add_run(entry)
    return {"ok": True, "message": "Lot lancé par n8n : les contes valides iront dans Grist, bilan ntfy à la fin.", "n8n": resp.text[:300], **entry}

@app.post("/try")
def try_one(r: RunIn):
    cfg = get_config()
    known = known_titles()
    body = {"theme": (r.theme or cfg["theme"]).strip(), "count": r.count or 1,
            "exclude_titles": [x["title"] for x in known], "exclude_slugs": [x["slug"] for x in known]}
    if cfg["model"]: body["model"] = cfg["model"]
    if cfg["effort"]: body["effort"] = cfg["effort"]
    try:
        resp = httpx.post(RUNNER + "/tales", json=body, timeout=30)
    except httpx.HTTPError as e:
        raise HTTPException(502, "runner injoignable : %s" % e)
    if resp.status_code >= 400:
        raise HTTPException(502, "runner : %s" % resp.text[:300])
    j = resp.json()
    add_run({"kind": "essai", "when": time.strftime("%Y-%m-%d %H:%M:%S"), "theme": body["theme"], "count": body["count"], "job": j.get("job")})
    return {"ok": True, "message": "Essai lancé (sans Grist) : quelques minutes.", **j}


# ------------------------------------------------------------------ lots (jobs du runner, mode tales)
def runner_get(path: str) -> Any:
    try:
        resp = httpx.get(RUNNER + path, timeout=15)
    except httpx.HTTPError as e:
        raise HTTPException(502, "runner injoignable : %s" % e)
    if resp.status_code >= 400: raise HTTPException(resp.status_code, resp.text[:300])
    return resp.json()

def job_summary(j: dict, kinds: dict) -> dict:
    r = j.get("result") or {}
    return {"id": j["id"], "status": j.get("status"), "title": j.get("title"), "queued": j.get("queued"), "finished": j.get("finished"),
            "kind": kinds.get(j["id"], "horaire"), "error": j.get("error"), "log_tail": j.get("log_tail") or [],
            "tales": [{"title": t["title"], "slug": t["slug"]} for t in r.get("tales", [])], "rejected": r.get("rejected") or [],
            "rounds": r.get("rounds"), "seconds": r.get("seconds"), "cost_usd": r.get("cost_usd"), "model": r.get("model"), "out": r.get("out")}

def import_summary(x: dict) -> dict:
    return {"id": "import-" + x["when"].replace(" ", "-").replace(":", ""), "status": "done" if x.get("ok") else "failed", "title": ("Contes du Mac " if x.get("kind") == "mac" else "Import à la main ") + x["when"][:10],
            "queued": x["when"], "finished": x["when"], "kind": x.get("kind", "mac"), "error": None if x.get("ok") else "aucun conte valide", "log_tail": [],
            "tales": [{"title": t, "slug": s} for t, s in zip(x.get("titles", []), x.get("slugs", []) or [""] * len(x.get("titles", [])))],
            "rejected": x.get("rejected") or [], "rounds": None, "seconds": None, "cost_usd": 0, "model": "session Claude (forfait)", "out": None, "note": x.get("note", "")}

@app.get("/jobs")
def jobs():
    kinds = {x["job"]: x["kind"] for x in runs() if x.get("job")}
    try:
        js = [job_summary(j, kinds) for j in runner_get("/jobs") if j.get("mode") == "tales"]
    except HTTPException as e:
        js = [{"id": "runner", "status": "failed", "title": "Runner injoignable", "queued": "", "kind": "horaire", "error": str(e.detail), "log_tail": [], "tales": [], "rejected": []}]
    js += [import_summary(x) for x in runs() if x.get("kind") in ("mac", "manuel")]
    js.sort(key=lambda j: j.get("queued") or "", reverse=True)
    return js[:30]

@app.get("/jobs/{jid}")
def job(jid: str):
    kinds = {x["job"]: x["kind"] for x in runs() if x.get("job")}
    j = runner_get("/jobs/" + jid)
    if j.get("mode") != "tales": raise HTTPException(404, "pas un lot de contes")
    out = job_summary(j, kinds); out["result_tales"] = (j.get("result") or {}).get("tales", [])
    return out


# ------------------------------------------------------------------ exemples (archive)
@app.get("/examples")
def examples():
    out = []
    for p in sorted(ARCHIVE.glob("*/*.json"), key=lambda p: (p.parent.name, p.name), reverse=True):
        d = read_json(p, {})
        if not d.get("title"): continue
        out.append({"date": p.parent.name, "slug": p.stem, "title": d["title"], "hero": hero(d["title"]), "style": d.get("style"),
                    "shots": len(d.get("shots", [])), "fr": (d.get("narration") or {}).get("fr", ""), "words_fr": len((d.get("narration") or {}).get("fr", "").split())})
    return out

@app.get("/examples/{date}/{slug}")
def example(date: str, slug: str):
    p = ARCHIVE / Path(date).name / (Path(slug).name + ".json")
    if not p.exists(): raise HTTPException(404, "conte introuvable")
    return read_json(p, {})


# ------------------------------------------------------------------ vue par projet (9 nov. 2026) : routes /projects, /tales, /journal,
# /thumb, /media et page d'avant sur /ancien. Tout est dans projets.py ; rien au-dessus ne change.
from . import projets  # noqa: E402

projets.install(app)
