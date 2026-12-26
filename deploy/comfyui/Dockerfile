FROM pytorch/pytorch:2.14.1-cuda12.6-cudnn9-runtime
RUN apt-get update && apt-get install -y git ffmpeg libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
RUN git clone https://github.com/comfyanonymous/ComfyUI.git /opt/ComfyUI
WORKDIR /opt/ComfyUI
# L'image PyTorch 2.14 utilise le Python système (PEP 668) : --break-system-packages est requis, comme pour PyTorch lui-même
RUN pip install --no-cache-dir --break-system-packages -r requirements.txt
# Manager intégré (paquet comfyui_manager), dépendances des custom nodes montés depuis /srv/ai/custom_nodes
# (ComfyUI-GGUF, VideoHelperSuite) et huggingface_hub pour télécharger les modèles depuis le conteneur.
RUN pip install --no-cache-dir --break-system-packages -r manager_requirements.txt \
    "gguf>=0.13.0" sentencepiece protobuf opencv-python-headless imageio-ffmpeg huggingface_hub
EXPOSE 8188
CMD ["python", "main.py", "--listen", "0.0.0.0", "--port", "8188", "--enable-manager"]
