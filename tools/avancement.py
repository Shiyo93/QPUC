#!/usr/bin/env python3
"""Écrit transcriptions/avancement.json : compteurs de qualité affichés sur la page Transcriptions."""
import os, json, glob, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); TR = os.path.join(ROOT, "transcriptions")
n = lambda p: len(glob.glob(os.path.join(TR, p)))
rows = [l for l in open(os.path.join(ROOT, "coup-fatal.csv"), encoding="utf-8-sig").read().split("\n") if l.strip()]
dates = {l.split(";")[0] for l in rows}
doutes = 0
p = os.path.join(ROOT, "coup-fatal-doutes.txt")
if os.path.exists(p): doutes = sum(1 for l in open(p, encoding="utf-8") if l.strip())
both = len({os.path.basename(f)[:-4] for f in glob.glob(os.path.join(TR, "voix2/*.txt"))} & {os.path.basename(f)[:-4] for f in glob.glob(os.path.join(TR, "ecran2/*.txt"))})
json.dump({"qualite": both, "voix2": n("voix2/*.txt"), "ecran2": n("ecran2/*.txt"), "csv_lignes": len(rows), "csv_emissions": len(dates), "doutes": doutes, "maj": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, open(os.path.join(TR, "avancement.json"), "w"))
