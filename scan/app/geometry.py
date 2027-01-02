"""Seiten geraderücken, aufs Papier zuschneiden und den Papierton aufhellen.

Die Geometrie einer Seite besteht aus drei Angaben, die sich immer auf das
unveränderte Scannerbild beziehen:
  turn   0/90/180/270 Grad im Uhrzeigersinn
  angle  feine Korrektur in Grad im Uhrzeigersinn, um die Bildmitte
  crop   [links, oben, rechts, unten] als Anteile des gedrehten Bildes
Ein Ausschnitt darf über das Bild hinausragen, der Rest wird weiss.
"""
import numpy as np
from PIL import Image

A4 = (210 / 25.4, 297 / 25.4)  # Zoll
WHOLE = [0.0, 0.0, 1.0, 1.0]


def text_skew(im):
    """Neigung der Textzeilen in Grad (gegen den Uhrzeigersinn) und wie deutlich sie ist."""
    g = im.convert("L")
    if g.width > 1240:
        g = g.resize((1240, round(g.height * 1240 / g.width)), Image.Resampling.BOX)
    a = np.asarray(g, dtype=np.int16)
    h, w = a.shape
    a = a[int(h * .03):int(h * .97), int(w * .06):int(w * .96)]
    ink = a < np.median(a) - 60
    y, x = np.nonzero(ink[:-1] & ~ink[1:])  # Unterkanten der Buchstaben
    if len(y) < 400:
        return 0.0, 0.0
    if len(y) > 60000:
        pick = np.random.default_rng(0).choice(len(y), 60000, False)
        y, x = y[pick], x[pick]
    x = x - a.shape[1] / 2

    def score(deg):
        p = np.round(y + x * np.tan(np.radians(deg))).astype(np.int64)
        return float((np.bincount(p - p.min()).astype(float) ** 2).sum())
    coarse = np.arange(-7, 7.01, .25)
    values = np.array([score(d) for d in coarse])
    best = coarse[values.argmax()]
    fine = np.arange(best - .3, best + .301, .03)
    tuned = np.array([score(d) for d in fine])
    return float(fine[tuned.argmax()]), float(tuned.max() / np.median(values))


def _first_edge(lines):
    """Je Zeile: wo endet vom Rand her der Scannerdeckel? -1 = kein Deckel, n = nur Deckel.

    lines: (Zeilen, Tiefe, 3). Der Deckel ist leicht gelblich, Papier meist
    neutral bis bläulich, und die Papierkante wirft einen feinen Schatten.
    """
    n, depth, _ = lines.shape
    light = lines.mean(2)
    tone = lines[..., 0] - lines[..., 2]
    start_l, start_t = np.median(light[:, 2:6], 1), np.median(tone[:, 2:6], 1)
    lid = (start_l > 218) & (start_l < 251) & (start_t > 1.5) & (start_t < 13)
    recent = light.copy()
    for k in range(1, 4):  # Nur ein plötzlicher Abfall ist ein Schatten, kein Verlauf.
        recent[:, k:] = np.maximum(recent[:, k:], light[:, :-k])
    shadow = (recent - light) > 9
    other = np.abs(tone - start_t[:, None]) > 4.5
    # Der Farbwechsel muss anhalten, sonst ist es nur Rauschen.
    hold = other.copy()
    for k in range(1, 5):
        hold[:, :-k] &= other[:, k:]
        hold[:, -k:] = False
    hit = shadow | hold
    hit[:, :3] = False
    edge = np.where(hit.any(1), hit.argmax(1), depth)
    return np.where(lid, edge, -1)


def _side(a):
    """Linke Papierkante in a: (Abstand in Pixeln, Neigung in Grad) oder None."""
    n, depth, _ = a.shape
    block = 6
    rows = a[:n // block * block].reshape(-1, block, depth, 3)
    edges = _first_edge(np.median(rows, 1))
    at = np.nonzero((edges >= 0) & (edges < depth - 4))[0]
    # Zu wenige Zeilen mit Deckel am Rand: Das Papier reicht bis zum Bildrand.
    if len(at) < 8:
        return None
    x, y = edges[at].astype(float), at * block + block / 2
    # Gerade durch die Mehrheit der Punkte, Ausreisser (Text, Eselsohren) zählen nicht.
    rng, best = np.random.default_rng(0), None
    for _ in range(150):
        i, j = rng.integers(0, len(at), 2)
        if abs(y[i] - y[j]) < 20:
            continue
        m = (x[j] - x[i]) / (y[j] - y[i])
        if abs(m) > .14:
            continue
        ok = np.abs(x - (x[i] + m * (y - y[i]))) < 1.6
        if best is None or ok.sum() > best.sum():
            best = ok
    if best is None or best.sum() < max(8, .5 * len(at)):
        return None
    m, c = np.polyfit(y[best], x[best], 1)
    return float(np.median(x[best])), float(np.degrees(np.arctan(m)))


def paper(im, dpi):
    """Papierrand in Pixeln, ob etwas gefunden wurde, und die Neigung der Kanten."""
    f = max(1, round(dpi / 75))
    small = im.convert("RGB").resize((im.width // f, im.height // f), Image.Resampling.BOX)
    a = np.asarray(small, dtype=np.float32)
    flipped = a.transpose(1, 0, 2)
    sides = [_side(a), _side(flipped), _side(a[:, ::-1]), _side(flipped[:, ::-1])]
    left, top, right, bottom = [s[0] if s else 0 for s in sides]
    h, w = a.shape[:2]
    whole = [0, 0, im.width, im.height]
    if not any(sides) or w - left - right < w * .15 or h - top - bottom < h * .08:
        return whole, False, 0.0
    # Links/rechts und oben/unten kippen die Kanten gegengleich.
    tilts = [t * s[1] for t, s in zip((1, -1, -1, 1), sides) if s]
    box = [round(left * f), round(top * f), im.width - round(right * f), im.height - round(bottom * f)]
    return box, True, float(np.median(tilts))


def turned(im, turn):
    return im.rotate(-turn, expand=True) if turn % 360 else im


def straight(im, angle):
    if abs(angle) < .02:
        return im
    return im.rotate(-angle, Image.Resampling.BICUBIC, fillcolor=(255,) * len(im.getbands()) if im.mode == "RGB" else 255)


def detect(raw, turn, dpi):
    """Schlägt Winkel und Ausschnitt vor."""
    im = turned(raw, turn).convert("RGB")
    # Ecken beim Drehen in der Farbe des Bildrands füllen. Weiss sähe aus wie Papier.
    border = np.asarray(im.resize((64, 88), Image.Resampling.BOX))
    border = np.concatenate([border[0], border[-1], border[:, 0], border[:, -1]])
    light, tone = border.mean(1), border[:, 0].astype(int) - border[:, 2]
    lid = border[(light > 218) & (light < 251) & (tone > 1) & (tone < 13)]
    corner = tuple(int(v) for v in np.median(lid if len(lid) > 20 else border, 0))
    tilt, sure = text_skew(im)
    if sure < 1.6 or abs(tilt) > 6.9:
        _, found, tilt = paper(im, dpi)  # Ohne Text, zum Beispiel ein Foto, zählen die Kanten.
        if not found or abs(tilt) > 6.9:
            tilt = 0.0
    angle = round(tilt, 2) if abs(tilt) >= .04 else 0.0
    if angle:
        im = im.rotate(-angle, Image.Resampling.BILINEAR, fillcolor=corner)
    (x0, y0, x1, y1), found, _ = paper(im, dpi)
    if not found:
        return {"turn": turn, "angle": angle, "crop": list(WHOLE)}
    w4, h4 = A4[0] * dpi, A4[1] * dpi
    if x1 - x0 > y1 - y0:
        w4, h4 = h4, w4
    if abs(x1 - x0 - w4) < w4 * .035 and abs(y1 - y0 - h4) < h4 * .035:
        # A4: genaues Format, ausgerichtet an den Kanten, die wirklich zu sehen sind.
        if x0 > 0 or x1 == im.width:
            x1 = x0 + w4
        else:
            x0 = x1 - w4
        if y0 > 0 or y1 == im.height:
            y1 = y0 + h4
        else:
            y0 = y1 - h4
    else:
        # Kleineres Format: knapp innerhalb der Kante, damit kein Schatten stehen bleibt.
        e = dpi * .03
        x0, y0 = x0 + (e if x0 > 0 else 0), y0 + (e if y0 > 0 else 0)
        x1, y1 = x1 - (e if x1 < im.width else 0), y1 - (e if y1 < im.height else 0)
    return {"turn": turn, "angle": angle,
            "crop": [round(x0 / im.width, 5), round(y0 / im.height, 5), round(x1 / im.width, 5), round(y1 / im.height, 5)]}


def quarter(geo, degrees):
    """Dreht eine fertige Geometrie um Vielfache von 90 Grad im Uhrzeigersinn mit."""
    geo = dict(geo)
    for _ in range(degrees // 90 % 4):
        x0, y0, x1, y1 = geo["crop"]
        geo["crop"] = [round(1 - y1, 5), x0, round(1 - y0, 5), x1]
        geo["turn"] = (geo["turn"] + 90) % 360
    return geo


def whiten(im):
    """Hellt den Papierton auf. Farbige Flächen und Bilder bleiben, wie sie sind."""
    gray = im.mode == "L"
    a = np.asarray(im.convert("RGB"))
    step = 8
    small = a[::step, ::step].astype(np.float32)
    light = small.mean(2)
    hist = np.bincount(light.astype(np.int64).ravel(), minlength=256)
    peak = int(hist[190:].argmax()) + 190
    if hist[max(0, peak - 6):peak + 7].sum() < .25 * light.size:
        return im  # Kein heller Papiergrund, zum Beispiel ein Foto.
    tone = np.median(small[np.abs(light - peak) < 7], 0)
    if tone.max() - tone.min() > 24:
        return im  # Farbiges Papier bleibt farbig.
    # Falze und Schatten: Helligkeit des Papiers zeilen- und spaltenweise nachführen.
    near = np.where(np.abs(small - tone).max(2) < 16, light, np.nan)
    th, tw = 24, 24
    rows, cols = -(-near.shape[0] // th), -(-near.shape[1] // tw)
    field = np.full((rows, cols), tone.mean(), np.float32)
    for r in range(rows):
        for c in range(cols):
            t = near[r * th:(r + 1) * th, c * tw:(c + 1) * tw]
            ok = t[~np.isnan(t)]
            if ok.size > t.size * .25:
                field[r, c] = np.median(ok)
    f = Image.fromarray(field).resize(im.size, Image.Resampling.BILINEAR)
    out = np.empty_like(a)
    f = np.asarray(f)
    for top in range(0, a.shape[0], 512):  # In Streifen, damit es auf dem Pi wenig Speicher braucht.
        part = a[top:top + 512].astype(np.float32)
        part *= (255 / (tone / tone.mean()))[None, None] / f[top:top + 512, :, None]
        low = part.min(2, keepdims=True)
        # Was fast weiss ist, wird weiss. Darunter bleibt alles stetig.
        k = np.clip((low - 232) / 14, 0, 1)
        part += (255 - part) * k
        out[top:top + 512] = np.clip(part, 0, 255).astype(np.uint8)
    im2 = Image.fromarray(out)
    return im2.convert("L") if gray else im2


def colour(im):
    """Anteil der Seite, der wirklich farbig ist. Schwarz-weisse Scans liegen praktisch bei null."""
    # Verkleinern mittelt die feinen Farbsäume weg, die jeder Scanner an schwarzen Kanten hat.
    a = np.asarray(im.convert("RGB").resize((max(1, im.width // 6), max(1, im.height // 6)), Image.Resampling.BOX), np.float32)
    tone = a - a.mean(2, keepdims=True)
    light = a.mean(2) > 200
    if light.any():
        paper = np.median(tone[light], 0)
        if paper.max() - paper.min() < 16:  # Leichter Papierton zählt nicht, farbiges Papier schon.
            tone = tone - paper
    # Farbsäume sind oben rötlich und unten bläulich und heben sich in der Umgebung auf. Echte Farbe bleibt.
    pad = np.pad(tone, ((1, 1), (1, 1), (0, 0)), "edge")
    near = sum(pad[1 + y:pad.shape[0] - 1 + y, 1 + x:pad.shape[1] - 1 + x] for y in (-1, 0, 1) for x in (-1, 0, 1)) / 9
    return float(((tone.max(2) - tone.min(2) > 28) & (near.max(2) - near.min(2) > 10)).mean())


def cut_off(raw):
    """Läuft Gedrucktes über die letzte gelesene Zeile hinaus? Dann endet der Scan vor dem Papier."""
    g = np.asarray(raw.convert("L").crop((int(raw.width * .05), raw.height - 60, int(raw.width * .95), raw.height)), np.int16)
    light = np.median(g)
    dark = (g[-4:] < light - 70).all(axis=0)
    # Ein Buchstabe ist schmal. Ein durchgehender dunkler Streifen wäre ein Papierrand oder Schatten.
    edges = np.flatnonzero(np.diff(np.concatenate(([0], dark.astype(np.int8), [0]))))
    strokes = [b - a for a, b in zip(edges[::2], edges[1::2])]
    return light > 150 and sum(1 <= n <= 40 for n in strokes) >= 8 and dark.mean() < .4


def render(raw, geo, dpi, clean=True):
    im = straight(turned(raw, geo["turn"]), geo["angle"])
    x0, y0, x1, y1 = geo["crop"]
    box = [round(x0 * im.width), round(y0 * im.height), round(x1 * im.width), round(y1 * im.height)]
    if box != [0, 0, im.width, im.height]:
        white = (255, 255, 255) if im.mode == "RGB" else 255
        page = Image.new(im.mode, (max(1, box[2] - box[0]), max(1, box[3] - box[1])), white)
        # Den Schatten der Papierkante nicht mitnehmen, wo sie im Bild liegt.
        full = abs(max(page.size) - A4[1] * dpi) < 4 and abs(min(page.size) - A4[0] * dpi) < 4
        rim = 0 if not full else round(dpi * .055)  # 1,4 mm: so schief liegt das Papier oft noch zum Druck
        inner = [max(box[0] + (rim if x0 > .001 else 0), 0), max(box[1] + (rim if y0 > .001 else 0), 0),
                 min(box[2] - (rim if x1 < .999 else 0), im.width), min(box[3] - (rim if y1 < .999 else 0), im.height)]
        if inner[2] > inner[0] and inner[3] > inner[1]:
            page.paste(im.crop(inner), (inner[0] - box[0], inner[1] - box[1]))
        im = page
    return whiten(im) if clean else im
