#!/usr/bin/env python3
"""Relecture ciblée des doutes : pour chaque vidéo de transcriptions/cibles.json, retraite seulement les zones autour des heures des doutes
(voix Whisper medium + lecture d'écran 1 image / s) et écrit transcriptions/cibles/<id>.txt. Une seule téléchargement par vidéo.
Variables : IDS, NSHARDS/SHARD, FB_COOKIES, AVANT (défaut 40 s), APRES (défaut 70 s)."""
import os, re, sys, json, glob, subprocess, tempfile, time
os.environ["OMP_THREAD_LIMIT"] = "1"
from multiprocessing import Pool
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TR = os.path.join(ROOT, "transcriptions"); OUT = os.path.join(TR, "cibles"); os.makedirs(OUT, exist_ok=True)
NS = int(os.environ.get("NSHARDS") or 1); SH = int(os.environ.get("SHARD") or 0)
IDX = json.load(open(os.path.join(TR, "index.json"))); CIB = json.load(open(os.path.join(TR, "cibles.json")))
AV = int(os.environ.get("AVANT") or 40); AP = int(os.environ.get("APRES") or 70)
def fmt(t): t = int(round(t)); return "%d:%02d:%02d" % (t // 3600, t % 3600 // 60, t % 60)
def zones(L):
    z = []
    for d in sorted(L, key=lambda d: d["t"]):
        a, b = max(0, d["t"] - AV - (30 if d["type"] == "OMISSION" else 0)), d["t"] + AP
        if z and a <= z[-1][1] + 20: z[-1][1] = max(z[-1][1], b)
        else: z.append([a, b])
    return z
def ocr_one(args):
    t, path = args
    from PIL import Image, ImageOps
    im = Image.open(path).convert("L"); w, h = im.size
    if w < 1800: im = im.resize((1800, int(h * 1800 / w)), Image.LANCZOS)
    im = ImageOps.autocontrast(im, cutoff=1); tmp = path + ".o.png"; im.save(tmp)
    r = subprocess.run(["tesseract", tmp, "-", "-l", "fra", "--psm", "6"], capture_output=True, text=True).stdout
    return t, " / ".join(l.strip() for l in r.splitlines() if len(re.findall(r"[A-Za-zÀ-ÿ]", l)) >= 4)
def changed(frames):
    from PIL import Image, ImageChops
    keep, prev = [], None
    for t, p in frames:
        im = Image.open(p).convert("L").resize((96, 54))
        if prev is None or sum(ImageChops.difference(im, prev).getdata()) / (96 * 54) > 6: keep.append((t, p))
        prev = im
    return keep
def main():
    from faster_whisper import WhisperModel
    ids = [x for x in re.split(r"[\s,]+", os.environ.get("IDS", "")) if x]
    ids = [v for i, v in enumerate(ids) if i % NS == SH]
    model = WhisperModel("medium", device="cpu", compute_type="int8")
    for vid in ids:
        dst = os.path.join(OUT, vid + ".txt")
        if os.path.exists(dst) and not os.environ.get("FORCE"): continue
        e = IDX.get(vid) or {}; L = CIB.get(vid)
        if not e.get("url") or not L: print("rien à faire pour", vid); continue
        tmp = tempfile.mkdtemp(); z = zones(L); print("==>", vid, e.get("label"), [(fmt(a), fmt(b)) for a, b in z], flush=True)
        cached = glob.glob(os.path.join(os.environ.get("VCACHE") or "/nonexistent", vid + ".*"))
        ck = []
        if not cached and os.environ.get("FB_COOKIES"):
            cf = os.path.join(tmp, "cookies.txt"); open(cf, "w").write(os.environ["FB_COOKIES"]); ck = ["--cookies", cf]
        r = None if cached else subprocess.run(["yt-dlp"] + ck + ["-f", "b[height<=720]/b", "--no-playlist", "-o", os.path.join(tmp, "v.%(ext)s"), e["url"]], capture_output=True, text=True)
        files = cached or [f for f in glob.glob(os.path.join(tmp, "v.*")) if not f.endswith((".json", ".part"))]
        if not files: print("téléchargement impossible", vid, r.stderr[-300:] if r else "", flush=True); continue
        out = ["# %s %s : zones autour des doutes %s" % (vid, e.get("label"), ", ".join("%s %s" % (d["date"], fmt(d["t"])) for d in L))]
        for a, b in z:
            wav = os.path.join(tmp, "a.wav")
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(a), "-t", str(b - a), "-i", files[0], "-vn", "-ac", "1", "-ar", "16000", wav])
            out.append("## VOIX %s -> %s" % (fmt(a), fmt(b)))
            if os.path.exists(wav):
                def trans(prompt):
                    segs, _ = model.transcribe(wav, language="fr", beam_size=5, vad_filter=True, condition_on_previous_text=False, initial_prompt=prompt,
                        temperature=[0.0, 0.2, 0.4], compression_ratio_threshold=2.0)
                    return [(a + s.start, s.text.strip()) for s in segs]
                res_v = trans("Les 12 coups de midi, le coup fatal. Top ! Jean-Luc Reichmann pose des questions rapides : Quel, Quelle, Qui, Dans quel film, En quelle année.")
                if sum(len(t) for _, t in res_v if t.count(")") > 20) > 0.5 * max(1, sum(len(t) for _, t in res_v)):   # sortie dégénérée « ))))) » : on recommence sans amorce
                    print("voix dégénérée, nouvel essai sans amorce", flush=True); res_v = trans(None)
                for t, x in res_v:
                    if x.count(")") <= 20: out.append("[%s] %s" % (fmt(t), x))
            fr = os.path.join(tmp, "f"); subprocess.run(["rm", "-rf", fr]); os.makedirs(fr)
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(a), "-t", str(b - a), "-i", files[0], "-vf", "fps=1", "-q:v", "2", os.path.join(fr, "%05d.jpg")])
            frames = [(a + i * 1.0, p) for i, p in enumerate(sorted(glob.glob(os.path.join(fr, "*.jpg"))))]
            out.append("## ECRAN %s -> %s" % (fmt(a), fmt(b)))
            if frames:
                with Pool(4) as pool: res = pool.map(ocr_one, changed(frames), chunksize=4)
                last = ""
                for t, s in sorted(res):
                    if s and s != last: out.append("[%s] %s" % (fmt(t), s))
                    last = s or last
        open(dst, "w", encoding="utf-8").write("\n".join(out) + "\n")
        subprocess.run(["rm", "-rf", tmp]); print("fait", vid, flush=True)
        time.sleep(int(os.environ.get("PAUSE") or 0))
main()
