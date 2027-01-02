# Scan

## Ablauf

1. Papier einlegen, **Scannen** tippen.
2. Ordnen: Antippen zeigt eine Seite gross, Wischen blättert dort zur nächsten. Gedrückt halten wählt sie aus, danach lassen sich weitere antippen und zusammen drehen, verschieben, löschen oder zu einem neuen Brief machen. Wer beim Halten weiterzieht, verschiebt direkt. Die Schere trennt zwei Briefe. **Rückgängig** nimmt den letzten Schritt zurück, **Wie eingescannt** stellt die Reihenfolge aus dem Scanner wieder her. Mit **Weitere Seiten** kommen weitere Seiten dazu.
3. **Benennen**: Namen eintragen, Ordner wählen, **Ablegen**. Datum, Absender, Dokumentart und passende Ordner lassen sich antippen, nochmals antippen nimmt sie wieder heraus. In der Ordnerwahl lässt sich auch ein neuer Ordner anlegen. Auch Wörter im Brief lassen sich antippen: Ein Tipp nimmt ein Wort, gedrückt halten die Zeile, ziehen einen ganzen Satz. Nochmals antippen nimmt es wieder heraus.

Jede Seite wird automatisch ausgerichtet und zugeschnitten. Passt das einmal nicht, hilft in der Grossansicht das Zuschneiden-Symbol. Das Original bleibt bis zum Ablegen erhalten, «Automatisch» stellt den Vorschlag wieder her.

Auf dem Computer erscheint die angeklickte Seite rechts gross. Die Pfeiltasten blättern, Entf löscht, Esc hebt eine Auswahl auf.

Ob eine Seite farbig oder schwarz-weiss ist, erkennt die App selbst. Schon ein kleiner Stempel oder eine blaue Unterschrift zählt als Farbe. Unten links im Bild lässt es sich umschalten.

Ein angefangener Stapel bleibt erhalten, auch wenn Home Assistant neu startet. Er gehört nicht zu den Home-Assistant-Backups.

## PDFs aus dem Eingang

Das Abteil **Eingang** zeigt die PDFs, die direkt im vorgeschlagenen Ordner liegen, zum Beispiel `00 Eingang`. Antippen öffnet eines, **Alle durchgehen** nimmt sie der Reihe nach. Ordnen und Benennen gehen wie beim Scannen, auch trennen und verbinden.

- **Digitale PDFs** bleiben Byte für Byte gleich und werden nur umbenannt und verschoben.
- **Scans** werden ausgerichtet und durchsuchbar gemacht, sobald eine Seite schief liegt oder keinen Text hat. Unten links im Bild lässt sich zwischen **Ausgerichtet** und **Original** wechseln. Gespeichert wird, was gewählt ist. Liegt ein Scan schon gerade und hat Text, ist das Original vorgewählt. Musste die App ein PDF neu schreiben, kommt das alte in den **Ordner für Ersetztes und Gelöschtes**.
- **Löschen** verschiebt eine Datei ebenfalls dorthin. Bis Mitternacht lässt sie sich in der Liste zurückholen. Endgültig löscht die App nie etwas.
- **Erledigtes** bleibt bis Mitternacht grau und durchgestrichen in der Liste.
- **Überspringen** schliesst ein PDF, ohne etwas daran zu ändern.
- Ändert sich eine Datei, während sie offen ist, fasst die App sie nicht an und sagt es.
- PDFs, die zum Öffnen ein Passwort brauchen, kann die App nicht lesen.

Beide Abteile sind unabhängig: Ein Stapel vom Scanner kann offen bleiben, während man den Eingang aufräumt.

## Konfiguration

- **Adresse des Scanners**: `https://` und die IP-Adresse. Manche Geräte antworten nur über https. Das selbst signierte Zertifikat des Scanners wird nicht geprüft.
- **NAS**: Am besten ein eigener Benutzer, der nur den Zielordner beschreiben darf.
- **Vorgeschlagener Ordner**: Zugleich der Ordner für das Abteil Eingang.
- **Vorschläge lernen aus**: Ein Ordner mit Dateien, die nach dem Muster `2026-03-01 Absender Dokumentart.pdf` benannt sind. Die App liest davon alle sechs Stunden die Namen, nie die Inhalte. Ordner mit «Archiv» oder «Backup» im Namen lässt sie aus. Nach dem Ablegen merkt sie sich zusätzlich Web-Adresse und Firmennummer eines Absenders, aber keinen Brieftext.
- **Beidseitig scannen**: Der XP-7100 liest beidseitig höchstens 297 mm ab Beginn des Scans. Weil das Papier etwas später beginnt, fehlen unten etwa 2,5 mm. Einseitig ist das nicht so. Ist der untere Rand wichtig, hilft **Beidseitig in zwei Durchgängen** unter **Weitere Optionen**.
- **Beidseitig in zwei Durchgängen**: Gilt jeweils für einen Stapel. Zuerst alle Vorderseiten scannen. Dann den ganzen Stapel mit den Rückseiten nach oben wieder einlegen, ohne die Blätter umzuordnen, und die Rückseiten scannen. Die App rechnet damit, dass das letzte Blatt nun zuoberst liegt. Passt die Zuordnung nicht, hilft **Umkehren**.
- Nach einer Änderung die App neu starten.

## Wenn etwas nicht geht

- *Der Scanner antwortet nicht*: Ist er eingeschaltet, und stimmt die IP-Adresse noch?
- *Das NAS lehnt Benutzer oder Passwort ab*: Passwort in der Konfiguration neu eintragen, App neu starten.
- Alles andere steht im Protokoll der App.
