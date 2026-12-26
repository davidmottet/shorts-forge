#!/usr/bin/env bash
# Assemble un Short 1080x1920 : clips enchaînés avec fondu, voix, sous-titres incrustés.
#   assemble.sh --out /srv/data/shorts/slug.mp4 --voice voice.wav --srt subs.srt \
#               --clip clip1.mp4[:durée_s] --clip clip2.mp4[:durée_s] ...
# durée_s : place du plan dans le montage (défaut : durée propre du clip). Un clip trop court est
# figé sur sa dernière image, un clip trop long est coupé. Le dernier plan est étiré jusqu'à la fin
# de la voix. Encodeur h264_nvenc si disponible, sinon libx264. Variables : FADE (0.3), FPS (30),
# SUB_STYLE (style libass), FONTS_DIR (dossier de polices .ttf passé à libass, en plus de fontconfig), ENCODER (nvenc|x264).
set -euo pipefail
FADE="${FADE:-0.3}"; FPS="${FPS:-30}"; ENCODER="${ENCODER:-auto}"; FONTS_DIR="${FONTS_DIR:-}"
SUB_STYLE="${SUB_STYLE:-FontName=DejaVu Sans,FontSize=17,Bold=1,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,Outline=1,Shadow=0,BorderStyle=4,BackColour=&H66000000,Alignment=2,MarginV=45,MarginL=30,MarginR=30}"
OUT=""; VOICE=""; SRT=""; CLIPS=(); SPANS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --out) OUT="$2"; shift 2;;
    --voice) VOICE="$2"; shift 2;;
    --srt) SRT="$2"; shift 2;;
    --clip) spec="$2"; shift 2
            path="${spec%%:*}"; span=""; [ "$path" != "$spec" ] && span="${spec#*:}"
            CLIPS+=("$path"); SPANS+=("$span");;
    *) echo "argument inconnu : $1" >&2; exit 1;;
  esac
done
[ -n "$OUT" ] && [ -n "$VOICE" ] && [ ${#CLIPS[@]} -gt 0 ] || { sed -n 2,6p "$0" >&2; exit 1; }
dur() { ffprobe -v error -show_entries format=duration -of csv=p=0 "$1"; }
VDUR=$(dur "$VOICE")
N=${#CLIPS[@]}
# Spans : défaut = durée du clip ; le dernier s'étire jusqu'à la fin de la voix (+ 0,4 s de respiration).
for i in $(seq 0 $((N-1))); do [ -z "${SPANS[$i]}" ] && SPANS[$i]=$(dur "${CLIPS[$i]}"); done
TOTAL=$(python3 -c "import sys;print(sum(float(x) for x in sys.argv[1:]))" "${SPANS[@]}")
TARGET=$(python3 -c "print(max($TOTAL, $VDUR + 0.4))")
SPANS[$((N-1))]=$(python3 -c "print(round(${SPANS[$((N-1))]} + ($TARGET - $TOTAL), 3))")
INPUTS=(); FILTER=""
for i in $(seq 0 $((N-1))); do
  INPUTS+=(-i "${CLIPS[$i]}")
  # durée à produire pour ce clip : son span + le fondu qu'il partage avec le suivant
  if [ $i -lt $((N-1)) ]; then d=$(python3 -c "print(${SPANS[$i]} + $FADE)"); else d="${SPANS[$i]}"; fi
  FILTER+="[$i:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,fps=$FPS,tpad=stop_mode=clone:stop_duration=60,trim=duration=$d,setpts=PTS-STARTPTS,fps=$FPS[v$i];"
done
# chaîne de xfade : l'offset est la longueur courante moins le fondu
cur="v0"; len="${SPANS[0]}"
for i in $(seq 1 $((N-1))); do
  off=$len   # le clip précédent dure span+FADE ; la transition commence à span
  if [ $i -lt $((N-1)) ]; then FILTER+="[$cur][v$i]xfade=transition=fade:duration=$FADE:offset=$off[x$i];"; cur="x$i"
  else FILTER+="[$cur][v$i]xfade=transition=fade:duration=$FADE:offset=$off[xv];"; cur="xv"; fi
  len=$(python3 -c "print(round($len + ${SPANS[$i]}, 3))")
done
[ $N -eq 1 ] && { FILTER+="[v0]null[xv];"; }
if [ -n "$SRT" ]; then FILTER+="[xv]subtitles='$SRT':force_style='$SUB_STYLE'${FONTS_DIR:+:fontsdir='$FONTS_DIR'}[vout]"; else FILTER+="[xv]null[vout]"; fi
VCODEC=(-c:v libx264 -preset medium -crf 20)
if [ "$ENCODER" != "x264" ] && ffmpeg -hide_banner -encoders 2>/dev/null | grep h264_nvenc >/dev/null; then VCODEC=(-c:v h264_nvenc -preset p5 -rc vbr -cq 23 -b:v 0 -maxrate 12M -bufsize 24M); fi
mkdir -p "$(dirname "$OUT")"
t0=$(date +%s)
if ! ffmpeg -v error -y "${INPUTS[@]}" -i "$VOICE" -filter_complex "$FILTER" -map "[vout]" -map "$N:a" \
     "${VCODEC[@]}" -pix_fmt yuv420p -r "$FPS" -c:a aac -b:a 160k -ar 48000 -t "$TARGET" -movflags +faststart "$OUT"; then
  [ "${VCODEC[1]}" = "h264_nvenc" ] || exit 1
  echo "h264_nvenc a échoué, repli sur libx264" >&2
  ffmpeg -v error -y "${INPUTS[@]}" -i "$VOICE" -filter_complex "$FILTER" -map "[vout]" -map "$N:a" \
     -c:v libx264 -preset medium -crf 20 -pix_fmt yuv420p -r "$FPS" -c:a aac -b:a 160k -ar 48000 -t "$TARGET" -movflags +faststart "$OUT"
fi
echo "$OUT : $(dur "$OUT") s, $(du -h "$OUT" | cut -f1), encodeur ${VCODEC[1]}, $(( $(date +%s) - t0 )) s" >&2
echo "$OUT"
