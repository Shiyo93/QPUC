#!/usr/bin/env python3
"""Relit le texte affiché à l'écran pendant le coup fatal, en bonne qualité (vidéo 720p, une image par seconde,
agrandissement + contraste, uniquement les images qui changent). Écrit transcriptions/ecran2/<id>.txt et quelques images d'exemple.
Variables : IDS (identifiants séparés par des virgules ou espaces), NSHARDS/SHARD, CROP="haut,bas" (fractions de la hauteur à lire, facultatif)."""
import os, re, sys, json, glob, subprocess, tempfile, time
os.environ["OMP_THREAD_LIMIT"] = "1"
from multiprocessing import Pool
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TR = os.path.join(ROOT, "transcriptions"); OUT = os.path.join(TR, os.environ.get("OUTDIR2") or "ecran2"); os.makedirs(OUT, exist_ok=True)
NS = int(os.environ.get("NSHARDS") or 1); SH = int(os.environ.get("SHARD") or 0)
CROP = os.environ.get("CROP", "")
STEP = float(os.environ.get("STEP") or 2)
IDX = json.load(open(os.path.join(TR, "index.json")))

def hms(s):
    h, m, x = s.split(":"); return int(h) * 3600 + int(m) * 60 + int(x)
def fmt(t): t = int(round(t)); return "%d:%02d:%02d" % (t // 3600, t % 3600 // 60, t % 60)

def window(vid):
    if os.environ.get("WINFILE"):
        w = json.load(open(os.environ["WINFILE"])).get(vid)
        if w: return w[0], w[1]
    txt = open(os.path.join(TR, vid + ".txt"), encoding="utf-8").read()
    ocr_part, _, voix = txt.partition("=== VOIX ===")
    ocr = [hms(m.group(1)) for m in re.finditer(r"^\[(\d+:\d\d:\d\d)\]", ocr_part, re.M)]
    sp = [(hms(m.group(1)), m.group(2)) for m in re.finditer(r"^\[(\d+:\d\d:\d\d)\]\s*(.*)$", voix, re.M)]
    cf = [t for t, x in sp if re.search(r"coup\s*fa[ts]", x, re.I)]
    if cf:
        a = cf[0] - 150
        if ocr: a = min(a, min(ocr) - 90)   # les questions lues à l'écran en 1re passe peuvent précéder la 1re mention de « coup fatal »
        pq = [t for t, x in sp if t > a + 120 and re.search(r"premi[eè]re\s+question", x, re.I)]
        b = (pq[0] + 10) if pq else a + 900
        return max(0, a), min(b, a + 1400)
    if ocr: return max(0, min(ocr) - 90), max(ocr) + 90
    last = max([t for t, _ in sp] or [1800]); return max(0, last - 1000), last

def ocr_one(args):
    t, path = args
    from PIL import Image, ImageOps
    im = Image.open(path).convert("L")
    if CROP:
        a, b = [float(x) for x in CROP.split(",")]; w, h = im.size; im = im.crop((0, int(h * a), w, int(h * b)))
    w, h = im.size
    if w < 1800: im = im.resize((1800, int(h * 1800 / w)), Image.LANCZOS)
    im = ImageOps.autocontrast(im, cutoff=1)
    tmp = path + ".o.png"; im.save(tmp)
    best = ""
    for psm in ("6",):
        r = subprocess.run(["tesseract", tmp, "-", "-l", "fra", "--psm", psm], capture_output=True, text=True).stdout
        lines = [l.strip() for l in r.splitlines() if len(re.findall(r"[A-Za-zÀ-ÿ]", l)) >= 4]
        s = " / ".join(lines)
        if len(re.findall(r"[A-Za-zÀ-ÿ]", s)) > len(re.findall(r"[A-Za-zÀ-ÿ]", best)): best = s
    return t, best

def changed(frames):
    """Garde les images qui diffèrent nettement de la précédente (une question reste affichée plusieurs secondes)."""
    from PIL import Image, ImageChops
    keep, prev = [], None
    for t, p in frames:
        im = Image.open(p).convert("L").resize((96, 54))
        if prev is None or sum(ImageChops.difference(im, prev).getdata()) / (96 * 54) > 6: keep.append((t, p))
        prev = im
    return keep

def main():
    ids = [x for x in re.split(r"[\s,]+", os.environ.get("IDS", "")) if x]
    ids = [v for i, v in enumerate(ids) if i % NS == SH]
    print(len(ids), "vidéos pour ce travailleur", flush=True)
    for vid in ids:
        dst = os.path.join(OUT, vid + ".txt")
        if os.path.exists(dst) and not os.environ.get("FORCE"): continue
        e = IDX.get(vid) or {}
        if not e.get("url") or not os.path.exists(os.path.join(TR, vid + ".txt")): print("pas de transcription pour", vid); continue
        a, b = window(vid); tmp = tempfile.mkdtemp(); print("==>", vid, e.get("label"), fmt(a), "->", fmt(b), flush=True); T1 = time.time()
        cached = glob.glob(os.path.join(os.environ.get("VCACHE") or "/nonexistent", vid + ".*"))
        ck = []
        if not cached and os.environ.get("FB_COOKIES"):
            cf = os.path.join(tmp, "cookies.txt"); open(cf, "w").write(os.environ["FB_COOKIES"]); ck = ["--cookies", cf]
        r = None if cached else subprocess.run(["yt-dlp"] + ck + ["-f", "b[height<=720]/b", "--no-playlist", "-o", os.path.join(tmp, "v.%(ext)s"), e["url"]], capture_output=True, text=True)
        files = cached or [f for f in glob.glob(os.path.join(tmp, "v.*")) if not f.endswith((".json", ".part"))]
        if not files: print("téléchargement impossible", r.stderr[-300:] if r else ""); continue
        fr = os.path.join(tmp, "f"); os.makedirs(fr)
        print("téléchargé en %d s" % (time.time() - T1), flush=True)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(a), "-t", str(b - a), "-i", files[0], "-vf", "fps=%g" % (1 / STEP), "-q:v", "2", os.path.join(fr, "%05d.jpg")])
        ps = sorted(glob.glob(os.path.join(fr, "*.jpg"))); frames = [(a + i * STEP, p) for i, p in enumerate(ps)]
        if not frames: print("aucune image"); continue
        # images d'exemple pour régler la lecture (une par minute environ)
        ex = os.path.join(OUT, "exemples"); os.makedirs(ex, exist_ok=True)
        for k in range(0, len(frames), max(1, len(frames) // 4))[:4]:
            subprocess.run(["cp", frames[k][1], os.path.join(ex, "%s_%d.jpg" % (vid, int(frames[k][0])))])
        kept = changed(frames)[:1500]; print(len(frames), "images,", len(kept), "différentes", flush=True)
        t0 = time.time()
        with Pool(4) as pool: res = pool.map(ocr_one, kept, chunksize=4)
        print('OCR en %d s' % (time.time() - t0), flush=True)
        qs = [t for t, x in res if "?" in x][:8]
        pm = dict(frames)
        for t in qs: subprocess.run(["cp", pm[t], os.path.join(ex, "%s_q%d.jpg" % (vid, int(t)))])
        h = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", files[0]], capture_output=True, text=True).stdout.strip()
        print("résolution", h, flush=True)
        with open(dst, "w", encoding="utf-8") as f:
            f.write("# %s %s fenêtre %s -> %s\n" % (vid, e.get("label"), fmt(a), fmt(b)))
            last = ""
            for t, s in sorted(res):
                if s and s != last: f.write("[%s] %s\n" % (fmt(t), s))
                last = s or last
        subprocess.run(["rm", "-rf", tmp])

main()
