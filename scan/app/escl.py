"""Steuert den Scanner über eSCL (AirScan), ohne Treiber und ohne Hersteller-App."""
import re
import time
import xml.etree.ElementTree as ET
from urllib.parse import urlparse

import requests
import urllib3

# Scanner im Heimnetz haben selbst signierte Zertifikate, die sich nicht prüfen
# lassen. Das betrifft nur die Verbindung zur eingestellten Scanner-Adresse.
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

PWG = "http://www.pwg.org/schemas/2010/12/sm"
SCAN = "http://schemas.hp.com/imaging/escl/2011/05/03"

SETTINGS = """<?xml version="1.0" encoding="UTF-8"?>
<scan:ScanSettings xmlns:scan="{SCAN}" xmlns:pwg="{PWG}">
  <pwg:Version>2.63</pwg:Version>
  <pwg:ScanRegions>
    <pwg:ScanRegion>
      <pwg:ContentRegionUnits>escl:ThreeHundredthsOfInches</pwg:ContentRegionUnits>
      <pwg:XOffset>0</pwg:XOffset>
      <pwg:YOffset>0</pwg:YOffset>
      <pwg:Width>2480</pwg:Width>
      <pwg:Height>3508</pwg:Height>
    </pwg:ScanRegion>
  </pwg:ScanRegions>
  <pwg:InputSource>{source}</pwg:InputSource>{duplex}
  <scan:ColorMode>{color}</scan:ColorMode>
  <scan:XResolution>{dpi}</scan:XResolution>
  <scan:YResolution>{dpi}</scan:YResolution>
  <pwg:DocumentFormat>image/jpeg</pwg:DocumentFormat>
  <scan:DocumentFormatExt>image/jpeg</scan:DocumentFormatExt>
</scan:ScanSettings>"""


class ScannerError(Exception):
    """Fehler mit einer Meldung, die man so anzeigen kann."""


ADF_MESSAGES = {
    "ScannerAdfJam": "Papierstau im Einzug. Bitte Papier entfernen und neu einlegen.",
    "ScannerAdfHatchOpen": "Die Abdeckung des Einzugs ist offen.",
    "ScannerAdfMultipickDetected": "Der Einzug hat mehrere Blätter auf einmal erwischt.",
    "ScannerAdfMispick": "Der Einzug konnte das Blatt nicht einziehen.",
    "ScannerAdfEmpty": "Im Einzug liegt kein Papier.",
}


class Scanner:
    def __init__(self, url):
        self.base = url.rstrip("/")
        self.http = requests.Session()
        self.http.verify = False
        # Nie über einen Proxy: Der Scanner steht im eigenen Netz.
        self.http.trust_env = False

    def _request(self, method, path, timeout=10, **kw):
        try:
            return self.http.request(method, self.base + path, timeout=timeout, **kw)
        except requests.RequestException as e:
            raise ScannerError("Der Scanner antwortet nicht. Ist er eingeschaltet?") from e

    def status(self, timeout=5):
        r = self._request("GET", "/eSCL/ScannerStatus", timeout=timeout)
        if r.status_code != 200:
            raise ScannerError(f"Der Scanner meldet einen Fehler ({r.status_code}).")
        try:
            root = ET.fromstring(r.content)
        except ET.ParseError as e:
            raise ScannerError("Der Scanner hat unverständlich geantwortet.") from e
        return {
            "state": root.findtext(f"{{{PWG}}}State") or "Unknown",
            "adf": root.findtext(f"{{{SCAN}}}AdfState") or "Unknown",
        }

    def start(self, source, duplex, color, dpi):
        """Startet einen Scan und gibt den Pfad des Auftrags zurück."""
        feeder = source == "feeder"
        body = SETTINGS.format(
            SCAN=SCAN, PWG=PWG, dpi=dpi,
            source="Feeder" if feeder else "Platen",
            duplex=f"\n  <scan:Duplex>{'true' if duplex else 'false'}</scan:Duplex>" if feeder else "",
            color="RGB24" if color else "Grayscale8",
        )
        for attempt in range(6):
            r = self._request("POST", "/eSCL/ScanJobs", timeout=30, data=body.encode(),
                              headers={"Content-Type": "text/xml"})
            if r.status_code == 201:
                # Der Scanner nennt manchmal eine Adresse, die er selbst nicht
                # bedient (http statt https). Darum zählt nur der Pfad.
                path = urlparse(r.headers.get("Location", "")).path.rstrip("/")
                if not re.search(r"/ScanJobs/[^/]+$", path):
                    raise ScannerError("Der Scanner hat den Auftrag nicht bestätigt.")
                return path
            if r.status_code != 503:
                break
            time.sleep(2)
        if r.status_code == 503:
            raise ScannerError("Der Scanner ist gerade beschäftigt. Versuch es gleich nochmals.")
        if r.status_code == 409 and feeder:
            raise ScannerError(ADF_MESSAGES["ScannerAdfEmpty"])
        raise ScannerError(f"Der Scanner hat den Auftrag abgelehnt ({r.status_code}).")

    def pages(self, job, cancelled=lambda: False):
        """Liefert die Seiten eines Auftrags nacheinander als JPEG."""
        count, busy_since = 0, None
        while not cancelled():
            r = self._request("GET", job + "/NextDocument", timeout=120)
            if r.status_code == 200:
                if not r.content.startswith(b"\xff\xd8"):
                    raise ScannerError("Der Scanner hat kein Bild geliefert.")
                count, busy_since = count + 1, None
                yield r.content
            elif r.status_code in (404, 410):
                break
            elif r.status_code == 503:
                busy_since = busy_since or time.monotonic()
                if time.monotonic() - busy_since > 90:
                    raise ScannerError("Der Scanner liefert keine weiteren Seiten mehr.")
                time.sleep(1)
            else:
                self._raise_adf(f"Der Scan ist abgebrochen ({r.status_code}).")
        else:
            self.cancel(job)
            return
        # Nach einem Papierstau endet der Auftrag wie nach der letzten Seite.
        # Nur der Status verrät, dass Seiten fehlen könnten.
        try:
            adf = self.status()["adf"]
        except ScannerError:
            adf = ""
        if adf in ADF_MESSAGES and adf != "ScannerAdfEmpty":
            raise ScannerError(ADF_MESSAGES[adf] + " Es könnten Seiten fehlen.")
        if not count:
            raise ScannerError("Der Scanner hat keine Seite geliefert.")

    def _raise_adf(self, fallback):
        try:
            adf = self.status()["adf"]
        except ScannerError:
            adf = ""
        raise ScannerError(ADF_MESSAGES.get(adf, fallback))

    def cancel(self, job):
        try:
            self._request("DELETE", job)
        except ScannerError:
            pass
