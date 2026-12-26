#!/usr/bin/env python3
"""Télécharge les modèles du pipeline Shorts (dépôts publics, sans jeton) dans
/opt/ComfyUI/models (= /srv/ai/models sur l hôte), puis vérifie les SHA-256 publiées.
À lancer dans le conteneur forge-comfyui-1 :
  docker exec -d forge-comfyui-1 python /opt/ComfyUI/user/download_models.py
"""
import hashlib, os, shutil, sys, time
from huggingface_hub import hf_hub_download

ROOT = "/opt/ComfyUI/models"
MODELS = [
    # (dépôt, fichier dans le dépôt, sous-dossier cible, nom cible) ; SHA-256 vérifiées via l API HF
    ("comfyanonymous/flux_text_encoders", "clip_l.safetensors", "text_encoders", "clip_l.safetensors"),
    ("Comfy-Org/Lumina_Image_2.0_Repackaged", "split_files/vae/ae.safetensors", "vae", "ae.safetensors"),
    ("Comfy-Org/Wan_2.2_ComfyUI_Repackaged", "split_files/vae/wan2.2_vae.safetensors", "vae", "wan2.2_vae.safetensors"),
    ("comfyanonymous/flux_text_encoders", "t5xxl_fp8_e4m3fn.safetensors", "text_encoders", "t5xxl_fp8_e4m3fn.safetensors"),
    ("QuantStack/Wan2.2-TI2V-5B-GGUF", "Wan2.2-TI2V-5B-Q8_0.gguf", "diffusion_models", "Wan2.2-TI2V-5B-Q8_0.gguf"),
    ("Comfy-Org/Wan_2.2_ComfyUI_Repackaged", "split_files/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors", "text_encoders", "umt5_xxl_fp8_e4m3fn_scaled.safetensors"),
    ("city96/FLUX.1-schnell-gguf", "flux1-schnell-Q8_0.gguf", "diffusion_models", "flux1-schnell-Q8_0.gguf"),
    # Mode storyboard (18 oct. 2026) : Wan 2.1 VACE 1.3B pour les plans début+fin (flf), avec le VAE 2.1 qui va avec
    ("Comfy-Org/Wan_2.1_ComfyUI_repackaged", "split_files/diffusion_models/wan2.1_vace_1.3B_fp16.safetensors", "diffusion_models", "wan2.1_vace_1.3B_fp16.safetensors"),
    ("Comfy-Org/Wan_2.1_ComfyUI_repackaged", "split_files/vae/wan_2.1_vae.safetensors", "vae", "wan_2.1_vae.safetensors"),
]

def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 24), b""):
            h.update(chunk)
    return h.hexdigest()

def main():
    ok = True; new = []
    for repo, fname, sub, target in MODELS:
        dest = os.path.join(ROOT, sub, target)
        if os.path.exists(dest):
            print(f"[skip] {target} existe déjà", flush=True); continue
        t0 = time.time()
        print(f"[dl] {repo}/{fname} -> {sub}/{target}", flush=True)
        tmp = os.path.join(ROOT, "_dl")
        p = hf_hub_download(repo_id=repo, filename=fname, local_dir=tmp)
        shutil.move(p, dest); new.append((repo, fname, sub, target))
        print(f"[ok] {target} {os.path.getsize(dest)/1e9:.2f} Go en {time.time()-t0:.0f} s", flush=True)
    shutil.rmtree(os.path.join(ROOT, "_dl"), ignore_errors=True)
    print("[check] vérification des SHA-256 des fichiers téléchargés (valeurs publiées par l API Hugging Face)", flush=True)
    import json, urllib.request
    for repo, fname, sub, target in (new if "--all" not in sys.argv else MODELS):
        dest = os.path.join(ROOT, sub, target)
        api = json.load(urllib.request.urlopen(f"https://huggingface.co/api/models/{repo}?blobs=true"))
        expected = next(s["lfs"]["sha256"] for s in api["siblings"] if s["rfilename"] == fname)
        got = sha256(dest)
        status = "OK" if got == expected else "MISMATCH"
        ok = ok and got == expected
        print(f"[sha] {status} {target} {got[:16]}", flush=True)
    print("[done]" if ok else "[FAILED]", flush=True)
    sys.exit(0 if ok else 1)

if __name__ == "__main__":
    main()
