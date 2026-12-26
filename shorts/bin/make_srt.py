#!/usr/bin/env python3
"""words.json (Whisper, word_timestamps=true) -> SRT en lignes courtes, lisibles sur téléphone.
  make_srt.py words.json sortie.srt [--max-words 6] [--max-dur 3.5]
Coupe de préférence à la ponctuation, ne coupe pas juste avant un mot qui termine la phrase,
recolle les jetons Whisper commençant par - ou ' ("Savez" + "-vous"), ignore les segments fantômes
(durée < 0,3 s ou mention de sous-titrage).
"""
import argparse, json, re
ap = argparse.ArgumentParser(); ap.add_argument("words"); ap.add_argument("out")
ap.add_argument("--max-words", type=int, default=6); ap.add_argument("--max-dur", type=float, default=3.5)
a = ap.parse_args()
d = json.load(open(a.words))
words = []
for s in d["segments"]:
    if s["end"] - s["start"] < 0.3 or re.search(r"sous-?titr|amara\.org", s["text"], re.I):
        continue
    for w in s.get("words", []):
        tok = w["word"].strip()
        if not tok:
            continue
        if words and tok[0] in "-'’" and words[-1]["word"][-1].isalpha():
            words[-1] = {"word": words[-1]["word"] + tok, "start": words[-1]["start"], "end": w["end"]}
        else:
            words.append({"word": tok, "start": w["start"], "end": w["end"]})

def ts(t):
    h, r = divmod(t, 3600); m, s = divmod(r, 60)
    return "%02d:%02d:%02d,%03d" % (h, m, int(s), round((s - int(s)) * 1000))

cues, cur = [], []
for i, w in enumerate(words):
    cur.append(w)
    dur = cur[-1]["end"] - cur[0]["start"]
    ends_sentence = re.search(r"[.!?]$", w["word"]) is not None
    ends_clause = re.search(r"[.,;:!?]$", w["word"]) is not None
    nxt_ends = i + 1 < len(words) and re.search(r"[.!?]$", words[i + 1]["word"]) is not None
    full = len(cur) >= a.max_words and not nxt_ends or len(cur) > a.max_words
    if ends_sentence or full or dur >= a.max_dur or (ends_clause and len(cur) >= 4):
        cues.append(cur); cur = []
if cur:
    cues.append(cur)
with open(a.out, "w") as f:
    for i, c in enumerate(cues, 1):
        start = c[0]["start"]; end = max(c[-1]["end"], start + 0.6)
        if i < len(cues):
            end = min(end, cues[i][0]["start"] - 0.05)
        f.write("%d\n%s --> %s\n%s\n\n" % (i, ts(start), ts(end), " ".join(x["word"] for x in c)))
print("%d lignes, %d mots" % (len(cues), len(words)))
