"""Fusionne les fiches transcriptions/meta/<id>.json (écrites par les travailleurs parallèles) dans transcriptions/index.json
et régénère coup-fatal-brut.csv."""
import os, json, glob
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "transcriptions"); IDX = os.path.join(OUT, "index.json")
index = json.load(open(IDX, encoding="utf-8")) if os.path.exists(IDX) else {}
n = 0
for f in glob.glob(os.path.join(OUT, "meta", "*.json")):
    try: index[os.path.basename(f)[:-5]] = json.load(open(f, encoding="utf-8")); n += 1
    except Exception as ex: print("fiche illisible", f, ex); continue
    os.remove(f)
json.dump(index, open(IDX, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
rows = []
for k, v in sorted(index.items(), key=lambda kv: kv[1].get("date_emission") or "9"):
    if "fichier" not in v: continue
    try: dj = json.load(open(os.path.join(OUT, k + ".json"), encoding="utf-8"))
    except Exception: continue
    de = v.get("date_emission") or ""; ds = "%s/%s/%s" % (de[8:10], de[5:7], de[:4]) if de else "??/??/????"
    for x in dj.get("coup_fatal", []): rows.append("%s;%s;;%s" % (ds, x["q"].replace(";", ","), k))
open(os.path.join(ROOT, "coup-fatal-brut.csv"), "w", encoding="utf-8").write("\n".join(rows) + ("\n" if rows else ""))
print("%d fiche(s) fusionnée(s), %d vidéos dans l'index" % (n, len(index)))
