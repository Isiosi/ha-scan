"""Ordner lesen und PDFs ablegen, per SMB und nur unterhalb des eingestellten Ordners."""
import hashlib
import ntpath
import re
import unicodedata

import smbclient
import smbclient.path
from smbclient._io import SMBFileTransaction, SMBRawIO, set_info
from smbprotocol.exceptions import (
    LogonFailure, SMBAuthenticationError, SMBException, SMBOSError,
)
from smbprotocol.file_info import FileRenameInformation
from smbprotocol.open import CreateOptions, FilePipePrinterAccessMask


class NasError(Exception):
    pass


class NameTaken(NasError):
    pass


FORBIDDEN = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def clean_name(name):
    """Prüft einen Dateinamen so, dass NAS und OneDrive ihn beide annehmen."""
    name = unicodedata.normalize("NFC", name or "").strip()
    if name.lower().endswith(".pdf"):
        name = name[:-4].rstrip()
    if not name:
        raise NasError("Der Name fehlt noch.")
    if FORBIDDEN.search(name):
        raise NasError('Diese Zeichen gehen nicht im Namen: \\ / : * ? " < > |')
    if name.startswith((".", "~$")) or name.endswith("."):
        raise NasError("Der Name darf nicht mit einem Punkt beginnen oder enden.")
    if len(name.encode()) > 200:
        raise NasError("Der Name ist zu lang.")
    return name + ".pdf"


def split_folder(folder):
    parts = [p for p in (folder or "").split("/") if p]
    for p in parts:
        if p in (".", "..") or FORBIDDEN.search(p):
            raise NasError("Dieser Ordner ist ungültig.")
    return parts


def missing(e):
    """NAS-Geräte melden «gibt es nicht» unterschiedlich."""
    return e.errno == 2 or getattr(e, "ntstatus", 0) in (0xC000000F, 0xC0000034, 0xC000003A)


def _rename(source, target, auth):
    try:
        smbclient.rename(source, target, **auth)
    except SMBOSError as e:
        # smbclient prüft zuerst das Ziel und kennt nur eine der Antworten für «gibt es nicht».
        if getattr(e, "ntstatus", 0) != 0xC000000F or not smbclient.path.exists(source, **auth):
            raise
        with SMBRawIO(source, mode="r", share_access="rwd", desired_access=FilePipePrinterAccessMask.DELETE,
                      create_options=CreateOptions.FILE_OPEN_REPARSE_POINT, **auth) as f:
            with SMBFileTransaction(f) as change:
                info = FileRenameInformation()
                info["replace_if_exists"] = False
                info["file_name"] = target.lstrip("\\").split("\\", 2)[2]
                set_info(change, info)


class Nas:
    def __init__(self, host, share, path, user, password):
        self.host, self.share, self.user, self.password = host, share, user, password
        self.root = [p for p in re.split(r"[\\/]", path or "") if p]

    def _path(self, *parts):
        return ntpath.join(rf"\\{self.host}\{self.share}", *self.root, *parts)

    def _run(self, fn):
        if not (self.host and self.share and self.user and self.password):
            raise NasError("Die Angaben zum NAS fehlen noch in den Einstellungen der App.")
        auth = {"username": self.user, "password": self.password, "connection_timeout": 10}
        for last in (False, True):
            try:
                return fn(auth)
            except (LogonFailure, SMBAuthenticationError) as e:
                smbclient.reset_connection_cache(fail_on_error=False)
                raise NasError("Das NAS lehnt Benutzer oder Passwort ab.") from e
            except SMBOSError:
                raise
            except (SMBException, ValueError, OSError) as e:
                # Nach längerer Pause ist die Verbindung tot: einmal neu aufbauen.
                smbclient.reset_connection_cache(fail_on_error=False)
                if last:
                    raise NasError("Das NAS ist nicht erreichbar.") from e

    def folders(self, folder):
        parts = split_folder(folder)

        def work(auth):
            with smbclient.scandir(self._path(*parts), **auth) as it:
                names = [e.name for e in it if e.is_dir()]
            hidden = (".", "#", "@", "$")
            return sorted((n for n in names if not n.startswith(hidden)), key=str.casefold)
        try:
            return self._run(work)
        except SMBOSError as e:
            raise NasError(self._explain(e, "Der Ordner lässt sich nicht öffnen.")) from e

    def make_folder(self, parent, name):
        """Legt einen Unterordner an und gibt seinen Pfad zurück."""
        name = unicodedata.normalize("NFC", " ".join((name or "").split())).rstrip(". ")
        if not name or name.startswith(("~", ".")) or len(name) > 120 or FORBIDDEN.search(name) \
                or re.fullmatch(r"(con|prn|aux|nul|com\d|lpt\d|desktop\.ini|\.lock)", name, re.I) or "_vti_" in name:
            raise NasError('Dieser Ordnername geht nicht. Nicht erlaubt sind / \\ : * ? " < > | und ein paar reservierte Namen.')
        parts = split_folder(parent)
        if any(f.casefold() == name.casefold() for f in self.folders("/".join(parts))):
            raise NameTaken("Diesen Ordner gibt es hier schon.")
        try:
            self._run(lambda auth: smbclient.mkdir(self._path(*parts, name), **auth))
        except SMBOSError as e:
            if e.errno == 17:
                raise NameTaken("Diesen Ordner gibt es hier schon.") from e
            raise NasError(self._explain(e, "Der Ordner konnte nicht angelegt werden.")) from e
        return "/".join([*parts, name])

    def free(self):
        """Freier Platz in Bytes, oder None, wenn das NAS ihn nicht verrät."""
        try:
            return self._run(lambda auth: smbclient.stat_volume(self._path(), **auth).caller_available_size)
        except Exception:  # Nicht jedes NAS kennt diese Abfrage, und wichtig ist sie nicht.
            return None

    def names(self, folder, limit=20000):
        """Alle PDF-Namen unterhalb eines Ordners als (Ordner, Name). Nur Namen, keine Inhalte."""
        found, todo = [], ["/".join(split_folder(folder))]

        def work(auth):
            with smbclient.scandir(self._path(*split_folder(here)), **auth) as it:
                return [(e.name, e.is_dir()) for e in it]
        while todo and len(found) < limit:
            here = todo.pop()
            try:
                entries = self._run(work)
            except SMBOSError:
                continue  # Kein Zugriff oder inzwischen weg
            for name, is_dir in entries:
                if name.startswith((".", "#", "@", "$")):
                    continue
                if is_dir:
                    if not re.search(r"backup|archiv|papierkorb", name, re.I):
                        todo.append(f"{here}/{name}" if here else name)
                elif name.lower().endswith(".pdf"):
                    found.append((here, unicodedata.normalize("NFC", name)))
        return found

    def files(self, folder):
        """Die PDFs in einem Ordner, neuste zuerst."""
        def work(auth):
            found = []
            with smbclient.scandir(self._path(*split_folder(folder)), **auth) as it:
                for e in it:
                    if e.name.lower().endswith(".pdf") and not e.name.startswith((".", "~")) and not e.is_dir():
                        st = e.stat()
                        found.append({"name": e.name, "bytes": st.st_size, "time": st.st_mtime})
            return sorted(found, key=lambda f: -f["time"])
        try:
            return self._run(work)
        except SMBOSError as e:
            raise NasError(self._explain(e, "Der Ordner konnte nicht gelesen werden.")) from e

    def fetch(self, folder, name, target):
        """Kopiert eine Datei vom NAS. Gibt Grösse und Datum zurück, um Änderungen zu bemerken."""
        source = self._path(*split_folder(folder), name)

        def work(auth):
            st = smbclient.stat(source, **auth)
            with smbclient.open_file(source, mode="rb", share_access="r", **auth) as f, open(target, "wb") as out:
                while chunk := f.read(1 << 20):
                    out.write(chunk)
            return {"bytes": st.st_size, "time": st.st_mtime}
        try:
            return self._run(work)
        except SMBOSError as e:
            if missing(e):
                raise NasError("Diese Datei liegt nicht mehr hier.") from e
            raise NasError(self._explain(e, "Die Datei konnte nicht gelesen werden.")) from e

    def unchanged(self, folder, name, known):
        try:
            st = self._run(lambda auth: smbclient.stat(self._path(*split_folder(folder), name), **auth))
        except SMBOSError as e:
            if missing(e):
                return False
            raise NasError(self._explain(e, "Die Datei konnte nicht geprüft werden.")) from e
        return st.st_size == known["bytes"] and abs(st.st_mtime - known["time"]) < 2

    def move(self, folder, name, to, new):
        """Verschiebt und benennt um, ohne die Datei selbst anzufassen. Überschreibt nie."""
        same = "/".join(split_folder(folder)) == "/".join(split_folder(to))
        if same and name == new:
            return
        if not (same and name.casefold() == new.casefold()) and self.exists(to, new):
            raise NameTaken("In diesem Ordner gibt es schon eine Datei mit diesem Namen.")
        source, target = self._path(*split_folder(folder), name), self._path(*split_folder(to), new)
        try:
            self._run(lambda auth: _rename(source, target, auth))
        except SMBOSError as e:
            if e.errno == 17:
                raise NameTaken("In diesem Ordner gibt es schon eine Datei mit diesem Namen.") from e
            raise NasError(self._explain(e, "Die Datei konnte nicht verschoben werden.")) from e
        if not self.exists(to, new):
            raise NasError("Die Datei ist nicht am neuen Ort angekommen.")

    def exists(self, folder, name):
        parts = split_folder(folder)

        def work(auth):
            try:
                smbclient.stat(self._path(*parts, name), **auth)
                return True
            except SMBOSError as e:
                if missing(e):
                    return False
                raise
        try:
            return self._run(work)
        except SMBOSError as e:
            raise NasError(self._explain(e, "Der Ordner lässt sich nicht öffnen.")) from e

    def free_name(self, folder, name):
        stem, n = name[:-4], 2
        while self.exists(folder, f"{stem} ({n}).pdf"):
            n += 1
        return f"{stem} ({n})"

    def store(self, folder, name, source):
        """Legt die Datei ab, liest sie zurück und vergleicht. Überschreibt nie."""
        target = self._path(*split_folder(folder), name)
        data = open(source, "rb").read()
        want = hashlib.sha256(data).hexdigest()
        if self.exists(folder, name):
            raise NameTaken("In diesem Ordner gibt es schon eine Datei mit diesem Namen.")

        def write(auth):
            created = False
            try:
                with smbclient.open_file(target, mode="xb", **auth) as f:
                    created = True
                    for i in range(0, len(data), 1 << 20):
                        f.write(data[i:i + (1 << 20)])
                got = hashlib.sha256()
                with smbclient.open_file(target, mode="rb", share_access="r", **auth) as f:
                    while chunk := f.read(1 << 20):
                        got.update(chunk)
                if got.hexdigest() != want:
                    raise NasError("Die Datei ist unvollständig angekommen.")
            except Exception:
                # Nur wegräumen, was dieser Versuch selbst angelegt hat.
                if created:
                    try:
                        smbclient.remove(target, **auth)
                    except Exception:
                        pass
                raise
        try:
            self._run(write)
        except SMBOSError as e:
            if e.errno == 17:
                raise NameTaken("In diesem Ordner gibt es schon eine Datei mit diesem Namen.") from e
            raise NasError(self._explain(e, "Das NAS hat die Datei nicht angenommen.")) from e

    @staticmethod
    def _explain(e, fallback):
        if missing(e):
            return "Diesen Ordner gibt es auf dem NAS nicht."
        return {
            13: "Der NAS-Benutzer hat hier keine Rechte.",
            28: "Auf dem NAS ist kein Platz mehr.",
        }.get(e.errno, fallback)
