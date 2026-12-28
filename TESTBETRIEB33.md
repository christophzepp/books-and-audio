# Books & Audio · Teststand 33

Dieser Teststand baut auf der veröffentlichten Beta 30 auf. Das Standardprojekt im ZIP enthält die Anwendung. Für die Funktionsprüfung gibt es daneben ein eigenes, kurzlebiges Compose-Projekt. Die [Übersicht der 17 Anforderungen](INTEGRATION33.html) trennt die jeweils getesteten Funktionen von den offenen Punkten. [CSV herunterladen](INTEGRATION33.csv).

## Isoliert prüfen

Im entpackten Verzeichnis `books-audio` mit Docker Compose v2 starten.

```sh
docker compose -p books-audio-test -f compose.test33.yaml run --build --rm probe
```

Der erste Build benötigt Internetzugang für die Abhängigkeiten. Der anschließende Lauf verwendet ausschließlich Loopback im Container. Er bindet keine Volumes ein und veröffentlicht keine Ports. Das laufende Compose-Projekt, Konten, Musik und Hörstände werden nicht benötigt. Der Testprozess arbeitet mit Benutzer 1000, schreibgeschütztem Root-Dateisystem und einem temporären Verzeichnis im Arbeitsspeicher. Die Tests erzeugen ihre Daten selbst.

Der Probelauf startet die echte Kontoverwaltung für den Anmeldetest, verwendet Beets und prüft sieben Zustände des Katalogzugangs. Das Server-ZIP legt zusätzlich die Testdateien und eine eigene Build-Datei für die Python-Prüfungen bei. Diese Tests laufen automatisch mit. Bei einer fehlgeschlagenen oder ausgelassenen Prüfung beendet sich der Prozess mit einem Fehlercode. Der reguläre Server-Build übernimmt die Testdateien nicht.

## Anmeldung und Konsole

Der Zugangstest richtet ein Wegwerfkonto ein, aktiviert die lokale Anmeldung über die normale Kontoverwaltung, startet eine Sitzung und stellt den Passwortmodus wieder her. [Lokale Anmeldung und Voraussetzungen](PARITY32-ZUGANG.md). Zugriffe über Proxys oder Netzwerkadressen erhalten keine solche Freigabe.

Für **freie lokale Shellbefehle** ist eine zweite Betriebsart vorgesehen. Sie öffnet im gleichen Testimage eine interaktive Konsole mit zwei selbst erzeugten Tönen und einer frischen Beets-Datenbank. Sie besitzt keinen Anschluss an den Hauptcontainer. Im Terminal ausführen.

```sh
docker compose -p books-audio-test -f compose.test33.yaml run --build --rm probe terminal
```

Mit `beet ls`, `beet stats` und `beet ls -f '$track_label'` lassen sich die Testtitel, die Statistik und eine Beets-Inline-Vorlage prüfen. Mit `exit` endet die Sitzung. Der lokale Container stellt das Terminal und die Größenänderung bereit. Die GUI weist bei der Beets-Konsole auf den Startbefehl hin. Es gibt keine freie Shell über HTTP.

[Beets-Ausdrücke für Titel und Alben](PARITY33-BEETS.md) · [Dienstinventar aus Docker-Exporten](PARITY33-INVENTAR.md) · [Dateiübernahmen und Wiederaufnahme](PARITY33-BIBLIOTHEK.md)

## Musik und Katalogzugänge

Unter **Musik → Katalogzugänge und eigene Aufnahmen → Sitzung lokal testen** lassen sich Zeitlimit, Cache-Dauer und Anzahl der Versuche vorab prüfen. Die Tests verwenden den Sitzungsablauf des Programms mit einer simulierten Uhr, einer festen Testadresse unter `.invalid` und erfundenen Testdaten. Die Eingaben gehen ausschließlich an den Testlauf. Die sieben Prüfungen umfassen Ursprung, Sitzungsdatei, Ablauf des Cache, Zeitlimit, temporäre Fehler, Prüfung des Ausstellers und das Verhalten bei einer Zugriffsverweigerung.

Für **TIDAL** erscheint nach dem Start der Geräteanmeldung ein kurz gültiger Einmalcode. Auf einem zweiten Gerät in Books & Audio anmelden und den Code eingeben. Das erste Gerät fragt den Stand alle sechs Sekunden bis zum Ende der Anfrage ab. [TIDAL dokumentiert den Authorization-Code-Ablauf mit PKCE](https://developer.tidal.com/documentation/api-sdk/api-sdk-authorization). Der Gerätecode gehört zu Books & Audio.

Für **Deezer** lässt sich im Streamrip-Profil zusätzlich zu einem vorhandenen API-Token eine eigene registrierte Deezer-App verwenden. Als Rücksprungadresse dient die HTTPS-Adresse der Oberfläche mit dem Pfad `/deezer33/callback`. Zur Anmeldung werden die App-ID und der zugehörige App-Schlüssel benötigt. Der Dienst fordert ausschließlich `basic_access` an. Das Ergebnis muss eindeutig zum laufenden Vorgang passen. Ablauf und Kontozuordnung werden vor einer Übernahme geprüft. Die Sitzung wurde nur mit Testantworten geprüft. Referenz für die API-Zuordnung ist die [Deezer-Integration von Python Social Auth](https://github.com/python-social-auth/social-core/blob/master/social_core/backends/deezer.py).

Für **YouTube** steht die Anmeldung am eigenen Kanal mit Leserechten für Playlist-Metadaten zur Verfügung. Bei allen drei Anbietern kann die Rücksprungseite eine gültige Antwort an das geöffnete Ursprungsfenster derselben Adresse übertragen. Der Anwender bestätigt den Anschluss dort ausdrücklich. Bei getrennter Browserumgebung ist weiterhin eine manuelle Übernahme der vollständigen Adresse möglich. Zugangsdaten und Rücksprungadressen niemals teilen.

Bei **Spotify und YouTube** verwendet der Hörprobenplayer geprüfte eigene Aufnahmen. Werden zum selben Katalogtreffer mehrere verschiedene Fassungen gefunden, lassen sich bis zu zwölf Kandidaten anhand von Album, Format, Herkunft und kurzer Kennung auswählen. **Fassung merken** bindet die Wahl an Anbieter, Konto, Treffer und Dateinachweis. **Zuordnung lösen** entfernt diese Bindung. Ändert sich die Tonspur oder Datei, verlangt der Player eine neue Zuordnung. Beim Wiederherstellen der Liste werden keine externen Aufnahmen geladen.

## Grenzen

Die Tests für eigene Webkataloge übernehmen Prüfgrenzen aus Tubifarry. Sie enthalten keine FlareSolverr-Anbindung, keine Übernahme fremder Browser-Sitzungen und keinen Dienst zur Umgehung von Schutzabfragen. Für Übernahmen aus Lucida-, Streamrip- und YouTube-Katalogen wird eine eigene autorisierte Dateiquelle benötigt. Die Testbibliothek liefert synthetisch erzeugte FLAC-Dateien über lokales HTTPS. Im Test werden keine externen Providerkonten benutzt.

## Herkunft

Der Anmeldeablauf orientiert sich am [Powarr-Quellcode](https://github.com/ConniptionFit/powarr/blob/fd876703ea12ba06e0500b33ff3db02fa99e5a9a/backend/app/api/v1/auth.py), die Hörproben an dessen Dienst für Künstlervorschauen. Die lokale Konsole greift das Sitzungsmodell von Beets-Flask auf. Renderer, Auswahl von Fassungen, OAuth-Rücksprung und die Trennung von Test und Betrieb sind Anpassungen für Books & Audio. Die [Übersicht](INTEGRATION33.html) verlinkt je Funktion auf die Originaldatei und nennt die lokale Implementierung. Die Lizenz- und Quellenhinweise unter `third_party` bleiben Teil des Pakets.
