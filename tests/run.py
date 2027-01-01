"""Startet die App mit simuliertem Scanner und NAS und prüft den ganzen Ablauf."""
import json
import os
import re
import subprocess
import sys
import tempfile
import time

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, "..", "scan", "app")
sys.path[:0] = [HERE, APP]
from fakes import FakeScanner, fake_nas  # noqa: E402

NASPORT, SCANPORT, PORT = 445, 9101, 9100
tmp = tempfile.mkdtemp()
data, share = os.path.join(tmp, "data"), os.path.join(tmp, "nas")
os.makedirs(data)
json.dump({"scanner_url": f"http://127.0.0.1:{SCANPORT}", "nas_host": "127.0.0.1", "nas_share": "privat",
           "nas_path": "Dokumente", "nas_user": "scan", "nas_password": "geheim", "default_folder": "00 Eingang",
           "ocr_languages": "deu+eng", "dpi": "300", "jpeg_quality": 75}, open(os.path.join(data, "options.json"), "w"))
fake_nas(share, NASPORT)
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
idle = lambda s: not s["scan"]["running"] and all(p["ocr"] in ("done", "failed") for p in s["pages"].values())  # noqa: E731


def text_of(path):
    out = subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True, text=True).stdout
    return re.sub(" +", " ", out)


def main():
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
        d = s["docs"][0]; a, b, c, e = d["pages"]
        ok("Vier Seiten in einem Brief", len(s["docs"]) == 1 and len(d["pages"]) == 4)
        ok("Nur die leere Rückseite ist markiert", [s["pages"][p]["blank"] for p in d["pages"]] == [False, False, False, True])
        ok("Kopfstehende Seite wurde gedreht", s["pages"][b]["v"] == 1 and s["pages"][a]["v"] == 0)
        ok("Briefdatum steht vor Geburtsdatum: " + str(d["dates"]), d["dates"][0] == "2026-12-03")

        s = post("api/op", op="delete", pages=[e]).json()
        ok("Leere Seite gelöscht, zurückholbar", s["trash"] == [e] and len(s["docs"][0]["pages"]) == 3)
        s = post("api/op", op="restore", page=e).json()
        ok("Zurückgeholt am alten Platz", s["docs"][0]["pages"] == [a, b, c, e])
        post("api/op", op="delete", pages=[e])
        s = post("api/op", op="split", doc=d["id"], index=2).json()
        ok("Geteilt in zwei Briefe", [x["pages"] for x in s["docs"]] == [[a, b], [c]])
        d2 = s["docs"][1]
        s = post("api/op", op="move", page=c, doc=d["id"], index=0).json()
        ok("Verschoben, leerer Brief verschwindet", [x["pages"] for x in s["docs"]] == [[c, a, b]])
        s = post("api/op", op="split", doc=d["id"], index=1).json()
        s = post("api/op", op="merge", doc=s["docs"][1]["id"]).json()
        ok("Wieder verbunden", [x["pages"] for x in s["docs"]] == [[c, a, b]])
        post("api/op", op="split", doc=d["id"], index=1)
        s = post("api/op", op="rotate", page=c, degrees=90).json()
        ok("Von Hand gedreht", s["pages"][c]["w"] > s["pages"][c]["h"])
        post("api/op", op="rotate", page=c, degrees=270)

        srv.kill(); srv.wait(); srv = launch()
        s = until("Neustart", idle)
        ok("Stapel überlebt einen Absturz", [x["pages"] for x in s["docs"]] == [[c], [a, b]])

        ok("Ordner ohne Systemordner", H.get(U + "api/folders").json()["folders"] == ["00 Eingang", "01 Dokumente"])
        ok("Unterordner", H.get(U + "api/folders", params={"path": "01 Dokumente"}).json()["folders"] == ["Steuern", "Versicherung"])
        ok("Kein Ausbruch aus dem Ordner", H.get(U + "api/folders", params={"path": "../.."}).status_code == 409)
        x, y = s["docs"][0]["id"], s["docs"][1]["id"]
        ok("Verbotene Zeichen abgelehnt", post("api/file", doc=x, name="a/b", folder="00 Eingang").status_code == 409)

        base = os.path.join(share, "Dokumente", "01 Dokumente", "Versicherung")
        first = "2026-12-03 Muster Versicherung Prämie"
        post("api/file", doc=y, name=first, folder="01 Dokumente/Versicherung")
        s = until("Ablegen", lambda s: len(s["docs"]) == 1 or s["docs"][1]["error"])
        path = os.path.join(base, first + ".pdf")
        ok("PDF liegt auf dem NAS", os.path.exists(path))
        if len(s["docs"]) == 2:
            print("   ", s["docs"][1]["error"])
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
        ok("Auf dem Pi bleibt nichts liegen", left == [])
        ok("Zuletzt benutzte Ordner gemerkt", s["recent"] == ["00 Eingang", "01 Dokumente/Versicherung"])

        ok("Leerer Einzug wird gemeldet", post("api/scan", source="feeder").json().get("error") == "Im Einzug liegt kein Papier.")
        scanner.adf, scanner.jam_after = "ScannerAdfLoaded", 2
        post("api/scan", source="feeder", duplex=False, color=False)
        s = until("Papierstau", lambda s: not s["scan"]["running"])
        ok("Papierstau: Seiten bleiben, Hinweis kommt", len(s["pages"]) == 2 and "Papierstau" in (s["scan"]["error"] or ""))
        post("api/op", op="discard")
        ok("Verwerfen räumt auf", not get()["pages"])
    finally:
        srv.terminate()
    print("Fehler:", ok.bad)
    return ok.bad


if __name__ == "__main__":
    sys.exit(bool(main()))
