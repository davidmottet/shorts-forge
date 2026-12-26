#!/usr/bin/env bash
# Texte -> voice.wav par Kokoro (API compatible OpenAI), voix ff_siwis (français), vitesse 1.0.
#   tts.sh "texte" sortie.wav          ou          tts.sh fichier.txt sortie.wav
# Variables : KOKORO_URL (défaut https://kokoro.lan.example.com), KOKORO_VOICE (ff_siwis), KOKORO_SPEED (1.0)
# Voix d'un style, par langue (clé voice du style, moteur Kokoro ou Qwen, voir voice.py) :
#   tts.sh --style papier-decoupe --lang en "texte" sortie.wav
set -euo pipefail
case "${1:-}" in --style|--lang) exec python3 "$(dirname "$0")/voice.py" "$@";; esac
KOKORO_URL="${KOKORO_URL:-https://kokoro.lan.example.com}"
VOICE="${KOKORO_VOICE:-ff_siwis}"; SPEED="${KOKORO_SPEED:-1.0}"
[ $# -eq 2 ] || { echo "usage : tts.sh TEXTE|fichier.txt sortie.wav" >&2; exit 1; }
if [ -f "$1" ]; then TEXT=$(cat "$1"); else TEXT="$1"; fi
OUT="$2"
python3 -c "import json,sys;print(json.dumps({\"model\":\"kokoro\",\"input\":sys.argv[1],\"voice\":sys.argv[2],\"speed\":float(sys.argv[3]),\"response_format\":\"wav\",\"lang_code\":\"f\"}))" "$TEXT" "$VOICE" "$SPEED" \
  | curl -sS --fail -X POST "$KOKORO_URL/v1/audio/speech" -H "Content-Type: application/json" --data-binary @- -o "$OUT"
DUR=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$OUT")
WORDS=$(echo "$TEXT" | wc -w)
echo "$OUT : ${DUR%.*} s pour $WORDS mots" >&2
echo "$DUR"
