# qwen-tts : Qwen3-TTS (Apache 2.0) sur GPU, API de la forme de Kokoro. Modèles montés en lecture seule dans /models.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg sox libsndfile1 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir torch==2.8.0 torchaudio==2.8.0 --index-url https://download.pytorch.org/whl/cu126
RUN pip install --no-cache-dir qwen-tts==0.1.1 fastapi==0.115.6 "uvicorn[standard]==0.34.0"
RUN useradd -u 1000 -m app
WORKDIR /app
COPY app.py .
USER app
ENV HF_HUB_OFFLINE=1 PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
