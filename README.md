# HA Scan

Eine App für Home Assistant, die Briefe über einen Netzwerkscanner mit eSCL (AirScan) einliest und als durchsuchbare PDFs auf einem NAS ablegt. Alles läuft im Heimnetz, ohne Cloud, ohne Konto und ohne Hersteller-App. Entwickelt für den Epson XP-7100.

- Ein- und beidseitig aus dem Einzug oder vom Flachbett scannen
- Leere Seiten werden markiert, gelöscht wird erst auf Tippen
- Seiten verschieben, drehen, löschen und einen Stapel in mehrere Briefe trennen
- Das Dokument beim Benennen gross lesen, Datum aus dem Text übernehmen
- Automatisch geradegerückt, zugeschnitten und aufgehellt, von Hand korrigierbar
- Beidseitig automatisch oder in zwei Durchgängen, dann sortiert die App die Rückseiten ein
- Mehrere Seiten auswählen und gemeinsam bearbeiten
- Vorschläge für Absender, Dokumentart und Ordner, gelernt aus den eigenen Dateinamen
- PDFs aus einem Eingangsordner mit denselben Werkzeugen benennen und ablegen. Digitale PDFs bleiben dabei unverändert, Scans gibt es ausgerichtet oder als Original
- Wörter im Dokument antippen, um sie in den Namen zu übernehmen
- Texterkennung mit Tesseract, auf dem Kopf stehende Seiten werden gedreht
- Ablage per SMB. Es wird nie eine Datei überschrieben, und die Scans werden erst gelöscht, wenn die Kopie auf dem NAS geprüft ist

## Installieren

1. In Home Assistant im App-Store dieses Repository hinzufügen: `https://github.com/Isiosi/ha-scan`
2. «Scan» installieren, in der Konfiguration Scanner und NAS eintragen, starten
3. «Scan» erscheint in der Seitenleiste

Einzelheiten stehen in [scan/DOCS.md](scan/DOCS.md).

## Aufbau

| Datei | Aufgabe |
|---|---|
| `scan/app/server.py` | Webserver, aktueller Stapel, Hintergrundarbeiten |
| `scan/app/escl.py` | Scanner steuern |
| `scan/app/pages.py` | Leere Seiten, Drehen, Texterkennung, PDF, Datumssuche |
| `scan/app/geometry.py` | Neigung und Papierkanten finden, zuschneiden, aufhellen |
| `scan/app/tidy.py` | Eigener Prozess je Seite für diese Arbeit |
| `scan/app/suggest.py` | Vorschläge für Name und Ordner |
| `scan/app/pdfs.py` | Vorhandene PDFs prüfen, anzeigen und neu zusammensetzen |
| `scan/app/nas.py` | Ordner lesen, PDFs holen, verschieben und ablegen |
| `scan/app/static/` | Oberfläche (HTML, CSS, JavaScript) und die Schrift Archivo unter der SIL Open Font License |
| `tests/run.py` | Ganzer Ablauf mit simuliertem Scanner und NAS |

Für ein Update die Version in `scan/config.yaml` erhöhen und `scan/CHANGELOG.md` ergänzen. Home Assistant baut die App auf dem Gerät selbst.

Tests (brauchen Tesseract, qpdf, poppler-utils, Port 445 und `pip install -r scan/requirements.txt impacket`): `python3 tests/run.py`

In dieses Repository gehören keine Zugangsdaten und keine echten Dokumente.
