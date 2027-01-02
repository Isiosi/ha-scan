"""Simulierter Scanner (eSCL) und simuliertes NAS (SMB) für die Tests."""
import os
import threading
import time
from io import BytesIO

import numpy as np
from flask import Flask, Response, request
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from werkzeug.serving import make_server

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def on_lid(page, x, y, tilt, height=3510):
    """Legt eine Seite so ins Scannerbild, wie es der XP-7100 liefert: verschoben, schief, mit Deckelrand."""
    down = np.minimum(1, np.linspace(0, 2, height))[:, None]
    light = 245 - 9 * down + np.minimum(np.arange(2550), 60)[None] / 60 * 8 - 8
    lid = Image.fromarray(np.clip(np.stack([light + 2, light + 1, light - 4], 2), 0, 255).astype(np.uint8))
    size = (page.width + 300, page.height + 300)
    mask, sheet = Image.new("L", size, 0), Image.new("RGB", size)
    mask.paste(255, (150, 150, 150 + page.width, 150 + page.height))
    sheet.paste(page, (150, 150))
    mask, sheet = (i.rotate(tilt, Image.Resampling.BICUBIC) for i in (mask, sheet))
    shadow = mask.filter(ImageFilter.GaussianBlur(5)).point(lambda v: int(v * .35))
    lid.paste((150, 148, 145), (x - 150, y - 150), shadow)
    lid.paste(sheet, (x - 150, y - 150), mask)
    return lid


def jpeg(im):
    b = BytesIO()
    im.save(b, "JPEG", quality=90)
    return b.getvalue()


def receipt():
    im = Image.new("RGB", (900, 1500), (251, 251, 253))
    ImageDraw.Draw(im).multiline_text((60, 80), "\n".join(f"Kaffee und Gipfeli {i}.50 Franken" for i in range(20)),
                                      font=ImageFont.truetype(FONT, 40), fill=(25, 25, 30), spacing=24)
    return jpeg(on_lid(im, 700, 200, 2.0))


def letter(lines, upside_down=False, ghost=None, tilt=0.0):
    im = Image.new("RGB", (2480, 3508), (250, 250, 252))
    d = ImageDraw.Draw(im)
    f = ImageFont.truetype(FONT, 46)
    if ghost:  # durchscheinende Rückseite
        layer = Image.new("RGB", im.size, (250, 250, 252))
        ImageDraw.Draw(layer).multiline_text((260, 300), "\n".join(ghost * 4), font=f, fill=(226, 226, 228), spacing=30)
        im = layer.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        d = ImageDraw.Draw(im)
    d.multiline_text((260, 300), "\n".join(lines), font=f, fill=(25, 25, 30), spacing=30)
    d.ellipse((40, 1000, 110, 1070), fill=(60, 60, 60))  # Lochung am Rand
    if upside_down:
        im = im.rotate(180)
    return jpeg(on_lid(im, 70, 28, tilt))


def coloured(kind):
    """Derselbe Brief mit wenig Farbe: Unterschrift, kleiner Stempel, farbiges Papier, oder nur die Farbsäume eines Scanners."""
    im = Image.open(BytesIO(letter(BODY * 3))).convert("RGB")
    d = ImageDraw.Draw(im)
    if kind == "signature":
        d.line([(400 + i * 12, 2700 + (i * 37) % 120) for i in range(40)], fill=(40, 60, 170), width=5)
    elif kind == "stamp":
        d.ellipse((1900, 400, 2000, 500), outline=(200, 50, 40), width=10)
    elif kind == "paper":
        im = Image.fromarray((np.asarray(im) * np.array([1, .97, .7])).astype(np.uint8))
    elif kind == "fringe":
        # 0,7 Pixel Versatz zwischen Rot und Blau. Der XP-7100 liegt praktisch bei null.
        def moved(channel, by):
            return channel.transform(channel.size, Image.Transform.AFFINE, (1, 0, 0, 0, 1, by), Image.Resampling.BILINEAR, fillcolor=240)
        r, g, b = im.split()
        im = Image.merge("RGB", (r, moved(g, .35), moved(b, .7)))
    return jpeg(im)


def digital_pdf(path, pages):
    """Ein PDF, wie es eine Bank verschickt: echter Text, keine Bilder."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", "", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    for lines in pages:
        text = "BT /F1 11 Tf 15 TL 60 780 Td " + " ".join(f"({x}) Tj T*" for x in lines) + " ET"
        n = len(objects) + 1
        objects += [f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents {n + 1} 0 R /Resources << /Font << /F1 3 0 R >> >> >>",
                    f"<< /Length {len(text.encode('cp1252'))} >>\nstream\n{text}\nendstream"]
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(pages)))
    objects[1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>"
    out, at = b"%PDF-1.4\n", []
    for n, body in enumerate(objects, 1):
        at.append(len(out))
        out += f"{n} 0 obj\n{body}\nendobj\n".encode("cp1252")
    start = len(out)
    out += f"xref\n0 {len(at) + 1}\n0000000000 65535 f \n".encode() + b"".join(b"%010d 00000 n \n" % a for a in at)
    with open(path, "wb") as f:
        f.write(out + f"trailer\n<< /Size {len(at) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode())


def table(turn):
    """Querformat mit kleiner Schrift, hochkant im Einzug: turn Grad im Uhrzeigersinn bringen es ins Lot."""
    im = Image.new("RGB", (3508, 2480), (250, 250, 252))
    d, f = ImageDraw.Draw(im), ImageFont.truetype(FONT, 27)
    d.text((180, 150), "Auszug aus dem Musterkonto", font=f, fill=(25, 25, 30))
    for i in range(26):
        y = 320 + i * 56
        for x, t in ((180, f"{100 + i}"), (380, f"{5503240 + i * 37}"), (900, "1-12"), (1150, str(2000 + i)), (1500, f"{1234 + i * 77}"),
                     (1900, ["Musterbetrieb AG, Luzern", "Beispiel Verlag, Bern", "Verein Probe, Basel"][i % 3])):
            d.text((x, y), t, font=f, fill=(25, 25, 30))
        d.line((170, y + 42, 3200, y + 42), fill=(70, 70, 75), width=2)
    return jpeg(on_lid(im.rotate(turn, expand=True), 70, 28, 0.3))


BODY = ["Sehr geehrter Herr Muster", "", "Vielen Dank für Ihre Anfrage. Gerne bestätigen wir Ihnen",
        "die Anpassung Ihrer Versicherung auf den nächsten Termin.", "Bitte bewahren Sie dieses Schreiben gut auf.",
        "", "Die Prämie beträgt neu 123.45 Franken pro Monat.", "Freundliche Grüsse"]


def stack():
    one = ["Muster Versicherung AG", "Geburtsdatum 04.05.1985", "", "Luzern, 3. Dezember 2026", ""] + BODY
    two = ["Fortsetzung des Schreibens, Seite zwei", ""] + BODY * 2
    three = ["Stadtwerke Beispiel", "", "Rechnungsdatum: 15.11.2026", "Zahlbar bis 15.12.2026", ""] + BODY
    return [letter(one, tilt=.8), letter(two, upside_down=True, tilt=-1.1), letter(three), letter([], ghost=three)]


class FakeScanner:
    def __init__(self, port):
        self.adf, self.queue, self.jam_after, self.requests = "ScannerAdfLoaded", stack(), None, []
        self.sent, self.busy, self.stopped, self.slow = 0, 2, 0, 0
        app = Flask("scanner")

        @app.get("/eSCL/ScannerStatus")
        def status():
            return Response(f"""<?xml version="1.0"?><scan:ScannerStatus xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03" xmlns:pwg="http://www.pwg.org/schemas/2010/12/sm"><pwg:Version>2.63</pwg:Version><pwg:State>{"Processing" if time.monotonic() < self.stopped else "Idle"}</pwg:State><scan:AdfState>{self.adf}</scan:AdfState></scan:ScannerStatus>""", mimetype="text/xml")

        @app.get("/eSCL/ScannerCapabilities")
        def caps():
            side = "".join(f"<scan:{n}><scan:MaxWidth>2550</scan:MaxWidth><scan:MaxHeight>{h}</scan:MaxHeight></scan:{n}>"
                           for n, h in (("PlatenInputCaps", 3510), ("AdfSimplexInputCaps", 4200), ("AdfDuplexInputCaps", 3510)))
            return Response(f'<scan:ScannerCapabilities xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03" xmlns:pwg="http://www.pwg.org/schemas/2010/12/sm"><pwg:MakeAndModel>MUSTER XP-7100 Series</pwg:MakeAndModel><scan:FeederCapacity>100</scan:FeederCapacity>{side}</scan:ScannerCapabilities>', mimetype="text/xml")

        @app.post("/eSCL/ScanJobs")
        def job():
            self.requests.append(request.data.decode())
            self.sent, self.busy = 0, 2
            # Falsche Adresse wie beim echten Gerät: Nur der Pfad stimmt.
            return Response(status=201, headers={"Location": "http://10.255.255.1/eSCL/ScanJobs/42"})

        @app.get("/eSCL/ScanJobs/42/NextDocument")
        def nxt():
            if self.busy:
                self.busy -= 1
                return Response(status=503)
            if self.jam_after is not None and self.sent >= self.jam_after:
                self.adf = "ScannerAdfJam"
                return Response(status=404)
            if self.sent >= len(self.queue):
                self.adf = "ScannerAdfEmpty"
                return Response(status=404)
            time.sleep(self.slow)
            self.sent += 1
            return Response(self.queue[self.sent - 1], mimetype="image/jpeg")

        @app.delete("/eSCL/ScanJobs/42")
        def stop():
            self.stopped = time.monotonic() + 3  # Das Blatt läuft noch durch.
            return Response(status=200)
        threading.Thread(target=make_server("127.0.0.1", port, app, threaded=True).serve_forever, daemon=True).start()


def fake_nas(root, port):
    from impacket import smbserver
    from impacket.ntlm import compute_lmhash, compute_nthash
    for d in ("00 Eingang", "01 Dokumente/Versicherung", "01 Dokumente/Steuern", "#recycle", "@eaDir"):
        os.makedirs(os.path.join(root, "Dokumente", d), exist_ok=True)
    s = smbserver.SimpleSMBServer("127.0.0.1", port)
    s.addShare("privat", root, "")
    s.setSMB2Support(True)
    s.addCredential("scan", 0, compute_lmhash("geheim"), compute_nthash("geheim"))
    threading.Thread(target=s.start, daemon=True).start()
    return s
