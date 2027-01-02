"""Bildverarbeitung, Texterkennung und PDF."""
import json
import os
import re
import subprocess
import sys
from datetime import date

from PIL import Image, ImageFilter

TIDY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tidy.py")
# Häufige kleine Wörter, um die Sprache eines Briefs zu erkennen.
COMMON = {
    "deu": set("der die und das ist nicht mit für von den zu im ein eine sie wir ihre auf bei".split()),
    "fra": set("le la les des et est pour vous dans une nous votre du au sur que".split()),
    "eng": set("the and of to for you your is with this our are we on be".split()),
    "ita": set("il di che per con della una non sono del la le vostra alla dei".split()),
}

MONTHS = {m: i + 1 for i, names in enumerate([
    ("januar", "jan", "january", "janvier"), ("februar", "feb", "february", "février"),
    ("märz", "mär", "maerz", "mrz", "march", "mars"), ("april", "apr", "avril"),
    ("mai", "may"), ("juni", "jun", "june", "juin"), ("juli", "jul", "july", "juillet"),
    ("august", "aug", "août"), ("september", "sept", "sep", "septembre"),
    ("oktober", "okt", "october", "oct", "octobre"),
    ("november", "nov", "novembre"), ("dezember", "dez", "december", "dec", "décembre"),
]) for m in names}


def ink(path):
    """Anteil deutlich dunkler Stellen. Durchscheinende Rückseiten zählen nicht."""
    im = Image.open(path)
    im.draft("L", (900, 1200))
    im = im.convert("L")
    w, h = im.size
    # Ränder weglassen: Dort liegen Schatten und Lochung.
    im = im.crop((int(w * .07), int(h * .05), int(w * .95), int(h * .95)))
    im = im.filter(ImageFilter.MedianFilter(3))
    hist, total = im.histogram(), im.width * im.height
    seen, paper = 0, 255
    for v, n in enumerate(hist):
        seen += n
        if seen >= total / 2:
            paper = v
            break
    return sum(hist[:max(0, paper - 70)]) / total


def quick_turn(path, degrees):
    """Dreht die Vorschau sofort. Die saubere Fassung entsteht danach aus dem Original."""
    im = Image.open(path)
    dpi = im.info.get("dpi", (300, 300))
    im = im.transpose({90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180,
                       270: Image.Transpose.ROTATE_90}[degrees])
    im.save(path + ".tmp", "JPEG", quality=88, dpi=dpi)
    os.replace(path + ".tmp", path)
    return im.size


def tidy(raw, out, geo, dpi, quality, straighten, clean, calm=True):
    """Richtet eine Seite in einem eigenen, zurückhaltenden Prozess her (siehe tidy.py)."""
    job = json.dumps({"raw": raw, "out": out, "geo": geo, "dpi": dpi, "quality": quality,
                      "straighten": straighten, "clean": clean})
    env = dict(os.environ, OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1")
    r = subprocess.run([*(["nice", "-n", "19"] if calm else []), sys.executable, TIDY], input=job, env=env,
                       timeout=180, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr.strip()[-400:])
    return json.loads(r.stdout)


def _tesseract(args, timeout):
    env = dict(os.environ, OMP_THREAD_LIMIT="1")
    return subprocess.run(["nice", "-n", "19", "tesseract", *args], env=env, timeout=timeout,
                          capture_output=True, text=True, errors="replace")


def orientation(path):
    """Um wie viel Grad muss die Seite im Uhrzeigersinn gedreht werden? Dazu, wie sicher das ist."""
    r = _tesseract([path, "-", "--psm", "0", "-l", "osd"], 60)
    turn = re.search(r"Rotate: (\d+)", r.stdout)
    conf = re.search(r"Orientation confidence: ([\d.]+)", r.stdout)
    if r.returncode or not turn or not conf:
        return 0, 0.0
    return int(turn[1]) % 360, float(conf[1])


def recognize(path, base, languages, dpi):
    """Schreibt base.pdf mit unsichtbarem Text. Gibt Text und Zahl sicherer Wörter zurück."""
    if languages == "auto":
        # Gemischte Sprachen verwechseln Umlaute («fiir»). Darum erst Deutsch und
        # nur bei einem klar anderssprachigen Brief nochmals in dessen Sprache.
        text, sure = recognize(path, base, "deu", dpi)
        words = re.findall(r"[a-zäöüàéè]+", text.lower())
        hits = {k: sum(w in v for w in words) for k, v in COMMON.items()}
        best = max(hits, key=hits.get)
        if best != "deu" and hits[best] >= 6 and hits[best] > 2 * hits["deu"]:
            return recognize(path, base, best, dpi)
        return text, sure
    r = _tesseract([path, base, "-l", languages, "--dpi", str(dpi), "pdf", "txt", "tsv"], 300)
    if r.returncode or not os.path.exists(base + ".pdf"):
        raise RuntimeError(r.stderr.strip()[-300:] or "Texterkennung fehlgeschlagen")
    with open(base + ".txt", encoding="utf-8", errors="replace") as f:
        text = f.read()
    sure = 0
    with open(base + ".tsv", encoding="utf-8", errors="replace") as f:
        for line in f:
            c = line.rstrip("\n").split("\t")
            # Durchscheinender, gespiegelter Text wird nur unsicher «erkannt».
            if len(c) == 12 and c[0] == "5" and float(c[10]) >= 80 and sum(x.isalpha() for x in c[11]) >= 4:
                sure += 1
    return text, sure


def image_only_pdf(path, base, dpi):
    """Notlösung, wenn die Texterkennung scheitert: Seite ohne Text."""
    Image.open(path).save(base + ".pdf", "PDF", resolution=dpi, quality=90)


def merge(parts, target):
    r = subprocess.run(["qpdf", "--empty", "--pages", *parts, "--", target],
                       capture_output=True, text=True, timeout=120)
    if r.returncode not in (0, 3):  # 3 = nur Warnungen
        raise RuntimeError(r.stderr.strip()[-300:])
    n = subprocess.run(["qpdf", "--show-npages", target], capture_output=True, text=True, timeout=60)
    if n.stdout.strip() != str(len(parts)):
        raise RuntimeError("Das PDF hat nicht alle Seiten.")


def find_dates(text, today=None):
    """Alle plausiblen Daten in Lesereihenfolge als YYYY-MM-DD."""
    today = today or date.today()
    found = []

    def add(pos, y, m, d):
        y = int(y)
        y += 2000 if y < 100 else 0
        try:
            day = date(y, int(m), int(d))
        except ValueError:
            return
        if 1990 <= day.year <= today.year + 1:
            found.append((pos, day.isoformat()))

    for m in re.finditer(r"(?<![\d.])(\d{1,2})\.\s?(\d{1,2})\.\s?(\d{4}|\d{2})(?![\d.]*\d)", text):
        add(m.start(), m[3], m[2], m[1])
    for m in re.finditer(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)", text):
        add(m.start(), m[1], m[2], m[3])
    for m in re.finditer(r"(?<!\d)(\d{1,2})\.?\s+([A-Za-zäéû]{3,9})\.?\s+(\d{4})(?!\d)", text):
        if m[2].lower() in MONTHS:
            add(m.start(), m[3], MONTHS[m[2].lower()], m[1])
    out = []
    for _, d in sorted(found):
        if d not in out:
            out.append(d)
    return out


def best_dates(text, today=None):
    """Briefdatum zuerst: «Luzern, 3. Januar 2027» schlägt Geburtsdaten und Fristen."""
    today = today or date.today()
    dates = find_dates(text, today)
    line_hits = []
    for line in text.splitlines():
        if re.match(r"\s*([A-ZÄÖÜ][\wäöüéè. -]{2,30},\s*(den\s+|le\s+)?\d|Datum\b|Rechnungsdatum\b|Date\b)", line):
            line_hits += [d for d in find_dates(line, today) if d not in line_hits]
    ranked = line_hits + [d for d in dates if d not in line_hits]
    past = [d for d in ranked if d <= today.isoformat()]
    return (past + [d for d in ranked if d not in past])[:4]
