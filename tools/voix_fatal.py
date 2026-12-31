#!/usr/bin/env python3
"""Retranscrit la voix du seul coup fatal avec un modèle Whisper plus précis (medium, beam 5). Écrit transcriptions/voix2/<id>.txt.
Variables : IDS, NSHARDS/SHARD, WHISPER_MODEL (défaut medium), FORCE."""
import os, re, sys, json, glob, subprocess, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
TR = os.path.join(ROOT, "transcriptions"); OUT = os.path.join(TR, os.environ.get("OUTDIR") or "voix2"); os.makedirs(OUT, exist_ok=True)
NS = int(os.environ.get("NSHARDS") or 1); SH = int(os.environ.get("SHARD") or 0)
IDX = json.load(open(os.path.join(TR, "index.json")))
def hms(s):
    h, m, x = s.split(":"); return int(h) * 3600 + int(m) * 60 + int(x)
def fmt(t): t = int(t); return "%d:%02d:%02d" % (t // 3600, t % 3600 // 60, t % 60)
BACK = int(os.environ.get("BACK") or 0)
def window(vid):
    if os.environ.get("WINFILE"):
        w = json.load(open(os.environ["WINFILE"])).get(vid)
        if w: return w[0], w[1]
    a, b = window0(vid)
    return max(0, a - BACK), b
def window0(vid):
    txt = open(os.path.join(TR, vid + ".txt"), encoding="utf-8").read()
    ocr_part, _, voix = txt.partition("=== VOIX ===")
    ocr = [hms(m.group(1)) for m in re.finditer(r"^\[(\d+:\d\d:\d\d)\]", ocr_part, re.M)]
    sp = [(hms(m.group(1)), m.group(2)) for m in re.finditer(r"^\[(\d+:\d\d:\d\d)\]\s*(.*)$", voix, re.M)]
    cf = [t for t, x in sp if re.search(r"coup\s*fa[ts]", x, re.I)]
    last = max([t for t, _ in sp] or [1800])
    if cf:
        a = cf[0] - 150
        if ocr: a = min(a, min(ocr) - 90)   # les questions lues à l'écran en 1re passe peuvent précéder la 1re mention de « coup fatal »
        pq = [t for t, x in sp if t > a + 120 and re.search(r"premi[eè]re\s+question", x, re.I)]
        return max(0, a), min((pq[0] + 15) if pq else a + 1000, a + 1500)
    if ocr: return max(0, min(ocr) - 120), max(ocr) + 120
    return max(0, last - 1100), last
def main():
    from faster_whisper import WhisperModel
    ids = [x for x in re.split(r"[\s,]+", os.environ.get("IDS", "")) if x]
    ids = [v for i, v in enumerate(ids) if i % NS == SH]
    model = WhisperModel(os.environ.get("WHISPER_MODEL") or "medium", device="cpu", compute_type="int8")
    for vid in ids:
        dst = os.path.join(OUT, vid + ".txt")
        if os.path.exists(dst) and not os.environ.get("FORCE"): continue
        e = IDX.get(vid) or {}
        if not e.get("url") or not os.path.exists(os.path.join(TR, vid + ".txt")): print("pas de transcription pour", vid); continue
        a, b = window(vid); tmp = tempfile.mkdtemp(); T1 = time.time(); print("==>", vid, e.get("label"), fmt(a), "->", fmt(b), flush=True)
        cached = glob.glob(os.path.join(os.environ.get("VCACHE") or "/nonexistent", vid + ".*"))
        ck = []
        if not cached and os.environ.get("FB_COOKIES"):
            cf = os.path.join(tmp, "cookies.txt"); open(cf, "w").write(os.environ["FB_COOKIES"]); ck = ["--cookies", cf]
        r = None if cached else subprocess.run(["yt-dlp"] + ck + ["-f", "b[height<=480]/b", "--no-playlist", "-o", os.path.join(tmp, "v.%(ext)s"), e["url"]], capture_output=True, text=True)
        files = cached or [f for f in glob.glob(os.path.join(tmp, "v.*")) if not f.endswith((".json", ".part"))]
        if not files: print("téléchargement impossible", r.stderr[-300:] if r else ""); continue
        wav = os.path.join(tmp, "a.wav")
        rr = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(a), "-t", str(b - a), "-i", files[0], "-vn", "-ac", "1", "-ar", "16000", wav])
        if rr.returncode != 0 or not os.path.exists(wav):
            print("extraction audio impossible", vid, flush=True); subprocess.run(["rm", "-rf", tmp]); continue
        segs, _ = model.transcribe(wav, language="fr", beam_size=5, vad_filter=True, condition_on_previous_text=False,
            initial_prompt="Les 12 coups de midi, le coup fatal. Top ! Jean-Luc Reichmann pose des questions rapides : Quel, Quelle, Qui, Dans quel film, En quelle année.")
        with open(dst, "w", encoding="utf-8") as f:
            f.write("# %s %s fenêtre %s -> %s (Whisper %s)\n" % (vid, e.get("label"), fmt(a), fmt(b), os.environ.get("WHISPER_MODEL") or "medium"))
            for s in segs: f.write("[%s] %s\n" % (fmt(a + s.start), s.text.strip()))
        print("fait en %d s" % (time.time() - T1), flush=True)
        subprocess.run(["rm", "-rf", tmp])
        time.sleep(int(os.environ.get("PAUSE") or 0))   # pause entre deux téléchargements Facebook
main()
