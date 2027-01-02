# Books & Audio 0.1.0-beta.72

Diese Vorabversion korrigiert 28 Befunde aus der Modulprüfung von Beta 71. Die Nummern in Klammern entsprechen den Regressionstests im Quellcode.

## Änderungen

1. **Podcast-Hörstände** (01, 02, 13, 14) · rPodder trennt pausierte Zeiträume und reine Beobachtungen von bestätigten Übertragungen. MinusPod prüft Konto und Abonnements vor der Freigabe erneut. Eine bestätigte Floppy-Zustellung schließt nachweislich ersetzte Altvorgänge desselben Hörvorgangs.
2. **Musikimport** (03, 19–23) · Manuelle und automatische Bereinigung prüfen Index und Ziel. Veraltete Verknüpfungen lassen sich nachprüfen. Fehlende Tags zählen bei der Erkennung als unbekannt. Die Zuordnung unterscheidet Live- und Studioaufnahmen. Ein fehlendes Importziel lässt sich nach einer neuen Vorschau gezielt wieder aufnehmen. Ein Auftrag erscheint in der Übersicht nur einmal.
3. **Benachrichtigungen** (04, 05) · Beim Wechsel der Versandwege bleibt festgehalten, welcher Weg eine Meldung übernommen hat. Bei voller Warteschlange bleiben kritische Meldungen verschlüsselt vorgemerkt. Unklare Zustellbestätigungen bleiben sichtbar.
4. **Nachtlauf** (06, 07) · Die Nachprüfung für SnapRAID muss zum vorgesehenen Termin passen. Die Abschlussanzeige berücksichtigt auch den NeutArr-Nachlauf und unterscheidet reguläre Verschiebungen von fehlenden Belegen.
5. **Dienstüberwachung** (08–12) · Floppy, die Buchdienste und Lidarr zeigen fehlgeschlagene Abrufe unabhängig vom Prozessstatus. Drei aufeinanderfolgende Fehler lösen einen Vorfall aus. Eine erfolgreiche Abfrage desselben Profils beendet ihn. DAV und LiveTV räumen veraltete Hinweise bei Konfigurationswechseln auf.
6. **Buchkataloge** (15–18) · Konten und Bibliothekszuordnungen grenzen Konflikte voneinander ab. Fällt der führende Katalog aus, bleiben offene Zielkonflikte erhalten. Der Einstellungsvergleich erkennt bestätigte Referenzbestände anhand ihrer gebundenen Prüfsummen.
7. **Zentrale Prüfung** (24, 25) · Die Hörspielprüfung liest den Katalog seitenweise aus einem gemeinsamen Datenstand. Bei 1.500 belegten Plätzen speichert sie neue Fälle separat und setzt die übrigen Prüfungen fort. Eine erneute Prüfung schützt vor Aktionen auf Basis veralteter Daten.
8. **KI-Freigaben** (26–28) · Neue Freigaben erreichen bereits offene Fälle. Geerbte Vorschläge bleiben an ihren Dienst gebunden. Nach Ablauf der Aufbewahrungsfrist kann wieder ein neuer Vorschlag entstehen.

## Update

- Den Stack samt Datenbanken, Zustandsverzeichnissen, Schlüsseln und Hostkonfiguration vor dem Wechsel sichern. Die vorhandenen Volumes und Zugangsdaten beibehalten. Diese Version benötigt keine Änderung an den Hostdiensten.
- Ältere MinusPod-Verbindungen ohne eindeutigen Kontonachweis vor der Verwendung erneut prüfen. Alte KI-Vorschläge ohne belegte Dienstbindung verwerfen und neu bewerten.
- Für die Wiederaufnahme eines früher bestätigten Archivimports zuerst Quelle und Ziel prüfen. Nur die aktuell vorgeschlagene Titel-ID mit dem zugehörigen Nachweis bestätigen. Der frühere Importbeleg bleibt erhalten.

## Prüfung

Die sechs Testmodule `test_sync72`, `test_music72`, `test_ops72`, `test_services72`, `test_central72` und `test_ai72` stellen die Befunde mit isolierten Daten nach. Jeder Fall hat die entsprechende Nummer im Testnamen. Die GUI-Prüfungen im GitHub-Quellstand ergänzen diese Tests.
