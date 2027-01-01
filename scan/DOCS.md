# Scan

## Ablauf

1. Papier einlegen, **Scannen** tippen.
2. Ordnen: Seite antippen für die Grossansicht, gedrückt halten zum Verschieben. Die Schere trennt zwei Briefe. Unter **Mehr** kommen weitere Seiten dazu.
3. **Benennen**: Namen eintragen, Ordner wählen, **Ablegen**.

Ein angefangener Stapel bleibt erhalten, auch wenn Home Assistant neu startet. Er gehört nicht zu den Home-Assistant-Backups.

## Konfiguration

- **Adresse des Scanners**: `https://` und die IP-Adresse. Manche Geräte antworten nur über https. Das selbst signierte Zertifikat des Scanners wird nicht geprüft.
- **NAS**: Am besten ein eigener Benutzer, der nur den Zielordner beschreiben darf.
- Nach einer Änderung die App neu starten.

## Wenn etwas nicht geht

- *Der Scanner antwortet nicht*: Ist er eingeschaltet, und stimmt die IP-Adresse noch?
- *Das NAS lehnt Benutzer oder Passwort ab*: Passwort in der Konfiguration neu eintragen, App neu starten.
- Alles andere steht im Protokoll der App.
