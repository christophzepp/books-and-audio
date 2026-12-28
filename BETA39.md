# Books & Audio · Beta 39

## Tdarr-Sammelaustausch

Unter **Wartung → Nachtlauf & Vorlage** zeigt der letzte Hostbeleg, wie viele Ausgaben vollständig geprüft und wie viele tatsächlich übernommen wurden. Zusätzlich zeigt er für Sonarr, Radarr, Whisparr und Whisparr v3 die Zahl der Stopps im Auftrag. „Bereit“ bestätigt die Installation. Das erste reale Ergebnis entsteht erst bei der nächsten Ausführung. Fehlt der Beleg, bleibt der Hoststatus unbestätigt.

### Ablauf auf dem Host

1. Der bestehende Controller prüft die Zuständigkeit für jede Datei und verarbeitet eindeutige Kandidaten auf der NVMe. Die Obergrenzen für Anzahl, Alter, Speicherplatz, Ersparnis und Zeit bleiben in Kraft.
2. Nach beendeter Kodierung und Dekodierprüfung bereitet der Publisher die geprüften Ausgaben je zuständigem Dienst auf dem richtigen Datenträger vor. Der Dienst bleibt während der Kopie verfügbar.
3. Vor dem Stopp prüft die Steuerung erneut Wiedergabe, Laufwerke, Sicherungssperre, Zeitbudget, Leerlauf, Identität und Erreichbarkeit. Sie reserviert ein Fenster je Dienst und Berliner Nacht dauerhaft unter der vorhandenen Verarbeitungssperre. Auch ein weiterer Auftrag oder ein Neustart öffnet kein zweites Fenster.
4. Im gemeinsamen Stoppfenster werden die Originale einzeln erneut auf Identität, offene Zugriffe und Inhalt geprüft. Jede Übernahme erfolgt separat per atomarer Umbenennung mit eigenem Journal. Ein geändertes Original bleibt erhalten. Bei einem Abbruch bleiben bereits bestätigte Ergebnisse bestehen.
5. Die Steuerung stellt den vorher laufenden Dienst wieder her und prüft die neue Startzeit, die Container-ID und die API. Unklare Übernahmen und offene Wiederanläufe sperren die Fortsetzung. Die Dauer einer gemeinsamen Pause hängt von den geprüften Dateigrößen ab.

### Benachrichtigungen

Der Host erstellt kurzlebige Belege in `/run/books-audio-tdarr39`. Ein Beleg gilt nur für die zugehörige Instanz, den verantwortlichen Prozess und das begrenzte Zeitfenster. Nur ein regulärer Exit mit Code 0 und die zugehörige Startphase sind planmäßig. Ein fehlender oder ungültiger Beleg, ein Speicherabbruch, ein ungesunder Zustand oder eine überschrittene Startfrist lässt die normale Fehlerüberwachung aktiv. Bestehende Versandfreigaben bleiben unverändert.

### Bereitstellung

Das Image enthält den gemeinsamen Ablauf in `tdarr_batch39.py`, den Belegprüfer in `tdarr_notice39.py` und die Anzeige. Der getrennte Hostbeobachter benötigt `night_host36.py`, `ntfy_host35.py` und `tdarr_notice39.py` derselben Version. Wer den eigenen Host-Controller verwendet, bindet `Batch.add` nach der Decoderprüfung und `Batch.flush` nach dem bestätigten Leerlauf ein. Der Host-Publisher muss die Dateien zunächst mittels `prepare` vorbereiten und im Kontext `paused_arr` mit Instanzprüfung und dauerhafter Reservierung übernehmen. Die Tests in `test_tdarr_batch39.py` beschreiben den Vertrag.

Der privilegierte Nachtlauf, sein Publisher und eigenständige Meldeprogramme sind installationsabhängig. Das Docker-Update allein ändert diese Dateien weder auf dem Host noch in fremden Containern. Die Oberfläche benötigt keine zusätzlichen Medienrechte und keinen Docker-Socket. Die Zeitsteuerung und der gewählte Vergleichsmodus bleiben bestehen.
