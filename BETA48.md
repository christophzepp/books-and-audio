# Beta 48 · Gemeinsame Mediendatenbank

Books & Audio speichert abgeleitete Nachweise im privaten Verzeichnis `$BA22_ROOT/media48`. Die SQLite-Datei `media.sqlite` verwendet WAL und bleibt auf dem Zustandsspeicher. Für den Betrieb sollte dieser auf der internen NVMe liegen. Sicherungen korrigierter Musikdateien und temporäre Prüfkopien befinden sich ebenfalls dort. Für eine konsistente Sicherung den SQLite-Backupmechanismus nutzen oder den Stack anhalten und das gesamte Verzeichnis einschließlich der Sicherungsordner kopieren.

Unter **Musik → Bibliothekspflege und Mediennachweise → Medienindex auf der NVMe** lassen sich Einträge nach Medium, Kennung, Pfad oder Titel suchen. Die Bedienoberfläche zeigt den letzten geprüften Zustand, zugehörige Nachweise mit demselben Pfad oder derselben Prüfsumme, technische Ergebnisse und den Verlauf der Reparaturen. Die Zahlen beziehen sich auf Nachweise je Quelle. Ein Dienst und eine Datei können getrennte Nachweise desselben Titels erzeugen.

## Herkunft der Daten

| Quelle | Inhalt |
|---|---|
| Musikprüfung und Archiv | Dateieigenschaften, SHA-256, PCM und Streamparameter, soweit verfügbar Chromaprint, technische Befunde, Tags, eingebettete Titelbilder und Lidarr-Zuordnungen |
| Import und KI | Prüfergebnisse, Reparaturangaben, KI-Einschätzung und bestätigte Importzuordnung aus der Musikverarbeitung |
| Hörbuchabgleich | Bestätigte gemeinsame Dateiliste von Audiobookshelf und BookOrbit mit Zuordnung pro Tondatei |
| Hörspiele | Bestätigtes Serienziel und Herkunft der abgeschlossenen Sortierung |
| Podcastabgleich | Teilnehmer, Folgenkennung, Dateistand, Abgleichstatus und letzter bestätigter Fortschrittsstand |
| E-Books | Gemeinsame Dateikennung, SHA-256 und bestätigte BookOrbit-/Jellyfin-Zuordnung |
| Rücknahme und Bereinigung | Quellbeleg und Verlauf je bestätigter Aktion |

Die Fortschrittsdienste verwenden nur Daten, die im regulären Abgleich bereits vorliegen. Daraus entstehen keine zusätzlichen Zugriffe auf Medienordner. Die Nachweisdatenbank erteilt keine Schreibfreigaben, setzt keine Hörstände zurück und führt keine unterschiedlichen Konten zusammen. Standalone-Worker ohne gemeinsames Zustandsverzeichnis arbeiten weiter. Ein Ausfall des optionalen Index blockiert den Fortschrittsabgleich nicht.

## Technische Tiefenprüfung

Die ausführliche Dateiprüfung lässt sich im Wartungsprofil für jede Quelle getrennt einschalten. Neben der Musik sind `/audiobooks`, `/audio-dramas`, `/podcasts` und `/ebooks` als schreibgeschützte Eingänge vorgesehen. Ein Eingang muss als eigener Mount vorliegen. Die Auswahl eines leeren Ordners verändert keine Zuordnung in den angeschlossenen Diensten.

Nur bei geändertem Gerätestand, Inode, Dateigröße, Änderungszeit, Statuszeit, Verknüpfungszahl oder einer ausdrücklich vorgemerkten Prüfung wird der Inhalt erneut eingelesen. Musik, Hörbücher, Hörspiele und Podcasts erhalten bei erfolgreicher vollständiger Dekodierung einen PCM-Nachweis. EPUB und CBZ werden zusätzlich auf Containerstruktur und Archivprüfsummen geprüft. Bei anderen E-Book-Formaten bleibt der Nachweis auf Datei und SHA-256 beschränkt. Fehlende Codec-Unterstützung und Größen- oder Zeitgrenzen werden als offene Prüfung ausgewiesen.

Bestätigte Zustände werden getrennt vom aktuellen Prüfergebnis aufbewahrt. Wird ein Datenträger nicht vollständig gelesen, bleiben bisherige Nachweise erhalten. Eine Änderung der Dateieigenschaften entwertet den bisherigen technischen Nachweis. Die nächste Prüfung erzeugt einen neuen Beleg. Die Reparaturhistorie bleibt erhalten. Unveränderte Einträge werden nicht erneut gespeichert.
