"""Scan-App für Home Assistant: Webserver, Stapelverwaltung und Hintergrundarbeiten.

Es gibt zwei getrennte Abteile mit denselben Werkzeugen: «scan» für neue Scans und
«inbox» für PDFs, die schon im Eingang liegen. Welches gemeint ist, steht in BOX.
"""
import contextvars
import json
import logging
import math
import os
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone

from flask import Flask, abort, jsonify, request, send_file, send_from_directory
from werkzeug.local import LocalProxy

import geometry
import pages as pg
import pdfs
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
SESSIONS = {"scan": os.path.join(DATA, "session"), "inbox": os.path.join(DATA, "session-eingang")}
RECENT = os.path.join(DATA, "recent.json")
HISTORY = os.path.join(DATA, "history.json")
LEARNED = os.path.join(DATA, "learned.json")
DONE = os.path.join(DATA, "erledigt.json")
BLANK_INK = 0.0006
COLOURED = 0.00012  # Ab diesem Anteil gilt eine Seite als farbig. Schon ein kleiner Stempel genügt.

with open(os.path.join(DATA, "options.json"), encoding="utf-8") as f:
    OPT = json.load(f)
DPI = int(OPT.get("dpi") or 300)
QUALITY = int(OPT.get("jpeg_quality") or 75)
LANGS = OPT.get("ocr_languages") or "auto"
STRAIGHTEN = bool(OPT.get("straighten", True))
CLEAN = bool(OPT.get("whiten", True))
REPLACED_TO = (OPT.get("replaced_to") or "").strip("/ ")  # Wohin das Original kommt, wenn es neu gespeichert wurde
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


# Seiten aus vorhandenen PDFs gibt es in zwei Fassungen. «digital»: echter Text, sie kommt aus dem
# Original. «scan»: ein Bild, das hergerichtet wird wie ein neuer Scan. Mit «orig» gilt das Original.

def as_is(p):
    """Kommt diese Seite aus dem Original statt aus dem hergerichteten Bild?"""
    return bool(p.get("digital") or p.get("orig"))


def overlaid(p):
    """Digitale Seite mit gezeichneter Schrift, über die erkannter Text gelegt wird."""
    return bool(p.get("overlay") and not p.get("orig"))


def turned(p):
    return p.get("oturn", 0) if p.get("scan") else (p["geo"] or {"turn": 0})["turn"]


def settled(p):
    return p["ocr"] in ("done", "failed") or (as_is(p) and not overlaid(p))


def mark(p):
    """Ändert sich, sobald die Seite anders aussieht oder anders gespeichert wird."""
    if p.get("scan") and (p.get("orig") or not p.get("made")):
        return f"o{p['oturn']}{'' if p.get('orig') else 'n'}"
    return f"{p['v']}{'g' if p.get('grey') else ''}{'o' if p.get('orig') else ''}"


class Store:
    """Der aktuelle Stapel. Liegt auf der Platte, damit ein Neustart nichts kostet."""

    def __init__(self, folder):
        self.dir, self.state_file = folder, os.path.join(folder, "state.json")
        self.cv = threading.Condition(threading.RLock())
        self.scan = {"running": False, "cancelling": False, "count": 0, "error": None, "notice": None}
        self.cancel = False
        self.job = None
        self.failed = {}  # Dateien aus dem Eingang, die sich nicht öffnen liessen
        self.s = self._empty()
        try:
            with open(self.state_file, encoding="utf-8") as f:
                self.s.update(json.load(f))
        except (OSError, ValueError):
            pass
        for p in self.s["pages"].values():
            if p["ocr"] == "run":
                p["ocr"] = "wait"
            p.setdefault("geo", {"turn": 0, "angle": 0.0, "crop": geometry.WHOLE})
            p.setdefault("clean", False)
        for d in self.s["docs"]:
            d["filing"] = False
        self.s["loading"] = []
        pair = self.s["pair"]
        if pair and pair["phase"] in ("front", "back"):  # Neustart mitten im Durchgang
            self.s["pair"] = {**pair, "phase": "wait"} if pair["phase"] == "back" else None
        os.makedirs(self.dir, exist_ok=True)

    @staticmethod
    def _empty():
        return {"docs": [], "pages": {}, "trash": [], "filed": [], "pair": None, "sources": {}, "loading": [], "undo": []}

    def save(self):
        write_json(self.state_file, self.s)
        self.cv.notify_all()

    # Dateien
    def image(self, pid):
        return os.path.join(self.dir, f"{pid}.jpg")

    def grey(self, pid):
        return os.path.join(self.dir, f"{pid}-grau.jpg")

    def shown(self, pid):
        """Die Fassung, die man sieht und die ins PDF kommt."""
        p = self.s["pages"][pid]
        if p.get("scan") and (p.get("orig") or not p.get("made")):
            return os.path.join(self.dir, f"{pid}-orig{p['oturn']}.jpg")
        return self.grey(pid) if self.s["pages"][pid].get("grey") and os.path.exists(self.grey(pid)) else self.image(pid)

    def raw(self, pid):
        """Das unveränderte Bild des Scanners. Jede Korrektur geht davon aus."""
        path = os.path.join(self.dir, f"{pid}-raw.jpg")
        return path if os.path.exists(path) else self.image(pid)

    def ocr_base(self, pid, v):
        return os.path.join(self.dir, f"{pid}-{v}")

    def drop_files(self, pid):
        for name in os.listdir(self.dir):
            if name.startswith(pid):
                try:
                    os.remove(os.path.join(self.dir, name))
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
        # Auch die gemerkte Reihenfolge wird Blatt für Blatt, als wäre beidseitig gescannt worden.
        pages, behind = self.s["pages"], dict(zip(pair["fronts"], reversed(pair["backs"])))
        behind = {f: b for f, b in behind.items() if f in pages and b in pages}
        order, paired = [], set(behind.values())
        for p in pages:
            if p in paired:
                continue
            order.append(p)
            if p in behind:
                pages[behind[p]]["run"] = pages[p].get("run")
                order.append(behind[p])
        self.s["pages"] = {p: pages[p] for p in order}
        pair["phase"] = "done"
        self.prune()

    # Reihenfolge: self.s["pages"] behält immer die, in der die Seiten ankamen.
    def arranged(self, whole):
        """Die Briefe, wie sie eingescannt wurden. whole hebt auch alle Trennungen auf, sonst bleiben die Briefe bestehen."""
        place = {p: i for i, p in enumerate(self.s["pages"])}
        free = [d for d in self.s["docs"] if not d["filing"]]
        if not whole:
            return sorted(((d, sorted(d["pages"], key=place.get)) for d in free), key=lambda x: place[x[1][0]])
        groups = {}
        for p in sorted((p for d in free for p in d["pages"]), key=place.get):
            x = self.s["pages"][p]
            groups.setdefault(x.get("src") or x.get("run"), []).append(p)
        return [(next((d for d in free if set(d["pages"]) == set(g)), None), g) for g in groups.values()]

    def misplaced(self, whole):
        return [d["pages"] for d in self.s["docs"] if not d["filing"]] != [g for _, g in self.arranged(whole)]

    def arrange(self, whole):
        busy, new = [d for d in self.s["docs"] if d["filing"]], []
        for d, group in self.arranged(whole):
            if d is None:
                d = self.new_doc()
                src = self.s["sources"].get(self.s["pages"][group[0]].get("src"))
                if src:
                    d.update(source=self.s["pages"][group[0]]["src"], original=src["name"])
            d["pages"] = group
            new.append(d)
        self.s["docs"] = busy + new
        for t in self.s["trash"]:  # Gelöschtes bleibt gelöscht, findet beim Zurückholen aber seinen alten Platz.
            x = self.s["pages"][t["page"]]
            home = next((d for d in new if whole and any((self.s["pages"][p].get("src") or self.s["pages"][p].get("run"))
                                                         == (x.get("src") or x.get("run")) for p in d["pages"])), None)
            t.update(index=None, **({"doc": home["id"]} if home else {}))

    def layout(self):
        return {"docs": [{**d, "pages": list(d["pages"])} for d in self.s["docs"]], "trash": [dict(t) for t in self.s["trash"]]}

    def fits(self, old):
        """Ein früherer Stand passt nur, solange dieselben Seiten da sind."""
        return {p for d in old["docs"] for p in d["pages"]} | {t["page"] for t in old["trash"]} == set(self.s["pages"])

    def can_undo(self):
        undo = self.s["undo"]
        return bool(undo) and not any(d["filing"] for d in self.s["docs"]) and self.fits(undo[-1])

    def untouched(self, d):
        """Ein PDF aus dem Eingang, an dem nichts geändert wurde. Es wird nur verschoben, nie neu geschrieben."""
        src = self.s["sources"].get(self.s["pages"][d["pages"][0]].get("src")) if d["pages"] else None
        return bool(src and d["pages"] == src["pages"] and all(
            as_is(p) and not overlaid(p) and not turned(p) for p in map(self.s["pages"].get, d["pages"])))

    def source_file(self, sid):
        return os.path.join(self.dir, f"quelle-{sid}.pdf")

    def prune(self):
        self.s["docs"] = [d for d in self.s["docs"] if d["pages"]]

    def view(self):
        with self.cv:
            pages = {}
            for pid, p in self.s["pages"].items():
                blank = p["ink"] < BLANK_INK and p["words"] < 5
                old = p.get("scan") and (p.get("orig") or not p.get("made"))
                w, h = p["osize"][::-1 if p["oturn"] % 180 else 1] if old else (p["w"], p["h"])
                pages[pid] = {"v": mark(p), "grey": bool(p.get("grey")), "w": w, "h": h, "ocr": "done" if settled(p) else p["ocr"], "blank": blank,
                              "geo": p["geo"], "clean": p["clean"], "tidy": bool(p.get("tidy") or p.get("orig")),
                              "cut": bool(p.get("cut")) and not p.get("src"), "digital": as_is(p),
                              "crop": bool(p.get("made")) if p.get("scan") else not p.get("digital"),
                              # Zwei Fassungen zur Wahl, und hat das Original Text?
                              "both": "scan" if p.get("scan") else "text" if p.get("overlay") else "", "orig": bool(p.get("orig")),
                              "text": bool(p.get("otext", not p.get("overlay")))}
            docs = []
            for d in self.s["docs"]:
                dates = []
                for pid in d["pages"]:
                    dates += [x for x in self.s["pages"][pid]["dates"] if x not in dates]
                docs.append({**d, "dates": dates[:4], "hint": hints.get(d["id"]), "untouched": self.untouched(d)})
            pair = self.s["pair"]
            if pair:
                pair = {"phase": pair["phase"], "fronts": len(pair["fronts"]), "backs": len(pair["backs"]),
                        "flip": self.can_flip()}
            return {
                "docs": docs, "pages": pages, "pair": pair, "undo": self.can_undo(),
                "misplaced": {"pages": self.misplaced(False), "all": self.misplaced(True)}, "trash": [t["page"] for t in self.s["trash"]],
                "filed": self.s["filed"], "history": shared["history"][:12], "scan": dict(self.scan), "recent": shared["recent"], "loading": self.s["loading"], "failed": self.failed,
                "done": shared["done"] if self.dir == SESSIONS["inbox"] else [],
                "default_folder": OPT.get("default_folder") or "",
                "configured": {"scanner": bool(OPT.get("scanner_url")),
                               "nas": bool(OPT.get("nas_host") and OPT.get("nas_password"))},
            }


def read_list(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


BOX = contextvars.ContextVar("box", default="scan")
STORES = {box: Store(folder) for box, folder in SESSIONS.items()}
store = LocalProxy(lambda: STORES[BOX.get()])
shared = {"recent": read_list(RECENT), "history": read_list(HISTORY), "done": read_list(DONE)}
shared_lock = threading.Lock()
SLOTS = threading.Semaphore(3)  # Ein Kern bleibt frei, egal in wie vielen Abteilen gearbeitet wird.


def spawn(target, *args):
    """Neuer Faden im selben Abteil."""
    threading.Thread(target=contextvars.copy_context().run, args=(target, *args), daemon=True).start()


# Scannen -------------------------------------------------------------------

def run_scan(source, duplex, color, side=None):
    did, run = None, new_id()
    try:
        job = store.job = scanner.start(source, duplex, color, DPI)
        if store.cancel:
            scanner.cancel(job)
        for jpeg in scanner.pages(job, lambda: store.cancel):
            pid = new_id()
            for path in (os.path.join(store.dir, f"{pid}-raw.jpg"), store.image(pid)):
                with open(path, "wb") as f:
                    f.write(jpeg)
            with pg.Image.open(store.image(pid)) as im:
                w, h = im.size
            share = pg.ink(store.image(pid))
            log.info("Seite: %d x %d, %d KB", w, h, len(jpeg) // 1024)
            with store.cv:
                store.s["pages"][pid] = {"v": 0, "w": w, "h": h, "ink": share, "ocr": "wait",
                                         "words": 0, "dates": [], "geo": None, "clean": CLEAN, "run": run}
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
        SLOTS.acquire()
        try:
            if job:
                if p.get("scan") and not os.path.exists(os.path.join(store.dir, f"{pid}-raw.jpg")):
                    pdfs.render(store.source_file(p["src"]), p["n"], DPI, os.path.join(store.dir, f"{pid}-raw.jpg"))
                tmp = os.path.join(store.dir, f"{pid}-{v}-neu.jpg")
                r = pg.tidy(store.raw(pid), tmp, job[0], DPI, QUALITY, STRAIGHTEN, job[1])
                with store.cv:
                    if current():
                        os.replace(tmp, store.image(pid))
                        os.replace(tmp + ".grau", store.grey(pid))
                        if not p.get("chosen"):  # Von Hand Gewähltes bleibt.
                            p["grey"] = r["colour"] < COLOURED
                        p.update(geo=r["geo"], w=r["w"], h=r["h"], ink=r["ink"], cut=r["cut"], v=v + 1, tidy=True, made=True, ocr="wait")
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
                    if p.get("scan") and not p.get("made"):
                        p["orig"], status = True, "failed"
                else:
                    status = "failed"
        finally:
            SLOTS.release()
        with store.cv:
            if store.s["pages"].get(pid) is not p:
                store.drop_files(pid)
            elif p["v"] == v:
                if not (job and status == "done"):
                    p.update(ocr=status, words=words, dates=pg.best_dates(text) or p.get("odates", []))
                    store.save()
            elif p["ocr"] == "run" and p["by"] == turn:
                p["ocr"] = "wait"  # Inzwischen geändert: nochmals von vorne.
                store.save()


# Vorschläge für Absender, Dokumentart und Ordner ------------------------------

class Hints:
    """Lernt aus den Dateinamen auf dem NAS und rechnet im Hintergrund, damit nichts warten muss."""

    def __init__(self):
        self.files, self.names, self.version, self.ready = [], suggest.Names([]), 0, {}
        self.lock = threading.Lock()
        try:
            with open(LEARNED, encoding="utf-8") as f:
                self.learned = json.load(f)
        except (OSError, ValueError):
            self.learned = []

    def wake(self):
        for st in STORES.values():
            with st.cv:
                st.cv.notify_all()

    def get(self, did):
        return self.ready.get(did, (None, None))[1]

    def read_names(self):
        """Alle paar Stunden neu, denn abgelegt und umbenannt wird auch am Computer."""
        while LEARN_FROM:
            try:
                began, files = time.monotonic(), nas.names(LEARN_FROM)
                names = suggest.Names(files)
                with self.lock:
                    self.files, self.names = files, names
                    self.version += 1
                self.wake()
                log.info("Namen von %d Dateien gelesen: %.1f s", len(files), time.monotonic() - began)
                time.sleep(6 * 3600)
            except Exception as e:
                log.warning("Dateinamen konnten nicht gelesen werden: %s", e)
                time.sleep(600)

    def text(self, pids):
        out = []
        for p in pids:
            for path in (store.ocr_base(p, store.s["pages"].get(p, {}).get("v")) + ".txt", os.path.join(store.dir, f"{p}-quelle.txt")):
                try:
                    with open(path, encoding="utf-8", errors="replace") as f:
                        out.append(f.read())
                    break
                except OSError:
                    pass
        return "\n".join(out)[:40000]

    def worker(self):
        while True:
            with store.cv:
                job = None
                while job is None:
                    for d in store.s["docs"]:
                        pages = [store.s["pages"][p] for p in d["pages"]]
                        sig = (self.version, tuple((p, x["v"], settled(x)) for p, x in zip(d["pages"], pages)))
                        if all(settled(x) or x.get("otext") for x in pages) and self.ready.get(d["id"], (None,))[0] != sig:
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
                alive = {d["id"] for st in STORES.values() for d in list(st.s["docs"])}
                with self.lock:
                    self.ready = {**{k: v for k, v in self.ready.items() if k in alive}, did: (sig, hint)}
                store.cv.notify_all()

    def learn(self, folder, filename, text):
        """Nach dem Ablegen. Gemerkt werden nur Absender, Web-Adressen und Firmennummern, kein Brieftext."""
        entry = suggest.learn(filename, text)
        with self.lock:
            if entry and entry not in self.learned:
                self.learned = (self.learned + [entry])[-500:]
                write_json(LEARNED, self.learned)
            if LEARN_FROM and (folder + "/").startswith(LEARN_FROM + "/"):
                self.files = self.files + [(folder, filename)]
                self.names = suggest.Names(self.files)
                self.version += 1
        self.wake()


hints = Hints()


# Ablegen -------------------------------------------------------------------

def build(pids, out):
    """Schreibt das PDF. Digitale Seiten kommen unverändert aus dem Original, der Rest aus den Bildern."""
    with store.cv:
        pages = {p: dict(store.s["pages"][p]) for p in pids}
        scans = [p for p in pids if not as_is(pages[p])]
        images = [(store.shown(p), store.ocr_base(p, pages[p]["v"]) + ".pdf") for p in scans]
    if len(scans) == len(pids):
        return pg.merge(images, out, DPI)
    extra = [out + ".scans"]
    try:
        if scans:
            pg.merge(images, extra[0], DPI)
        parts = []
        for p in pids:
            x = pages[p]
            if not as_is(x):
                parts.append((extra[0], scans.index(p) + 1, 0))
                continue
            path, number, text = store.source_file(x["src"]), x["n"], store.ocr_base(p, x["v"]) + ".pdf"
            if overlaid(x) and os.path.exists(text):
                extra.append(f"{out}.{p}")
                pdfs.add_text(path, number, text, extra[-1])
                path, number = extra[-1], 1
            parts.append((path, number, turned(x)))
        pdfs.assemble(parts, out)
    finally:
        for path in extra:
            if os.path.exists(path):
                os.remove(path)


def put_away(src):
    """Legt eine Datei aus dem Eingang in den Ordner für Ersetztes und Gelöschtes. Gibt den Namen dort zurück."""
    try:
        nas.folders(REPLACED_TO)
    except NasError:
        nas.make_folder("/".join(REPLACED_TO.split("/")[:-1]), REPLACED_TO.split("/")[-1])
    name = src["name"]
    if nas.exists(REPLACED_TO, name):
        name = nas.free_name(REPLACED_TO, name) + ".pdf"
    nas.move(src["folder"], src["name"], REPLACED_TO, name)
    return name


def tick(src, **more):
    """Merkt sich, was mit einer Datei aus dem Eingang geschehen ist. Die Liste zeigt es einen Tag lang."""
    now = time.time()
    with shared_lock:
        n = max([int(now * 1000), *(x["n"] + 1 for x in shared["done"][-1:])])
        shared["done"] = [x for x in shared["done"] if x["at"] > now - 86400][-79:] + [
            {"n": n, "from": src["name"], "time": src.get("time"), "at": now, **more}]
        write_json(DONE, shared["done"])


def file_doc(did):
    with store.cv:
        d = store.doc(did, editable=False)
        name, folder, pids = d["name"], d["folder"], list(d["pages"])
    out = os.path.join(store.dir, f"out-{did}.pdf")
    error = suggest = notice = None
    try:
        filename = clean_name(name)
        with store.cv:
            store.cv.wait_for(lambda: all(settled(store.s["pages"][p]) for p in pids))
            sources = {sid: src for sid, src in store.s["sources"].items() if any(store.s["pages"][p].get("src") == sid for p in pids)}
            plain = store.untouched(d)
            # Originale, von denen nach diesem Brief nichts mehr offen ist
            rest = {store.s["pages"][p].get("src") for x in store.s["docs"] if x is not d for p in x["pages"]}
            if any(src.get("partial") and sid not in rest for sid, src in sources.items()):
                notice = "Abgelegt. Das Original liegt noch im Eingang, weil du einen Teil davon geschlossen hast."
            finished = [src for sid, src in sources.items() if sid not in rest and not src.get("partial")]
        for src in sources.values():
            if not nas.unchanged(src["folder"], src["name"], src):
                raise NasError(f"«{src['name']}» wurde inzwischen geändert oder verschoben. Schliesse den Brief und öffne ihn neu.")
        if plain:
            src = next(iter(sources.values()))
            nas.move(src["folder"], src["name"], folder, filename)
            size = src["bytes"]
            tick(src, name=filename, folder=folder, here=folder == src["folder"])
        else:
            build(pids, out)
            size = os.path.getsize(out)
            own = next((x for x in finished if x["folder"] == folder and x["name"].casefold() == filename.casefold()), None)
            # Gleicher Name am gleichen Ort: erst neu speichern, dann das Original weglegen, dann umbenennen.
            first = nas.free_name(folder, filename) + ".pdf" if own else filename
            nas.store(folder, first, out)
            for src in finished:
                if not REPLACED_TO:
                    notice = "Abgelegt. Das Original liegt noch im Eingang."
                    continue
                try:
                    put_away(src)
                    tick(src, name=filename, folder=folder, here=folder == src["folder"])
                except NasError as e:
                    log.warning("Original nicht weggelegt: %s", e)
                    notice = "Abgelegt. Das Original liegt noch im Eingang, es liess sich nicht verschieben."
            if own and not notice:
                nas.move(folder, first, folder, filename)
            elif own:
                filename = first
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
            drop(d)
            store.scan["notice"] = notice
            store.s["filed"].append({"name": filename, "folder": folder, "pages": len(pids)})
            shared["history"] = [{"name": filename, "folder": folder, "pages": len(pids), "bytes": size,
                                  "time": datetime.now(timezone.utc).isoformat(timespec="seconds")}, *shared["history"]][:50]
            write_json(HISTORY, shared["history"])
            shared["recent"] = [folder] + [f for f in shared["recent"] if f != folder][:5]
            write_json(RECENT, shared["recent"])
            if idle():
                clear(keep_filed=True)
        store.save()
    if os.path.exists(out):
        os.remove(out)


def drop(d):
    """Nimmt einen Brief samt Dateien aus dem Abteil. Das NAS bleibt davon unberührt."""
    store.s["docs"].remove(d)
    forget(d["pages"])


def forget(pids):
    for p in list(pids):
        store.s["pages"].pop(p)
        store.drop_files(p)
    used = {p.get("src") for p in store.s["pages"].values()}
    for sid in [x for x in store.s["sources"] if x not in used]:
        store.s["sources"].pop(sid)
        if os.path.exists(store.source_file(sid)):
            os.remove(store.source_file(sid))


def idle():
    return not store.s["docs"] and not store.scan["running"] and not store.s["loading"]


# Eingang --------------------------------------------------------------------

def open_files(names):
    """Öffnet PDFs aus dem Eingang, eines nach dem anderen."""
    for name in names:
        error = None
        try:
            open_file(name)
        except (NasError, pdfs.PdfError) as e:
            error = str(e)
        except Exception:
            log.exception("PDF konnte nicht geöffnet werden")
            error = "Dieses PDF lässt sich nicht öffnen. Details stehen im Protokoll der App."
        with store.cv:
            if name in store.s["loading"]:
                store.s["loading"].remove(name)
            if error:
                store.failed[name] = error
                used = {f"quelle-{sid}.pdf" for sid in store.s["sources"]}
                for x in os.listdir(store.dir):
                    if x.startswith("quelle-") and x not in used:
                        os.remove(os.path.join(store.dir, x))
            store.save()


def open_file(name):
    sid, folder, began = new_id(), OPT.get("default_folder") or "", time.monotonic()
    path = store.source_file(sid)
    known = nas.fetch(folder, name, path)
    added, whole, poor = {}, {"turn": 0, "angle": 0.0, "crop": geometry.WHOLE}, False
    for n, x in enumerate(pdfs.inspect(path), 1):
        pid, bare = new_id(), pdfs.letters(x["text"]) < 25
        w, h = (math.ceil(v * pdfs.PREVIEW_DPI / 72 - .01) for v in x["size"])
        p = {"v": 0, "w": w, "h": h, "ink": 1, "ocr": "done", "words": pdfs.letters(x["text"]) // 5, "dates": pg.best_dates(x["text"]),
             "geo": whole, "clean": False, "tidy": True, "src": sid, "n": n}
        if x["image"]:
            p.update(scan=True, orig=True, oturn=0, osize=[math.ceil(v * pdfs.SCAN_DPI / 72 - .01) for v in x["size"]],
                     otext=not bare, odates=p["dates"], geo=None, clean=CLEAN, tidy=False)
            if not poor and (bare or not x["own"]):
                # Fehlt irgendwo der Text oder liegt etwas schief, wird das ganze PDF hergerichtet.
                probe = store.image(pid)
                pdfs.render(path, n, 100, probe)
                poor = pg.ink(probe) >= BLANK_INK if bare else pdfs.crooked(probe)
                os.remove(probe)
        else:
            p["digital"] = True
            if bare:
                # Weder Text noch Bild: leer, oder Schrift, die nur als Zeichnung vorliegt.
                w, h = pdfs.render(path, n, DPI, store.image(pid))
                p.update(w=w, h=h, ink=pg.ink(store.image(pid)))
                if p["ink"] >= BLANK_INK:
                    p.update(ocr="wait", overlay=True)
        with open(os.path.join(store.dir, f"{pid}-quelle.txt"), "w", encoding="utf-8") as f:
            f.write(x["text"])
        added[pid] = p
    for p in added.values() if poor else ():
        if p.get("scan"):
            p.update(orig=False, ocr="wait")
    stem = name[:-4]
    with store.cv:
        store.s["pages"].update(added)
        store.s["sources"][sid] = {**known, "name": name, "folder": folder, "pages": list(added)}
        d = store.new_doc(added)
        # Ein Name nach dem eigenen Muster bleibt stehen, «Dokument_4711» hilft niemandem.
        d.update(original=name, source=sid, name=stem if suggest.DATE.match(stem) else "")
        store.s["docs"].append(d)
        store.save()
    log.info("PDF geöffnet: %.1f s, %d Seiten, davon %d neu herzurichten", time.monotonic() - began, len(added),
             sum(p["ocr"] == "wait" for p in added.values()))


PREVIEW = threading.Lock()


def preview(pid):
    """Bild einer Seite aus dem Original. Es entsteht erst, wenn es jemand sehen will."""
    with store.cv:
        p = store.s["pages"].get(pid)
        if not p or not (p.get("digital") or p.get("scan")):
            return
        p, target = dict(p), store.shown(pid)
    if not os.path.exists(target):
        with PREVIEW:
            if not os.path.exists(target):
                pdfs.render(store.source_file(p["src"]), p["n"], pdfs.SCAN_DPI if p.get("scan") else pdfs.PREVIEW_DPI, target, turned(p))


def clear(keep_filed=False):
    filed = store.s["filed"] if keep_filed else []
    store.s = {**Store._empty(), "filed": filed, "loading": store.s["loading"]}
    shutil.rmtree(store.dir, ignore_errors=True)
    os.makedirs(store.dir, exist_ok=True)


# Webserver -----------------------------------------------------------------

app = Flask(__name__, static_folder=None)


@app.before_request
def only_home_assistant():
    BOX.set("inbox" if request.args.get("box") == "inbox" else "scan")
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
@app.errorhandler(pdfs.PdfError)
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
    if BOX.get() != "scan":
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
    spawn(run_scan, source, bool(b.get("duplex")) and not side, bool(b.get("color", True)), side)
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
    if request.args.get("size") != "raw":
        preview(pid)
    with store.cv:
        if pid not in store.s["pages"]:
            abort(404)
        path = store.shown(pid)
        if request.args.get("size") == "raw":
            # Vorlage zum Zuschneiden: das Original, nur grob richtig herum.
            turn = (store.s["pages"][pid]["geo"] or {"turn": 0})["turn"]
            small = os.path.join(store.dir, f"{pid}-edit{turn}.jpg")
            if not os.path.exists(small):
                im = pg.Image.open(store.raw(pid))
                im.draft("RGB", (1300, 1800))
                im.thumbnail((1300, 1800))
                geometry.turned(im.convert("RGB"), turn).save(small, "JPEG", quality=82)
            return send_file(small, mimetype="image/jpeg")
        if request.args.get("size") != "thumb":
            return send_file(path, mimetype="image/jpeg")
        v = mark(store.s["pages"][pid])
        thumb = os.path.join(store.dir, f"{pid}-thumb{v}.jpg")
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
        before = store.layout() if kind in ("move", "extract", "split", "merge", "delete", "restore", "sort") else None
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
                at = t["index"]
                if at is None:
                    place = {p: i for i, p in enumerate(s["pages"])}
                    at = next((i for i, p in enumerate(d["pages"]) if place[p] > place[t["page"]]), len(d["pages"]))
                d["pages"].insert(min(at, len(d["pages"])), t["page"])
        elif kind == "sort":
            store.arrange(bool(b.get("whole")))
        elif kind == "undo":
            if not store.can_undo():
                raise UserError("Das lässt sich nicht mehr rückgängig machen.")
            old, now = s["undo"].pop(), {d["id"]: d for d in s["docs"]}
            # Nur die Anordnung geht zurück. Ein inzwischen eingetippter Name bleibt.
            s["docs"] = [{**d, **now.get(d["id"], {}), "pages": d["pages"]} for d in old["docs"]]
            s["trash"] = old["trash"]
        elif kind == "rotate":
            turn = int(b["degrees"]) % 360
            if turn not in (90, 180, 270):
                abort(400)
            for pid in b["pages"]:
                store.doc_of(pid)
                p = s["pages"][pid]
                if p.get("scan") and p.get("orig"):
                    p["oturn"] = (p["oturn"] + turn) % 360
                    continue
                if p.get("scan") and not p.get("made"):
                    raise UserError("Diese Seite wird gerade ausgerichtet.")
                if overlaid(p) and not settled(p):
                    raise UserError("Der Text dieser Seite wird noch erkannt.")
                start = p["geo"] or {"turn": 0, "angle": 0.0, "crop": geometry.WHOLE}
                if os.path.exists(store.image(pid)):
                    p["w"], p["h"] = pg.quick_turn(store.image(pid), turn)
                elif turn % 180:
                    p["w"], p["h"] = p["h"], p["w"]
                if p.get("digital"):
                    # Gedreht wird erst beim Ablegen, der Text gilt weiter.
                    for end in (".txt", ".pdf"):
                        if os.path.exists(store.ocr_base(pid, p["v"]) + end):
                            os.replace(store.ocr_base(pid, p["v"]) + end, store.ocr_base(pid, p["v"] + 1) + end)
                    p.update(geo=geometry.quarter(start, turn), v=p["v"] + 1)
                    continue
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
            if p.get("digital") or p.get("scan") and not p.get("made"):
                raise UserError("Diese Seite ist digital und lässt sich nicht zuschneiden." if p.get("digital") else "Diese Seite wird gerade ausgerichtet.")
            if p.get("scan"):
                p["orig"] = False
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
                if s["pages"][pid].get("tidy") and not as_is(s["pages"][pid]):
                    s["pages"][pid].update(grey=bool(b.get("grey")), chosen=True)
        elif kind == "version":
            # Hergerichtet oder Original. Gespeichert wird, was gewählt ist.
            for pid in b["pages"]:
                store.doc_of(pid)
                p = s["pages"][pid]
                if p.get("scan") or p.get("overlay"):
                    p["orig"] = bool(b.get("orig"))
                    if p.get("scan") and not p["orig"] and not p.get("made") and p["ocr"] != "run":
                        p.update(ocr="wait", tidy=False)
        elif kind == "close":
            # Nichts ändern, die Datei bleibt im Eingang.
            d = store.doc(b["doc"])
            for pid in d["pages"]:
                src = s["sources"].get(s["pages"][pid].get("src"))
                if src:
                    src["partial"] = True  # Ein Teil bleibt ungelöst, also muss das Original bleiben.
            drop(d)
        elif kind == "pair_flip":
            if not store.can_flip():
                raise UserError("Das geht nicht mehr, weil schon Seiten gelöscht oder abgelegt sind.")
            backs = s["pair"]["backs"]
            swap = dict(zip(backs, reversed(backs)))
            for d in s["docs"]:
                d["pages"] = [swap.get(p, p) for p in d["pages"]]
            backs.reverse()
            s["pages"] = {swap.get(p, p): s["pages"][swap.get(p, p)] for p in s["pages"]}
        elif kind == "pair_end":
            if s["pair"] and s["pair"]["phase"] in ("wait", "done"):
                s["pair"] = None
        elif kind == "discard":
            if store.scan["running"] or s["loading"] or any(d["filing"] for d in s["docs"]):
                raise UserError("Bitte warte, bis die laufende Arbeit fertig ist.")
            clear()
        else:
            abort(400)
        store.prune()
        if before and before != store.layout():
            s["undo"] = [x for x in s["undo"] if store.fits(x)][-29:] + [before]
        if idle() and not store.s["trash"]:
            clear(keep_filed=True)
        store.save()
        return state()


@app.get("/api/inbox")
def inbox():
    """Was im Eingang liegt."""
    folder = OPT.get("default_folder") or ""
    # Was nach diesem Zeitpunkt erledigt wird, kann in der Liste noch stehen.
    seen = max([0, *(x["n"] for x in shared["done"])])
    return jsonify(folder=folder, files=nas.files(folder), replaced_to=REPLACED_TO, seen=seen)


@app.post("/api/inbox/open")
def inbox_open():
    """Öffnet Dateien aus dem Eingang."""
    if BOX.get() != "inbox":
        abort(400)
    b = request.get_json()
    names = [str(n) for n in b["names"]][:60]
    if any("/" in n or "\\" in n or not n.lower().endswith(".pdf") for n in names):
        abort(400)
    with store.cv:
        there = {src["name"] for src in store.s["sources"].values()} | set(store.s["loading"])
        names = [n for n in dict.fromkeys(names) if n not in there]
        for n in names:
            store.failed.pop(n, None)
        store.s["loading"] += names
        store.save()
    if names:
        spawn(open_files, names)
    return state()


@app.post("/api/inbox/delete")
def inbox_delete():
    """Legt eine Datei aus dem Eingang zum Gelöschten. Endgültig gelöscht wird hier nie etwas."""
    name = str(request.get_json()["name"])
    if BOX.get() != "inbox" or "/" in name or "\\" in name or not name.lower().endswith(".pdf"):
        abort(400)
    if not REPLACED_TO:
        raise UserError("Dafür braucht es in den Einstellungen der App einen Ordner für Ersetztes und Gelöschtes.")
    folder = OPT.get("default_folder") or ""
    with store.cv:
        if name in store.s["loading"]:
            raise UserError("Diese Datei wird gerade geöffnet.")
        sids = {sid for sid, src in store.s["sources"].items() if src["name"] == name}
        pids = {p for p, x in store.s["pages"].items() if x.get("src") in sids}
        if any(d["filing"] and pids & set(d["pages"]) for d in store.s["docs"]):
            raise UserError("Dieser Brief wird gerade abgelegt.")
        known = next((f for f in nas.files(folder) if f["name"] == name), None)
        if not known:
            raise UserError("Diese Datei liegt nicht mehr im Eingang.")
        stored = put_away({"folder": folder, "name": name})
        tick(known, deleted=True, stored=stored, folder=REPLACED_TO)
        store.failed.pop(name, None)
        for d in store.s["docs"]:
            d["pages"] = [p for p in d["pages"] if p not in pids]
        store.s["trash"] = [t for t in store.s["trash"] if t["page"] not in pids]
        forget(pids)
        store.prune()
        if idle() and not store.s["trash"]:
            clear(keep_filed=True)
        store.save()
    return state()


@app.post("/api/inbox/restore")
def inbox_restore():
    """Holt eine eben gelöschte Datei zurück."""
    n = request.get_json()["n"]
    entry = next((x for x in shared["done"] if x["n"] == n and x.get("deleted")), None)
    if not entry:
        raise UserError("Das lässt sich nicht mehr rückgängig machen. Die Datei liegt noch beim Gelöschten.")
    nas.move(entry["folder"], entry["stored"], OPT.get("default_folder") or "", entry["from"])
    with shared_lock:
        shared["done"] = [x for x in shared["done"] if x["n"] != n]
        write_json(DONE, shared["done"])
    return state()


@app.get("/api/page/<pid>/words")
def page_words(pid):
    """Die Wörter der Seite, so wie sie gerade zu sehen ist. Zum Antippen beim Benennen."""
    with store.cv:
        p = store.s["pages"].get(pid)
        if not p:
            abort(404)
        p, read = dict(p), store.ocr_base(pid, p["v"]) + ".pdf"
    old = p.get("scan") and (p.get("orig") or not p.get("made"))
    if old or p.get("digital") and not overlaid(p):
        found = pdfs.words(store.source_file(p["src"]), p["n"], turned(p))
        return jsonify(ready=bool(found) or as_is(p), words=found)
    if p["ocr"] not in ("done", "failed"):
        return jsonify(ready=False, words=[])
    found = pdfs.words(read, 1, turned(p) if p.get("digital") else 0) if os.path.exists(read) else []
    return jsonify(ready=True, words=found)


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
    if b.get("folder") is None:
        raise UserError("Wähle zuerst einen Ordner.")
    folder = "/".join(split_folder(b.get("folder")))
    with store.cv:
        d = store.doc(b["doc"])
        d.update(name=b["name"], folder=folder, filing=True, error=None, suggest=None)
        store.save()
    spawn(file_doc, d["id"])
    return state()


def start_workers(box):
    BOX.set(box)
    for _ in range(3):
        spawn(page_worker)
    spawn(hints.worker)


if __name__ == "__main__":
    for box in STORES:
        contextvars.copy_context().run(start_workers, box)
    threading.Thread(target=hints.read_names, daemon=True).start()
    from waitress import serve
    log.info("Scan-App bereit")
    serve(app, host="0.0.0.0", port=int(os.environ.get("SCAN_PORT", 8099)), threads=8, ident=None)
