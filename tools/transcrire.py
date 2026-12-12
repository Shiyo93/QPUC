#!/usr/bin/env python3
"""Télécharge les vidéos listées dans videos.txt, les transcrit (voix) et lit le texte affiché à l'écran (OCR).
Écrit transcriptions/<id>.txt et <id>.json, et tient à jour transcriptions/index.json."""
import difflib, random, json, os, re, subprocess, sys, glob, tempfile, shutil, time
T0 = time.time()
MAX = int(os.environ.get('MAX_VIDEOS') or 12)        # vidéos traitées par lancement
TAIL = int(os.environ.get('TAIL_MIN') or 20)          # ne garder que les N dernières minutes (le coup fatal est à la fin) ; 0 = vidéo entière
OCR_ON = os.environ.get('OCR') == '1'                      # lecture du texte à l'écran : désactivée par défaut (bruyante et lente)
MIN_MIN = int(os.environ.get('MIN_MIN') or 25)            # en dessous, ce n'est pas une émission entière : on ignore
BUDGET = int(os.environ.get('BUDGET_MIN') or 250) * 60   # on s'arrête avant la limite de GitHub (6 h)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "transcriptions")
os.makedirs(OUT, exist_ok=True)
IDX = os.path.join(OUT, "index.json")
META = os.path.join(OUT, "meta")                          # mode « plusieurs travailleurs en parallèle » : une fiche par vidéo, fusionnée ensuite par tools/fusion_index.py
NSHARDS = int(os.environ.get("NSHARDS") or 1); SHARD = int(os.environ.get("SHARD") or 0)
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

QSTART = re.compile(r"\b(Quel(?:le)?s?|Qui|Que|Quoi|Où|Comment|Combien|Pourquoi|Lequel|Laquelle|Dans|À|A|De|Du|En|Sur|Au|Avec|Par|Pour|Sous|Selon|Depuis|Parmi|Si|Lors|Avant|Après|Chez|Entre|Quand|Les|La|Le|Un|Une)\b")
def clean_questions(block):
    """Extrait les phrases qui ressemblent à une question dans un texte lu à l'écran (bruit enlevé)."""
    t = re.sub(r"\s*/\s*", " ", block)
    t = re.sub(r"[“”]", '"', t)
    t = re.sub(r"\s[2?7]{1,2}\s*$", " ?", t)           # le « ? » est souvent lu « 2 »
    t = re.sub(r"\s[^\sA-Za-zÀ-ÿ0-9]+(?=\s)", " ", t)                       # symboles isolés
    t = re.sub(r"\s(?:[A-Za-zÀ-ÿ][\"'’]|[B-Zb-zÀ-ÿ])(?=\s)", " ", t)       # lettres isolées (bruit)
    t = re.sub(r"\s+", " ", t)
    out = []
    for m in re.finditer(r"([^?]{20,260}\?)", t):
        q = m.group(1)
        k = QSTART.search(q)
        if not k: continue
        q = q[k.start():].strip()
        letters = len(re.findall(r"[A-Za-zÀ-ÿ]", q))
        if len(q) < 25 or letters / len(q) < 0.72: continue
        out.append(q)
    return out

def add_question(lst, q, t):
    for e in lst:
        if difflib.SequenceMatcher(None, e["q"].lower(), q.lower()).ratio() > 0.8:
            if len(q) > len(e["q"]) and len(re.findall(r"[a-zà-ÿ]", q)) / len(q) >= len(re.findall(r"[a-zà-ÿ]", e["q"])) / len(e["q"]): e["q"] = q
            return
    lst.append({"t": t, "q": q})

def fmt(t):
    t = int(t); return "%d:%02d:%02d" % (t // 3600, t % 3600 // 60, t % 60)

todo = []
for line in open(os.path.join(ROOT, "videos.txt"), encoding="utf-8"):
    line = line.strip()
    if not line or line.startswith("#"): continue
    url, _, label = line.partition(" ")
    e = index.get(vid_id(url), {})
    if ("fichier" in e or "erreur" in e or "ignoree" in e) and not os.environ.get("FORCE"): continue   # déjà fait, ou déjà en échec (FORCE=oui pour refaire)
    if os.environ.get("ONLY") and os.environ["ONLY"] not in url: continue   # ONLY = identifiant d'une vidéo précise
    todo.append((url, label.strip()))
if not todo:
    print("Rien de nouveau."); sys.exit(0)

from faster_whisper import WhisperModel
model = WhisperModel(os.environ.get("WHISPER_MODEL", "small"), device="cpu", compute_type="int8")

# on commence par les émissions les plus anciennes : date écrite dans videos.txt (document de Flo), sinon bas du fichier
todo.reverse()
todo.sort(key=lambda e: find_date(e[1]) or "9999")   # tri stable : les vidéos sans date gardent l'ordre « bas du fichier d'abord » et passent après
if NSHARDS > 1: todo = todo[SHARD::NSHARDS]   # chaque travailleur prend une vidéo sur NSHARDS (les plus anciennes d'abord)
print("%d vidéo(s) à traiter, %d lancées maintenant." % (len(todo), min(len(todo), MAX)), flush=True)
done_n = 0; tries = 0
def ignore(vid, url, label, why, title=""):
    for ext in ("txt", "json"):
        try: os.remove(os.path.join(OUT, vid + "." + ext))
        except OSError: pass
    index[vid] = {"url": url, "label": label, "titre": title, "ignoree": why}
    print("IGNORÉE :", why, flush=True)

def browser_download(url, cookies_txt, dst):
    """Dernier recours quand yt-dlp échoue : ouvre la page dans un vrai navigateur connecté, repère les flux vidéo/audio
    (fichiers mp4 du CDN Facebook, sans les paramètres bytestart/byteend), les télécharge et les fusionne avec ffmpeg."""
    import urllib.request, html as H
    try:
        from playwright.sync_api import sync_playwright
    except Exception as ex:
        return False, "playwright absent: %s" % ex
    ck = []
    for l in (cookies_txt or "").splitlines():
        c = l.strip().split("\t")
        if len(c) >= 7 and not l.startswith("#") and "facebook" in c[0]:
            ck.append({"name": c[5], "value": c[6], "domain": c[0], "path": c[2] or "/", "secure": c[3].upper() == "TRUE"})
    clean = re.sub(r"[?&]idorvanity=\d+", "", url)
    seen = {}
    html_txt = ""
    try:
        with sync_playwright() as pw:
            br = pw.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
            ctx = br.new_context(locale="fr-FR", viewport={"width": 1280, "height": 900}, user_agent="Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")
            if ck: ctx.add_cookies(ck)
            pg = ctx.new_page()
            def on_resp(r):
                u = r.url
                if "fbcdn" in u and ".mp4" in u:
                    base = re.sub(r"[&?](bytestart|byteend)=\d+", "", u)
                    seen[base] = r.headers.get("content-type", "")
            pg.on("response", on_resp)
            pg.goto(clean, wait_until="domcontentloaded", timeout=45000); pg.wait_for_timeout(4000)
            try: pg.mouse.click(640, 450)
            except Exception: pass
            pg.wait_for_timeout(9000)
            html_txt = pg.content(); br.close()
    except Exception as ex:
        return False, "navigateur: %s" % str(ex)[:150]
    cands = list(seen)
    html_txt = html_txt.replace("\\/", "/").replace("\\u0025", "%").replace("\\u0026", "&").replace("&amp;", "&")
    print("diag page: fbcdn=%d, 'dash'=%d, 'playable'=%d, 'unavailable'=%s, extrait=%r" % (html_txt.count("fbcdn"), html_txt.lower().count("dash"), html_txt.count("playable"),
          re.findall(r"(?:indisponible|n.est plus disponible|not available|contenu est introuvable)", html_txt, re.I)[:2], re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html_txt[:200000]))[:0]), flush=True)
    for m in re.finditer(r'https:[^"\\<> ]{0,300}fbcdn[^"\\<> ]{0,300}\.mp4[^"\\<> ]{0,300}', html_txt):
        cands.append(re.sub(r"[&?](bytestart|byteend)=\d+", "", m.group(0)))
    for m in re.finditer(r'"(?:playable_url|playable_url_quality_hd|browser_native_sd_url|browser_native_hd_url|base_url)":"(https:[^"]+)"', html_txt):
        cands.append(H.unescape(m.group(1).replace("\\/", "/")))
    cands = list(dict.fromkeys(cands))
    if not cands:
        keys = sorted(set(re.findall(r'"([a-z_]*(?:video|playable|mp4)[a-z_]*)"', html_txt)))[:15]
        return False, "aucun flux repéré (page %d car., connexion=%s, clés=%s)" % (len(html_txt), "login" not in html_txt[:3000].lower(), keys)
    got = []
    for i, u in enumerate(cands[:6]):
        f = os.path.join(dst, "part%d.mp4" % i)
        try:
            data = urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=240).read()
            if len(data) > 200000: open(f, "wb").write(data); got.append(f)
        except Exception as ex:
            print("flux", i, "illisible:", str(ex)[:80], flush=True)
    if not got: return False, "flux repérés (%d) mais non téléchargeables" % len(cands)
    out = os.path.join(dst, "v.mp4")
    if len(got) == 1:
        os.replace(got[0], out)
    else:
        def kind(f):
            q = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", f], capture_output=True, text=True).stdout
            return ("v" if "video" in q else "") + ("a" if "audio" in q else "")
        vs = [f for f in got if "v" in kind(f)]; as_ = [f for f in got if kind(f) == "a"]
        cmd = ["ffmpeg", "-y", "-loglevel", "error"] + (["-i", vs[0]] if vs else ["-i", got[0]]) + (["-i", as_[0]] if as_ else []) + ["-c", "copy", out]
        subprocess.run(cmd)
    return os.path.exists(out), "navigateur: %d flux, fichier %s" % (len(got), os.path.exists(out))

def fetch_date_browser(url, cookies_txt):
    """Ouvre la page Facebook dans un vrai navigateur (avec la connexion) et lit la phrase « Le replay du … »."""
    try:
        from playwright.sync_api import sync_playwright
    except Exception as ex:
        return "", "playwright absent: %s" % ex
    ck = []
    for l in cookies_txt.splitlines():
        c = l.strip().split("\t")
        if len(c) >= 7 and not l.startswith("#") and "facebook" in c[0]:
            ck.append({"name": c[5], "value": c[6], "domain": c[0], "path": c[2] or "/", "secure": c[3].upper() == "TRUE"})
    clean = re.sub(r"[?&]idorvanity=\d+", "", url)
    try:
        with sync_playwright() as pw:
            br = pw.chromium.launch()
            ctx = br.new_context(locale="fr-FR", viewport={"width": 1280, "height": 900}, user_agent="Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")
            ctx.add_cookies(ck)
            pg = ctx.new_page(); pg.goto(clean, wait_until="domcontentloaded", timeout=45000); pg.wait_for_timeout(7000)
            body = pg.inner_text("body")[:20000]
            meta = pg.evaluate("() => Array.from(document.querySelectorAll('meta[property=\"og:description\"],meta[name=\"description\"],meta[property=\"og:title\"]')).map(m => m.content).join(' | ')")
            title = pg.title(); br.close()
    except Exception as ex:
        return "", "navigateur: %s" % str(ex)[:120]
    cands = re.findall(r"[^\n]{0,40}(?:replay|[ée]mission)[^\n]{0,80}", body + " | " + meta, re.I)
    d = find_date(" ".join(cands[:8])) or find_date(meta)
    return d, "navigateur: titre=%r, %d car., replay=%s, date=%s, extrait=%r" % (title[:50], len(body), bool(cands), d, (cands[0] if cands else body[:100])[:100])

def fetch_date(url, vid, cookies_txt):
    """Date de l'émission écrite dans la description (« Le replay du vendredi 24 novembre 2023 ») : lecture de la page avec la connexion."""
    import urllib.request, html as H
    ck = []
    for l in cookies_txt.splitlines():
        c = l.strip().split("\t")
        if len(c) >= 7 and not l.startswith("#"): ck.append(c[5] + "=" + c[6])
    hdr = {"User-Agent": "Mozilla/5.0 (Linux; Android 13; SM-S918B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36", "Accept-Language": "fr-FR,fr;q=0.9", "Cookie": "; ".join(ck)}
    diag = []
    for u in ("https://mbasic.facebook.com/watch/?v=" + vid, "https://m.facebook.com/watch/?v=" + vid, "https://www.facebook.com/watch/?v=" + vid, re.sub(r"[?&]idorvanity=\d+", "", url)):
        try:
            raw = urllib.request.urlopen(urllib.request.Request(u, headers=hdr), timeout=30).read().decode("utf-8", "replace")
        except Exception as ex:
            diag.append("%s: %s" % (u.split("/")[2], str(ex)[:60])); continue
        raw = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), raw)
        txt = H.unescape(raw).replace("\\/", "/")
        m = re.search(r"(?:replay|[ée]mission|midi)[^<>{}\"]{0,60}", txt, re.I)
        d = find_date(" ".join(re.findall(r"(?:replay|[ée]mission|12 coups)[^<>{}\"]{0,60}", txt, re.I)[:6])) or ""
        diag.append("%s: %d o, replay=%s, date=%s" % (u.split("/")[2], len(txt), bool(re.search("replay", txt, re.I)), d))
        if d: return d, "; ".join(diag)
    return "", "; ".join(diag)

class _Skip(Exception): pass
for url, label in todo:
    if done_n >= MAX or tries >= 3 * MAX or time.time() - T0 > BUDGET: break   # MAX = émissions transcrites ; les vidéos ignorées ne comptent pas
    tries += 1
    vid = vid_id(url); tmp = tempfile.mkdtemp()
    print("==>", url, vid, flush=True)
    try:
        ck = []
        if os.environ.get("FB_COOKIES") and re.search(r"facebook\.com|fb\.watch", url):
            cf = os.path.join(tmp, "cookies.txt"); open(cf, "w").write(os.environ["FB_COOKIES"]); ck = ["--cookies", cf]
        variantes = [url]
        if re.search(r"facebook\.com", url):
            variantes += ["https://www.facebook.com/watch/?v=" + vid, "https://m.facebook.com/watch/?v=" + vid,
                          "https://www.facebook.com/video.php?v=" + vid, "https://www.facebook.com/reel/" + vid]
        essais = [(u2, ck) for u2 in variantes] + ([(url, []), ("https://www.facebook.com/watch/?v=" + vid, [])] if ck else [])
        for u2, ck2 in essais:
            r = subprocess.run(["yt-dlp"] + ck2 + ["-f", "b[height<=480]/b", "--no-playlist", "--no-simulate", "--write-info-json", "-o", os.path.join(tmp, "v.%(ext)s"),
                                "--print", "%(title)s|%(duration)s|%(upload_date)s", u2], capture_output=True, text=True)
            if not r.returncode and glob.glob(os.path.join(tmp, "v.*")):
                if u2 != url: print("réussi avec la variante", u2, flush=True)
                break
            print("échec avec", u2, "(sans connexion)" if not ck2 and ck else "", r.stderr[-160:].replace("\n", " "), flush=True)
        print(r.stdout, r.stderr[-1500:], flush=True)
        files = [f for f in glob.glob(os.path.join(tmp, "v.*")) if not f.endswith(".json")]
        msg_nav = ""
        if (r.returncode or not files) and re.search(r"facebook\.com", url):
            ok_nav, msg_nav = browser_download(url, os.environ.get("FB_COOKIES", ""), tmp)
            print("repli navigateur :", msg_nav, flush=True)
            if ok_nav:
                files = [os.path.join(tmp, "v.mp4")]; r = subprocess.CompletedProcess([], 0, "|||\n", "")
        if r.returncode or not files:
            index[vid] = {"url": url, "label": label, "erreur": ((r.stderr or "téléchargement impossible")[-160:] + " | " + msg_nav)[-400:]}; continue
        video = files[0]; meta = (r.stdout.strip().splitlines() or [""])[0].split("|"); title = meta[0]
        info = {}
        try: info = json.load(open(os.path.join(tmp, "v.info.json"), encoding="utf-8"))
        except Exception: pass
        ddoc = find_date(label)                                                                        # date du document de Flo (videos.txt)
        edate = ddoc or find_date(" ".join([info.get("description") or "", info.get("title") or ""]))
        diag = ""
        if not edate and ck and re.search(r"facebook\.com", url):   # pas de date dans videos.txt : on la lit sur la page
            edate, diag = fetch_date_browser(url, open(cf).read())
            if not edate: e2, d2 = fetch_date(url, vid, open(cf).read()); edate = e2; diag += " | " + d2
            print("date :", edate, diag, flush=True)
        try: dur0 = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", video], capture_output=True, text=True).stdout.strip())
        except Exception: dur0 = 0
        short = bool(dur0 and dur0 < MIN_MIN * 60)   # vidéo courte : peut être un extrait du coup fatal, on la garde si on y trouve un coup fatal
        ud = meta[2] if len(meta) > 2 else ""; mdate = "%s-%s-%s" % (ud[:4], ud[4:6], ud[6:8]) if re.fullmatch(r"\d{8}", ud) else ""   # date de mise en ligne (pas forcément celle de l'émission)
        off = 0; video0 = video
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
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", video, "-vn", "-ac", "1", "-ar", "16000", wav])
        if r.returncode != 0 and video != video0:   # l'extrait coupé n'a pas de piste audio exploitable : on extrait le son depuis la vidéo entière
            print("extrait sans audio : extraction du son depuis la vidéo entière", flush=True)
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(off), "-i", video0, "-vn", "-ac", "1", "-ar", "16000", wav], check=True)
        elif r.returncode != 0:
            raise RuntimeError("ffmpeg : pas de piste audio")
        segs, _ = model.transcribe(wav, language="fr", vad_filter=True, beam_size=1)
        speech = [{"t": round(s.start) + off, "text": s.text.strip()} for s in segs]
        print("voix:", len(speech), "segments", flush=True)
        # --- coup fatal : on lit le texte affiché à l'écran sur quelques minutes seulement (rapide) ---
        cfs = [x["t"] for x in speech if re.search(r"coup\s*fa[ts]", x["text"], re.I)]
        cf0 = max(off, (cfs[0] if cfs else (off if short else off + TAIL * 60 - 600)) - 10)
        cms = [x["t"] for x in speech if x["t"] > cf0 + 90 and re.search(r"premi[eè]re\s+question", x["text"], re.I)]   # « première question » = début du coup de maître, qui clôt le coup fatal
        cf1 = min(cms[0] + 8, cf0 + 900) if cms else cf0 + 540
        fatal = []
        frd = os.path.join(tmp, "cf"); os.makedirs(frd)
        FS = int(os.environ.get("FATAL_STEP", "2"))   # une image toutes les 2 s sur tout le coup fatal
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(max(0, cf0 - off)), "-t", str(cf1 - cf0), "-i", video, "-vf", "fps=1/%d,scale=1280:-1" % FS, os.path.join(frd, "%05d.png")], check=False)
        for i, pth in enumerate(sorted(glob.glob(os.path.join(frd, "*.png")))):
            tt = subprocess.run(["tesseract", pth, "-", "-l", "fra", "--psm", "6"], capture_output=True, text=True).stdout
            for q in clean_questions(" / ".join(l.strip() for l in tt.splitlines() if l.strip())): add_question(fatal, q, cf0 + i * FS)
        print("coup fatal :", len(fatal), "questions lues à l'écran", flush=True)
        if not cfs and len(fatal) < 3 and short and not os.environ.get("ONLY"):   # seules les vidéos courtes sont ignorées ; une émission entière est toujours gardée (voix + écran) pour relecture
            ignore(vid, url, label, ("durée %d min : pas une émission entière, et pas de coup fatal" % (dur0 // 60)) if short else "pas de coup fatal dans la vidéo", title); continue
        intro = []   # plus de transcription du début : la date vient de la description de la vidéo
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
        data = {"coup_fatal": fatal, "intro": intro, "url": url, "label": label, "titre": title, "date_emission": edate, "mise_en_ligne": mdate, "voix": speech, "ecran": ocr}
        json.dump(data, open(os.path.join(OUT, vid + ".json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        with open(os.path.join(OUT, vid + ".txt"), "w", encoding="utf-8") as f:
            f.write("%s\n%s\nDate de l'émission : %s\nMise en ligne : %s\n" % (title or label, url, edate or "inconnue", mdate or "inconnue"))
            if off: f.write("(seules les %d dernières minutes sont transcrites, à partir de %s)\n" % (TAIL, fmt(off)))
            if ocr:
                f.write("\n=== TEXTE À L'ÉCRAN ===\n")
                for o in ocr: f.write("[%s] %s\n" % (fmt(o["t"]), o["text"]))
            if fatal:
                f.write("\n=== COUP FATAL : QUESTIONS LUES À L'ÉCRAN ===\n")
                for x in fatal: f.write("[%s] %s\n" % (fmt(x["t"]), x["q"]))
            if intro:
                f.write("\n=== DÉBUT DE L'ÉMISSION (150 premières secondes) ===\n")
                for x in intro: f.write("[%s] %s\n" % (fmt(x["t"]), x["text"]))
            f.write("\n=== VOIX ===\n")
            for s in speech: f.write("[%s] %s\n" % (fmt(s["t"]), s["text"]))
        done_n += 1
        index[vid] = {"date_diag": diag, "url": url, "label": label, "titre": title, "date_emission": edate, "mise_en_ligne": mdate, "fichier": vid + ".txt"}
        if "facebook" in url: time.sleep(random.randint(60, 120))   # pause entre deux vidéos, pour ne pas ressembler à un robot
    except Exception as ex:   # une vidéo qui plante ne doit pas arrêter tout le lot
        import traceback; traceback.print_exc()
        index[vid] = {"url": url, "label": label, "erreur": ("%s : %s" % (type(ex).__name__, ex))[:200]}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if NSHARDS > 1:
            if vid in index:
                os.makedirs(META, exist_ok=True)
                json.dump(index[vid], open(os.path.join(META, vid + ".json"), "w", encoding="utf-8"), ensure_ascii=False)
        else:
            json.dump(index, open(IDX, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        try:   # liste brute des questions du coup fatal : date;question;réponse (à compléter);id
            if NSHARDS > 1: raise _Skip()
            rows = []
            for k, v in sorted(index.items(), key=lambda kv: kv[1].get("date_emission") or "9"):
                if "fichier" not in v: continue
                try: dj = json.load(open(os.path.join(OUT, k + ".json"), encoding="utf-8"))
                except Exception: continue
                de = v.get("date_emission") or ""; ds = "%s/%s/%s" % (de[8:10], de[5:7], de[:4]) if de else "??/??/????"
                for x in dj.get("coup_fatal", []): rows.append("%s;%s;;%s" % (ds, x["q"].replace(";", ","), k))
            open(os.path.join(ROOT, "coup-fatal-brut.csv"), "w", encoding="utf-8").write("\n".join(rows) + ("\n" if rows else ""))
        except _Skip: pass
        except Exception as ex: print("csv brut :", ex, flush=True)
        if os.environ.get("GITHUB_ACTIONS"):   # enregistre après chaque vidéo : la page de suivi avance en direct et rien n'est perdu
            def g(*c): return subprocess.run(["git", "-C", ROOT] + list(c), capture_output=True, text=True)
            g("config", "user.name", "transcription-bot"); g("config", "user.email", "bot@users.noreply.github.com")
            g("add", "transcriptions", "coup-fatal-brut.csv")
            if g("diff", "--cached", "--quiet").returncode:
                g("commit", "-m", "Transcription : %s" % vid)
                for _ in range(8):
                    if g("pull", "--rebase", "-X", "theirs", "-q").returncode:
                        g("rebase", "--abort"); time.sleep(random.randint(2, 8)); continue
                    if g("push", "-q").returncode == 0: break
