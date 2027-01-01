# Scan

## Ablauf

1. Papier einlegen, **Scannen** tippen.
2. Ordnen: Antippen zeigt eine Seite gross. Gedrückt halten wählt sie aus, danach lassen sich weitere antippen und zusammen drehen, verschieben, löschen oder zu einem neuen Brief machen. Wer beim Halten weiterzieht, verschiebt direkt. Die Schere trennt zwei Briefe. Unter **Mehr** kommen weitere Seiten dazu.
3. **Benennen**: Namen eintragen, Ordner wählen, **Ablegen**.

Jede Seite wird automatisch ausgerichtet und zugeschnitten. Passt das einmal nicht, hilft in der Grossansicht das Zuschneiden-Symbol. Das Original bleibt bis zum Ablegen erhalten, «Automatisch» stellt den Vorschlag wieder her.

Ein angefangener Stapel bleibt erhalten, auch wenn Home Assistant neu startet. Er gehört nicht zu den Home-Assistant-Backups.

## Konfiguration

- **Adresse des Scanners**: `https://` und die IP-Adresse. Manche Geräte antworten nur über https. Das selbst signierte Zertifikat des Scanners wird nicht geprüft.
- **NAS**: Am besten ein eigener Benutzer, der nur den Zielordner beschreiben darf.
- **Beidseitig scannen**: Der XP-7100 liest beidseitig höchstens 297 mm ab Beginn des Scans. Weil das Papier etwas später beginnt, fehlen unten etwa 2,5 mm. Einseitig ist das nicht so.
- Nach einer Änderung die App neu starten.

## Wenn etwas nicht geht

- *Der Scanner antwortet nicht*: Ist er eingeschaltet, und stimmt die IP-Adresse noch?
- *Das NAS lehnt Benutzer oder Passwort ab*: Passwort in der Konfiguration neu eintragen, App neu starten.
- Alles andere steht im Protokoll der App.
