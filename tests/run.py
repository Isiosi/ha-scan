"""Startet die App mit simuliertem Scanner und NAS und prüft den ganzen Ablauf."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from io import BytesIO

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, "..", "scan", "app")
sys.path[:0] = [HERE, APP]
from fakes import BODY, FakeScanner, coloured, digital_pdf, fake_nas, letter, receipt, table  # noqa: E402

NASPORT, SCANPORT, PORT = 445, 9101, 9100
tmp = tempfile.mkdtemp()
data, share = os.path.join(tmp, "data"), os.path.join(tmp, "nas")
os.makedirs(data)
json.dump({"scanner_url": f"http://127.0.0.1:{SCANPORT}", "nas_host": "127.0.0.1", "nas_share": "privat",
           "nas_path": "Dokumente", "nas_user": "scan", "nas_password": "geheim", "default_folder": "00 Eingang", "learn_from": "01 Dokumente", "replaced_to": "zum löschen",
           "ocr_languages": "auto", "straighten": True, "whiten": True, "dpi": "300", "jpeg_quality": 75}, open(os.path.join(data, "options.json"), "w"))
fake_nas(share, NASPORT)
for name in ("Steuern/2024-11-14 Stadtwerke Beispiel Rechnung Strom.pdf", "Steuern/2025-11-12 Stadtwerke Beispiel Rechnung Strom.pdf",
             "Backup/2025-01-01 Stadtwerke Beispiel Rechnung.pdf", "Versicherung/2025-02-02 Andere Firma Police.pdf"):
    path = os.path.join(share, "Dokumente", "01 Dokumente", name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "wb").close()
scanner = FakeScanner(SCANPORT)
H = requests.Session()
H.trust_env = False
U = f"http://127.0.0.1:{PORT}/"


def launch(dev="1"):
    p = subprocess.Popen([sys.executable, "server.py"], cwd=APP,
                         env={**os.environ, "SCAN_DATA": data, "SCAN_DEV": dev, "SCAN_PORT": str(PORT)})
    for _ in range(60):
        try:
            H.get(U + "api/state", timeout=1)
            return p
        except requests.RequestException:
            time.sleep(.2)
    raise SystemExit("App startet nicht")


def get():
    return H.get(U + "api/state").json()


def post(path, **b):
    return H.post(U + path, json=b)


def until(what, cond, limit=120):
    t = time.time()
    while time.time() - t < limit:
        s = get()
        if cond(s):
            return s
        time.sleep(.3)
    raise AssertionError("Zeit abgelaufen: " + what + "\n" + json.dumps(get(), indent=1))


def ok(text, cond):
    print(("ok    " if cond else "FEHLER"), text, flush=True)
    if not cond:
        ok.bad += 1


ok.bad = 0
idle = lambda s: not s["scan"]["running"] and all(p["ocr"] in ("done", "failed") for k, p in s["pages"].items() if k not in s["trash"])  # noqa: E731


def text_of(path):
    out = subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True, text=True).stdout
    return re.sub(" +", " ", out)


def the_order():
    """Zurück zur Reihenfolge, in der die Seiten aus dem Scanner kamen."""
    op = lambda **b: H.post(U + "api/op", json=b)  # noqa: E731
    docs = lambda s: [d["pages"] for d in s["docs"]]  # noqa: E731
    scanner.adf, scanner.jam_after = "ScannerAdfLoaded", None
    scanner.queue = [letter([f"Seite {n}"] + BODY) for n in range(6)]
    H.post(U + "api/scan", json={"source": "feeder", "duplex": False})
    s = until("sechs Seiten", lambda s: idle(s) and len(s["pages"]) == 6)
    a = docs(s)[0]
    ok("Frisch gescannt: nichts zurückzustellen", not s["undo"] and not s["misplaced"]["all"])
    op(op="split", doc=s["docs"][0]["id"], index=3)
    s = get()
    one, two = (d["id"] for d in s["docs"])
    op(op="move", pages=[a[5]], doc=one, index=0)
    op(op="move", pages=[a[0]], doc=two)
    op(op="delete", pages=[a[2]])
    s = get()
    ok("Chaos gemacht", docs(s) == [[a[5], a[1]], [a[3], a[4], a[0]]] and s["misplaced"] == {"pages": True, "all": True})
    s = op(op="sort", whole=False).json()
    ok("Briefe behalten, Seiten sortiert", docs(s) == [[a[0], a[3], a[4]], [a[1], a[5]]] and not s["misplaced"]["pages"])
    s = op(op="undo").json()
    ok("Rückgängig", docs(s) == [[a[5], a[1]], [a[3], a[4], a[0]]])
    s = op(op="sort", whole=True).json()
    ok("Ein Stapel wie eingescannt", docs(s) == [[a[0], a[1], a[3], a[4], a[5]]])
    s = op(op="restore", pages=[a[2]]).json()
    ok("Gelöschtes kommt an seinen alten Platz", docs(s) == [a] and not s["misplaced"]["all"])
    for _ in range(6):
        s = op(op="undo").json()
    ok("Alles bis zum Anfang rückgängig", docs(s) == [a] and not s["undo"] and not s["trash"])
    ok("Mehr geht nicht", op(op="undo").status_code == 409)
    scanner.adf = "ScannerAdfLoaded"
    scanner.queue = [letter([f"Anhang {n}"] + BODY) for n in range(2)]
    H.post(U + "api/scan", json={"source": "feeder", "duplex": False})
    s = until("zweiter Stapel", lambda s: idle(s) and len(s["pages"]) == 8)
    ok("Zwei Scans sind zwei Stapel", len(s["docs"]) == 2 and not s["misplaced"]["all"])
    op(op="merge", doc=s["docs"][1]["id"])
    s = op(op="sort", whole=True).json()
    ok("Und werden es wieder", [len(x) for x in docs(s)] == [6, 2] and docs(s)[0] == a)
    op(op="discard")


def the_inbox():
    """Das zweite Abteil: PDFs, die schon im Eingang liegen."""
    import hashlib
    from PIL import Image
    sys.path.insert(0, APP)
    import pages as pg
    root = os.path.join(share, "Dokumente")
    at = lambda *x: os.path.join(root, *x)  # noqa: E731
    made = {n: at("00 Eingang", n) for n in ("Dokument_4711.pdf", "scan0001.pdf", "schief mit Text.pdf", "geheim.pdf", "gesperrt.pdf", "kaputt.pdf")}
    for old in os.listdir(at("00 Eingang")):
        os.remove(at("00 Eingang", old))
    bank = ["Stadtwerke Beispiel", "www.stadtwerke-beispiel.ch", "Luzern, 12. Dezember 2026", "Rechnung", "Sehr geehrter Herr Muster", "Betrag 123.45 Franken", "Freundliche Gr\u00fcsse"]
    digital_pdf(made["Dokument_4711.pdf"], [bank, ["Seite zwei der Rechnung mit Einzelheiten und noch mehr Text"]])
    plain = os.path.join(data, "probe")
    for name, tilt in (("gerade", 0.0), ("schief", 1.5)):
        im = Image.open(BytesIO(letter(["Stadtwerke Beispiel", "Luzern, 3. November 2026", ""] + BODY, tilt=tilt))).crop((70, 28, 2550, 3508))
        im.save(f"{plain}-{name}.jpg", quality=90, dpi=(300, 300))
    pg.write_pdf([(f"{plain}-gerade.jpg", (2480, 3480))], made["scan0001.pdf"], 300)
    subprocess.run(["tesseract", f"{plain}-schief.jpg", made["schief mit Text.pdf"][:-4], "-l", "deu", "--dpi", "300", "pdf"], capture_output=True)
    subprocess.run(["qpdf", "--encrypt", "geheim", "x", "256", "--", made["Dokument_4711.pdf"], made["geheim.pdf"]])
    subprocess.run(["qpdf", "--encrypt", "", "besitzer", "256", "--modify=none", "--", made["Dokument_4711.pdf"], made["gesperrt.pdf"]])
    open(made["kaputt.pdf"], "wb").write(b"%PDF-1.4 nichts")
    sha = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()  # noqa: E731
    bank_sum = sha(made["Dokument_4711.pdf"])
    B = "?box=inbox"
    get_ = lambda: H.get(U + "api/state" + B).json()  # noqa: E731
    send = lambda path, **b: H.post(U + path + B, json=b)  # noqa: E731

    def wait(what, test, secs=90):
        end = time.time() + secs
        while time.time() < end:
            s = get_()
            if test(s):
                return s
            time.sleep(.2)
        raise AssertionError(f"Zeit abgelaufen: {what} {s}")
    ready = lambda s: not s["loading"] and idle(s) and all(d["hint"] for d in s["docs"])  # noqa: E731

    listed = H.get(U + "api/inbox").json()
    ok("Eingang gelesen", {f["name"] for f in listed["files"]} == set(made) and listed["replaced_to"] == "zum löschen")
    send("api/inbox/open", names=list(made))
    s = wait("geöffnet", ready)
    docs = {d["original"]: d for d in s["docs"]}
    ok("Passwort und Schaden erklärt: " + str(s["failed"]), set(s["failed"]) == {"geheim.pdf", "kaputt.pdf"} and "Passwort" in s["failed"]["geheim.pdf"])
    ok("Nichts davon im Abteil Scannen", not get()["docs"] and not get()["pages"])
    a, b, c, e = (docs[n] for n in ("Dokument_4711.pdf", "scan0001.pdf", "schief mit Text.pdf", "gesperrt.pdf"))
    ok("Digital bleibt unangetastet", a["untouched"] and e["untouched"] and not b["untouched"] and not c["untouched"])
    ok("Schiefer Scan gerade: " + str(s["pages"][c["pages"][0]]["geo"]["angle"]), abs(abs(s["pages"][c["pages"][0]]["geo"]["angle"]) - 1.5) < .2)
    ok("Absender, Datum und Ordner vorgeschlagen", a["hint"]["sender"] == "Stadtwerke Beispiel" and a["dates"][0] == "2026-12-12" and a["hint"]["folders"][0] == "01 Dokumente/Steuern")
    pic = H.get(U + f"api/page/{a['pages'][0]}.jpg" + B)
    ok("Vorschau einer digitalen Seite", pic.ok and Image.open(BytesIO(pic.content)).size == (s["pages"][a["pages"][0]]["w"], s["pages"][a["pages"][0]]["h"]))
    ok("Ohne Ordner kein Ablegen", send("api/file", doc=a["id"], name="x").status_code == 409)
    ok("Digitale Seite lässt sich nicht zuschneiden", send("api/op", op="adjust", page=a["pages"][0], geo=None).status_code == 409)

    send("api/file", doc=a["id"], name="2026-12-12 Stadtwerke Beispiel Rechnung", folder="01 Dokumente/Steuern")
    s = wait("verschoben", lambda s: all(d["id"] != a["id"] or d["error"] for d in s["docs"]))
    new = at("01 Dokumente", "Steuern", "2026-12-12 Stadtwerke Beispiel Rechnung.pdf")
    ok("Digitales PDF Byte für Byte gleich, aus dem Eingang weg", os.path.exists(new) and sha(new) == bank_sum and not os.path.exists(made["Dokument_4711.pdf"]))

    send("api/file", doc=b["id"], name="2026-11-03 Stadtwerke Beispiel Brief", folder="01 Dokumente/Steuern")
    wait("neu gespeichert", lambda s: all(d["id"] != b["id"] or d["error"] for d in s["docs"]))
    new = at("01 Dokumente", "Steuern", "2026-11-03 Stadtwerke Beispiel Brief.pdf")
    ok("Scan ist jetzt durchsuchbar, Original weggelegt", "Versicherung" in text_of(new) and os.path.exists(at("zum löschen", "scan0001.pdf")) and not os.path.exists(made["scan0001.pdf"]))

    send("api/file", doc=c["id"], name="schief mit Text", folder="00 Eingang")
    wait("am gleichen Ort", lambda s: all(d["id"] != c["id"] or d["error"] for d in s["docs"]))
    ok("Gleicher Name am gleichen Ort ersetzt das Original", sorted(os.listdir(at("00 Eingang"))) == ["geheim.pdf", "gesperrt.pdf", "kaputt.pdf", "schief mit Text.pdf"]
       and os.path.exists(at("zum löschen", "schief mit Text.pdf")) and "Versicherung" in text_of(made["schief mit Text.pdf"]))

    # Digitale Seiten drehen, trennen und einzeln ablegen
    x, y = e["pages"]
    send("api/op", op="rotate", pages=[y], degrees=90)
    s = send("api/op", op="split", doc=e["id"], index=1).json()
    second = next(d for d in s["docs"] if d["pages"] == [y])
    ok("Gedreht zählt als geändert", not second["untouched"] and s["pages"][y]["w"] > s["pages"][y]["h"])
    send("api/file", doc=e["id"], name="Teil 1", folder="00 Eingang")
    wait("Teil 1", lambda s: len(s["docs"]) == 1)
    ok("Original bleibt, solange ein Teil offen ist", os.path.exists(made["gesperrt.pdf"]))
    send("api/file", doc=second["id"], name="Teil 2", folder="00 Eingang")
    s = wait("Teil 2", lambda s: not s["docs"] or s["docs"][0]["error"])
    info = subprocess.run(["pdfinfo", at("00 Eingang", "Teil 2.pdf")], capture_output=True, text=True).stdout
    ok("Digitale Seite gedreht, Text und Vektoren erhalten", "Page rot: 90" in " ".join(info.split()) and "Seite zwei" in text_of(at("00 Eingang", "Teil 2.pdf"))
       and len(subprocess.run(["pdfimages", "-list", at("00 Eingang", "Teil 2.pdf")], capture_output=True, text=True).stdout.splitlines()) == 2)
    ok("Erst jetzt ist das Original weg", not os.path.exists(made["gesperrt.pdf"]) and os.path.exists(at("zum löschen", "gesperrt.pdf")))

    # Überspringen, behalten, und eine Datei, die sich unterwegs ändert
    pg.write_pdf([(f"{plain}-gerade.jpg", (2480, 3480))], at("00 Eingang", "nochmals.pdf"), 300)
    before = sha(at("00 Eingang", "nochmals.pdf"))
    send("api/inbox/open", names=["nochmals.pdf"])
    s = wait("offen", lambda s: s["docs"] and not s["loading"])
    p = s["docs"][0]["pages"][0]
    ok("Scan ohne Text: hergerichtet ist vorgewählt", s["pages"][p]["both"] == "scan" and not s["pages"][p]["orig"] and not s["docs"][0]["untouched"])
    s = send("api/op", op="version", pages=[p], orig=True).json()
    ok("Umschalten auf das Original", s["docs"][0]["untouched"] and s["pages"][p]["orig"])
    seen = H.get(U + f"api/page/{p}.jpg" + B)
    ok("Das Original ist auch zu sehen", seen.ok and Image.open(BytesIO(seen.content)).size == (s["pages"][p]["w"], s["pages"][p]["h"]))
    w = H.get(U + f"api/page/{p}/words" + B).json()
    ok("Das Original hat keine Wörter", w == {"ready": True, "words": []})
    send("api/op", op="version", pages=[p], orig=False)
    wait("hergerichtet", idle)
    w = H.get(U + f"api/page/{p}/words" + B).json()
    at_ = next((x for x in w["words"] if x[4].startswith("Stadtwerke")), None)
    ok("Hergerichtet lassen sich Wörter antippen: " + str(at_), at_ and .05 < at_[0] < .3 and at_[1] < .2 and at_[2] > at_[0] and at_[3] > at_[1])
    send("api/op", op="close", doc=s["docs"][0]["id"])
    ok("Überspringen ändert nichts", not get_()["docs"] and sha(at("00 Eingang", "nochmals.pdf")) == before)
    send("api/inbox/open", names=["Teil 1.pdf"])
    s = wait("offen", lambda s: s["docs"] and not s["loading"])
    with open(at("00 Eingang", "Teil 1.pdf"), "ab") as f:
        f.write(b"\n% neu")
    send("api/file", doc=s["docs"][0]["id"], name="Anders", folder="00 Eingang")
    s = wait("geändert", lambda s: not s["docs"] or s["docs"][0]["error"])
    ok("Inzwischen geänderte Datei wird nicht angefasst", "inzwischen geändert" in s["docs"][0]["error"] and os.path.exists(at("00 Eingang", "Teil 1.pdf")))
    send("api/op", op="discard")

    # Erledigtes, Löschen und Zurückholen
    done = get_()["done"]
    ok("Erledigtes ist vermerkt: " + ", ".join(x["from"] for x in done), {"Dokument_4711.pdf", "scan0001.pdf", "gesperrt.pdf"} <= {x["from"] for x in done}
       and next(x for x in done if x["from"] == "scan0001.pdf")["name"] == "2026-11-03 Stadtwerke Beispiel Brief.pdf")
    send("api/inbox/open", names=["nochmals.pdf"])
    wait("offen", lambda s: s["docs"] and not s["loading"])
    s = send("api/inbox/delete", name="nochmals.pdf").json()
    last = s["done"][-1]
    ok("Gelöscht heisst weggelegt", not s["docs"] and last["deleted"] and not os.path.exists(at("00 Eingang", "nochmals.pdf")) and sha(at("zum löschen", "nochmals.pdf")) == before)
    ok("Zweimal löschen geht nicht", send("api/inbox/delete", name="nochmals.pdf").status_code == 409)
    s = send("api/inbox/restore", n=last["n"]).json()
    ok("Zurückgeholt", sha(at("00 Eingang", "nochmals.pdf")) == before and all(x["n"] != last["n"] for x in s["done"]))
    ok("Nur aus dem Eingang löschen", send("api/inbox/delete", name="../01 Dokumente/x.pdf").status_code == 400)

    # Ein gerader Scan mit Text bleibt, wie er ist. Umschalten geht trotzdem, und die Wahl zählt.
    subprocess.run(["tesseract", f"{plain}-gerade.jpg", at("00 Eingang", "gerade"), "-l", "deu", "--dpi", "300", "pdf"], capture_output=True)
    shutil.copy(at("01 Dokumente", "Steuern", "2026-11-03 Stadtwerke Beispiel Brief.pdf"), at("00 Eingang", "eigenes.pdf"))
    send("api/inbox/open", names=["gerade.pdf", "eigenes.pdf"])
    s = wait("gerade", lambda s: len(s["docs"]) == 2 and ready(s))
    ok("Gerade und mit Text, oder von dieser App: Original vorgewählt", all(d["untouched"] and d["hint"]["sender"] == "Stadtwerke Beispiel" for d in s["docs"]))
    d = s["docs"][0]
    p = d["pages"][0]
    w = H.get(U + f"api/page/{p}/words" + B).json()["words"]
    ok("Wörter im Original", any(x[4] == "Versicherung" for x in w))
    one = next(x for x in w if x[4] == "Versicherung")
    send("api/op", op="rotate", pages=[p], degrees=90)
    two = next(x for x in H.get(U + f"api/page/{p}/words" + B).json()["words"] if x[4] == "Versicherung")
    ok("Wörter drehen mit", abs(two[1] - one[0]) < .01 and abs(two[2] - (1 - one[1])) < .01)
    send("api/op", op="rotate", pages=[p], degrees=270)
    s = send("api/op", op="version", pages=[p], orig=False).json()
    ok("Herrichten erst auf Wunsch", s["pages"][p]["ocr"] in ("wait", "run"))
    s = wait("nachgeholt", idle)
    ok("Jetzt hergerichtet", not s["docs"][0]["untouched"] and s["pages"][p]["tidy"] and s["pages"][p]["crop"])
    first = sha(at("00 Eingang", "gerade.pdf"))
    send("api/op", op="version", pages=[p], orig=True)
    send("api/file", doc=d["id"], name="Gerade abgelegt", folder="01 Dokumente/Steuern")
    wait("abgelegt", lambda s: len(s["docs"]) == 1)
    ok("Gewähltes Original ist Byte für Byte das Original", sha(at("01 Dokumente", "Steuern", "Gerade abgelegt.pdf")) == first)
    send("api/op", op="discard")
    ok("Keine Reste", os.listdir(os.path.join(data, "session-eingang")) in ([], ["state.json"]))


def two_passes():
    fronts = [letter([f"Vorderseite Blatt {n}"] + BODY) for n in "ABC"]
    backs = [letter([f"Rückseite Blatt {n}"] + BODY, upside_down=True) for n in "CBA"]

    def go(side, queue, jam=None):
        scanner.adf, scanner.queue, scanner.jam_after = "ScannerAdfLoaded", queue, jam
        r = post("api/scan", source="feeder", duplex=True, color=True, side=side)
        return until(side, lambda s: not s["scan"]["running"]) if r.ok else r

    ok("Rückseiten ohne Vorderseiten abgelehnt", go("back", backs).status_code == 409)
    s = go("front", fronts)
    ok("Einseitig verlangt, trotz Beidseitig", "<scan:Duplex>false" in scanner.requests[-1] and "<pwg:Height>3600<" in scanner.requests[-1])
    F = s["docs"][0]["pages"]
    ok("Wartet auf die Rückseiten", s["pair"]["phase"] == "wait" and s["pair"]["fronts"] == 3)
    s = go("back", backs[:2])
    ok("Ein Blatt zu wenig: nichts vermischt", [len(d["pages"]) for d in s["docs"]] == [3, 2] and "geht nicht auf" in s["scan"]["error"])
    s = go("back", backs, jam=1)
    ok("Papierstau: nochmals möglich", s["pair"]["phase"] == "wait" and s["docs"][0]["pages"] == F and "Papierstau" in s["scan"]["error"])
    post("api/op", op="split", doc=s["docs"][0]["id"], index=2)
    s = go("back", backs)
    got = [d["pages"] for d in s["docs"]]
    ok("Einsortiert, auch in schon getrennte Briefe", [len(x) for x in got] == [4, 2] and [got[0][0], got[0][2], got[1][0]] == F)
    s = post("api/op", op="pair_flip").json()
    flipped = [d["pages"] for d in s["docs"]]
    ok("Umkehren vertauscht die Rückseiten", flipped == [[F[0], got[1][1], F[1], got[0][3]], [F[2], got[0][1]]])
    post("api/op", op="pair_flip")
    s = until("fertig", idle)
    ok("Zurückgekehrt", [d["pages"] for d in s["docs"]] == got)
    s = post("api/op", op="merge", doc=s["docs"][1]["id"]).json()
    ok("Gemerkt ist die Reihenfolge Blatt für Blatt", not s["misplaced"]["all"])
    post("api/file", doc=s["docs"][0]["id"], name="Zwei Durchgänge", folder="00 Eingang")
    until("abgelegt", lambda s: not s["docs"] or s["docs"][0]["error"])
    txt = text_of(os.path.join(share, "Dokumente", "00 Eingang", "Zwei Durchgänge.pdf"))
    order = re.findall(r"(Vorder|Rück)seite Blatt (\w)", txt)
    ok("Reihenfolge im PDF: " + str(order), order == [(x, n) for n in "ABC" for x in ("Vorder", "Rück")])
    post("api/op", op="discard")
    s = go("front", fronts, jam=1)
    ok("Stau bei den Vorderseiten beendet den Ablauf", s["pair"] is None and len(s["pages"]) == 1)
    post("api/op", op="discard")
    go("front", fronts)
    s = post("api/op", op="pair_end").json()
    ok("Ohne Rückseiten weiter", s["pair"] is None and len(s["docs"][0]["pages"]) == 3)
    post("api/op", op="discard")


def suggestions():
    """Die Regeln für Vorschläge, ohne Scanner und NAS."""
    import suggest
    names = suggest.Names([("V/Kasse", "2024-01-02 KVB Vorsorgeausweis.pdf"), ("V/Kasse", "2025-01-02 KVB Vorsorgeausweis.pdf"),
                           ("S/Steuern 2025", "2025-06-10 Film Beispielstadt Rechnung.pdf"), ("S/Steuern 2026", "2026-02-01 Kaufhaus Lohnausweis.pdf"),
                           ("S/Steuern 2025", "2024-06-10 Film Beispielstadt Rechnung.pdf"), ("W/Talweg 5", "2026-01-01 Lüthy Rechnung.pdf"),
                           ("W/Bergstrasse 9", "2024-01-01 Lüthy Rechnung.pdf"), ("W", "Anna QR Rechnung.pdf")])
    to = "Frau\nAnna Beispiel\nTalweg 5\n6000 Luzern\nSehr geehrte Frau Beispiel\n"
    go = lambda t, d="", mem=(): suggest.suggest(names, t, d, mem)  # noqa: E731
    h = go("LUETHY AG\nwww.luethy.ch\n" + to + "Rechnung\nFreundliche Grüsse\nLüthy AG")
    ok("Umlaute egal, Adresse entscheidet den Ordner", (h["sender"], h["folders"][0], h["kinds"][0]) == ("Lüthy", "W/Talweg 5", "Rechnung"))
    other = suggest.Names([("Steuern 2024/Versicherung", "2024-12-01 Muster Steuerbescheinigung.pdf"), ("Steuern 2024/Versicherung", "2024-12-02 Muster Police.pdf"),
                           ("Vorsorge/Muster", "2025-05-01 Muster Antrag.pdf")])
    h = suggest.suggest(other, "Muster Versicherung AG\nwww.muster.ch\nVersicherung\n" + to + "Police\nMuster Versicherung AG", "2026-12-11")
    ok("Steuerordner eines anderen Jahres kommt zuletzt", h["folders"][0] == "Vorsorge/Muster")
    fund = "Vorsorgestiftung Film und Ton\nwww.kvb-stiftung.ch\n" + to + "Vorsorgeausweis"
    ok("«Film» allein ist kein Absender", go("Stiftung Film und Ton\n" + to)["sender"] != "Film")
    mem = [suggest.learn("2024-01-02 KVB Vorsorgeausweis.pdf", "Mail info@traeger.ch\nCHE-123.456.789 MWST")]
    h = go("Ihre Kasse\nCHE-123.456.789\n" + to, mem=mem)
    ok("An der Firmennummer erkannt", (h["sender"], h["folders"]) == ("KVB", ["V/Kasse"]))
    ok("An der Web-Adresse erkannt", go(fund)["sender"] == "KVB")
    h = go("Film Beispielstadt\nwww.filmbeispielstadt.ch\n" + to + "Rechnung", "2026-06-01")
    ok("Jahresordner passt zum Briefdatum", h["folders"][0] == "S/Steuern 2026")
    ok("Neuer Absender aus dem Briefkopf", go("Velos Muster GmbH\n" + to)["sender"] == "Velos Muster")
    ok("Nie man selbst", go(to + "Hallo")["sender"] is None and go("")["sender"] is None)


def main():
    suggestions()
    srv = launch("0")
    ok("Ohne Home Assistant kein Zugriff", H.get(U + "api/state").status_code == 403)
    srv.terminate(); srv.wait()
    srv = launch()
    try:
        r = post("api/scan", source="feeder", duplex=True, color=True)
        ok("Scan startet", r.status_code == 200)
        ok("Zweiter Scan gleichzeitig wird abgelehnt", post("api/scan", source="feeder").status_code == 409)
        s = until("Scan und Texterkennung", lambda s: idle(s) and s["pages"])
        ok("Auftrag verlangt Duplex aus dem Einzug", "<scan:Duplex>true" in scanner.requests[0] and "Feeder" in scanner.requests[0])
        ok("Ganze Breite statt A4 verlangt", "<pwg:Width>2550<" in scanner.requests[0] and "<pwg:Height>3510<" in scanner.requests[0])
        d = s["docs"][0]; a, b, c, e = d["pages"]
        ok("Vier Seiten in einem Brief", len(s["docs"]) == 1 and len(d["pages"]) == 4)
        ok("Nur die leere Rückseite ist markiert", [s["pages"][p]["blank"] for p in d["pages"]] == [False, False, False, True])
        P = s["pages"]
        ok("Kopfstehende Seite wurde gedreht", P[b]["geo"]["turn"] == 180 and P[a]["geo"]["turn"] == 0)
        ok("Gerade gerückt: %s, %s" % (P[a]["geo"]["angle"], P[b]["geo"]["angle"]),
           abs(P[a]["geo"]["angle"] - .8) < .1 and abs(P[b]["geo"]["angle"] + 1.1) < .1)
        ok("Alle genau A4: " + str([(P[x]["w"], P[x]["h"], P[x]["geo"]) for x in d["pages"] if P[x]["w"] != 2480 or P[x]["h"] != 3508]), all((P[x]["w"], P[x]["h"]) == (2480, 3508) for x in d["pages"]))
        ok("Briefdatum steht vor Geburtsdatum: " + str(d["dates"]), d["dates"][0] == "2026-12-03")

        s = post("api/op", op="delete", pages=[e]).json()
        ok("Leere Seite gelöscht, zurückholbar", s["trash"] == [e] and len(s["docs"][0]["pages"]) == 3)
        s = post("api/op", op="restore", pages=[e]).json()
        ok("Zurückgeholt am alten Platz", s["docs"][0]["pages"] == [a, b, c, e])
        post("api/op", op="delete", pages=[e])
        s = post("api/op", op="split", doc=d["id"], index=2).json()
        ok("Geteilt in zwei Briefe", [x["pages"] for x in s["docs"]] == [[a, b], [c]])
        d2 = s["docs"][1]
        s = post("api/op", op="move", pages=[c], doc=d["id"], index=0).json()
        ok("Verschoben, leerer Brief verschwindet", [x["pages"] for x in s["docs"]] == [[c, a, b]])
        s = post("api/op", op="split", doc=d["id"], index=1).json()
        s = post("api/op", op="merge", doc=s["docs"][1]["id"]).json()
        ok("Wieder verbunden", [x["pages"] for x in s["docs"]] == [[c, a, b]])
        post("api/op", op="split", doc=d["id"], index=1)
        s = post("api/op", op="extract", pages=[b, c]).json()
        ok("Mehrere in einen neuen Brief, in Reihenfolge", [x["pages"] for x in s["docs"]] == [[c, b], [a]])
        s = post("api/op", op="move", pages=[c, b], doc=s["docs"][1]["id"]).json()
        ok("Mehrere ans Ende verschoben", [x["pages"] for x in s["docs"]] == [[a, c, b]])
        s = post("api/op", op="delete", pages=[a, b]).json()
        s = post("api/op", op="restore", pages=[a, b]).json()
        ok("Mehrere gelöscht und zurückgeholt", [x["pages"] for x in s["docs"]] == [[a, c, b]])
        s = post("api/op", op="extract", pages=[c]).json()
        before = [x["pages"] for x in s["docs"]]
        post("api/op", op="delete", pages=[a, b, c])
        s = post("api/op", op="restore", pages=[a, b, c]).json()
        ok("Alles gelöscht und in gleicher Ordnung zurück", [x["pages"] for x in s["docs"]] == before)
        post("api/op", op="delete", pages=[c])
        s = post("api/op", op="restore", pages=[c]).json()
        one = next(x["id"] for x in s["docs"] if x["pages"] == [c])
        post("api/op", op="move", pages=[a, b], doc=next(x["id"] for x in s["docs"] if a in x["pages"]))
        s = post("api/op", op="rotate", pages=[c, a], degrees=90).json()
        ok("Zwei Seiten von Hand gedreht", all(s["pages"][x]["w"] > s["pages"][x]["h"] for x in (a, c)))
        s = until("Fertig gedreht", idle)
        ok("Gedreht bleibt gedreht: " + str([(s["pages"][x]["w"], s["pages"][x]["geo"]) for x in (a, c)]), all(s["pages"][x]["w"] == 3508 and s["pages"][x]["geo"]["turn"] == 90 for x in (a, c)))
        post("api/op", op="rotate", pages=[c, a], degrees=270)
        post("api/op", op="adjust", page=c, geo={"angle": 1.5, "crop": [.1, .1, .9, .5]}, clean=False)
        s = until("Zugeschnitten", idle)
        ok("Von Hand zugeschnitten: %d x %d" % (s["pages"][c]["w"], s["pages"][c]["h"]), (s["pages"][c]["w"], s["pages"][c]["h"]) == (2040, 1404))
        ok("Unsinniger Ausschnitt abgelehnt", post("api/op", op="adjust", page=c, geo={"angle": 0, "crop": [.5, .5, .4, .9]}).status_code == 409)
        post("api/op", op="adjust", page=c, geo=None, clean=True)
        s = until("Wieder automatisch", idle)
        ok("Zurück auf automatisch", (s["pages"][c]["w"], s["pages"][c]["h"]) == (2480, 3508))

        srv.kill(); srv.wait(); srv = launch()
        s = until("Neustart", idle)
        ok("Stapel überlebt einen Absturz", sorted(x["pages"] for x in s["docs"]) == sorted([[c], [a, b]]))

        ok("Ordner ohne Systemordner", H.get(U + "api/folders").json()["folders"] == ["00 Eingang", "01 Dokumente"])
        ok("Unterordner", H.get(U + "api/folders", params={"path": "01 Dokumente"}).json()["folders"] == ["Backup", "Steuern", "Versicherung"])
        ok("Kein Ausbruch aus dem Ordner", H.get(U + "api/folders", params={"path": "../.."}).status_code == 409)
        x, y = (next(q["id"] for q in s["docs"] if q["pages"] == w) for w in ([c], [a, b]))
        s = until("Vorschlag", lambda s: idle(s) and all(d["hint"] for d in s["docs"]))
        h = next(d["hint"] for d in s["docs"] if d["id"] == x)
        ok("Vorschlag aus den Dateinamen: " + str(h), h["sender"] == "Stadtwerke Beispiel" and h["folders"] == ["01 Dokumente/Steuern"])
        made = post("api/folders", parent="01 Dokumente/Steuern", name="  Jahr 2027. ")
        ok("Neuer Ordner", made.json() == {"path": "01 Dokumente/Steuern/Jahr 2027"}
           and os.path.isdir(os.path.join(share, "Dokumente", "01 Dokumente", "Steuern", "Jahr 2027")))
        ok("Gleicher Name in anderer Schreibweise abgelehnt", "schon" in post("api/folders", parent="01 Dokumente/Steuern", name="jahr 2027").json()["error"])
        ok("Ungültige Ordnernamen abgelehnt", all(post("api/folders", parent="", name=x).status_code >= 400 for x in ("a/b", "..", " ", "CON", "x?")))
        ok("Kein Ausbruch aus dem Ordner", post("api/folders", parent="../..", name="x").status_code >= 400)
        ok("Verbotene Zeichen abgelehnt", post("api/file", doc=x, name="a/b", folder="00 Eingang").status_code == 409)

        base = os.path.join(share, "Dokumente", "01 Dokumente", "Versicherung")
        first = "2026-12-03 Muster Versicherung Prämie"
        post("api/file", doc=y, name=first, folder="01 Dokumente/Versicherung")
        s = until("Ablegen", lambda s: len(s["docs"]) == 1 or any(q["error"] for q in s["docs"]))
        path = os.path.join(base, first + ".pdf")
        ok("PDF liegt auf dem NAS", os.path.exists(path))
        if len(s["docs"]) == 2:
            print("   ", [q["error"] for q in s["docs"]])
        txt = text_of(path)
        ok("Zwei Seiten, durchsuchbar, auch die gedrehte", txt.count("\f") == 2 and "Anpassung Ihrer Versicherung" in txt and "Seite zwei" in txt)
        ok("Umlaute stimmen", "bestätigen" in txt and "nächsten" in txt)
        ok("Dateigrösse sinnvoll: %d KB" % (os.path.getsize(path) // 1024), 20_000 < os.path.getsize(path) < 3_000_000)

        before = open(path, "rb").read()
        post("api/file", doc=x, name=first, folder="01 Dokumente/Versicherung")
        s = until("Namenskonflikt", lambda s: s["docs"] and s["docs"][0]["error"])
        ok("Gleicher Name: nichts überschrieben, Vorschlag: " + str(s["docs"][0]["suggest"]),
           open(path, "rb").read() == before and s["docs"][0]["suggest"] == first + " (2)")
        post("api/file", doc=x, name="Test", folder="gibt es nicht")
        s = until("Falscher Ordner", lambda s: s["docs"] and s["docs"][0]["error"] and not s["docs"][0]["filing"])
        ok("Fehlender Ordner: " + s["docs"][0]["error"], len(s["docs"]) == 1)
        post("api/file", doc=x, name="2026-11-15 Stadtwerke Rechnung", folder="00 Eingang")
        s = until("Zweites Ablegen", lambda s: not s["docs"])
        ok("Zusammenfassung zeigt beide", [f["pages"] for f in s["filed"]] == [2, 1])
        left = [f for f in os.listdir(os.path.join(data, "session")) if f != "state.json"]
        ok("Verlauf, neuster zuerst", [f["name"][:10] for f in s["history"]] == ["2026-11-15", first[:10]] and s["history"][0]["bytes"] > 20_000)
        ok("Auf dem Pi bleibt nichts liegen", left == [])
        ok("Zuletzt benutzte Ordner gemerkt", s["recent"] == ["00 Eingang", "01 Dokumente/Versicherung"])

        about, info = H.get(U + "api/scanner").json(), H.get(U + "api/system").json()
        import escl
        try:
            escl.Scanner("https://127.0.0.1:9").status()
            off = False
        except escl.ScannerOffline:
            off = True
        ok("An und aus werden unterschieden", about["online"] is True and off)
        ok("Scanner nennt seinen Namen", (about["name"], about["capacity"]) == ("Muster XP-7100", 30))
        ok("Angaben zu Ablage und Gelerntem", info["nas"]["ok"] and info["learned"]["files"] >= 3)
        ok("Nur die eigenen Dateien der Oberfläche", H.get(U + "static/app.js").ok and H.get(U + "static/archivo-LICENSE.txt").status_code == 404)
        ok("Leerer Einzug wird gemeldet", post("api/scan", source="feeder").json().get("error") == "Im Einzug liegt kein Papier.")
        scanner.adf, scanner.slow = "ScannerAdfLoaded", 1
        post("api/scan", source="feeder", duplex=True)
        until("Erste Seite", lambda s: s["pages"])
        t = time.time()
        s = post("api/scan/cancel").json()
        ok("Abbrechen ist sofort zu sehen", s["scan"]["cancelling"] and time.time() - t < .5)
        s = until("Abgebrochen", lambda s: not s["scan"]["running"])
        ok("Fertig erst, wenn der Scanner steht (%.1f s)" % (time.time() - t), time.time() - t > 2 and s["scan"]["notice"] and not s["scan"]["error"])
        ok("Bisherige Seiten bleiben: %d" % len(s["pages"]), 1 <= len(s["pages"]) < 4)
        until("Ruhe", idle)
        post("api/op", op="discard")
        scanner.adf, scanner.slow = "ScannerAdfLoaded", 0
        english = ["Example Company Ltd", "", "Dear Mr Sample", "", "Thank you for your letter. We are happy to confirm",
                   "that the contract is valid and that you will receive", "the invoice for the next year by the end of this month.",
                   "Please do not hesitate to contact us with any questions.", "Yours sincerely"]
        scanner.queue = [receipt(), letter(english)]
        post("api/scan", source="platen")
        s = until("Beleg", lambda s: idle(s) and len(s["pages"]) == 2)
        q = s["pages"][s["docs"][0]["pages"][0]]
        ok("Beleg zugeschnitten: %d x %d, %.2f Grad" % (q["w"], q["h"], q["geo"]["angle"]),
           abs(q["w"] - 900) < 30 and abs(q["h"] - 1500) < 30 and abs(q["geo"]["angle"] - 2) < .15)
        post("api/file", doc=s["docs"][0]["id"], name="Beleg und Brief", folder="00 Eingang")
        until("Beleg abgelegt", lambda s: not s["docs"])
        txt = text_of(os.path.join(share, "OneDrive" if os.path.exists(os.path.join(share, "OneDrive")) else "Dokumente", "00 Eingang", "Beleg und Brief.pdf"))
        ok("Englischer Brief auf Englisch erkannt", "contract is valid" in txt and "Yours sincerely" in txt and "Gipfeli" in txt)
        scanner.adf, scanner.jam_after = "ScannerAdfLoaded", 2
        post("api/scan", source="feeder", duplex=False, color=False)
        s = until("Papierstau", lambda s: not s["scan"]["running"])
        ok("Papierstau: Seiten bleiben, Hinweis kommt", len(s["pages"]) == 2 and "Papierstau" in (s["scan"]["error"] or ""))
        post("api/op", op="discard")
        ok("Verwerfen räumt auf", not get()["pages"])

        # Unten angeschnittener Text
        scanner.adf, scanner.jam_after, scanner.queue = "ScannerAdfLoaded", None, [letter(BODY), letter(BODY + [""] * 35 + ["Muster Genossenschaft, Postfach, Telefon 041 000 00 00"])]
        post("api/scan", source="feeder", duplex=True)
        s = until("Anschnitt", idle)
        ok("Angeschnittene Fusszeile erkannt", [s["pages"][x]["cut"] for x in s["docs"][0]["pages"]] == [False, True])
        post("api/op", op="discard")

        # Farbe erkennen und umschalten
        kinds = ["none", "fringe", "signature", "stamp", "paper"]
        scanner.adf, scanner.queue = "ScannerAdfLoaded", [coloured(x) for x in kinds]
        post("api/scan", source="feeder", duplex=True)
        s = until("Farbe", idle)
        P = s["docs"][0]["pages"]
        ok("Immer farbig gescannt", "RGB24" in scanner.requests[-1])
        ok("Farbe erkannt: " + str({k: s["pages"][x]["grey"] for k, x in zip(kinds, P)}), [s["pages"][x]["grey"] for x in P] == [True, True, False, False, False])
        before = s["pages"][P[2]]["v"]
        s = post("api/op", op="grey", pages=[P[2]], grey=True).json()
        ok("Umschalten ohne neue Texterkennung", s["pages"][P[2]]["grey"] and s["pages"][P[2]]["ocr"] == "done" and s["pages"][P[2]]["v"] != before)
        post("api/op", op="grey", pages=[P[0]], grey=False)
        post("api/op", op="rotate", pages=[P[2]], degrees=180)
        post("api/op", op="rotate", pages=[P[2]], degrees=180)
        s = until("gedreht", idle)
        ok("Gewähltes bleibt beim Drehen", s["pages"][P[2]]["grey"])
        post("api/file", doc=s["docs"][0]["id"], name="Farbprobe", folder="00 Eingang")
        until("abgelegt", lambda s: not s["docs"] or s["docs"][0]["error"])
        pdf = os.path.join(share, "Dokumente", "00 Eingang", "Farbprobe.pdf")
        rows = [x.split() for x in subprocess.run(["pdfimages", "-list", pdf], capture_output=True, text=True).stdout.splitlines()[2:]]
        ok("PDF enthält die gewählte Fassung", [x[5] for x in rows] == ["rgb", "gray", "gray", "rgb", "rgb"] and {x[8] for x in rows} == {"jpeg"})
        ok("Text auf allen Seiten, PDF fehlerfrei", text_of(pdf).count("Versicherung auf den") == 15
           and subprocess.run(["qpdf", "--check", pdf], capture_output=True).returncode == 0)
        box = subprocess.run(["pdftotext", "-bbox", "-l", "1", pdf, "-"], capture_output=True, text=True).stdout
        x, y = map(float, re.search(r'xMin="([\d.]+)" yMin="([\d.]+)"[^>]*>Sehr<', box).groups())
        ok(f"Text liegt über dem Bild ({x:.0f}, {y:.0f})", abs(x - 260 * .24) < 6 and abs(y - 300 * .24) < 8)
        post("api/op", op="discard")

        # Querformat mit kleiner Schrift, in beiden Richtungen eingelegt
        scanner.adf, scanner.queue = "ScannerAdfLoaded", [table(90), table(270)]
        post("api/scan", source="feeder", duplex=True)
        s = until("Querformat", idle)
        pages = [s["pages"][x] for x in s["docs"][0]["pages"]]
        ok("Querformat richtig gedreht", [(x["geo"]["turn"], x["w"] > x["h"]) for x in pages] == [(90, True), (270, True)])
        post("api/op", op="discard")

        # Zwei Durchgänge: Der Stapel kommt umgekehrt und kopfüber wieder in den Einzug.
        two_passes()
        the_order()
        the_inbox()
    finally:
        srv.terminate()
    print("Fehler:", ok.bad)
    return ok.bad


if __name__ == "__main__":
    result = main()
    sys.stdout.flush()
    os._exit(bool(result))  # Das simulierte NAS lässt sich nicht sauber beenden.
