#!/usr/bin/env python3
"""Télécharge les vidéos listées dans videos.txt, les transcrit (voix) et lit le texte affiché à l'écran (OCR).
Écrit transcriptions/<id>.txt et <id>.json, et tient à jour transcriptions/index.json."""
import random, json, os, re, subprocess, sys, glob, tempfile, shutil, time
T0 = time.time()
MAX = int(os.environ.get('MAX_VIDEOS') or 12)        # vidéos traitées par lancement
TAIL = int(os.environ.get('TAIL_MIN') or 20)          # ne garder que les N dernières minutes (le coup fatal est à la fin) ; 0 = vidéo entière
OCR_ON = os.environ.get('OCR') == '1'                      # lecture du texte à l'écran : désactivée par défaut (bruyante et lente)
BUDGET = int(os.environ.get('BUDGET_MIN') or 250) * 60   # on s'arrête avant la limite de GitHub (6 h)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "transcriptions")
os.makedirs(OUT, exist_ok=True)
IDX = os.path.join(OUT, "index.json")
index = json.load(open(IDX)) if os.path.exists(IDX) else {}

def vid_id(url):
    # l'identifiant de la vidéo, pas celui du groupe (?idorvanity=...) qui est identique pour tous les liens
    for pat in (r"/(?:videos|reel|reels|video)/(?:[^/?]+/)?(\d{6,})", r"[?&]v=(\d{6,})", r"fb\.watch/(\w+)"):
        m = re.search(pat, url)
        if m: return m.group(1)
    m = re.findall(r"\d{6,}", url.split("?")[0])
    return m[-1] if m else re.sub(r"\W+", "_", url)[-40:]

MOIS = {"janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6, "juillet": 7, "août": 8, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11, "décembre": 12, "decembre": 12}
def find_date(text):
    """« replay du vendredi 24 novembre 2023 » ou « 24/11/2023 » -> 2023-11-24 (vide si rien)."""
    m = re.search(r"\b(1er|\d{1,2})\s+(janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|septembre|octobre|novembre|d[ée]cembre)\s+(\d{4})", text, re.I)
    if m: return "%s-%02d-%02d" % (m.group(3), MOIS[m.group(2).lower()], int(m.group(1).replace("er", "")))
    m = re.search(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b", text)
    if m: return "%s-%02d-%02d" % (m.group(3), int(m.group(2)), int(m.group(1)))
    return ""

def fmt(t):
    t = int(t); return "%d:%02d:%02d" % (t // 3600, t % 3600 // 60, t % 60)

todo = []
for line in open(os.path.join(ROOT, "videos.txt"), encoding="utf-8"):
    line = line.strip()
    if not line or line.startswith("#"): continue
    url, _, label = line.partition(" ")
    e = index.get(vid_id(url), {})
    if ("fichier" in e or "erreur" in e) and not os.environ.get("FORCE"): continue   # déjà fait, ou déjà en échec (FORCE=oui pour refaire)
    todo.append((url, label.strip()))
if not todo:
    print("Rien de nouveau."); sys.exit(0)

from faster_whisper import WhisperModel
model = WhisperModel(os.environ.get("WHISPER_MODEL", "small"), device="cpu", compute_type="int8")

print("%d vidéo(s) à traiter, %d lancées maintenant." % (len(todo), min(len(todo), MAX)), flush=True)
done_n = 0
for url, label in todo:
    if done_n >= MAX or time.time() - T0 > BUDGET: break
    done_n += 1
    vid = vid_id(url); tmp = tempfile.mkdtemp()
    print("==>", url, vid, flush=True)
    try:
        ck = []
        if os.environ.get("FB_COOKIES") and re.search(r"facebook\.com|fb\.watch", url):
            cf = os.path.join(tmp, "cookies.txt"); open(cf, "w").write(os.environ["FB_COOKIES"]); ck = ["--cookies", cf]
        r = subprocess.run(["yt-dlp"] + ck + ["-f", "b[height<=480]/b", "--no-playlist", "--no-simulate", "--write-info-json", "-o", os.path.join(tmp, "v.%(ext)s"),
                            "--print", "%(title)s|%(duration)s|%(upload_date)s", url], capture_output=True, text=True)
        print(r.stdout, r.stderr[-1500:], flush=True)
        files = [f for f in glob.glob(os.path.join(tmp, "v.*")) if not f.endswith(".json")]
        if r.returncode or not files:
            index[vid] = {"url": url, "label": label, "erreur": (r.stderr or "téléchargement impossible")[-300:]}; continue
        video = files[0]; meta = (r.stdout.strip().splitlines() or [""])[0].split("|"); title = meta[0]
        info = {}
        try: info = json.load(open(os.path.join(tmp, "v.info.json"), encoding="utf-8"))
        except Exception: pass
        edate = find_date(" ".join([info.get("description") or "", info.get("title") or "", label]))   # date de l'émission écrite dans la description
        ud = meta[2] if len(meta) > 2 else ""; mdate = "%s-%s-%s" % (ud[:4], ud[4:6], ud[6:8]) if re.fullmatch(r"\d{8}", ud) else ""   # date de mise en ligne (pas forcément celle de l'émission)
        off = 0
        if TAIL > 0:
            try:
                dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", video], capture_output=True, text=True).stdout.strip())
            except Exception:
                dur = 0
            if dur > TAIL * 60 + 30:
                off = int(dur - TAIL * 60)
                cut = os.path.join(tmp, "tail.mp4")
                subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(off), "-i", video, "-c", "copy", cut], check=True)
                video = cut
                print("durée %d min : on garde les %d dernières minutes (depuis %s)" % (dur // 60, TAIL, fmt(off)), flush=True)
        wav = os.path.join(tmp, "a.wav")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", video, "-vn", "-ac", "1", "-ar", "16000", wav], check=True)
        segs, _ = model.transcribe(wav, language="fr", vad_filter=True, beam_size=1)
        speech = [{"t": round(s.start) + off, "text": s.text.strip()} for s in segs]
        print("voix:", len(speech), "segments", flush=True)
        fr = os.path.join(tmp, "f"); os.makedirs(fr)
        ocr, last = [], ""
        step = int(os.environ.get("OCR_STEP", "4"))
        if OCR_ON: subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", video, "-vf", "fps=1/%d,scale=1280:-1" % step, os.path.join(fr, "%05d.png")], check=True)
        for i, p in enumerate(sorted(glob.glob(os.path.join(fr, "*.png")))):
            txt = subprocess.run(["tesseract", p, "-", "-l", "fra", "--psm", "6"], capture_output=True, text=True).stdout
            lines = [l.strip() for l in txt.splitlines() if len(re.findall(r"[A-Za-zÀ-ÿ]", l)) >= 8]
            block = " / ".join(lines)
            if block and block != last: ocr.append({"t": i * step + off, "text": block}); last = block
        print("écran:", len(ocr), "blocs", flush=True)
        data = {"url": url, "label": label, "titre": title, "date_emission": edate, "mise_en_ligne": mdate, "voix": speech, "ecran": ocr}
        json.dump(data, open(os.path.join(OUT, vid + ".json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        with open(os.path.join(OUT, vid + ".txt"), "w", encoding="utf-8") as f:
            f.write("%s\n%s\nDate de l'émission : %s\nMise en ligne : %s\n" % (title or label, url, edate or "inconnue", mdate or "inconnue"))
            if off: f.write("(seules les %d dernières minutes sont transcrites, à partir de %s)\n" % (TAIL, fmt(off)))
            if ocr:
                f.write("\n=== TEXTE À L'ÉCRAN ===\n")
                for o in ocr: f.write("[%s] %s\n" % (fmt(o["t"]), o["text"]))
            f.write("\n=== VOIX ===\n")
            for s in speech: f.write("[%s] %s\n" % (fmt(s["t"]), s["text"]))
        index[vid] = {"url": url, "label": label, "titre": title, "date_emission": edate, "mise_en_ligne": mdate, "fichier": vid + ".txt"}
        if "facebook" in url: time.sleep(random.randint(20, 60))   # pause entre deux vidéos, pour ne pas ressembler à un robot
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        json.dump(index, open(IDX, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        if os.environ.get("GITHUB_ACTIONS"):   # enregistre après chaque vidéo : la page de suivi avance en direct et rien n'est perdu
            def g(*c): return subprocess.run(["git", "-C", ROOT] + list(c), capture_output=True, text=True)
            g("config", "user.name", "transcription-bot"); g("config", "user.email", "bot@users.noreply.github.com")
            g("add", "transcriptions")
            if g("diff", "--cached", "--quiet").returncode: g("commit", "-m", "Transcription : %s" % vid); g("pull", "--rebase", "-q"); g("push", "-q")
