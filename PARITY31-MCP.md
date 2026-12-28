# Lokale Anmeldung und externe Werkzeuge

Alle Erweiterungen sind zunächst aus. Die Versionsstände entsprechen den Quellen in INTEGRATION25.csv.

## Powarr · discovery-005

[auth.py, Zeilen 14–96](https://github.com/ConniptionFit/powarr/blob/fd876703ea12ba06e0500b33ff3db02fa99e5a9a/backend/app/api/v1/auth.py#L14-L96) liefert das Vorbild für die automatische Anmeldung bei ausgeschaltetem Passwortschutz. Unter **Benutzerkonto** kann ein Administrator nach erneuter Kennwortprüfung einzelne direkt verbundene private Adressen (/32 oder /128) einschließlich der eigenen freigeben. Solche Adressen dürfen keinem Gateway, Reverse Proxy oder gemeinsam genutzten Gerät gehören. Der Dienst verlässt sich auf die vom Server gesehene Quelladresse. Ein zweiter Faktor bleibt wirksam. Die lokale Sitzung nutzt weiterhin die vorhandenen Cookies und CSRF-Prüfungen. Nach dem Abmelden bleibt die aktuelle Seite abgemeldet. Keine weltweite anonyme Freigabe.

## arr-mcp · arr-090

[Konfigurationsoberfläche, Zeile 170](https://github.com/bardesss/arr-mcp/blob/632a4b81229d24851ab1428e269038d306d53c40/docs/config-ui.md#L170) und die Originalfunktionen in src/discovery/catalog.ts:9–26, addresses.ts:13–37 und match.ts:52–175 liefern die Dienste, Standardports, Adressfilter und Trefferklassen. Unter **Verbindungen → Automatische Erkennung im privaten Netz** die Quellen und einen privaten CIDR-Bereich wählen. Dazu ein freigegebenes Verzeichnis ausschließlich mit den gewünschten Inventaren schreibgeschützt als /service-inventory einbinden. Ein lokaler Betreiber stellt die Dateien bereit. Keine Portsuche und kein Zugriff auf den Docker-Socket.

* docker.json enthält die freigegebene Projektion der Netzwerkliste, etwa `[{"Containers":{"id":{"Name":"lidarr","IPv4Address":"172.18.0.4/16"}}}]`.
* dnssd.json enthält aufgelöste Dienstmeldungen, etwa `[{"service":"_lidarr._tcp.local","address":"172.18.0.4","port":8686,"tls":false}]`.

Je Quelle maximal 1 MiB. Das Intervall beträgt 60 bis 86400 Sekunden. Das Ergebnis nennt fehlende Quellen und unterscheidet bekannte, neue und mögliche weitere Instanzen. Erst das Speichern eines Profils übernimmt den Vorschlag. Das Abschalten löscht das lokale Ergebnis.

## arr-mcp · arr-109 und arr-110

[Schreibablauf](https://github.com/bardesss/arr-mcp/blob/632a4b81229d24851ab1428e269038d306d53c40/src/tools/write.ts#L523-L579) und src/core/confirm.ts:5–43 laufen über den bestehenden Adapter third_party/arr-mcp/books.mjs:94–113. Für **externe Ausführung** erst ein externes Konto mit dem einzelnen Werkzeug freigeben. In der Vorschau das konkrete Ziel bestätigen, Konto, Nutzungszahl (1–10) und Dauer (1–1440 Minuten) wählen. Löschungen brauchen die separate Löschberechtigung und eine ausdrückliche Bestätigung und sind einmalig. Alle Freigaben sind widerruflich. Änderungen am Profil oder an der MCP-Konfiguration machen sie ungültig.

Der Client ruft das freigegebene Werkzeug mit genau diesen Parametern auf. Ein Probelauf mit dry_run liefert keinen Bestätigungscode. Die Vorschau ohne confirm erzeugt einen einmaligen confirm_token. Erst der nächste Aufruf mit unveränderten Parametern und diesem Wert als confirm führt den Auftrag aus. Der Verbrauch wird vor dem Versand in der verschlüsselten Auftragsdatenbank verbucht. Bei unklarer Antwort den Verlauf prüfen.

[OAuth-Konfiguration](https://github.com/bardesss/arr-mcp/blob/632a4b81229d24851ab1428e269038d306d53c40/docs/configuration.md#L881) nutzt src/mcp/oauthVerifier.ts:85–125 und src/web/jwksProbe.ts:46–140 aus dem Original. src/mcp/resourceMetadata.ts:25–73 ist als Metadatenantwort für ausdrücklich festgelegte TLS-Hosts adaptiert. Der externe Anbieter stellt die Token aus. Books & Audio prüft Signatur, Aussteller, Zielgruppe, Nutzer, Client und die getrennten Lese-, Schreib- und Löschrechte. Jedes Werkzeug braucht zusätzlich die lokale Freigabe. Die Vorabprüfung zeigt nur Schlüsselkennung, Algorithmus und Eignung. Kein Token im URL-Pfad bei OAuth.

## arr-mcp · arr-125

[Originale Verwaltungs-API](https://github.com/bardesss/arr-mcp/blob/632a4b81229d24851ab1428e269038d306d53c40/docs/api.md#L309), src/api/reads.ts:108 und src/api/writes.ts:108–129 liefern den Aufbau der MCP-Zugänge unter /api/v1/token. Die Verwaltung benannter Zugriffsschlüssel ist eine Erweiterung von Books & Audio. Im Konto einen Verwaltungsschlüssel erstellen und bei Bedarf **Verwaltung per /api/v1/key** aktivieren. Zugriff per X-Api-Key, ohne Cookie und Origin. GET liefert die Liste und einen ETag. POST mit name, role (read oder stats), days (1–365) und aktuellem If-Match erzeugt einen Schlüssel. DELETE /api/v1/key/NAME benötigt ebenfalls If-Match. Verwaltungsschlüssel selbst lassen sich nur im Benutzerkonto nach erneuter Anmeldung verwalten. Neue Schlüssel erscheinen einmalig, gespeichert wird nur ein Hashwert.

## Powarr · discovery-019, discovery-020 und discovery-239

Die [Quellenkombination aus artist_preview.py:16–68](https://github.com/ConniptionFit/powarr/blob/fd876703ea12ba06e0500b33ff3db02fa99e5a9a/backend/app/services/artist_preview.py#L16-L68) und [artist_discovery.py:488–495](https://github.com/ConniptionFit/powarr/blob/fd876703ea12ba06e0500b33ff3db02fa99e5a9a/backend/app/api/v1/artist_discovery.py#L488-L495) sind für die Empfehlungen unter Musik angepasst. Pro Auswahl können bis zu zehn Künstler mit mehreren Quellen und einer bevorzugten Quelle geprüft werden. Der Trefferstatus bleibt pro Quelle sichtbar. Bei Ausfall der ersten Quelle erscheint der nächste verfügbare Treffer. Die lokale Datenbank speichert die letzte Auswahl, die Reihenfolge und die Metadaten je Quellenprofil. Treffer gelten 24 Stunden, erfolglose Suchen eine Stunde, höchstens 500 Einträge. Gespeicherte Auswahlen laden ohne externe Nachfragen. Ein neues Hörprofil oder ein abgelaufener Empfehlungslauf erfordern eine neue Auswahl.

Im eingebauten Player laufen nur geprüfte lokale MP3- oder FLAC-Aufnahmen aus eigenen Uploads oder der aktuell zugeordneten internen Beets-Bibliothek. Erst beim Abspielen prüft die bestehende Medienroute den Dateiinhalt. Die Warteschlange schaltet nach 30 Sekunden oder einem Wiedergabefehler weiter. Bei Spotify und YouTube fragt der Dienst nach Zustimmung nur die Katalogdaten ab und öffnet die offizielle Seite auf Wunsch des Benutzers in einem neuen Tab. Die Wiedergabe dieser externen Plattformen bleibt dort. Der frühere Audioproxy und die Videoeinbettung entfallen.
