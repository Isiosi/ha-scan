"""Vorhandene PDFs ansehen: Welche Seiten sind digital, welche nur ein Bild, und wo fehlt der Text?"""
import html
import os
import re
import subprocess

from PIL import Image

import geometry

PREVIEW_DPI = 130
SCAN_DPI = 200  # Für das Original eines Scans, damit der Vergleich mit der neuen Fassung fair ist.


class PdfError(Exception):
    """Fehler mit einer Meldung, die man so anzeigen kann."""


def _run(*args, timeout=180):
    return subprocess.run(["nice", "-n", "10", *args], capture_output=True, text=True, errors="replace", timeout=timeout)


def inspect(path, limit=300):
    """Je Seite: Grösse in Punkten, Text, und ob sie fast ganz aus einem Bild besteht."""
    r = _run("pdfinfo", "-f", "1", "-l", str(limit + 1), path)
    if r.returncode:
        if "password" in r.stderr.lower():
            raise PdfError("Dieses PDF ist mit einem Passwort geschützt.")
        raise PdfError("Dieses PDF lässt sich nicht öffnen.")
    sizes = re.findall(r"^Page\s+\d+ size:\s+([\d.]+) x ([\d.]+)", r.stdout, re.M)
    turns = re.findall(r"^Page\s+\d+ rot:\s+(\d+)", r.stdout, re.M)
    if not sizes:
        raise PdfError("Dieses PDF hat keine Seiten.")
    if len(sizes) > limit:
        raise PdfError(f"Dieses PDF hat mehr als {limit} Seiten.")
    texts = _run("pdftotext", path, "-").stdout.split("\f")
    area = [0.0] * len(sizes)
    for line in _run("pdfimages", "-list", path).stdout.splitlines()[2:]:
        c = line.split()
        try:
            if c[2] in ("image", "stencil"):
                area[int(c[0]) - 1] += float(c[3]) / float(c[-4]) * float(c[4]) / float(c[-3]) * 72 * 72
        except (IndexError, ValueError, ZeroDivisionError):
            continue
    pages = []
    own = re.search(r"^Producer:\s+HA Scan$", r.stdout, re.M) is not None
    for i, (w, h) in enumerate(sizes):
        w, h = float(w), float(h)
        pages.append({"text": texts[i] if i < len(texts) else "", "image": area[i] > .8 * w * h, "own": own,
                      "size": (h, w) if i < len(turns) and int(turns[i]) % 180 else (w, h)})
    return pages


def letters(text):
    return sum(c.isalnum() for c in text)


def render(path, number, dpi, target, turn=0):
    """Zeichnet eine Seite als JPEG. turn kommt zusätzlich im Uhrzeigersinn dazu."""
    base = target + ".neu"
    r = _run("pdftoppm", "-jpeg", "-jpegopt", "quality=90", "-r", str(dpi), "-f", str(number), "-l", str(number),
             "-singlefile", path, base)
    if r.returncode or not os.path.exists(base + ".jpg"):
        raise PdfError("Eine Seite lässt sich nicht darstellen.")
    with Image.open(base + ".jpg") as im:
        im.load()
        size = im.size
        if turn:
            im = im.rotate(-turn, expand=True)
            size = im.size
            im.save(base + ".jpg", "JPEG", quality=90, dpi=(dpi, dpi))
    os.replace(base + ".jpg", target)
    return size


def crooked(image):
    """Liegt ein gescanntes Bild sichtbar schief?"""
    with Image.open(image) as im:
        tilt, sure = geometry.text_skew(im.convert("RGB"))
    return sure >= 1.6 and .25 < abs(tilt) < 7


def words(path, number, turn=0):
    """Alle Wörter einer Seite in Lesereihenfolge: Lage in Anteilen der Seite, Text, Zeile."""
    out = _run("pdftotext", "-bbox-layout", "-f", str(number), "-l", str(number), path, "-").stdout
    size = re.search(r'<page width="([\d.]+)" height="([\d.]+)"', out)
    if not size:
        return []
    w, h = float(size[1]) or 1, float(size[2]) or 1
    found, line = [], 0
    for m in re.finditer(r'<line |<word xMin="([-\d.]+)" yMin="([-\d.]+)" xMax="([-\d.]+)" yMax="([-\d.]+)">(.*?)</word>', out, re.S):
        if m[5] is None:
            line += 1
            continue
        text = html.unescape(m[5]).strip()
        x0, y0, x1, y1 = float(m[1]) / w, float(m[2]) / h, float(m[3]) / w, float(m[4]) / h
        if turn == 90:
            x0, y0, x1, y1 = 1 - y1, x0, 1 - y0, x1
        elif turn == 180:
            x0, y0, x1, y1 = 1 - x1, 1 - y1, 1 - x0, 1 - y0
        elif turn == 270:
            x0, y0, x1, y1 = y0, 1 - x1, y1, 1 - x0
        if text and x1 > 0 and y1 > 0 and x0 < 1 and y0 < 1:
            found.append([round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4), text, line])
    return found


def assemble(parts, target):
    """Setzt Seiten aus verschiedenen PDFs zusammen. parts: (PDF, Seite, Drehung) in Reihenfolge."""
    args, turns = [], {}
    for i, (path, number, turn) in enumerate(parts, 1):
        args += [path, str(number)]
        if turn:
            turns.setdefault(turn, []).append(str(i))
    r = subprocess.run(["qpdf", "--empty", "--pages", *args, "--",
                        *(f"--rotate=+{t}:{','.join(n)}" for t, n in turns.items()), target],
                       capture_output=True, text=True, timeout=180)
    if r.returncode not in (0, 3):
        raise RuntimeError(r.stderr.strip()[-300:])
    n = subprocess.run(["qpdf", "--show-npages", target], capture_output=True, text=True, timeout=60).stdout.strip()
    if n != str(len(parts)):
        raise RuntimeError("Das PDF hat nicht alle Seiten.")


def add_text(path, number, text, target):
    """Legt erkannten Text unsichtbar über eine Seite, die sonst bleibt, wie sie ist."""
    single = target + ".seite"
    try:
        for args in (["--empty", "--pages", path, str(number), "--", single], [single, "--overlay", text, "--", target]):
            r = subprocess.run(["qpdf", *args], capture_output=True, text=True, timeout=120)
            if r.returncode not in (0, 3):
                raise RuntimeError(r.stderr.strip()[-300:])
    finally:
        if os.path.exists(single):
            os.remove(single)
