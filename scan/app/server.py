"""Scan-App für Home Assistant: Webserver, Stapelverwaltung und Hintergrundarbeiten."""
import json
import logging
import os
import shutil
import threading
import uuid

from flask import Flask, abort, jsonify, request, send_file, send_from_directory

import pages as pg
from escl import Scanner, ScannerError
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
BLANK_INK = 0.0006

with open(os.path.join(DATA, "options.json"), encoding="utf-8") as f:
    OPT = json.load(f)
DPI = int(OPT.get("dpi") or 300)
QUALITY = int(OPT.get("jpeg_quality") or 75)
LANGS = OPT.get("ocr_languages") or "deu+eng"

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
        self.scan = {"running": False, "count": 0, "error": None}
        self.cancel = False
        self.s = self._empty()
        try:
            with open(STATE, encoding="utf-8") as f:
                self.s = json.load(f)
        except (OSError, ValueError):
            pass
        for p in self.s["pages"].values():
            if p["ocr"] == "run":
                p["ocr"] = "wait"
        for d in self.s["docs"]:
            d["filing"] = False
        try:
            with open(RECENT, encoding="utf-8") as f:
                self.recent = json.load(f)
        except (OSError, ValueError):
            self.recent = []
        os.makedirs(SESSION, exist_ok=True)

    @staticmethod
    def _empty():
        return {"docs": [], "pages": {}, "trash": [], "filed": []}

    def save(self):
        write_json(STATE, self.s)
        self.cv.notify_all()

    # Dateien
    def image(self, pid):
        return os.path.join(SESSION, f"{pid}.jpg")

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

    def prune(self):
        self.s["docs"] = [d for d in self.s["docs"] if d["pages"]]

    def view(self):
        with self.cv:
            pages = {}
            for pid, p in self.s["pages"].items():
                blank = p["ink"] < BLANK_INK and p["words"] < 5
                pages[pid] = {"v": p["v"], "w": p["w"], "h": p["h"], "ocr": p["ocr"], "blank": blank}
            docs = []
            for d in self.s["docs"]:
                dates = []
                for pid in d["pages"]:
                    dates += [x for x in self.s["pages"][pid]["dates"] if x not in dates]
                docs.append({**d, "dates": dates[:4]})
            return {
                "docs": docs, "pages": pages, "trash": [t["page"] for t in self.s["trash"]],
                "filed": self.s["filed"], "scan": dict(self.scan), "recent": self.recent,
                "default_folder": OPT.get("default_folder") or "",
                "configured": {"scanner": bool(OPT.get("scanner_url")),
                               "nas": bool(OPT.get("nas_host") and OPT.get("nas_password"))},
            }


store = Store()


# Scannen -------------------------------------------------------------------

def run_scan(source, duplex, color):
    did = None
    try:
        job = scanner.start(source, duplex, color, DPI)
        for jpeg in scanner.pages(job, lambda: store.cancel):
            pid = new_id()
            w, h = pg.import_page(jpeg, store.image(pid), QUALITY, DPI)
            share = pg.ink(store.image(pid))
            with store.cv:
                store.s["pages"][pid] = {"v": 0, "w": w, "h": h, "ink": share, "ocr": "wait",
                                         "words": 0, "dates": [], "manual": False}
                # Der Brief kann während des Scans geteilt oder verschoben worden sein.
                target = next((d for d in store.s["docs"] if d["id"] == did and not d["filing"]), None)
                if target is None:
                    target = store.new_doc()
                    store.s["docs"].append(target)
                    did = target["id"]
                target["pages"].append(pid)
                store.scan["count"] += 1
                store.save()
    except ScannerError as e:
        store.scan["error"] = str(e)
    except Exception:
        log.exception("Scan fehlgeschlagen")
        store.scan["error"] = "Beim Scannen ist etwas schiefgegangen. Details stehen im Protokoll der App."
    finally:
        with store.cv:
            store.scan["running"] = False
            store.cv.notify_all()


# Texterkennung -------------------------------------------------------------

def ocr_worker():
    while True:
        with store.cv:
            pid = None
            while pid is None:
                order = [p for d in sorted(store.s["docs"], key=lambda d: not d["filing"]) for p in d["pages"]]
                pid = next((p for p in order if store.s["pages"][p]["ocr"] == "wait"), None)
                if pid is None:
                    store.cv.wait()
            p = store.s["pages"][pid]
            p["ocr"], v, manual = "run", p["v"], p["manual"]
        path, text, words, status = store.image(pid), "", 0, "done"
        try:
            if not manual:
                turn = pg.orientation(path)
                if turn:
                    with store.cv:
                        if pid in store.s["pages"] and p["v"] == v:
                            p["w"], p["h"] = pg.rotate(path, turn, QUALITY)
                            p["v"] = v = v + 1
                            store.save()
            base = store.ocr_base(pid, v)
            try:
                text, words = pg.recognize(path, base, LANGS, DPI)
            except Exception as e:
                log.warning("Texterkennung fehlgeschlagen: %s", e)
                pg.image_only_pdf(path, base, DPI)
                status = "failed"
        except Exception:
            log.exception("Seite konnte nicht verarbeitet werden")
            status = "failed"
        with store.cv:
            if store.s["pages"].get(pid) is not p:
                store.drop_files(pid)
            elif p["v"] == v:
                p["ocr"] = status
                p["words"] = words
                p["dates"] = pg.best_dates(text)
                store.save()
            else:
                p["ocr"] = "wait"  # Inzwischen gedreht: nochmals von vorne.
                store.save()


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
            parts = [store.ocr_base(p, store.s["pages"][p]["v"]) + ".pdf" for p in pids]
        pg.merge(parts, out)
        nas.store(folder, filename, out)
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


@app.get("/api/state")
def state():
    return jsonify(store.view())


@app.get("/api/scanner")
def scanner_status():
    if not OPT.get("scanner_url"):
        raise UserError("Die Adresse des Scanners fehlt noch in den Einstellungen der App.")
    return jsonify(scanner.status())


@app.post("/api/scan")
def scan():
    b = request.get_json()
    source = b.get("source")
    if source not in ("feeder", "platen"):
        abort(400)
    if source == "feeder" and scanner.status()["adf"] == "ScannerAdfEmpty":
        raise UserError("Im Einzug liegt kein Papier.")
    with store.cv:
        if store.scan["running"]:
            raise UserError("Es läuft schon ein Scan.")
        if not store.s["docs"]:
            clear()
        store.cancel = False
        store.scan.update(running=True, count=0, error=None)
        store.save()
    threading.Thread(target=run_scan, daemon=True,
                     args=(source, bool(b.get("duplex")), bool(b.get("color", True)))).start()
    return state()


@app.post("/api/scan/cancel")
def scan_cancel():
    store.cancel = True
    return state()


@app.post("/api/scan/dismiss")
def scan_dismiss():
    store.scan["error"] = None
    return state()


@app.get("/api/page/<pid>.jpg")
def page(pid):
    with store.cv:
        if pid not in store.s["pages"]:
            abort(404)
        path = store.image(pid)
        if request.args.get("size") != "thumb":
            return send_file(path, mimetype="image/jpeg")
        v = store.s["pages"][pid]["v"]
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
            src, dst = store.doc_of(b["page"]), store.doc(b["doc"])
            src["pages"].remove(b["page"])
            dst["pages"].insert(max(0, int(b["index"])), b["page"])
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
                d = store.doc_of(pid)
                s["trash"].append({"page": pid, "doc": d["id"], "index": d["pages"].index(pid)})
                d["pages"].remove(pid)
        elif kind == "restore":
            t = next((t for t in s["trash"] if t["page"] == b["page"]), None)
            if not t:
                raise UserError("Diese Seite gibt es nicht mehr.")
            s["trash"].remove(t)
            d = next((d for d in s["docs"] if d["id"] == t["doc"] and not d["filing"]), None)
            if d:
                d["pages"].insert(t["index"], t["page"])
            else:
                s["docs"].append(store.new_doc([t["page"]]))
        elif kind == "rotate":
            store.doc_of(b["page"])
            p = s["pages"][b["page"]]
            p["w"], p["h"] = pg.rotate(store.image(b["page"]), int(b["degrees"]) % 360, QUALITY)
            p.update(v=p["v"] + 1, manual=True)
            if p["ocr"] != "run":
                p["ocr"] = "wait"
        elif kind == "edit":
            d = store.doc(b["doc"])
            d["name"] = str(b.get("name", d["name"]))[:250]
            if "folder" in b:
                d["folder"] = "/".join(split_folder(b["folder"]))
            d.update(error=None, suggest=None)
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
    for _ in range(2):
        threading.Thread(target=ocr_worker, daemon=True).start()
    from waitress import serve
    log.info("Scan-App bereit")
    serve(app, host="0.0.0.0", port=int(os.environ.get("SCAN_PORT", 8099)), threads=8, ident=None)
