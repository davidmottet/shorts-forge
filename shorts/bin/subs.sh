#!/usr/bin/env bash
# voice.wav -> voice.srt par Whisper (faster_whisper large-v3-turbo), en français sauf langue donnée.
#   subs.sh voice.wav voice.srt [en]
# Variable : WHISPER_URL (défaut https://whisper.lan.example.com)
set -euo pipefail
WHISPER_URL="${WHISPER_URL:-https://whisper.lan.example.com}"
[ $# -eq 2 ] || [ $# -eq 3 ] || { echo "usage : subs.sh entrée.wav sortie.srt [langue]" >&2; exit 1; }
LANG_CODE="${3:-fr}"
curl -sS --fail -X POST "$WHISPER_URL/asr?output=srt&language=$LANG_CODE&task=transcribe&word_timestamps=false" \
  -F "audio_file=@$1;type=audio/wav" -o "$2"
echo "$2 : $(grep -c -- "-->" "$2") segments" >&2
