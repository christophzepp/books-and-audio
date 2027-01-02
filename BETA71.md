# Books & Audio 0.1.0-beta.71

Diese Vorabversion enthält auch die [KI-Diagnose aus Beta 69](BETA69.md) und die [Modulprüfungen aus Beta 70](BETA70.md).

## Was sich ändert

1. **Podcast-Abgleich** berücksichtigt gesondert gesperrte Folgen und laufende Metadatenkorrekturen auch bei rPodder und vor einem Kontowechsel. Eine erfolgreiche Rückmeldung zählt nur für die passende Folge, Verbindung und Teilnehmergruppe. Dauerhaft entfernte Folgen können gesondert abgeschlossen werden. Das erzeugt keinen erfundenen Hörstand.
2. **Lidarr-Nachweise** prüfen die Zuordnung zum gesendeten Auftrag, zur Quelle und zum Zeitpunkt. Widersprüche verhindern eine Erfolgsbestätigung und die davon abhängige Bereinigung. Eine Änderung am Intervall lässt die Zielprüfung desselben Kontos zu.
3. **Musikimporte** führen bei einer nachträglichen Bestätigung auch die zugehörige Albumsperre und den Medienindex nach. Fehlt der Dateinachweis, bleibt die Arbeitskopie zur Prüfung erhalten.
4. **Buchkataloge** merken sich die geprüfte Verbindung bereits vor dem Abruf. Eine erfolgreiche Wiederholung bei Chaptarr kann den Fehler desselben Zielprofils schließen. Ein Kontowechsel bestätigt den alten Fall nicht.
5. **Nachtlauf und Sicherungen** unterscheiden Kopia-Regeln derselben Quelle, den Lidarr-Nachlauf und den Abgleich von SnapRAID. Alte Abschlussbelege bleiben dem ursprünglichen Termin zugeordnet. Sie erteilen keine neue Ausführungsfreigabe. Wartende, laufende, eingeplante und bestätigte Hostaufträge sind getrennt erkennbar.
6. **Handlungsbedarf** bündelt Störungsmeldungen und verweist zur passenden Ansicht. CardAndCalSyncer, rPodder und LiveTV-HD melden auch fachliche Fehler bei laufendem Prozess. DAV-Konflikte führen zum betroffenen Paar.
7. **KI und MCP** lesen denselben Zeitplan und dieselben Zähler wie die Startseite. Diagnosefreigaben bleiben auf die jeweilige Aufgabe beschränkt. Die Zusammenfassung enthält keine Auftragsnamen oder Rohprotokolle.
8. **Sicherungen** erfassen auch die Verwaltungsdatenbank, den Zeitplan für den Fortschrittsabgleich und Änderungen an Verbindungen, Ordnern und Podcastzuordnungen. Die Datenbankarchive durchlaufen beim Erstellen eine isolierte Wiederherstellungsprüfung. Der Einstellungsvergleich aktiviert keine alten Zugänge oder Freigaben.

## Vor dem Update

- Den bestehenden Stack, Datenbanken, Zustandsverzeichnisse, Schlüssel und die Hostkonfiguration sichern. Das Datenbankarchiv enthält private Daten. Es gehört an einen geschützten Speicherort. Die Kontoverwaltung zeigt an, welche externen Daten separat zu sichern sind.
- Die bestehenden Volume-Zuordnungen und Konten beibehalten. Über [Dockge](DOCKGE.md) ist das Image `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.71` auswählbar.
- Wer die optionalen Hostdienste verwendet, muss [plan40.py](host_plan40/plan40.py) und beim Wechsel von Beta 68 auch [host67.py](host67.py) gemäß [Serveranleitung](host_plan40/README.md) und [Freigaben](BETA67.md) getrennt aktualisieren. Die bestehenden Zeit- und Freigabedateien erhalten. Ein Containerwechsel installiert keine systemd-Komponenten.
- Vor automatischen Schreibvorgängen im eigenen Betrieb den ersten realen Lauf einschließlich der konfigurierten Kopia-Prüfer, des Lidarr-Nachlaufs und der Hostbelege kontrollieren.

## Nachvollziehbare Prüfungen

Im entpackten Serverpaket prüft `python -B versions25.py --check` den Programmbestand. Die gezielten Gegenproben laufen in der Testumgebung mit `python -B -m unittest test_sync71 test_music71 test_host71 test_links71 test_services71 test_backup71`. Sie verwenden lokale Testzustände und simulierte Dienstantworten. Die UI-Tests im Git-Repository benötigen Node.js und jsdom.
