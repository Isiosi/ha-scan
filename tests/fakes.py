"""Simulierter Scanner (eSCL) und simuliertes NAS (SMB) für die Tests."""
import os
import threading
from io import BytesIO

from flask import Flask, Response, request
from PIL import Image, ImageDraw, ImageFont
from werkzeug.serving import make_server

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def letter(lines, upside_down=False, ghost=None):
    im = Image.new("RGB", (2480, 3508), (250, 249, 245))
    d = ImageDraw.Draw(im)
    f = ImageFont.truetype(FONT, 46)
    if ghost:  # durchscheinende Rückseite
        layer = Image.new("RGB", im.size, (250, 249, 245))
        ImageDraw.Draw(layer).multiline_text((260, 300), "\n".join(ghost * 4), font=f, fill=(226, 225, 221), spacing=30)
        im = layer.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        d = ImageDraw.Draw(im)
    d.multiline_text((260, 300), "\n".join(lines), font=f, fill=(25, 25, 30), spacing=30)
    d.ellipse((40, 1000, 110, 1070), fill=(60, 60, 60))  # Lochung am Rand
    if upside_down:
        im = im.rotate(180)
    b = BytesIO()
    im.save(b, "JPEG", quality=90)
    return b.getvalue()


BODY = ["Sehr geehrter Herr Muster", "", "Vielen Dank für Ihre Anfrage. Gerne bestätigen wir Ihnen",
        "die Anpassung Ihrer Versicherung auf den nächsten Termin.", "Bitte bewahren Sie dieses Schreiben gut auf.",
        "", "Die Prämie beträgt neu 123.45 Franken pro Monat.", "Freundliche Grüsse"]


def stack():
    one = ["Muster Versicherung AG", "Geburtsdatum 04.05.1985", "", "Luzern, 3. Dezember 2026", ""] + BODY
    two = ["Fortsetzung des Schreibens, Seite zwei", ""] + BODY * 2
    three = ["Stadtwerke Beispiel", "", "Rechnungsdatum: 15.11.2026", "Zahlbar bis 15.12.2026", ""] + BODY
    return [letter(one), letter(two, upside_down=True), letter(three), letter([], ghost=three)]


class FakeScanner:
    def __init__(self, port):
        self.adf, self.queue, self.jam_after, self.requests = "ScannerAdfLoaded", stack(), None, []
        self.sent, self.busy = 0, 2
        app = Flask("scanner")

        @app.get("/eSCL/ScannerStatus")
        def status():
            return Response(f"""<?xml version="1.0"?><scan:ScannerStatus xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03" xmlns:pwg="http://www.pwg.org/schemas/2010/12/sm"><pwg:Version>2.63</pwg:Version><pwg:State>Idle</pwg:State><scan:AdfState>{self.adf}</scan:AdfState></scan:ScannerStatus>""", mimetype="text/xml")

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
            self.sent += 1
            return Response(self.queue[self.sent - 1], mimetype="image/jpeg")

        @app.delete("/eSCL/ScanJobs/42")
        def stop():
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
