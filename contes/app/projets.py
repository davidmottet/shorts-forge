"""Vue « par projet » du site contes (9 nov. 2026) : un lot de contes = un projet, suivi sur cinq étapes
(écriture, vérification, relecture, rendu, publication). Ajouts seulement : api.py garde ses routes et ses fichiers.

Rien n'est stocké en double : un projet est recalculé à chaque passage à partir de
  - data/runs.json      (imports du Mac, essais et lancements faits depuis la page),
  - le runner           (travaux « tales » = écriture par l'API ; travaux « storyboard » = rendu d'un conte),
  - l'archive           (/srv/data/shorts/contes/<jour>/<slug>.json : le texte de chaque conte),
  - la table Grist Shorts, lue dans le fichier .grist (Statut, Fichier, Publie… de chaque conte),
  - /srv/data/shorts    (vidéos et miniatures, en lecture seule, servies sous /media).
Ce que la page ajoute est dans data/projets.json : décisions garder / jeter, projets masqués, réécritures rattachées.

Garder / jeter : un conte jeté avant son rendu reçoit Statut « jeté » dans Grist (« Shorts de la nuit » ignore ce statut) ;
le regarder à nouveau lui rend un Statut vide. Un conte d'essai gardé est envoyé à Grist par le webhook d'import.
Écriture Grist : API de Grist avec GRIST_API_KEY (http://grist:8484 + en-tête Host, comme la stack clips).
Un fil (watch_loop) recalcule les projets toutes les 20 s, applique ce qui attendait (conte jeté avant que sa ligne
existe, réécriture finie à importer) et écrit le journal à partir de ce qui a changé.
"""
from __future__ import annotations

import json, logging, os, re, sqlite3, tempfile, threading, time, unicodedata, urllib.error, urllib.request, zipfile
from pathlib import Path
from typing import Any, Literal, Optional

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from . import api as core

log = logging.getLogger("contes.projets")
router = APIRouter()

OUT = Path(os.environ.get("SHORTS_OUT", "/app/out"))                 # /srv/data/shorts, lecture seule
OUT_HOST = os.environ.get("SHORTS_OUT_HOST", "/srv/data/shorts")     # le même dossier vu de forge (colonne Fichier de Grist)
GRIST_URL = os.environ.get("GRIST_URL", "http://grist:8484").rstrip("/")
GRIST_HOST = os.environ.get("GRIST_HOST", "grist.lan.example.com")
GRIST_DOC = os.environ.get("GRIST_DOC", "GRIST_DOC_ID")
GRIST_KEY = os.environ.get("GRIST_API_KEY", "")
DRY = os.environ.get("CONTES_DRY") == "1"                            # banc d'essai : aucune écriture hors de data/
EVERY = int(os.environ.get("WATCH_EVERY", "20"))
JETE = "jeté"
STEPS = ["Écriture", "Vérification", "Relecture", "Rendu", "Publication"]
MAX_PROJECTS = 40
wlock = threading.Lock()            # un seul recalcul à la fois
_cache: dict = {"at": 0.0, "projects": [], "etat": {}}
_sb_slug: dict = {}
_health: dict = {"at": 0.0, "data": {}}


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")

def norm(s: Any) -> str:
    return unicodedata.normalize("NFKD", str(s or "").strip().lower()).encode("ascii", "ignore").decode()

def digits(s: str) -> str:
    return re.sub(r"\D", "", s or "")


# ------------------------------------------------------------------ ce que la page ajoute : data/projets.json, data/journal.json
def overlay() -> dict:
    o = core.read_json(core.DATA / "projets.json", {})
    return {"hidden": o.get("hidden") or [], "decisions": o.get("decisions") or {}, "children": o.get("children") or {}}

def overlay_update(fn) -> dict:
    with core.lock:
        o = overlay(); fn(o); core.write_json(core.DATA / "projets.json", o)
    _cache["at"] = 0.0
    return o

def add_journal(kind: str, message: str, project: Optional[str] = None, ok: bool = True) -> dict:
    entry = {"when": now(), "kind": kind, "message": message, "project": project, "ok": ok}
    with core.lock:
        j = core.read_json(core.DATA / "journal.json", []); j.insert(0, entry); core.write_json(core.DATA / "journal.json", j[:400])
    log.info("%s : %s", kind, message)
    return entry


# ------------------------------------------------------------------ Grist : lecture dans le fichier, écriture par l'API
def grist_rows() -> tuple[dict, dict]:
    """Lignes de la table Shorts, par slug (lu dans le JSON Storyboard) et par titre."""
    by_slug: dict = {}; by_title: dict = {}
    if not core.GRIST_DB.exists():
        return by_slug, by_title
    try:
        con = sqlite3.connect("file:%s?mode=ro" % core.GRIST_DB, uri=True, timeout=5)
        try:
            q = "SELECT id, Titre, Statut, Fichier, Minutes, Erreur, Fait_le, Publie, Publier_le, Publier_le_en, Storyboard FROM Shorts ORDER BY id"
            for rid, titre, statut, fichier, minutes, erreur, fait, publie, pfr, pen, sb in con.execute(q):
                key = (rid, len(sb or ""))
                if key not in _sb_slug:
                    slug = ""
                    if sb:
                        try: slug = (json.loads(sb) or {}).get("slug", "") or ""
                        except (ValueError, AttributeError): slug = ""
                    _sb_slug[key] = slug
                pub: list = []
                if isinstance(publie, str) and publie.strip().startswith("["):
                    try: pub = [x for x in json.loads(publie) if isinstance(x, str) and x != "L"]
                    except ValueError: pub = []
                row = {"id": rid, "slug": _sb_slug[key], "title": titre or "", "statut": statut or "", "st": norm(statut), "files": [f for f in str(fichier or "").splitlines() if f.strip()],
                       "minutes": minutes or 0, "error": str(erreur or "")[:600], "done_at": int(fait) if fait else None, "pub": pub,
                       "pub_fr": int(pfr) if pfr else None, "pub_en": int(pen) if pen else None}
                if _sb_slug[key]: by_slug[_sb_slug[key]] = row
                if titre: by_title[titre] = row
        finally:
            con.close()
    except sqlite3.Error as e:
        log.warning("Grist illisible : %s", e)
    return by_slug, by_title

def grist_storyboard(rid: int) -> dict:
    try:
        con = sqlite3.connect("file:%s?mode=ro" % core.GRIST_DB, uri=True, timeout=5)
        try:
            r = con.execute("SELECT Storyboard FROM Shorts WHERE id = ?", (rid,)).fetchone()
        finally:
            con.close()
        return json.loads(r[0]) if r and r[0] else {}
    except (sqlite3.Error, ValueError):
        return {}

def grist_ready() -> bool:
    return bool(GRIST_DOC) and GRIST_KEY not in ("", "CHANGE_ME")

def grist_set_statut(ids: list[int], statut: str) -> None:
    """Change le Statut de lignes de la table Shorts (jeter / reprendre un conte, remettre un échec en file)."""
    if not ids:
        return
    if DRY:
        log.info("banc d'essai : Statut « %s » non écrit pour %s", statut, ids); return
    if not grist_ready():
        raise HTTPException(503, "clé GRIST_API_KEY absente : la page ne peut pas écrire dans Grist (voir README)")
    body = json.dumps({"records": [{"id": i, "fields": {"Statut": statut}} for i in ids]}).encode()
    req = urllib.request.Request(f"{GRIST_URL}/api/docs/{GRIST_DOC}/tables/Shorts/records", data=body, method="PATCH",
                                 headers={"Host": GRIST_HOST, "Content-Type": "application/json", "Authorization": "Bearer " + GRIST_KEY})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            r.read()
    except urllib.error.HTTPError as e:
        raise HTTPException(502, "Grist a refusé (HTTP %d) : %s" % (e.code, e.read().decode(errors="replace")[:200]))
    except (urllib.error.URLError, OSError) as e:
        raise HTTPException(502, "Grist injoignable : %s" % e)


# ------------------------------------------------------------------ runner, archive, fichiers
def runner_jobs() -> tuple[list, bool]:
    try:
        return core.runner_get("/jobs"), True
    except HTTPException:
        return [], False

def runner_health() -> dict:
    if time.time() - _health["at"] > 60:
        try: _health["data"] = core.runner_get("/health")
        except HTTPException: _health["data"] = {}
        _health["at"] = time.time()
    return _health["data"]

def archive_index() -> dict:
    """slug -> fichier le plus récent de l'archive."""
    idx: dict = {}
    for p in sorted(core.ARCHIVE.glob("*/*.json"), key=lambda p: p.parent.name):
        idx[p.stem] = p
    return idx

def tale_json(slug: str, row: Optional[dict] = None, idx: Optional[dict] = None) -> dict:
    p = (idx if idx is not None else archive_index()).get(slug)
    if p:
        d = core.read_json(p, {})
        if d: return d
    return grist_storyboard(row["id"]) if row else {}

def narr(t: dict, lang: str = "fr") -> str:
    n = t.get("narration")
    return (n.get(lang) or "") if isinstance(n, dict) else (str(n or "") if lang == "fr" else "")

def tale_brief(t: dict) -> dict:
    fr = narr(t); yt = t.get("youtube") or {}
    ytfr = yt.get("fr") if isinstance(yt.get("fr"), dict) else yt
    n = t.get("narration")
    return {"shots": len(t.get("shots") or []), "words": len(fr.split()), "secs": round(len(fr.split()) / 2.5), "excerpt": fr[:260],
            "yt_title": (ytfr or {}).get("title", "") or "", "langs": [k for k in ("fr", "en") if isinstance(n, dict) and n.get(k)] or ["fr"]}

def tale_files(slug: str, row: Optional[dict]) -> dict:
    out: dict = {"video": {}, "thumb": False}
    d = OUT / slug
    if not slug or not d.is_dir():
        return out
    for lang in ("fr", "en"):
        if (d / f"{slug}.{lang}.mp4").exists(): out["video"][lang] = f"/media/{slug}/{slug}.{lang}.mp4"
    if not out["video"] and (d / f"{slug}.mp4").exists(): out["video"]["fr"] = f"/media/{slug}/{slug}.mp4"
    out["thumb"] = (d / "thumbnail.png").exists()
    return out


# ------------------------------------------------------------------ état d'un conte, d'un projet
def tale_state(row: Optional[dict], sjob: Optional[dict], dec: str, age_days: float, files: dict, langs: list) -> str:
    busy = bool(sjob) and sjob.get("status") in ("queued", "running")
    if not row:
        if dec in ("garde", "jete"): return dec
        return "jete" if age_days > 2 else "tri"            # essai jamais gardé : classé au bout de deux jours
    st = row["st"]
    if st == norm(JETE): return "jete"
    if st in ("en cours",) or (busy and st in ("", "a faire", "planche prete", "echec")): return "rendu"
    if st in ("", "a faire"): return dec if dec in ("garde", "jete") else "tri"      # « jete » ici : l'écriture dans Grist arrive (reconcile)
    if st == "planche prete": return "garde"
    if st == "echec": return "echec"
    if st in ("fait", "traduit", "traduire"):
        made = list(files["video"]) or langs
        return "publie" if row["pub"] and all(l in row["pub"] for l in made) else "fait"
    return "fait" if files["video"] else "garde"

def make_tale(slug: str, title: str, rows: tuple, sb: dict, dec: dict, idx: dict, created: str) -> dict:
    by_slug, by_title = rows
    row = by_slug.get(slug) or (by_title.get(title) if title else None)
    slug = slug or (row or {}).get("slug", "")
    t = tale_json(slug, row, idx) if slug or row else {}
    brief = tale_brief(t) if t else {"shots": 0, "words": 0, "secs": 0, "excerpt": "", "yt_title": "", "langs": ["fr"]}
    files = tale_files(slug, row); sjob = sb.get(slug)
    try: age = (time.time() - time.mktime(time.strptime(created, "%Y-%m-%d %H:%M:%S"))) / 86400
    except (ValueError, TypeError): age = 0
    state = tale_state(row, sjob, dec.get(slug, ""), age, files, brief["langs"])
    out = {"slug": slug, "title": t.get("title") or title or slug, **brief, "state": state, "in_grist": bool(row), "row": row["id"] if row else None, "st": row["st"] if row else None,
           "video": files["video"], "thumb": f"/thumb/{slug}.jpg" if files["thumb"] else "", "pub": row["pub"] if row else [],
           "minutes": row["minutes"] if row else 0, "done_at": row["done_at"] if row else None, "error": row["error"] if row and state == "echec" else ""}
    if state == "rendu" and sjob:
        out["progress"] = ((sjob.get("log_tail") or [""])[-1] or "")[:160]
        out["job_started"] = sjob.get("started") or sjob.get("queued")
    return out

def phase_of(p: dict) -> dict:
    c = p["counts"]; n = len(p["tales"])
    if p["write"] in ("queued", "running"):
        return {"key": "ecriture", "tone": "run", "step": 0, "label": "Écriture"}
    if not n:
        if p["write"] == "failed": return {"key": "ko", "tone": "ko", "step": 0, "label": "Écriture en échec"}
        return {"key": "ko", "tone": "ko", "step": 1, "label": "Aucun conte valide"}
    if c["rendu"]: return {"key": "rendu", "tone": "run", "step": 3, "label": "Rendu"}
    started = c["fait"] + c["publie"] + c["echec"] > 0
    if c["tri"] and not started: return {"key": "relire", "tone": "todo", "step": 2, "label": "À relire", "count": c["tri"]}
    if c["tri"] or c["garde"]: return {"key": "file", "tone": "wait", "step": 3, "label": "En file pour le rendu", "count": c["tri"]}
    if c["echec"]: return {"key": "ko", "tone": "ko", "step": 3, "label": "Rendu en échec"}
    if c["fait"]: return {"key": "publication", "tone": "wait", "step": 4, "label": "Rendu, à publier"}
    if c["publie"]: return {"key": "termine", "tone": "ok", "step": 5, "label": "Publié"}
    return {"key": "jete", "tone": "off", "step": 2, "label": "Jeté"}

def finish(p: dict) -> dict:
    c = {k: 0 for k in ("tri", "garde", "jete", "rendu", "fait", "publie", "echec")}
    for t in p["tales"]:
        c[t["state"]] = c.get(t["state"], 0) + 1
    p["counts"] = c; p["phase"] = phase_of(p)
    k = p["phase"]["key"]
    tone, step = p["phase"]["tone"], p["phase"]["step"]
    p["group"] = "encours" if tone == "run" else "relire" if k == "relire" else "attente" if tone == "wait" or (tone == "ko" and step == 3) else "termine"
    return p

def build_projects() -> tuple[list, dict]:
    ov = overlay(); rows = grist_rows(); jobs, runner_ok = runner_jobs(); idx = archive_index(); runs = core.runs(); cfg = core.get_config()
    sb: dict = {}
    for j in jobs:                                           # jobs triés du plus récent au plus ancien : le premier par slug gagne
        if j.get("mode") == "storyboard" and j.get("slug"): sb.setdefault(j["slug"], j)
    tales_jobs = {j["id"]: j for j in jobs if j.get("mode") == "tales"}
    child_of = {c["jid"]: pid for pid, lst in ov["children"].items() for c in lst}
    kinds = {x["job"]: x for x in runs if x.get("job")}
    manual = [x for x in runs if x.get("kind") == "manuel" and "titles" not in x]          # « Lancer » depuis la page : n8n crée le travail juste après
    dec = ov["decisions"]; out: list = []

    def attach_children(p: dict) -> None:
        for c in ov["children"].get(p["id"], []):
            j = tales_jobs.get(c["jid"])
            if not j:
                continue
            p["rewrites"].append({"jid": c["jid"], "status": j.get("status"), "what": c.get("what"), "when": c.get("when"), "error": str(j.get("error") or "")[:300]})
            r = j.get("result") or {}
            if j.get("status") in ("queued", "running"):
                p["write"] = j["status"]; p["progress"] = ((j.get("log_tail") or [""])[-1] or "")[:200]; p["write_since"] = j.get("started") or j.get("queued")
            if j.get("status") == "done":
                if c.get("what") == "rejetes": p["rejected"] = []
                have = {t["slug"] for t in p["tales"]}
                for t in r.get("tales", []):
                    if t.get("slug") and t["slug"] not in have:
                        p["tales"].append(make_tale(t["slug"], t.get("title", ""), rows, sb, dec, idx, j.get("finished") or p["created"]))
                p["rejected"] += [{"title": x.get("title", "?"), "issues": x.get("issues") or []} for x in (r.get("rejected") or [])]
                p["cost_usd"] = round((p.get("cost_usd") or 0) + (r.get("cost_usd") or 0), 3)

    for x in runs:
        if x.get("kind") not in ("mac", "manuel") or x.get("parent") or "titles" not in x:
            continue
        pid = "i" + digits(x["when"]); titles = x.get("titles") or []; slugs = x.get("slugs") or []
        slugs = slugs + [""] * (len(titles) - len(slugs))
        p = {"id": pid, "kind": "mac" if x["kind"] == "mac" else "main", "created": x["when"], "theme": x.get("theme") or "", "essai": False,
             "write": "done" if x.get("ok") else "failed", "write_error": "" if x.get("ok") else "aucun conte valide", "progress": "", "note": x.get("note") or "",
             "model": "", "cost_usd": 0, "rounds": None, "seconds": None, "rewrites": [],
             "tales": [make_tale(s or (rows[1].get(t) or {}).get("slug", ""), t, rows, sb, dec, idx, x["when"]) for t, s in zip(titles, slugs)],
             "rejected": [{"title": r.get("title", "?"), "issues": r.get("issues") or []} for r in (x.get("rejected") or [])]}
        p["count"] = len(p["tales"]) + len(p["rejected"])
        attach_children(p); out.append(p)

    for jid, j in tales_jobs.items():
        if jid in child_of:
            continue
        k = kinds.get(jid, {}); r = j.get("result") or {}; essai = k.get("kind") == "essai"
        m = re.match(r"\s*(\d+) conte\(s\) : (.*)$", j.get("title") or "")
        by_hand = any(0 <= time.mktime(time.strptime(j["queued"], "%Y-%m-%d %H:%M:%S")) - time.mktime(time.strptime(x["when"], "%Y-%m-%d %H:%M:%S")) <= 180 for x in manual) if j.get("queued") else False
        p = {"id": "j" + jid, "kind": "essai" if essai else "main" if by_hand else "api", "created": j.get("queued") or "", "theme": k.get("theme") or (m.group(2) if m else ""),
             "essai": essai, "write": j.get("status") or "done", "write_error": str(j.get("error") or "")[:600], "write_since": j.get("started") or j.get("queued"),
             "progress": ((j.get("log_tail") or [""])[-1] or "")[:200] if j.get("status") in ("queued", "running") else "", "note": "",
             "model": r.get("model") or "", "cost_usd": r.get("cost_usd") or 0, "rounds": r.get("rounds"), "seconds": r.get("seconds"), "rewrites": [],
             "tales": [make_tale(t.get("slug", ""), t.get("title", ""), rows, sb, dec, idx, j.get("finished") or j.get("queued") or "") for t in r.get("tales", [])],
             "rejected": [{"title": x.get("title", "?"), "issues": x.get("issues") or []} for x in (r.get("rejected") or [])]}
        p["count"] = int(m.group(1)) if m else j.get("count") or len(p["tales"])
        attach_children(p); out.append(p)

    out = [finish(p) for p in out if p["id"] not in ov["hidden"]]
    out.sort(key=lambda p: p["created"], reverse=True)
    h = runner_health(); ejp = h.get("ejp") or {}
    etat = {"runner": runner_ok, "grist_write": grist_ready() or DRY, "grist_read": core.GRIST_DB.exists(), "import_ready": core.capi is not None,
            "ejp_today": ejp.get("today") == "ejp", "ejp_pointe": bool(ejp.get("pointe")), "ejp_fin": ejp.get("fin") or "",
            "rendering": [j.get("slug") for j in jobs if j.get("mode") == "storyboard" and j.get("status") in ("queued", "running")], "now": now()}
    return out[:MAX_PROJECTS], etat

def projects(fresh: bool = False) -> tuple[list, dict]:
    with wlock:
        if fresh or time.time() - _cache["at"] > 8:
            ps, etat = build_projects()
            _cache.update(at=time.time(), projects=ps, etat=etat)
        return _cache["projects"], _cache["etat"]

def project_get(pid: str) -> dict:
    for p in projects(True)[0]:
        if p["id"] == pid: return p
    raise HTTPException(404, "projet inconnu : " + pid)

def title_of(p: dict) -> str:
    return (p["theme"] or "Contes du soir") + " · " + p["created"][:10]


# ------------------------------------------------------------------ import d'un conte écrit hors Grist (essai gardé, réécriture finie)
def import_tales(pid: str, tales: list, note: str) -> tuple[list, list]:
    """Mêmes contrôles que POST /import, sans compter le conte lui-même parmi les « déjà faits » (il est déjà dans l'archive)."""
    if core.capi is None: raise HTTPException(503, "vérificateur indisponible (shorts/bin non monté)")
    if not DRY and (not core.TOKEN or core.TOKEN == "CHANGE_ME"): raise HTTPException(503, "CONTES_TOKEN absent de .env (voir README)")
    own = {t.get("slug") for t in tales if isinstance(t, dict)}
    known = [x for x in core.known_titles() if x["slug"] not in own]
    taken_slugs = {x["slug"] for x in known if x["slug"]}; taken_heroes = {core.capi.hero(x["title"]) for x in known} - {""}
    good, rejected = [], []
    for t in tales:
        issues = core.capi.check(t, taken_slugs, taken_heroes)
        if issues: rejected.append({"title": t.get("title", "?"), "issues": issues}); continue
        good.append(t); taken_slugs.add(t["slug"]); taken_heroes.add(core.capi.hero(t["title"]))
    if not good:
        return good, rejected
    if DRY:
        log.info("banc d'essai : %d conte(s) non envoyé(s) à n8n", len(good))
    else:
        try:
            resp = httpx.post(core.N8N_IMPORT, json={"source": "manuel", "note": note, "tales": good, "rejected": rejected}, headers={"X-Contes-Token": core.TOKEN}, timeout=30)
        except httpx.HTTPError as e:
            raise HTTPException(502, "n8n injoignable : %s (rien n'est enregistré)" % e)
        if resp.status_code >= 400:
            raise HTTPException(502, "n8n a répondu %d : %s (rien n'est enregistré)" % (resp.status_code, resp.text[:300]))
    day = core.ARCHIVE / time.strftime("%Y-%m-%d")
    try:
        day.mkdir(parents=True, exist_ok=True)
        for t in good:
            if not any(core.ARCHIVE.glob("*/%s.json" % t["slug"])): core.write_json(day / (t["slug"] + ".json"), t)
    except OSError as e:
        log.warning("archive non écrite : %s", e)
    core.add_run({"kind": "manuel", "when": now(), "ok": True, "titles": [t["title"] for t in good], "slugs": [t["slug"] for t in good],
                  "rejected": rejected, "note": note, "parent": pid})
    return good, rejected


# ------------------------------------------------------------------ routes : projets
class NewProject(BaseModel):
    theme: str = Field(min_length=1, max_length=200)
    count: int = Field(default=5, ge=1, le=10)
    mode: Literal["nuit", "essai"] = "nuit"

class DecisionIn(BaseModel):
    decision: Literal["garde", "jete", ""] = ""

class RewriteIn(BaseModel):
    what: Literal["rejetes", "tout"] = "rejetes"
    model: str = ""

@router.get("/projects")
def projects_list():
    """Les projets (du plus récent au plus ancien) et l'état des services dont la page dépend."""
    ps, etat = projects()
    return {"projects": ps, "etat": etat, "steps": STEPS}

@router.get("/projects/{pid}")
def project_one(pid: str):
    return project_get(pid)

@router.post("/projects")
def project_new(b: NewProject):
    """Crée un projet écrit par l'API Claude : « nuit » = comme le lot de 20 h (n8n, Grist, rendu la nuit), « essai » = sans Grist."""
    theme = b.theme.strip()
    if DRY: raise HTTPException(503, "banc d'essai : rien n'est lancé")
    if b.mode == "essai":
        r = core.try_one(core.RunIn(theme=theme, count=b.count))
        add_journal("projet", f"Essai créé : {b.count} conte(s) sur « {theme} », écrit(s) par l'API", project="j" + str(r.get("job")))
        _cache["at"] = 0.0
        return {"ok": True, "project": "j" + str(r.get("job")), "message": "Essai lancé : l'écriture prend quelques minutes."}
    r = core.run(core.RunIn(theme=theme, count=b.count))
    add_journal("projet", f"Projet créé : {b.count} conte(s) sur « {theme} », écrit(s) par l'API pour cette nuit")
    _cache["at"] = 0.0
    return {"ok": True, "project": None, "message": "Projet lancé : il apparaît dans la liste dès que n8n a démarré l'écriture."}

def find_tale(slug: str) -> tuple[dict, dict]:
    for p in projects(True)[0]:
        for t in p["tales"]:
            if t["slug"] == slug: return p, t
    raise HTTPException(404, "conte inconnu : " + slug)

def set_decision(p: dict, t: dict, decision: str) -> None:
    """Garder / jeter / remettre à relire un conte pas encore rendu. Écrit dans Grist ce qui doit l'être."""
    slug = t["slug"]
    if t["state"] not in ("tri", "garde", "jete"):
        raise HTTPException(409, "ce conte est déjà parti au rendu : sa décision ne se change plus ici")
    if t["in_grist"]:
        if decision == "jete" and t["st"] in ("", "a faire"): grist_set_statut([t["row"]], JETE)
        if decision != "jete" and t["st"] == norm(JETE): grist_set_statut([t["row"]], "")
    elif decision == "garde" and p["essai"]:
        full = tale_json(slug)
        if not full: raise HTTPException(404, "texte du conte introuvable dans l'archive")
        good, rejected = import_tales(p["id"], [full], "essai gardé depuis la page")
        if not good: raise HTTPException(422, "le vérificateur refuse ce conte : " + " ; ".join(rejected[0]["issues"][:3]))
    overlay_update(lambda o: o["decisions"].pop(slug, None) if not decision else o["decisions"].__setitem__(slug, decision))

@router.post("/tales/{slug}/decision")
def tale_decision(slug: str, b: DecisionIn):
    p, t = find_tale(slug)
    set_decision(p, t, b.decision)
    add_journal("tri", {"garde": "Gardé", "jete": "Jeté", "": "Remis à relire"}[b.decision] + " : " + t["title"], project=p["id"])
    return {"ok": True, "decision": b.decision}

@router.post("/projects/{pid}/keep-all")
def project_keep_all(pid: str):
    p = project_get(pid); n = 0
    for t in p["tales"]:
        if t["state"] == "tri":
            set_decision(p, t, "garde"); n += 1
    add_journal("tri", f"{n} conte(s) gardé(s) d'un coup", project=pid)
    return {"ok": True, "kept": n}

@router.get("/tales/{slug}")
def tale_one(slug: str):
    """Le texte complet d'un conte (storyboard) et son état."""
    p, t = find_tale(slug)
    by_slug, _ = grist_rows()
    return {"project": p["id"], "state": t, "tale": tale_json(slug, by_slug.get(slug))}

@router.post("/projects/{pid}/rewrite")
def project_rewrite(pid: str, b: RewriteIn):
    """Réécriture par l'API : les contes rejetés, ou tout le projet (les contes pas encore rendus sont alors jetés)."""
    p = project_get(pid)
    if DRY: raise HTTPException(503, "banc d'essai : rien n'est lancé")
    if b.model not in core.MODELS: raise HTTPException(422, "modèle inconnu : " + b.model)
    if p["write"] in ("queued", "running"): raise HTTPException(409, "une écriture est déjà en cours pour ce projet")
    n = len(p["rejected"]) if b.what == "rejetes" else max(1, min(10, p["count"]))
    if n < 1: raise HTTPException(409, "aucun conte rejeté à réécrire")
    cfg = core.get_config(); known = core.known_titles()
    body = {"theme": p["theme"] or cfg["theme"], "count": min(10, n), "exclude_titles": [x["title"] for x in known], "exclude_slugs": [x["slug"] for x in known]}
    model = b.model or cfg["model"]
    if model: body["model"] = model
    if cfg["effort"]: body["effort"] = cfg["effort"]
    try:
        resp = httpx.post(core.RUNNER + "/tales", json=body, timeout=30)
    except httpx.HTTPError as e:
        raise HTTPException(502, "runner injoignable : %s" % e)
    if resp.status_code >= 400:
        raise HTTPException(resp.status_code if resp.status_code == 409 else 502, "runner : %s" % resp.text[:300])
    jid = resp.json().get("job")
    if b.what == "tout":
        for t in p["tales"]:
            if t["state"] in ("tri", "garde"):
                try: set_decision(p, t, "jete")
                except HTTPException as e: log.warning("conte non jeté (%s) : %s", t["slug"], e.detail)
    overlay_update(lambda o: o["children"].setdefault(pid, []).append({"jid": jid, "what": b.what, "when": now(), "import": not p["essai"], "imported": False}))
    add_journal("écriture", f"Réécriture lancée par l'API ({model or 'modèle par défaut'}) : {body['count']} conte(s)", project=pid)
    return {"ok": True, "job": jid}

@router.post("/projects/{pid}/requeue")
def project_requeue(pid: str):
    """Remet en file les contes dont le rendu a échoué (Statut « échec » → vide) : ils repartent au prochain « Shorts de la nuit »."""
    p = project_get(pid); ids = [t["row"] for t in p["tales"] if t["state"] == "echec" and t["row"]]
    if not ids: raise HTTPException(409, "aucun rendu en échec dans ce projet")
    grist_set_statut(ids, "")
    add_journal("rendu", f"{len(ids)} rendu(s) en échec remis en file", project=pid); _cache["at"] = 0.0
    return {"ok": True, "requeued": len(ids)}

@router.delete("/projects/{pid}")
def project_delete(pid: str):
    """Retire le projet de la page. Ses contes pas encore rendus reçoivent Statut « jeté » dans Grist ; rien n'est effacé
    (ni vidéo, ni ligne, ni archive) : pour le revoir, retirer son identifiant de « hidden » dans data/projets.json."""
    p = project_get(pid)
    ids = [t["row"] for t in p["tales"] if t["st"] in ("", "a faire") and t["state"] in ("tri", "garde") and t["row"]]
    grist_set_statut(ids, JETE)
    overlay_update(lambda o: o["hidden"].append(pid) if pid not in o["hidden"] else None)
    add_journal("projet", f"Projet retiré de la page : {title_of(p)}" + (f" ({len(ids)} conte(s) sorti(s) de la file du rendu)" if ids else ""))
    return {"ok": True, "dropped": len(ids)}

@router.get("/projects/{pid}/zip")
def project_zip(pid: str, what: Literal["fr", "en", "tout", "textes"] = "tout"):
    """Archive zip du projet : vidéos d'une langue (mp4 + srt), tout (vidéos, sous-titres, miniatures, textes) ou les textes seuls."""
    p = project_get(pid); idx = archive_index(); n = 0
    tmp = tempfile.NamedTemporaryFile(prefix="contes-", suffix=".zip", delete=False); tmp.close()
    with zipfile.ZipFile(tmp.name, "w", zipfile.ZIP_STORED) as z:
        for t in p["tales"]:
            slug = t["slug"]; d = OUT / slug
            if what in ("tout", "textes") and slug in idx:
                z.write(idx[slug], f"textes/{slug}.json"); n += 1
            if what == "textes" or not slug or not d.is_dir():
                continue
            for f in sorted(d.iterdir()):
                if not f.is_file(): continue
                if what == "tout" and f.suffix in (".mp4", ".srt", ".txt") or what == "tout" and f.name == "thumbnail.png" \
                        or what in ("fr", "en") and (f.name.endswith(f".{what}.mp4") or f.name.endswith(f".{what}.srt")):
                    z.write(f, f"{slug}/{f.name}" if what == "tout" else f.name); n += 1
    if not n:
        os.unlink(tmp.name); raise HTTPException(404, "rien à archiver pour ce projet")
    name = re.sub(r"[^a-z0-9]+", "-", norm(title_of(p))).strip("-") + ("" if what == "tout" else "-" + what) + ".zip"
    return FileResponse(tmp.name, media_type="application/zip", filename=name, background=BackgroundTask(os.unlink, tmp.name))

@router.get("/journal")
def journal_get(limit: int = 100, project: Optional[str] = None):
    """Événements, du plus récent au plus ancien ; `project` ne garde que ceux d'un projet."""
    es = core.read_json(core.DATA / "journal.json", [])
    if project: es = [e for e in es if e.get("project") == project]
    return es[: max(1, min(limit, 400))]

@router.get("/thumb/{name}")
def thumb(name: str):
    """Miniature réduite (360 px de large) d'un conte rendu, gardée dans data/thumbs."""
    slug = Path(name).stem; src = OUT / slug / "thumbnail.png"
    if not re.fullmatch(r"[a-z0-9-]+", slug) or not src.exists(): raise HTTPException(404, "pas de miniature")
    dst = core.DATA / "thumbs" / (slug + ".jpg")
    if not dst.exists() or dst.stat().st_mtime < src.stat().st_mtime:
        try:
            from PIL import Image
            dst.parent.mkdir(exist_ok=True)
            with Image.open(src) as im:
                im = im.convert("RGB"); im.thumbnail((360, 640)); im.save(dst, "JPEG", quality=82)
        except Exception as e:  # noqa: BLE001  (Pillow absent, image illisible) : on sert l'original
            log.warning("miniature %s : %s", slug, e)
            return FileResponse(src, headers={"Cache-Control": "max-age=3600"})
    return FileResponse(dst, media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"})


# ------------------------------------------------------------------ fil : ce qui attendait, puis le journal de ce qui a changé
def reconcile(ps: list) -> bool:
    """Applique ce qui attendait une ligne Grist ou la fin d'une réécriture. Vrai si quelque chose a bougé."""
    moved = False; ov = overlay()
    for p in ps:
        late = [t for t in p["tales"] if t["in_grist"] and t["st"] in ("", "a faire") and t["state"] == "jete" and ov["decisions"].get(t["slug"]) == "jete"]
        if late and not DRY:                                 # conte jeté avant que n8n ait créé sa ligne
            try:
                grist_set_statut([t["row"] for t in late], JETE); moved = True
            except HTTPException as e:
                log.warning("contes jetés non écrits dans Grist : %s", e.detail)
    jobs = None
    for pid, lst in ov["children"].items():
        for c in lst:
            if not c.get("import") or c.get("imported"):
                continue
            if jobs is None: jobs = {j["id"]: j for j in runner_jobs()[0]}
            j = jobs.get(c["jid"])
            if not j or j.get("status") not in ("done", "failed"):
                continue
            tales = (j.get("result") or {}).get("tales", []) if j.get("status") == "done" else []
            try:
                good, rejected = import_tales(pid, tales, "réécriture depuis la page") if tales else ([], [])
            except HTTPException as e:
                add_journal("écriture", f"Réécriture finie mais pas envoyée à Grist : {e.detail}", project=pid, ok=False); good = None
            if good is not None and tales:
                add_journal("écriture", f"Réécriture envoyée à Grist : {len(good)} conte(s) pour cette nuit" + (f", {len(rejected)} refusé(s)" if rejected else ""), project=pid)
            jid = c["jid"]
            overlay_update(lambda o: [x.__setitem__("imported", True) for x in o["children"].get(pid, []) if x["jid"] == jid])
            moved = True
    return moved

def snapshot(ps: list) -> dict:
    return {p["id"]: {"write": p["write"], "phase": p["phase"]["key"], "n": len(p["tales"]), "tales": {t["slug"]: t["state"] for t in p["tales"] if t["slug"]}} for p in ps}

def diff_journal(ps: list) -> None:
    path = core.DATA / "vu.json"; old = core.read_json(path, None); new = snapshot(ps)
    if old is not None:
        for p in ps:
            o = old.get(p["id"]); pid = p["id"]; who = {"mac": "le Mac", "api": "l'API", "main": "l'API (à la main)", "essai": "l'API (essai)"}.get(p["kind"], p["kind"])
            nv, nr = len(p["tales"]), len(p["rejected"])
            if o is None:
                if p["created"] < time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 3600)):
                    continue                                 # vieux projet qui réapparaît (runner revenu) : pas d'annonce
                if p["write"] in ("queued", "running"): add_journal("écriture", f"Écriture lancée par {who} : {p['count']} conte(s) sur « {p['theme']} »", project=pid)
                elif nv: add_journal("écriture", f"{nv} conte(s) écrit(s) par {who}" + (f", {nr} rejeté(s)" if nr else "") + " : à relire", project=pid)
                else: add_journal("écriture", f"Aucun conte valide reçu de {who}", project=pid, ok=False)
                continue
            if o["write"] in ("queued", "running") and p["write"] == "done":
                add_journal("écriture", f"Écriture terminée : {nv} valide(s)" + (f", {nr} rejeté(s)" if nr else "") + (f", {p['cost_usd']} $" if p["cost_usd"] else ""), project=pid)
            if o["write"] in ("queued", "running") and p["write"] == "failed":
                add_journal("écriture", "Écriture en échec : " + (p["write_error"].splitlines() or ["?"])[-1][:200], project=pid, ok=False)
            for t in p["tales"]:
                was = o["tales"].get(t["slug"]); st = t["state"]
                if was is None or was == st: continue
                if st == "rendu": add_journal("rendu", "Rendu commencé : " + t["title"], project=pid)
                elif st == "fait" and was != "publie": add_journal("rendu", f"Rendu terminé : {t['title']}" + (f" ({round(t['minutes'])} min)" if t["minutes"] else ""), project=pid)
                elif st == "echec": add_journal("rendu", f"Rendu en échec : {t['title']} : " + (t["error"].splitlines() or ["?"])[0][:160], project=pid, ok=False)
                elif st == "publie": add_journal("publication", f"Publié sur YouTube ({', '.join(t['pub'])}) : {t['title']}", project=pid)
            if o["phase"] != "termine" and p["phase"]["key"] == "termine":
                add_journal("projet", "Projet terminé : tout est en ligne", project=pid)
    if new != old:
        core.write_json(path, new)

def watch_once() -> None:
    ps, _ = projects(True)
    if reconcile(ps):
        ps, _ = projects(True)
    diff_journal(ps)

def watch_loop() -> None:
    time.sleep(3)
    while True:
        try:
            watch_once()
        except Exception as e:  # noqa: BLE001  (le fil ne doit jamais mourir)
            log.warning("veille des projets : %s", e)
        time.sleep(EVERY)

WATCH = threading.Thread(target=watch_loop, daemon=True, name="contes-veille")

def install(app) -> None:
    """Branché à la fin de api.py : routes des projets, /media (vidéos), page d'avant sur /ancien, fil de veille."""
    app.include_router(router)
    if OUT.is_dir():
        app.mount("/media", StaticFiles(directory=str(OUT)), name="media")
    else:
        log.warning("%s absent : pas de vidéos ni de miniatures sur la page", OUT)

    @app.get("/ancien", include_in_schema=False)
    def ancien():
        return FileResponse(core.STATIC / "ancien.html", headers={"Cache-Control": "no-cache"})

    @app.on_event("startup")
    def _start() -> None:
        if not WATCH.is_alive(): WATCH.start()
