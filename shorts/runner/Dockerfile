# shorts-runner : assemblage (et pipeline complet) des Shorts, appelé par n8n.
# Le code et les scripts viennent du bind mount /srv/stack/shorts -> /app (pas de rebuild pour changer un script).
FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir "fastapi>=0.115,<1" "uvicorn>=0.30,<1" "pyyaml>=6,<7" "pillow>=11,<13" "anthropic>=1,<2"   # anthropic : contes_api.py (POST /tales) ; pyyaml : styles/ ; pillow : planche-contact et miniatures du mode storyboard
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app/runner
EXPOSE 8000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
