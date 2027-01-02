"""Eigener Prozess je Seite: geraderücken, zuschneiden, aufhellen, richtig herum drehen.

Liest einen Auftrag als JSON von der Standardeingabe und schreibt das Ergebnis
als JSON auf die Standardausgabe. Getrennt von der App, damit sie dabei flüssig
bleibt und Home Assistant immer Vorrang hat.
"""
import json
import os
import sys

from PIL import Image

import geometry
import pages

job = json.load(sys.stdin)
raw = Image.open(job["raw"])
raw.load()
if raw.mode not in ("RGB", "L"):
    raw = raw.convert("RGB")
dpi, out, geo = job["dpi"], job["out"], job["geo"]
auto = geo is None
if auto:
    geo = geometry.detect(raw, 0, dpi) if job["straighten"] else {"turn": 0, "angle": 0.0, "crop": geometry.WHOLE}
im = geometry.render(raw, geo, dpi, job["clean"])


def save():
    im.save(out, "JPEG", quality=job["quality"], optimize=True, dpi=(dpi, dpi))
    im.convert("L").save(out + ".grau", "JPEG", quality=job["quality"], optimize=True, dpi=(dpi, dpi))


save()
if auto:
    # Volle Auflösung: Bei kleiner Schrift, etwa in Tabellen, ist die halbe zu unsicher.
    turn, sure = pages.orientation(out)
    if sure < 4:
        # Zweite Meinung. Nur wenn beide dasselbe sagen, wird gedreht.
        small = out + ".osd.jpg"
        im.resize((im.width // 2, im.height // 2), Image.Resampling.BOX).save(small, "JPEG", quality=85, dpi=(dpi // 2, dpi // 2))
        try:
            again, more = pages.orientation(small)
        finally:
            os.remove(small)
        if again != turn or sure + more < 4:
            turn = 0
    if turn:
        geo = geometry.quarter(geo, turn)
        im = im.rotate(-turn, expand=True)
        save()
print(json.dumps({"geo": geo, "w": im.width, "h": im.height, "ink": pages.ink(out), "cut": bool(geometry.cut_off(raw)), "colour": geometry.colour(im),
                  "bytes": os.path.getsize(out)}))
