"""Dépôt d'un Short fini pour l'outil de publication (https://publier.lan.example.com, stack /srv/stack/publier).

Le pipeline reste maître de sa production : il pose ses Shorts finis dans /srv/data/publier/<préfixe>-<langue>/
(contes-fr, contes-en) et ne sait rien de la suite. L'outil de publication lit ce dossier et ne déclenche jamais un rendu.

Contrat : <slug>.mp4, <slug>.srt et <slug>.jpg facultatifs, puis <slug>.json écrit EN DERNIER (fichier temporaire puis
renommage) : sans fiche, la vidéo est ignorée. Le sous-dossier publie/ appartient à l'outil de publication.
Si le dossier racine n'est pas monté dans le conteneur, deposit() ne fait rien.
"""
import json, os, shutil, time

DEPOT_ROOT = os.environ.get("SHORTS_DEPOT", "/srv/data/publier")
PREFIX = os.environ.get("SHORTS_DEPOT_PREFIX", "contes")


def deposit(slug, lang, mp4, youtube, title="", srt=None, thumbnail=None, root=None, log=print):
    """Copie le Short et écrit sa fiche. Renvoie le chemin de la fiche, ou None si rien n'a été déposé."""
    root = root or DEPOT_ROOT
    if not os.path.isdir(root):
        return None
    d = os.path.join(root, "%s-%s" % (PREFIX, lang))
    os.makedirs(d, exist_ok=True)
    if os.path.exists(os.path.join(d, "publie", slug + ".json")):
        log("dépôt : %s (%s) est déjà publié, pas de nouveau dépôt" % (slug, lang))
        return None
    base = os.path.join(d, slug)
    if os.path.exists(base + ".json"):      # nouveau montage d'un Short pas encore publié : la fiche part en premier
        os.remove(base + ".json")
    shutil.copyfile(mp4, base + ".mp4.part"); os.replace(base + ".mp4.part", base + ".mp4")
    if srt and os.path.exists(srt):
        shutil.copyfile(srt, base + ".srt")
    if thumbnail and os.path.exists(thumbnail):
        try:
            from PIL import Image
            Image.open(thumbnail).convert("RGB").save(base + ".jpg", quality=88)
        except Exception:
            shutil.copyfile(thumbnail, base + ".png")
    fiche = {"titre": youtube.get("title") or title or slug, "description": youtube.get("description") or "",
             "tags": list(youtube.get("tags") or []), "langue": lang, "outil": "contes",
             "origine": {"slug": slug, "titre": title, "fichier": mp4}, "depose_le": time.strftime("%Y-%m-%dT%H:%M:%S")}
    with open(base + ".json.tmp", "w", encoding="utf-8") as f:
        json.dump(fiche, f, ensure_ascii=False, indent=1)
    os.replace(base + ".json.tmp", base + ".json")
    log("dépôt : %s déposé dans %s" % (slug, d))
    return base + ".json"
