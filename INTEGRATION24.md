# Books & Audio · Erweiterung der sechs Arbeitspakete

Lokaler Entwicklungsstand auf Grundlage von Beta 22. Die Dateinamen mit der Endung 24 kennzeichnen den Arbeitsstand. Es wurde keine neue Version auf GitHub veröffentlicht und kein laufender Container ersetzt.

[Filterbare Übersicht](INTEGRATION24.html) · [Vergleich als CSV](INTEGRATION24.csv) · [Quellstände](third_party/originals.json) · [Herkunft und Lizenzen](third_party/README.md)

## Was ist integriert?

Von 1.698 Prüfpunkten des ursprünglichen Vergleichs sind 1.010 im Code umgesetzt, 362 teilweise umgesetzt und 326 offen. 685 Bewertungen bzw. Nachweise wurden überarbeitet, bei 609 Punkten änderte sich die Einstufung. Zuvor waren es 530 vollständige Umsetzungen. Der Vergleich zählt auch überschneidende Funktionen, separate Installationsarten und Optionen der Vorlagen. Der Status beschreibt den Quellcode. Die Prüfung umfasst keine Abnahme an produktiven Diensten.

| Paket | Änderungen in Books & Audio | Beispiele für offene Punkte |
|---|---|---|
| 1 · [Lidarr Cleaner, Importarr, Lidarr AI Import](IMPORTS24.md) | Eingangsprofile, Beets, Konfliktbewertung, Entscheidungshistorie, geprüfte MP3-zu-FLAC-Verbesserung aus Takeout mit Rücknahmekopie, Zustellung von Meldungen | Weitere Audioformate und einige CLI-Optionen |
| 2 · [Cleanuparr](CARE24.md) | Prüfprofile, Ersatztitelsuche, Clientregeln, Probeläufe, Benachrichtigungen, Statistik, Bereitschaft und Protokollrotation | Vollständige aMule- und SABnzbd-Aktionen, PostgreSQL, OIDC-Anmeldung an der Weboberfläche |
| 3 · [Tubifarry](DISCOVERY24.md) | Quellenwahl, Listen, Metadaten, Liedtexte, Lautheit und zusätzliche Audioeingänge | Teile von Streamrip, Lucida und YouTube, Opus-Header |
| 4 · [Beets-Flask und Beets-Lidarr-Mapper](CARE24.md) | Eingang prüfen, Vorschau, Hörprobe, Mapper-Editor, Pluginprüfung, Fortsetzen und Importprotokolle | Freies Nachladen von Plugins, Webterminal, direkter Schreibzugriff auf die Originalbibliothek |
| 5 · [Powarr](DISCOVERY24.md) | Importhistorien und Bewertung, Suche, Playlists, Vorschau einzelner Entfernungen, Prüfung von Serienpaketen und Pausen bei KI-Fehlern | Teile der KI-Gewichtung, Bedienoptionen und Bestandsautomatik |
| 6 · [arr-mcp und gemeinsame KI](AI22.md) | Medienwerkzeuge, Einmalfreigabe, lokales Ereignisarchiv, Wiedergabeverlauf, IMDb, MCP-Karten, Protokoll und Kontoschutz | Vollständige OAuth- und Streaming-Parität, Oberfläche ohne JavaScript, automatische Netzwerksuche |

Die umgesetzten Funktionen benötigen keinen separaten Start der neun Vorlagen. Lidarr und andere verwaltete Medienserver, Downloadclients, Kataloge und Modellanbieter bleiben je nach gewähltem Ablauf erforderlich.

## KI-Löschberechtigung

Beide Zugänge sind separat und standardmäßig aus. Der Entwicklungsstand hat keine Berechtigung auf dem Server aktiviert.

1. Unter **KI → Aufgaben → Musik → Doppelte Arbeitskopien aussondern → Einstellen** ein Modell wählen. Metadaten, Diagnose und begrenzte Automatik ausdrücklich freigeben. Alle zugelassenen Ersatzmodelle und Zweitmeinungen berücksichtigen.
2. Unter **Löschberechtigung für doppelte Arbeitskopien** die gewünschte Stufe wählen und bestätigen. `PAPIERKORB` erlaubt das Verschieben. `ENDGÜLTIG LÖSCHEN` erlaubt zusätzlich das Entfernen abgelaufener Papierkorbeinträge. Zum Entziehen **Aus** speichern. Nach einem Modell- oder Freigabewechsel die Bindung neu prüfen.
3. Pro 24 Stunden sind 1 bis 25 Aktionen einstellbar. Das Intervall reicht von 15 bis 43.200 Minuten. Die Verarbeitung erfolgt im Musiklauf bei freier Wartung. Die KI muss den konkret geprüften Kandidaten mit mindestens 99 Prozent Konfidenz ohne Warnung bestätigen. Das Programm prüft zusätzlich Dateityp, Hash, aktive Gegenkopie, Belegung und Verknüpfungen. Die älteste aktive Kopie bleibt erhalten. Der Lauf prüft höchstens die ersten 5.001 gespeicherten Arbeits- und Papierkorbeinträge. Bibliotheksdateien und Hörstände sind von dieser Automatik ausgeschlossen.
4. **Externe KI-Assistenten** können getrennt davon eine konkrete Medienaktion erhalten. Unter **KI → Werkzeuge** ein befristetes Konto anlegen, zulässige Aktionen auswählen und die Löschoption mit `LÖSCHEN` bestätigen. Auch das Zielprofil benötigt die passende Berechtigung. In der Vorschau des konkreten Auftrags Ziel und Wirkung prüfen und die Delegation erneut bestätigen. Die Einmalfreigabe gilt höchstens zwei Minuten. Eine solche Aktion kann je nach Werkzeug eine echte Bibliotheksdatei oder eine Anfrage endgültig löschen. Die Papierkorbfrist für Arbeitskopien gilt hier nicht. Bei fehlender Bestätigung zuerst **Offene Übertragungen** klären.

## Einrichtung und Betrieb

- **Musik → Beets-Konfiguration, Mapper und Protokolle** liest auf Wunsch eine geschützte, schreibgeschützt eingehängte `/scripts/config.env`. Adresse, API-Schlüssel und Musikordner werden erst nach Vorschau in ein deaktiviertes Musikprofil übernommen. Die Datei wird als Liste einfacher Werte gelesen. Die Beets-Einstellungen bleiben im geprüften YAML-Editor. Tekstowo ist als Quelle für manuell geprüfte Liedtexte verfügbar.
- **Musik → Protokollrotation und Archiv** speichert auf Wunsch zusätzliche begrenzte JSONL-Abschnitte in der Musikdatenbank. Der Arbeitsverlauf bleibt davon getrennt. Das verschlüsselte Änderungsarchiv der Medienwerkzeuge liegt in der Auftragsdatenbank. Es speichert bereinigte Argumente, Ziel, Werkzeug, Konto und Ergebnis. Die letzten 5.000 Werkzeugmeldungen sind separat durchsuchbar.
- **Mein Konto** bietet Passwortwechsel, Authenticator, Einmalcodes und getrennte API-Schlüssel. Die einmalige Initialisierung eines neuen Kontos unterstützt `BA_BOOTSTRAP_USERNAME` und `BA_BOOTSTRAP_PASSWORD_FILE` mit privater Passwortdatei im Besitz des Prozessbenutzers. Bereits bestehende Konten haben Vorrang. Neben der Oberfläche können `BA_STATS_API_KEY`, `BA_MEDIA_READ_API_KEY` und `BA_MANAGEMENT_API_KEY` gesetzt werden. Ein solcher Zugang bleibt bis zur Entfernung der Umgebungsvariable wirksam. Pro Rolle einen eigenen zufälligen Schlüssel verwenden.
- **Überwachung** verwendet `/health` für den Prozess, `/health/ready` für die Bereitschaft und `/health/detailed` mit `X-Api-Key` für Einzelheiten. `BA_HEALTH_FREE_MIB` gibt den Mindestplatz des lokalen Zustandsspeichers vor. Der Standard beträgt 64 MiB. Clientzustände sind die letzten Beobachtungen. Die Abfrage weckt keine Medienplatten.
- **API** bietet unter anderem `/api/v2/stats`, `/api/v2/stats/timeline`, `/api/v1/app`, `/api/v1/log` und `/api/v1/health`. Anfragen mit eigenem Schlüssel über HTTPS ohne Browser-Cookies senden. Revisionen für Änderungen über `If-Match` mitgeben. Die Medienprüfung in v1 kann externe Anfragen auslösen.
- **KI → Werkzeuge → Medienserver und Downloadclients** bietet die Archivoptionen. Für die Webhooks dient `/api/media-events/<Profilkennung>` mit eigenem Bearer-Token. Sonarr, Lidarr und Radarr akzeptieren auch Basic mit Benutzer `books` und dem Ereignisschlüssel als Passwort. Bei Plex können geheime URL-Teile im Proxy-Protokoll erscheinen. Eingehende Pfade dort verdecken. Eine neue Dienstidentität erhält ein separates Archiv. IMDb benötigt mindestens 6 GiB freien Speicher.
- Der lokale Standard-Ein-/Ausgabemodus über `python mcp_stdio24.py` verwendet `BA_MCP_TOKEN` und erlaubt nur Leseabfragen. Ein OAuth-Profil ist auf den festgelegten Aussteller, Client und Benutzer sowie die bestätigten Lesewerkzeuge begrenzt. Die kopierbare MCP-Konfiguration enthält das Token und gehört weder in ein öffentliches Repository noch in Fehlerberichte.

## Tests und Grenzen

Die Funktionsprüfung nutzt temporäre Zustände, lokale Testserver, simulierte Dienstantworten, synthetische Audiodateien sowie Beets, FFmpeg, FFprobe und den eingebetteten Node-Prozess. Die Tests der Löschaktionen nutzen nur Testdateien und simulierte Zielsysteme. Vollständige Live-Tests von Anbietern, dauerhafter Speicherverbrauch und Docker-Builds für die Zielarchitekturen sind offen. Die ursprünglichen Projekte und die verwendeten Quellstellen sind in der Vergleichstabelle verlinkt.

Im vollständigen Durchlauf liefen 2.407 Python-Testfälle erfolgreich. Für die zuletzt geänderten Module bestanden zusätzlich 91 Tests einschließlich Wiederholungen und zweier weiterer Fälle. Die JavaScript-Suiten meldeten 75 bestandene Tests. Zwei Oberflächensimulationen prüften außerdem die Modulübergaben, den Standardzustand der Löschberechtigung und die Vorschauen. Der Filter der Vergleichstabelle wurde separat getestet. Die Archivprüfung hat 217 eingebundene Dateien aus neun Projekten geprüft. Die Zählung umfasst Originale, Anpassungen, Daten und Lizenzdateien.
