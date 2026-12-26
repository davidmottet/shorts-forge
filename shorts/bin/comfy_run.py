#!/usr/bin/env python3
"""Soumet un workflow ComfyUI (format API) et attend le fichier produit.

  comfy_run.py WORKFLOW.json [--prompt TEXTE] [--seed N] [--width W --height H]
               [--length N] [--image NOM_DANS_INPUT] [--steps N] [--prefix shorts/xxx]
               [--negative TEXTE] [--fps N] [--end-image NOM] [--ref-image NOM] [--video NOM] [--dump]
               [--server URL]  (défaut : $COMFY_URL ou https://comfy.lan.example.com) [--json]

Remplace, dans le workflow : le texte des nœuds CLIPTextEncode*/CLIPTextEncodeFlux marqués
"PROMPT", la graine de tous les KSampler, la taille des nœuds Empty*Latent*/Wan22ImageToVideoLatent,
l image des LoadImage marqués INPUT_IMAGE (END_IMAGE et REF_IMAGE : --end-image, --ref-image, pour les workflows
début+fin et VACE ; la vidéo des LoadVideo marqués INPUT_VIDEO : --video, pour l agrandissement), le texte du CLIPTextEncode branché sur l entrée "negative" du
KSampler (--negative ; ignoré avec un avertissement si le workflow n en a pas, cas de Flux schnell), le fps
des nœuds CreateVideo (--fps). --dump imprime le workflow modifié sans rien envoyer.
Imprime le chemin du fichier produit (côté conteneur
/opt/ComfyUI/output = /srv/ai/output sur l hôte) et, en stderr, durée et VRAM de pointe.
Sans dépendance hors bibliothèque standard.
"""
import argparse, json, os, sys, time, urllib.error, urllib.request, uuid, subprocess

def api(server, path, data=None, tries=25):
    req = urllib.request.Request(server + path, data=json.dumps(data).encode() if data is not None else None,
                                 headers={"Content-Type": "application/json"})
    for i in range(tries):   # une coupure DNS ou réseau de quelques minutes ne doit pas tuer un rendu d une heure
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, OSError) as e:
            if i == tries - 1: raise
            wait = min(30, 5 * (i + 1))
            print("réseau : %s, nouvel essai dans %d s (%d/%d)" % (e, wait, i + 1, tries - 1), file=sys.stderr)
            time.sleep(wait)

def vram_used():
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5).stdout
        return int(out.strip().splitlines()[0])
    except Exception:
        return -1

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("workflow")
    ap.add_argument("--prompt"); ap.add_argument("--seed", type=int)
    ap.add_argument("--width", type=int); ap.add_argument("--height", type=int)
    ap.add_argument("--length", type=int); ap.add_argument("--steps", type=int)
    ap.add_argument("--image"); ap.add_argument("--prefix")
    ap.add_argument("--negative"); ap.add_argument("--fps", type=float)
    ap.add_argument("--end-image"); ap.add_argument("--ref-image"); ap.add_argument("--video")
    ap.add_argument("--dump", action="store_true", help="imprime le workflow modifié et sort")
    ap.add_argument("--server", default=os.environ.get("COMFY_URL", "https://comfy.lan.example.com"))
    ap.add_argument("--json", action="store_true", help="imprime un objet JSON complet au lieu du seul chemin")
    a = ap.parse_args()

    wf = json.load(open(a.workflow))
    for nid, node in wf.items():
        ct, inp = node["class_type"], node["inputs"]
        if ct in ("CLIPTextEncodeFlux",) and a.prompt is not None:
            for k in ("clip_l", "t5xxl"):
                if inp.get(k) == "PROMPT": inp[k] = a.prompt
        if ct == "CLIPTextEncode" and inp.get("text") == "PROMPT" and a.prompt is not None:
            inp["text"] = a.prompt
        if ct == "KSampler" or ct.startswith("KSampler"):
            if a.seed is not None: inp["seed"] = a.seed
            if a.steps is not None: inp["steps"] = a.steps
        if "width" in inp and "height" in inp:
            if a.width: inp["width"] = a.width
            if a.height: inp["height"] = a.height
        if ct == "Wan22ImageToVideoLatent" and a.length: inp["length"] = a.length
        if ct == "LoadImage" and inp.get("image") == "INPUT_IMAGE":
            if not a.image: sys.exit("ce workflow exige --image")
            inp["image"] = a.image
        if ct == "LoadImage" and inp.get("image") == "END_IMAGE":
            if not a.end_image: sys.exit("ce workflow exige --end-image")
            inp["image"] = a.end_image
        if ct == "LoadImage" and inp.get("image") == "REF_IMAGE":
            if not a.ref_image: sys.exit("ce workflow exige --ref-image")
            inp["image"] = a.ref_image
        if ct == "LoadVideo" and inp.get("file") == "INPUT_VIDEO":
            if not a.video: sys.exit("ce workflow exige --video")
            inp["file"] = a.video
        if "filename_prefix" in inp and a.prefix: inp["filename_prefix"] = a.prefix
        if ct == "CreateVideo" and a.fps: inp["fps"] = a.fps
    if a.negative is not None:
        def neg_source(node, hops=3):   # remonte l entrée "negative" jusqu au CLIPTextEncode (direct, ou via WanVaceToVideo, etc.)
            while hops and isinstance(node["inputs"].get("negative"), list):
                node = wf[node["inputs"]["negative"][0]]; hops -= 1
                if node["class_type"] == "CLIPTextEncode": return node
            return None
        neg_nodes = [m for n in wf.values() if n["class_type"].startswith("KSampler") for m in [neg_source(n)] if m]
        if neg_nodes:
            for n in neg_nodes: n["inputs"]["text"] = a.negative
        else:
            print("avertissement : ce workflow n a pas d entrée négatif texte, --negative ignoré", file=sys.stderr)
    if any(v == "PROMPT" for n in wf.values() for v in n["inputs"].values()):
        sys.exit("ce workflow exige --prompt")
    # VACE / début+fin : la longueur se règle sur le nœud de conditionnement, pas sur un latent vide
    for node in wf.values():
        if node["class_type"] in ("WanVaceToVideo", "WanFirstLastFrameToVideo") and a.length: node["inputs"]["length"] = a.length
        for k, v in list(node["inputs"].items()):   # jalons de longueur (images grises/masques du workflow VACE)
            if v == "LENGTH" or v == "LENGTH_MINUS_2":
                if not a.length: sys.exit("ce workflow exige --length")
                node["inputs"][k] = a.length if v == "LENGTH" else max(1, a.length - 2)
    if a.dump:
        print(json.dumps(wf, ensure_ascii=False, indent=1)); return

    client = str(uuid.uuid4())
    t0 = time.time(); peak = vram_used()
    r = api(a.server, "/prompt", {"prompt": wf, "client_id": client})
    if "prompt_id" not in r:
        sys.exit("refusé par ComfyUI : " + json.dumps(r, ensure_ascii=False)[:2000])
    pid = r["prompt_id"]
    while True:
        time.sleep(2)
        peak = max(peak, vram_used())
        h = api(a.server, "/history/" + pid)
        if pid in h:
            break
    hist = h[pid]
    status = hist.get("status", {})
    if status.get("status_str") == "error" or not status.get("completed", True):
        msgs = [m for m in status.get("messages", []) if m[0] == "execution_error"]
        sys.exit("erreur ComfyUI : " + json.dumps(msgs, ensure_ascii=False)[:3000])
    files = []
    for out in hist.get("outputs", {}).values():
        for key in ("images", "gifs", "video", "videos"):
            for f in out.get(key, []):
                if f.get("type") == "output":
                    files.append(os.path.join("/opt/ComfyUI/output", f.get("subfolder", ""), f["filename"]))
    dt = time.time() - t0
    print(f"durée {dt:.0f} s, VRAM de pointe {peak} MiB", file=sys.stderr)
    if a.json:
        print(json.dumps({"prompt_id": pid, "files": files, "seconds": round(dt, 1), "vram_peak_mib": peak}))
    else:
        for f in files: print(f)

if __name__ == "__main__":
    main()
