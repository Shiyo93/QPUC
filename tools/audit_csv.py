#!/usr/bin/env python3
"""Contrôle sans Facebook : compare chaque question du CSV au texte lu à l'écran (1re passe) de la même émission.
Écrit audit-csv.txt : CSV_DIVERGE (libellé proche mais mots différents), CSV_SANS_ECRAN (aucune ligne d'écran correspondante), ECRAN_SANS_CSV (question à l'écran absente du CSV)."""
import re, json, os, unicodedata, collections
from rapidfuzz import fuzz
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); TR = os.path.join(ROOT, "transcriptions")
def letters(s):
    s = unicodedata.normalize("NFKD", s.lower()).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", s)
def words(s):
    s = unicodedata.normalize("NFKD", s.lower()).encode("ascii", "ignore").decode()
    return [w for w in re.findall(r"[a-z0-9]+", s) if len(w) > 2]
idx = json.load(open(os.path.join(TR, "index.json")))
vids = collections.defaultdict(list)
for k, v in idx.items():
    if v.get("fichier") and v.get("date_emission"): vids[v["date_emission"]].append(k)
rows = collections.defaultdict(list)
for l in open(os.path.join(ROOT, "coup-fatal.csv"), encoding="utf-8-sig").read().replace("\r", "").split("\n"):
    p = l.split(";")
    if len(p) >= 3: rows[p[0]].append((p[1], p[2]))
out = []; st = collections.Counter()
for d, qs in sorted(rows.items(), key=lambda kv: kv[0][6:] + kv[0][3:5] + kv[0][:2]):
    iso = "%s-%s-%s" % (d[6:], d[3:5], d[:2])
    ocr = []; otm = []
    for vid in vids.get(iso, []):
        t = open(os.path.join(TR, vid + ".txt"), encoding="utf-8").read()
        sec = t.split("=== COUP FATAL : QUESTIONS LUES À L'ÉCRAN ===")
        if len(sec) < 2: continue
        sec = sec[1].split("=== VOIX ===")[0]
        for x in sec.split("\n"):
            if not x.strip(): continue
            m = re.match(r"^\[(\d+):(\d\d):(\d\d)\]\s*(.*)$", x)
            ocr.append(m.group(4) if m else x); otm.append((vid, int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))) if m else (vid, 0))
    if not ocr: st["émissions sans écran"] += 1; continue
    ol = [letters(o) for o in ocr]
    st["émissions comparées"] += 1
    cl = []; span = {}
    for q, a in qs:
        ql = letters(q)
        if len(ql) < 20: continue
        best = 0; bi = -1
        for i, o in enumerate(ol):
            c = fuzz.partial_ratio(ql, o)
            if c > best: best, bi = c, i
        cl.append(ql)
        st["questions comparées"] += 1
        if best >= 82:
            st["confirmées par l'écran"] += 1
            v, t = otm[bi]; lo, hi = span.get(v, (10**9, 0)); span[v] = (min(lo, t), max(hi, t))
        elif best < 60: st["sans écran"] += 1
        else:
            st["à contrôler"] += 1; out.append("CSV_A_CONTROLER|%s|%s|score %d|écran: %s" % (d, q[:100], best, ocr[bi][:120]))
    for i, o in enumerate(ol):
        if len(o) < 40 or "?" not in ocr[i]: continue
        v, t = otm[i]
        if v not in span or t < span[v][0] - 120 or t > span[v][1] + 20: continue   # hors du coup fatal : coup de maître, sélection du challenger…
        if max((fuzz.partial_ratio(o[-60:], c) for c in cl), default=0) < 60 and max((fuzz.partial_ratio(c[:60], o) for c in cl), default=0) < 60:
            st["écran sans CSV"] += 1; out.append("ECRAN_SANS_CSV|%s|%s" % (d, ocr[i][:130]))
open(os.path.join(ROOT, "audit-csv.txt"), "w", encoding="utf-8").write("\n".join(out))
print(dict(st))
