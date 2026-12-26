#!/usr/bin/env python3
"""Génère un clip Wan image-to-video par plan.
  run_clips.py plans.json DOSSIER_IMAGES_DANS_INPUT PREFIX_SORTIE [--steps 20] [--fade 0.3] [--max-sec 6] [--fps 24]
plans.json : liste de {id, start, end, motion}. L'image du plan i est INPUT/img%02d.png.
La longueur du clip = durée du plan + fondu, arrondie aux 4k+1 images, plafonnée à --max-sec.
Écrit <PREFIX>_clips.json : liste de {id, file, span, seconds, vram_peak_mib}.
"""
import argparse, json, os, subprocess, sys, time
ap = argparse.ArgumentParser()
ap.add_argument("plans"); ap.add_argument("input_dir"); ap.add_argument("prefix")
ap.add_argument("--steps", type=int, default=20); ap.add_argument("--fade", type=float, default=0.3)
ap.add_argument("--max-sec", type=float, default=6.0); ap.add_argument("--fps", type=int, default=24)
ap.add_argument("--workflow", default="/srv/stack/shorts/workflows/wan22_5b_i2v.json")
ap.add_argument("--seed", type=int, default=1000)
a = ap.parse_args()
plans = json.load(open(a.plans))
results = []
t_all = time.time()
for p in plans:
    span = p["end"] - p["start"]
    sec = min(span + a.fade, a.max_sec)
    frames = 4 * round((sec * a.fps - 1) / 4) + 1
    t0 = time.time()
    r = subprocess.run([sys.executable, "/srv/stack/shorts/bin/comfy_run.py", a.workflow, "--json",
                        "--seed", str(a.seed + p["id"]), "--image", "%s/img%02d.png" % (a.input_dir, p["id"]),
                        "--length", str(frames), "--steps", str(a.steps), "--prompt", p["motion"],
                        "--prefix", "%s%02d" % (a.prefix, p["id"])], capture_output=True, text=True)
    if r.returncode != 0:
        print("plan %d : ÉCHEC %s" % (p["id"], r.stderr.strip()[-500:]), flush=True); sys.exit(1)
    out = json.loads(r.stdout.strip().splitlines()[-1])
    f = out["files"][0].replace("/opt/ComfyUI/output", "/srv/ai/output")
    results.append({"id": p["id"], "file": f, "span": round(span, 3), "frames": frames,
                    "seconds": out["seconds"], "vram_peak_mib": out["vram_peak_mib"]})
    print("plan %d : %d images, %.0f s, VRAM %d MiB -> %s" % (p["id"], frames, out["seconds"], out["vram_peak_mib"], f), flush=True)
json.dump(results, open(os.path.join(os.path.dirname(a.plans), os.path.basename(a.prefix).rstrip("_") + "_clips.json"), "w"), indent=1)
print("total %.0f s pour %d clips" % (time.time() - t_all, len(results)), flush=True)
