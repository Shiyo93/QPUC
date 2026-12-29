#!/usr/bin/env python3
"""Télécharge UNE seule fois chaque vidéo (720p max) dans VCACHE/<id>.<ext>, avec une pause entre deux téléchargements.
Variables : IDS, NSHARDS/SHARD, VCACHE, PAUSE, FB_COOKIES."""
import os, re, sys, json, glob, subprocess, tempfile, time, random
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TR = os.path.join(ROOT, "transcriptions"); IDX = json.load(open(os.path.join(TR, "index.json")))
NS = int(os.environ.get("NSHARDS") or 1); SH = int(os.environ.get("SHARD") or 0)
VC = os.environ.get("VCACHE") or "/tmp/vid"; os.makedirs(VC, exist_ok=True)
ids = [x for x in re.split(r"[\s,]+", os.environ.get("IDS", "")) if x]
ids = [v for i, v in enumerate(ids) if i % NS == SH]
ck = []
if os.environ.get("FB_COOKIES"):
    cf = os.path.join(tempfile.mkdtemp(), "cookies.txt"); open(cf, "w").write(os.environ["FB_COOKIES"]); ck = ["--cookies", cf]
first = True
for vid in ids:
    if glob.glob(os.path.join(VC, vid + ".*")): continue
    if os.path.exists(os.path.join(TR, "voix2", vid + ".txt")) and os.path.exists(os.path.join(TR, "ecran2", vid + ".txt")) and not os.environ.get("FORCE"): continue
    e = IDX.get(vid) or {}
    if not e.get("url"): print("pas d'url", vid); continue
    if not first: P = int(os.environ.get("PAUSE") or 0); time.sleep(random.uniform(P, 2.5 * P))   # pause irrégulière, comme un humain
    first = False
    r = subprocess.run(["yt-dlp"] + ck + ["-f", "b[height<=720]/b", "--no-playlist", "-o", os.path.join(VC, vid + ".%(ext)s"), e["url"]], capture_output=True, text=True)
    if not glob.glob(os.path.join(VC, vid + ".*")): print("téléchargement impossible", vid, r.stderr[-300:], flush=True)
    else: print("téléchargé", vid, flush=True)
