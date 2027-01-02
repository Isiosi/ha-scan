"""Scan-App für Home Assistant: Webserver, Stapelverwaltung und Hintergrundarbeiten."""
import json
import logging
import os
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone

from flask import Flask, abort, jsonify, request, send_file, send_from_directory

import geometry
import pages as pg
import suggest
from escl import Scanner, ScannerError, ScannerOffline
from nas import NameTaken, Nas, NasError, clean_name, split_folder

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("scan")
# Das SMB-Paket protokolliert sonst jede Anfrage samt Dateinamen.
for noisy in ("smbprotocol", "spnego"):
    logging.getLogger(noisy).setLevel(logging.WARNING)

DATA = os.environ.get("SCAN_DATA", "/data")
DEV = os.environ.get("SCAN_DEV") == "1"
INGRESS_IP = "172.30.32.2"  # Nur Home Assistant selbst darf die App ansprechen.
SESSION = os.path.join(DATA, "session")
STATE = os.path.join(SESSION, "state.json")
RECENT = os.path.join(DATA, "recent.json")
HISTORY = os.path.join(DATA, "history.json")
LEARNED = os.path.join(DATA, "learned.json")
BLANK_INK = 0.0006
COLOURED = 0.00012  # Ab diesem Anteil gilt eine Seite als farbig. Schon ein kleiner Stempel genügt.

with open(os.path.join(DATA, "options.json"), encoding="utf-8") as f:
    OPT = json.load(f)
DPI = int(OPT.get("dpi") or 300)
QUALITY = int(OPT.get("jpeg_quality") or 75)
LANGS = OPT.get("ocr_languages") or "auto"
STRAIGHTEN = bool(OPT.get("straighten", True))
CLEAN = bool(OPT.get("whiten", True))
LEARN_FROM = (OPT.get("learn_from") or "").strip("/ ")

scanner = Scanner(OPT.get("scanner_url") or "")
nas = Nas(OPT.get("nas_host"), OPT.get("nas_share"), OPT.get("nas_path"),
          OPT.get("nas_user"), OPT.get("nas_password"))


class UserError(Exception):
    pass


def new_id():
    return uuid.uuid4().hex[:12]


def write_json(path, value):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


class Store:
    """Der aktuelle Stapel. Liegt auf der Platte, damit ein Neustart nichts kostet."""

    def __init__(self):
        self.cv = threading.Condition(threading.RLock())
        self.scan = {"running": False, "cancelling": False, "count": 0, "error": None, "notice": None}
        self.cancel = False
        self.job = None
        self.s = self._empty()
        try:
            with open(STATE, encoding="utf-8") as f:
                self.s = json.load(f)
        except (OSError, ValueError):
            pass
        for p in self.s["pages"].values():
            if p["ocr"] == "run":
                p["ocr"] = "wait"
            p.setdefault("geo", {"turn": 0, "angle": 0.0, "crop": geometry.WHOLE})
            p.setdefault("clean", False)
        for d in self.s["docs"]:
            d["filing"] = False
        pair = self.s.setdefault("pair", None)
        if pair and pair["phase"] in ("front", "back"):  # Neustart mitten im Durchgang
            self.s["pair"] = {**pair, "phase": "wait"} if pair["phase"] == "back" else None
        try:
            with open(RECENT, encoding="utf-8") as f:
                self.recent = json.load(f)
        except (OSError, ValueError):
            self.recent = []
        try:
            with open(HISTORY, encoding="utf-8") as f:
                self.history = json.load(f)
        except (OSError, ValueError):
            self.history = [dict(f) for f in reversed(self.s["filed"])]
        os.makedirs(SESSION, exist_ok=True)

    @staticmethod
    def _empty():
        return {"docs": [], "pages": {}, "trash": [], "filed": [], "pair": None}

    def save(self):
        write_json(STATE, self.s)
        self.cv.notify_all()

    # Dateien
    def image(self, pid):
        return os.path.join(SESSION, f"{pid}.jpg")

    def grey(self, pid):
        return os.path.join(SESSION, f"{pid}-grau.jpg")

    def shown(self, pid):
        """Die Fassung, die man sieht und die ins PDF kommt."""
        return self.grey(pid) if self.s["pages"][pid].get("grey") and os.path.exists(self.grey(pid)) else self.image(pid)

    def raw(self, pid):
        """Das unveränderte Bild des Scanners. Jede Korrektur geht davon aus."""
        path = os.path.join(SESSION, f"{pid}-raw.jpg")
        return path if os.path.exists(path) else self.image(pid)

    def ocr_base(self, pid, v):
        return os.path.join(SESSION, f"{pid}-{v}")

    def drop_files(self, pid):
        for name in os.listdir(SESSION):
            if name.startswith(pid):
                try:
                    os.remove(os.path.join(SESSION, name))
                except OSError:
                    pass

    # Abfragen
    def doc(self, did, editable=True):
        for d in self.s["docs"]:
            if d["id"] == did:
                if editable and d["filing"]:
                    raise UserError("Dieser Brief wird gerade abgelegt.")
                return d
        raise UserError("Diesen Brief gibt es nicht mehr.")

    def doc_of(self, pid):
        for d in self.s["docs"]:
            if pid in d["pages"]:
                return self.doc(d["id"])
        raise UserError("Diese Seite gibt es nicht mehr.")

    def new_doc(self, pages=()):
        return {"id": new_id(), "pages": list(pages), "name": "", "folder": None,
                "filing": False, "error": None, "suggest": None}

    # Zwei Durchgänge: erst alle Vorderseiten, dann alle Rückseiten
    def can_flip(self):
        """Umkehren geht, solange alle Seiten beider Durchgänge noch in Briefen liegen."""
        pair, there = self.s["pair"], {p for d in self.s["docs"] if not d["filing"] for p in d["pages"]}
        return bool(pair and pair["phase"] == "done" and len(pair["backs"]) > 1
                    and there.issuperset(pair["fronts"] + pair["backs"]))

    def interleave(self):
        """Setzt jede Rückseite hinter ihre Vorderseite. Der Stapel kam umgekehrt aus dem Einzug."""
        pair, prev = self.s["pair"], None
        for front, back in zip(pair["fronts"], reversed(pair["backs"])):
            src = next((d for d in self.s["docs"] if back in d["pages"]), None)
            if src is None:
                continue  # Inzwischen gelöscht, bleibt gelöscht.
            src["pages"].remove(back)
            for anchor in (front, prev):
                dst = next((d for d in self.s["docs"] if anchor in d["pages"]), None)
                if dst:
                    dst["pages"].insert(dst["pages"].index(anchor) + 1, back)
                    break
            else:
                next((d for d in self.s["docs"] if d["pages"]), src)["pages"].insert(0, back)
            prev = back
        pair["phase"] = "done"
        self.prune()

    def prune(self):
        self.s["docs"] = [d for d in self.s["docs"] if d["pages"]]

    def view(self):
        with self.cv:
            pages = {}
            for pid, p in self.s["pages"].items():
                blank = p["ink"] < BLANK_INK and p["words"] < 5
                pages[pid] = {"v": f"{p['v']}{'g' if p.get('grey') else ''}", "grey": bool(p.get("grey")), "w": p["w"], "h": p["h"], "ocr": p["ocr"], "blank": blank,
                              "geo": p["geo"], "clean": p["clean"], "tidy": bool(p.get("tidy")),
                              "cut": bool(p.get("cut"))}
            docs = []
            for d in self.s["docs"]:
                dates = []
                for pid in d["pages"]:
                    dates += [x for x in self.s["pages"][pid]["dates"] if x not in dates]
                docs.append({**d, "dates": dates[:4], "hint": hints.get(d["id"])})
            pair = self.s["pair"]
            if pair:
                pair = {"phase": pair["phase"], "fronts": len(pair["fronts"]), "backs": len(pair["backs"]),
                        "flip": self.can_flip()}
            return {
                "docs": docs, "pages": pages, "pair": pair, "trash": [t["page"] for t in self.s["trash"]],
                "filed": self.s["filed"], "history": self.history[:12], "scan": dict(self.scan), "recent": self.recent,
                "default_folder": OPT.get("default_folder") or "",
                "configured": {"scanner": bool(OPT.get("scanner_url")),
                               "nas": bool(OPT.get("nas_host") and OPT.get("nas_password"))},
            }


store = Store()


# Scannen -------------------------------------------------------------------

def run_scan(source, duplex, color, side=None):
    did = None
    try:
        job = store.job = scanner.start(source, duplex, color, DPI)
        if store.cancel:
            scanner.cancel(job)
        for jpeg in scanner.pages(job, lambda: store.cancel):
            pid = new_id()
            for path in (os.path.join(SESSION, f"{pid}-raw.jpg"), store.image(pid)):
                with open(path, "wb") as f:
                    f.write(jpeg)
            with pg.Image.open(store.image(pid)) as im:
                w, h = im.size
            share = pg.ink(store.image(pid))
            log.info("Seite: %d x %d, %d KB", w, h, len(jpeg) // 1024)
            with store.cv:
                store.s["pages"][pid] = {"v": 0, "w": w, "h": h, "ink": share, "ocr": "wait",
                                         "words": 0, "dates": [], "geo": None, "clean": CLEAN}
                # Der Brief kann während des Scans geteilt oder verschoben worden sein.
                target = next((d for d in store.s["docs"] if d["id"] == did and not d["filing"]), None)
                if target is None:
                    target = store.new_doc()
                    store.s["docs"].append(target)
                    did = target["id"]
                target["pages"].append(pid)
                if side and store.s["pair"]:
                    store.s["pair"][side + "s"].append(pid)
                store.scan["count"] += 1
                store.save()
        if store.cancel:
            # Der Scanner zieht das angefangene Blatt noch durch. Solange er
            # läuft, soll das auch zu sehen sein.
            scanner.wait_idle()
            store.scan["notice"] = "Scan abgebrochen."
    except ScannerError as e:
        if store.cancel:
            store.scan["notice"] = "Scan abgebrochen."
        else:
            store.scan["error"] = str(e)
    except Exception:
        log.exception("Scan fehlgeschlagen")
        store.scan["error"] = "Beim Scannen ist etwas schiefgegangen. Details stehen im Protokoll der App."
    finally:
        with store.cv:
            store.job = None
            if side:
                end_pass(side)
            store.scan.update(running=False, cancelling=False)
            store.save()


def end_pass(side):
    """Nach einem der zwei Durchgänge: auf die Rückseiten warten oder einsortieren."""
    pair, complete = store.s["pair"], not store.cancel and not store.scan["error"]
    if not pair:
        return
    if side == "front":
        if complete and pair["fronts"]:
            pair["phase"] = "wait"
        else:
            store.s["pair"] = None
        return
    fronts, backs = len(pair["fronts"]), len(pair["backs"])
    if complete and fronts == backs:
        store.interleave()
        return
    pair["phase"] = "wait"
    if complete:
        # Ein Blatt fehlt oder klebte fest. Dann lässt sich nicht sagen, was zusammengehört.
        store.scan["error"] = (f"Vorderseiten: {fronts}, Rückseiten: {backs}. Das geht nicht auf, darum liegen die "
                               "Rückseiten in einem eigenen Brief. Scanne sie nochmals oder ordne sie von Hand.")


# Seiten herrichten und Text erkennen ----------------------------------------

def page_worker():
    while True:
        with store.cv:
            pid = None
            while pid is None:
                order = [p for d in sorted(store.s["docs"], key=lambda d: not d["filing"]) for p in d["pages"]]
                waiting = [p for p in order if store.s["pages"][p]["ocr"] == "wait"]
                # Erst alle Seiten herrichten, das sieht man. Dann den Text erkennen.
                pid = next((p for p in waiting if not store.s["pages"][p].get("tidy")), None) or next(iter(waiting), None)
                if pid is None:
                    store.cv.wait()
            p = store.s["pages"][pid]
            p["ocr"], v, turn = "run", p["v"], new_id()
            p["by"] = turn  # Nur wer die Seite zuletzt genommen hat, darf sie zurückgeben.
            job = None if p.get("tidy") else (p["geo"], p["clean"])

        def current():
            return store.s["pages"].get(pid) is p and p["v"] == v

        text, words, status, began = "", 0, "done", time.monotonic()
        try:
            if job:
                tmp = os.path.join(SESSION, f"{pid}-{v}-neu.jpg")
                r = pg.tidy(store.raw(pid), tmp, job[0], DPI, QUALITY, STRAIGHTEN, job[1])
                with store.cv:
                    if current():
                        os.replace(tmp, store.image(pid))
                        os.replace(tmp + ".grau", store.grey(pid))
                        if not p.get("chosen"):  # Von Hand Gewähltes bleibt.
                            p["grey"] = r["colour"] < COLOURED
                        p.update(geo=r["geo"], w=r["w"], h=r["h"], ink=r["ink"], cut=r["cut"], v=v + 1, tidy=True, ocr="wait")
                        store.save()
                log.info("Seite ausgerichtet: %.1f s, %.2f Grad, %d x %d, %d KB, Farbe %.3f %%", time.monotonic() - began,
                         r["geo"]["angle"], r["w"], r["h"], r["bytes"] // 1024, r["colour"] * 100)
            else:
                base = store.ocr_base(pid, v)
                try:
                    text, words = pg.recognize(store.image(pid), base, LANGS, DPI)
                    log.info("Text erkannt: %.1f s, %d sichere Wörter", time.monotonic() - began, words)
                except Exception as e:
                    if current():
                        log.warning("Texterkennung fehlgeschlagen: %s", e)
                        status = "failed"
        except Exception:
            if current():
                log.exception("Seite konnte nicht verarbeitet werden")
                if job:
                    p["tidy"] = True  # Dann eben unbearbeitet weiter.
                    status = "wait"
                else:
                    status = "failed"
        with store.cv:
            if store.s["pages"].get(pid) is not p:
                store.drop_files(pid)
            elif p["v"] == v:
                if not (job and status == "done"):
                    p.update(ocr=status, words=words, dates=pg.best_dates(text))
                    store.save()
            elif p["ocr"] == "run" and p["by"] == turn:
                p["ocr"] = "wait"  # Inzwischen geändert: nochmals von vorne.
                store.save()


# Vorschläge für Absender, Dokumentart und Ordner ------------------------------

class Hints:
    """Lernt aus den Dateinamen auf dem NAS und rechnet im Hintergrund, damit nichts warten muss."""

    def __init__(self):
        self.files, self.names, self.version, self.ready = [], suggest.Names([]), 0, {}
        try:
            with open(LEARNED, encoding="utf-8") as f:
                self.learned = json.load(f)
        except (OSError, ValueError):
            self.learned = []

    def get(self, did):
        return self.ready.get(did, (None, None))[1]

    def read_names(self):
        """Alle paar Stunden neu, denn abgelegt und umbenannt wird auch am Computer."""
        while LEARN_FROM:
            try:
                began, files = time.monotonic(), nas.names(LEARN_FROM)
                names = suggest.Names(files)
                with store.cv:
                    self.files, self.names = files, names
                    self.version += 1
                    store.cv.notify_all()
                log.info("Namen von %d Dateien gelesen: %.1f s", len(files), time.monotonic() - began)
                time.sleep(6 * 3600)
            except Exception as e:
                log.warning("Dateinamen konnten nicht gelesen werden: %s", e)
                time.sleep(600)

    def text(self, pids):
        out = []
        for p in pids:
            try:
                with open(store.ocr_base(p, store.s["pages"][p]["v"]) + ".txt", encoding="utf-8", errors="replace") as f:
                    out.append(f.read())
            except (OSError, KeyError):
                pass
        return "\n".join(out)[:40000]

    def worker(self):
        while True:
            with store.cv:
                job = None
                while job is None:
                    for d in store.s["docs"]:
                        pages = [store.s["pages"][p] for p in d["pages"]]
                        sig = (self.version, tuple((p, x["v"]) for p, x in zip(d["pages"], pages)))
                        if all(x["ocr"] in ("done", "failed") for x in pages) and self.ready.get(d["id"], (None,))[0] != sig:
                            dates = [x for p in pages for x in p["dates"]]
                            job = d["id"], sig, self.text(d["pages"]), dates[0] if dates else ""
                            break
                    else:
                        store.cv.wait()
                names = self.names
            did, sig, text, date = job
            try:
                hint = suggest.suggest(names, text, date, self.learned) if text.strip() else None
            except Exception:
                log.exception("Kein Vorschlag möglich")
                hint = None
            with store.cv:
                alive = {d["id"] for d in store.s["docs"]}
                self.ready = {k: v for k, v in self.ready.items() if k in alive}
                self.ready[did] = (sig, hint)
                store.cv.notify_all()

    def learn(self, folder, filename, text):
        """Nach dem Ablegen. Gemerkt werden nur Absender, Web-Adressen und Firmennummern, kein Brieftext."""
        entry = suggest.learn(filename, text)
        with store.cv:
            if entry and entry not in self.learned:
                self.learned = (self.learned + [entry])[-500:]
                write_json(LEARNED, self.learned)
            if LEARN_FROM and (folder + "/").startswith(LEARN_FROM + "/"):
                self.files = self.files + [(folder, filename)]
                self.names = suggest.Names(self.files)
                self.version += 1


hints = Hints()


# Ablegen -------------------------------------------------------------------

def file_doc(did):
    with store.cv:
        d = store.doc(did, editable=False)
        name, folder, pids = d["name"], d["folder"], list(d["pages"])
    out = os.path.join(SESSION, f"out-{did}.pdf")
    error = suggest = None
    try:
        filename = clean_name(name)
        with store.cv:
            store.cv.wait_for(lambda: all(store.s["pages"][p]["ocr"] in ("done", "failed") for p in pids))
            parts = [(store.shown(p), store.ocr_base(p, store.s["pages"][p]["v"]) + ".pdf") for p in pids]
        pg.merge(parts, out, DPI)
        size = os.path.getsize(out)
        nas.store(folder, filename, out)
        try:
            hints.learn(folder, filename, hints.text(pids))
        except Exception:
            log.exception("Absender nicht gemerkt")
    except NameTaken as e:
        error = str(e)
        try:
            suggest = nas.free_name(folder, clean_name(name))
        except NasError:
            pass
    except NasError as e:
        error = str(e)
    except Exception:
        log.exception("Ablegen fehlgeschlagen")
        error = "Beim Ablegen ist etwas schiefgegangen. Details stehen im Protokoll der App."
    with store.cv:
        if error:
            d.update(filing=False, error=error, suggest=suggest)
        else:
            store.s["docs"].remove(d)
            for p in pids:
                store.s["pages"].pop(p)
                store.drop_files(p)
            store.s["filed"].append({"name": filename, "folder": folder, "pages": len(pids)})
            store.history = [{"name": filename, "folder": folder, "pages": len(pids), "bytes": size,
                              "time": datetime.now(timezone.utc).isoformat(timespec="seconds")}, *store.history][:50]
            write_json(HISTORY, store.history)
            store.recent = [folder] + [f for f in store.recent if f != folder][:5]
            write_json(RECENT, store.recent)
            if not store.s["docs"] and not store.scan["running"]:
                clear(keep_filed=True)
        store.save()
    if os.path.exists(out):
        os.remove(out)


def clear(keep_filed=False):
    filed = store.s["filed"] if keep_filed else []
    store.s = {**Store._empty(), "filed": filed}
    shutil.rmtree(SESSION, ignore_errors=True)
    os.makedirs(SESSION, exist_ok=True)


# Webserver -----------------------------------------------------------------

app = Flask(__name__, static_folder=None)


@app.before_request
def only_home_assistant():
    if not DEV and request.remote_addr != INGRESS_IP:
        abort(403)


@app.after_request
def no_traces(r):
    # Nichts soll im Zwischenspeicher des Handys liegen bleiben.
    r.headers["Cache-Control"] = "no-store"
    r.headers["X-Content-Type-Options"] = "nosniff"
    return r


@app.errorhandler(UserError)
@app.errorhandler(NasError)
@app.errorhandler(ScannerError)
def explain(e):
    return jsonify(error=str(e)), 409


@app.get("/")
def index():
    return send_from_directory(os.path.join(os.path.dirname(os.path.abspath(__file__)), "static"), "index.html")


@app.get("/static/<name>")
def static_file(name):
    if name not in ("app.css", "app.js", "archivo.woff2"):
        abort(404)
    return send_from_directory(os.path.join(os.path.dirname(os.path.abspath(__file__)), "static"), name)


@app.get("/api/state")
def state():
    return jsonify(store.view())


@app.get("/api/scanner")
def scanner_status():
    if not OPT.get("scanner_url"):
        raise UserError("Die Adresse des Scanners fehlt noch in den Einstellungen der App.")
    try:
        return jsonify({"online": True, **scanner.status(), **scanner.about()})
    except ScannerOffline:
        return jsonify(online=False, name=scanner.name, capacity=scanner.capacity)


@app.get("/api/system")
def system():
    """Was die Startseite über Ablage und Einstellungen zeigt."""
    try:
        nas.folders("")
        ok, error = True, None
    except NasError as e:
        ok, error = False, str(e)
    senders = {k[0] for k in hints.names.senders}
    return jsonify(nas={"ok": ok, "error": error, "free": nas.free() if ok else None},
                   learned={"files": len(hints.files), "senders": len(senders)} if LEARN_FROM else None,
                   dpi=DPI, address=(OPT.get("scanner_url") or "").split("//")[-1].strip("/"))


def trash(pid, d):
    store.s["trash"].append({"page": pid, "doc": d["id"], "index": d["pages"].index(pid),
                             "place": store.s["docs"].index(d)})
    d["pages"].remove(pid)


@app.post("/api/scan")
def scan():
    b = request.get_json()
    source = b.get("source")
    side = b.get("side")  # front oder back: einer von zwei einseitigen Durchgängen
    if source not in ("feeder", "platen") or side not in (None, "front", "back") or (side and source != "feeder"):
        abort(400)
    if source == "feeder" and scanner.status()["adf"] == "ScannerAdfEmpty":
        raise UserError("Im Einzug liegt kein Papier.")
    with store.cv:
        if store.scan["running"]:
            raise UserError("Es läuft schon ein Scan.")
        pair = store.s["pair"]
        if side == "back":
            if not pair or pair["phase"] != "wait":
                raise UserError("Zuerst braucht es die Vorderseiten.")
            for pid in pair["backs"]:  # Ein früherer Versuch kommt in den Papierkorb.
                d = next((d for d in store.s["docs"] if pid in d["pages"]), None)
                if d:
                    trash(pid, d)
            store.prune()
            pair.update(phase="back", backs=[])
        else:
            if not store.s["docs"]:
                clear()
            store.s["pair"] = {"phase": "front", "fronts": [], "backs": []} if side else None
        store.cancel = False
        store.scan.update(running=True, cancelling=False, count=0, error=None, notice=None)
        store.save()
    threading.Thread(target=run_scan, daemon=True,
                     args=(source, bool(b.get("duplex")) and not side, bool(b.get("color", True)), side)).start()
    return state()


@app.post("/api/scan/cancel")
def scan_cancel():
    with store.cv:
        if store.scan["running"] and not store.cancel:
            store.cancel = True
            store.scan["cancelling"] = True
            if store.job:
                threading.Thread(target=scanner.cancel, args=(store.job,), daemon=True).start()
    return state()


@app.post("/api/scan/dismiss")
def scan_dismiss():
    store.scan.update(error=None, notice=None)
    return state()


@app.get("/api/page/<pid>.jpg")
def page(pid):
    with store.cv:
        if pid not in store.s["pages"]:
            abort(404)
        path = store.shown(pid)
        if request.args.get("size") == "raw":
            # Vorlage zum Zuschneiden: das Original, nur grob richtig herum.
            turn = (store.s["pages"][pid]["geo"] or {"turn": 0})["turn"]
            small = os.path.join(SESSION, f"{pid}-edit{turn}.jpg")
            if not os.path.exists(small):
                im = pg.Image.open(store.raw(pid))
                im.draft("RGB", (1300, 1800))
                im.thumbnail((1300, 1800))
                geometry.turned(im.convert("RGB"), turn).save(small, "JPEG", quality=82)
            return send_file(small, mimetype="image/jpeg")
        if request.args.get("size") != "thumb":
            return send_file(path, mimetype="image/jpeg")
        v = f'{store.s["pages"][pid]["v"]}{"g" if path == store.grey(pid) else ""}'
        thumb = os.path.join(SESSION, f"{pid}-thumb{v}.jpg")
        if not os.path.exists(thumb):
            im = pg.Image.open(path)
            im.draft("RGB", (480, 680))
            im.thumbnail((480, 680))
            im.convert("RGB").save(thumb, "JPEG", quality=80)
        return send_file(thumb, mimetype="image/jpeg")


@app.post("/api/op")
def op():
    b = request.get_json()
    kind = b.get("op")
    with store.cv:
        s = store.s
        if kind == "move":
            # index zählt ohne die verschobenen Seiten; fehlt er, kommen sie ans Ende.
            moving = list(dict.fromkeys(b["pages"]))
            dst = store.doc(b["doc"])
            for pid in moving:
                store.doc_of(pid)["pages"].remove(pid)
            at = len(dst["pages"]) if b.get("index") is None else max(0, int(b["index"]))
            dst["pages"][at:at] = moving
        elif kind == "extract":
            moving = set(b["pages"])
            order = [p for d in s["docs"] for p in d["pages"] if p in moving]
            if not order:
                raise UserError("Diese Seiten gibt es nicht mehr.")
            first = store.doc_of(order[0])
            for pid in order:
                store.doc_of(pid)["pages"].remove(pid)
            s["docs"].insert(s["docs"].index(first) + 1, store.new_doc(order))
        elif kind == "split":
            d, i = store.doc(b["doc"]), int(b["index"])
            if not 0 < i < len(d["pages"]):
                raise UserError("Hier lässt sich der Brief nicht teilen.")
            s["docs"].insert(s["docs"].index(d) + 1, store.new_doc(d["pages"][i:]))
            d["pages"] = d["pages"][:i]
        elif kind == "merge":
            d = store.doc(b["doc"])
            i = s["docs"].index(d)
            if i == 0:
                raise UserError("Davor gibt es keinen Brief.")
            prev = store.doc(s["docs"][i - 1]["id"])
            prev["pages"] += d["pages"]
            prev["name"] = prev["name"] or d["name"]
            d["pages"] = []
        elif kind == "delete":
            for pid in b["pages"]:
                trash(pid, store.doc_of(pid))
        elif kind == "restore":
            back = [t for t in s["trash"] if t["page"] in b["pages"]]
            if not back:
                raise UserError("Diese Seite gibt es nicht mehr.")
            for t in reversed(back):  # Zuletzt gelöscht, zuerst zurück: So stimmen die Plätze.
                s["trash"].remove(t)
                d = next((d for d in s["docs"] if d["id"] == t["doc"] and not d["filing"]), None)
                if d is None:
                    d = store.new_doc()
                    if not any(x["id"] == t["doc"] for x in s["docs"]):
                        d["id"] = t["doc"]
                    s["docs"].insert(t.get("place", len(s["docs"])), d)
                d["pages"].insert(min(t["index"], len(d["pages"])), t["page"])
        elif kind == "rotate":
            turn = int(b["degrees"]) % 360
            if turn not in (90, 180, 270):
                abort(400)
            for pid in b["pages"]:
                store.doc_of(pid)
                p = s["pages"][pid]
                start = p["geo"] or {"turn": 0, "angle": 0.0, "crop": geometry.WHOLE}
                p["w"], p["h"] = pg.quick_turn(store.image(pid), turn)
                if os.path.exists(store.grey(pid)):
                    pg.quick_turn(store.grey(pid), turn)
                p.update(geo=geometry.quarter(start, turn), v=p["v"] + 1, tidy=False)
                if p["ocr"] != "run":
                    p["ocr"] = "wait"
        elif kind == "adjust":
            # Von Hand zugeschnitten, oder mit geo = null zurück auf automatisch.
            store.doc_of(b["page"])
            p = s["pages"][b["page"]]
            geo = b.get("geo")
            if geo is not None:
                crop = [float(x) for x in geo["crop"]]
                if not (-.2 <= crop[0] < crop[2] <= 1.2 and -.2 <= crop[1] < crop[3] <= 1.2
                        and crop[2] - crop[0] > .03 and crop[3] - crop[1] > .03 and abs(float(geo["angle"])) <= 15):
                    raise UserError("Dieser Ausschnitt ist zu klein.")
                geo = {"turn": (p["geo"] or {"turn": 0})["turn"], "angle": float(geo["angle"]), "crop": crop}
            p.update(geo=geo, clean=bool(b.get("clean", p["clean"])), v=p["v"] + 1, tidy=False)
            if p["ocr"] != "run":
                p["ocr"] = "wait"
        elif kind == "edit":
            d = store.doc(b["doc"])
            d["name"] = str(b.get("name", d["name"]))[:250]
            if "folder" in b:
                d["folder"] = "/".join(split_folder(b["folder"]))
            d.update(error=None, suggest=None)
        elif kind == "grey":
            for pid in b["pages"]:
                store.doc_of(pid)
                if s["pages"][pid].get("tidy"):
                    s["pages"][pid].update(grey=bool(b.get("grey")), chosen=True)
        elif kind == "pair_flip":
            if not store.can_flip():
                raise UserError("Das geht nicht mehr, weil schon Seiten gelöscht oder abgelegt sind.")
            backs = s["pair"]["backs"]
            swap = dict(zip(backs, reversed(backs)))
            for d in s["docs"]:
                d["pages"] = [swap.get(p, p) for p in d["pages"]]
            backs.reverse()
        elif kind == "pair_end":
            if s["pair"] and s["pair"]["phase"] in ("wait", "done"):
                s["pair"] = None
        elif kind == "discard":
            if store.scan["running"] or any(d["filing"] for d in s["docs"]):
                raise UserError("Bitte warte, bis die laufende Arbeit fertig ist.")
            clear()
        else:
            abort(400)
        store.prune()
        if not store.s["docs"] and not store.scan["running"] and not store.s["trash"]:
            clear(keep_filed=True)
        store.save()
        return state()


@app.get("/api/folders")
def folders():
    path = "/".join(split_folder(request.args.get("path", "")))
    return jsonify(path=path, folders=nas.folders(path))


@app.post("/api/folders")
def new_folder():
    b = request.get_json()
    return jsonify(path=nas.make_folder(b.get("parent"), b.get("name")))


@app.post("/api/file")
def file():
    b = request.get_json()
    clean_name(b.get("name"))
    folder = "/".join(split_folder(b.get("folder")))
    with store.cv:
        d = store.doc(b["doc"])
        d.update(name=b["name"], folder=folder, filing=True, error=None, suggest=None)
        store.save()
    threading.Thread(target=file_doc, args=(d["id"],), daemon=True).start()
    return state()


if __name__ == "__main__":
    for _ in range(3):  # Ein Kern bleibt frei, und alles läuft mit tiefster Priorität.
        threading.Thread(target=page_worker, daemon=True).start()
    threading.Thread(target=hints.worker, daemon=True).start()
    threading.Thread(target=hints.read_names, daemon=True).start()
    from waitress import serve
    log.info("Scan-App bereit")
    serve(app, host="0.0.0.0", port=int(os.environ.get("SCAN_PORT", 8099)), threads=8, ident=None)
