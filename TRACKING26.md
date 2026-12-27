# PinePods und Floppy im gemeinsamen Stack

Books & Audio kann den vorhandenen GPodder-Dienst als eigenen, beaufsichtigten Prozess betreiben. Der Dienst bleibt standardmäßig aus. Der separate Stack aus [TRACKING.md](TRACKING.md) bleibt unterstützt. Es darf immer nur **ein** Dienst für das Floppy-Konto aktiv sein.

## Was unverändert bleibt

Floppy verwendet seine originale GPodder-Schnittstelle unter `http://books-audio-tracking:8791` mit denselben persönlichen Zugangsdaten und derselben Gerätekennung. PinePods liefert die Hörstände. Der Prozess ruft sie erst auf eine authentifizierte Anfrage von Floppy hin ab. Status, Vorschau und lokale Funktionsprüfung lösen keinen Abruf aus. Floppys bisheriges Intervall bleibt bestehen.

Das Relay nutzt die vorhandene `config.json`, den persönlichen API-Schlüssel und das gesamte Verzeichnis `state` einschließlich `relay.sqlite`. Es behält die Startposition, bestätigte Importposition, bereits angebotene Antworten, Zustellversuche und Adressfreigaben. Eine offene Antwort wird bis zur Bestätigung erneut angeboten. Eine Bestätigung belegt den Transport zum GPodder-Client. Der Nachweis des Eintrags in Floppys Datenbank bleibt eine separate Prüfung.

## Vor dem Wechsel

1. Bisherigen Tracking-Dienst anhalten, seinen automatischen Wiederanlauf verhindern und prüfen, dass der Docker-Alias frei ist. Im Stillstand Konfiguration, Schlüssel und **vollständiges** Zustandsverzeichnis einschließlich SQLite-Begleitdateien sichern. Auch die aktuelle Floppy-Datenbank sichern. Die originalen Daten am bisherigen Ort auf der NVMe belassen.
2. Für den Hauptdienst dieselben Verzeichnisse und Dateien einbinden. Wenn das bisherige Dockge-Projekt in einem anderen Ordner liegt, absolute Hostpfade verwenden. Der Quellpfad muss jeweils schon vorhanden sein. Docker darf fehlende Quellen nicht als leere Verzeichnisse anlegen.
3. Das private Docker-Netz von Floppy zusätzlich mit dem Hauptdienst verbinden. Nur dort den Alias `books-audio-tracking` vergeben. Den Port **8791 keinesfalls auf dem Host veröffentlichen**. Der Dienst verwendet Basic-Authentifizierung über das private Docker-Netz. Nur vertrauenswürdige Teilnehmer in dieses Netz aufnehmen.
4. `BA_TRACKING=1` im Hauptdienst setzen und den Stack neu erstellen. Diese Freigabe am Host erlaubt den Steuerprozess. Auf einer neuen Installation bleibt sein GPodder-Anschluss bis zur expliziten Bestätigung in der GUI geschlossen.

| Eingabe | Verwendung |
| --- | --- |
| `/tracking/config.json:ro` | Bestehende Tracking-Konfiguration mit Modus 0600. Startposition, Konto, Quelle, Geräteausnahmen und Aliasse beibehalten. |
| `/tracking/pinepods-api.key:ro` | Nur bei `native_source`. Vorhandene Schlüsseldatei mit Modus 0600 am konfigurierten Pfad unter `/tracking` oder `/run/secrets`. |
| `/tracking/state:rw` | Originales lokales Verzeichnis, Modus 0700 und Eigentümer des Dienstkontos. Es muss SQLite und exklusive Verzeichnissperren unterstützen. |
| `/tracking-proof:ro`, `/tracking-alias:rw` | Die bisherigen Nachweise und Adressfreigaben weiterverwenden, falls eingerichtet. |
| `TRACKING_DELIVERY_DB=/tracking/state/relay.sqlite` | Der Supervisor setzt dies bei aktivierter Integration als Standard für die vorhandenen Zustellansichten. Eine bestehende abweichende Pfadangabe im Stack überprüfen. |
| `BA_TRACKING_BIND` | Standard ist der Alias `books-audio-tracking`. Er muss genau eine private IPv4-Adresse ergeben. Alternativ die feste IPv4 des Hauptcontainers im Floppy-Netz angeben. Der Listener bindet nur an diese Adresse. |

Der Hauptdienst teilt seine Mounts, Netze und sein Speicherlimit mit dem Tracking-Prozess. Der getrennte Stack bietet eine eigene Grenze für diese Rechte. Bei aktiviertem Host-Schalter ist der interne **MCP-Port 8794** schon vor einer Freigabe des Relays reserviert. Wer externes MCP verwendet, muss das Containerziel einer bisherigen MCP-Portweiterleitung von 8791 auf 8794 ändern. Der gewählte Host-Port kann gleich bleiben. Die Integration aktiviert MCP nicht. Ohne Host-Schalter bleibt der interne MCP-Port 8791.

## Freigabe und Nachkontrolle

1. In Books & Audio das aktive PinePods-Profil prüfen. Bei zwei Adressen derselben Instanz die zuvor bestätigte Zuordnung `TRACKING_PROFILE_ORIGIN` und `TRACKING_RELAY_UPSTREAM` gemäß [TRACKING.md](TRACKING.md) beibehalten. `TRACKING_PINE_USER_ID` kann die native Kontokennung zusätzlich festlegen.
2. Vorschau öffnen. Bei einer Übernahme müssen die bestehende Betriebsart und die erwartete Importposition erscheinen. **Bei unerwarteter Erstaufnahme abbrechen** und die Einbindungen prüfen. Die Vorschau zeigt Zahlen ohne Benutzernamen, Zugangsdaten oder Feed-Adressen. Zu diesem Zeitpunkt sind noch keine Zugangsdaten am entfernten Dienst geprüft.
3. Den Wechsel innerhalb von fünf Minuten ausdrücklich bestätigen. Eine geänderte Konfiguration, ein anderer Schlüssel oder ein inzwischen weitergelaufener Import erfordern eine neue Vorschau. Die lokale Freigabe liegt verschlüsselt in der Betriebsdatenbank des Hauptdienstes. Bei regulären Neustarts mit unveränderten Einbindungen nimmt der Supervisor den Dienst wieder auf.
4. Den Status erneut laden. Erst bei laufendem Dienst in Floppy einen regulären Abruf ausführen. Die Importposition, ausstehende Aktionen und gegebenenfalls offene Identitätsprüfungen kontrollieren. Nach einer tatsächlichen Änderung an einer einzelnen Folge erneut vergleichen. Ein lokaler Prozessstatus bestätigt weder die entfernte Anmeldung noch den fachlichen Import in Floppy.

Der interne Prozess akzeptiert eine **neue** Datenbank nur für die native PinePods-Quelle mit persönlicher numerischer Nutzer-ID, positiver Startposition und leeren `recovery_ids`. Die erste Aufnahme erzeugt keine historischen Hörereignisse. Bereits verarbeitete Wiederherstellungs-IDs in einer bestehenden nativen Datenbank werden nicht neu angewendet. Der ältere Aktionsmodus erfordert eine bereits benutzte Datenbank mit passender gespeicherter Position. Der Wechsel zwischen beiden Quellen bleibt ein eigener kontrollierter Migrationsschritt.

## Anhalten und Rückkehr

In der GUI deaktivieren und warten, bis der Listener alle laufenden Anfragen beendet hat. Bei einer defekten Einbindung ist das Abschalten weiterhin möglich. Danach den Host-Schalter und den Alias am Hauptdienst entfernen, die vorherigen Anschlussziele kontrollieren und den separaten Dienst mit dem **zuletzt verwendeten** Zustand starten. Über einen bereits bestätigten Import niemals ungeprüft eine ältere Sicherung zurückspielen.

Beide aktualisierten Startvarianten verwenden eine exklusive Sperre auf demselben lokalen Zustandsverzeichnis. Ältere Images und Kopien der Datenbank kennen diese gemeinsame Sperre nicht. Vor einem Wechsel müssen sie deshalb wirklich gestoppt sein. Eine fehlende oder ausgetauschte Datenbank nach der Aktivierung sperrt die automatische Wiederaufnahme. Bei einem regulären Speicherumzug kann eine neue Freigabe erforderlich sein. Keine manuelle Änderung am Importcursor vornehmen.

## Lokale Prüfung

`python -m unittest test_tracking26 test_gpodder_relay test_native_tracking_relay` prüft mit Wegwerfdaten unter anderem die Ersteinrichtung ohne Archivimport, Übergaben in beide Richtungen mit offener Antwort, den Schutz vor zweifachem Betrieb, den Verlust einer Datenbank, Kontowechsel, Supervisor-Status und die MCP-Portwahl. Die neuen Tests ersetzen DNS, Listener und externe Dienste durch lokale Testobjekte.
