# Books & Audio aus dem Quell-ZIP starten

**[v0.1.0-beta.73 · Importrechte, Benachrichtigungen und Abgleich](BETA73.md)**

Die [31 Korrekturen](BETA73.md) betreffen unter anderem die Freigabe von Musikimporten, die Zustellung an mehrere Themen und die Behandlung offener Konflikte. Wer den geschützten NeutArr-Nachlauf nutzt, sollte auch die Hostprüfung aktualisieren.

**[v0.1.0-beta.72 · Verlässliche Übergaben und erneute Prüfungen](BETA72.md)**

Beta 72 enthält Korrekturen für Hörstände, Musikimporte, Dienstmeldungen, Nachtlauf, Kataloge, zentrale Prüfungen und KI-Freigaben. Die Änderungen und Hinweise zum Update stehen im [Versionsbericht](BETA72.md).

**[v0.1.0-beta.70 · Modulübergreifende Prüfungen](BETA70.md)**

Dienstbezogene KI-Freigaben, bestätigte Abgleiche je Titel und eine gemeinsame Übersicht für Wartung und Zustellungen. Beim Einsatz der Hostbrücken bitte die Hinweise zum Wechsel beachten.

**[v0.1.0-beta.50](BETA50.md)** · [Musikanalyse und KI](BETA46.md) · [Bibliothekspflege](BETA47.md) · [Medienindex](BETA48.md) · [Handlungsbedarf](BETA49.md) · [Papierkorb und Rücknahmen](Sicherheit50.md)

Für den Grundbetrieb genügt ein Linux-Server mit Docker Engine und Docker Compose v2. Python, Node.js und die Medienwerkzeuge laufen im Container. [compose.server.yaml](compose.server.yaml) baut Books & Audio direkt aus dem entpackten Quellcode. Eine Anmeldung bei GitHub, ein veröffentlichtes Books-&-Audio-Image, Dockge und feste Medienpfade sind dafür entbehrlich. Der erste Build braucht Zugriff auf die Basisimages und die Paketquellen von Debian, Python und Node.js. Die Anleitung beschreibt also keinen Offline-Build.

[Beta 43](BETA43.md) erweitert den Musikimport um Albumgruppen, lokale Tonproben und Reparaturen auf getrennten Arbeitskopien.

[Beta 42](BETA42.md) aktualisiert die Prüfung fehlgeschlagener Lidarr-Importe mit SABnzbd.

[Beta 41](BETA41.md) erweitert die Wartungssteuerung, die ntfy-Meldungen und die Jellyfin-Anbindung. Die ausführende Systemkomponente setzt ein vorbereitetes Linux-Hostprofil voraus.

Beta 40 ergänzt den [Musikimport aus Altbeständen und den Wartungsvergleich](BETA40.md), den [Tdarr-Sammelaustausch](BETA39.md) und enthält die [Prüfung der Hostausführung, die Image-Überwachung und die ntfy-Empfangsnachweise](BETA38.md), die [ntfy-Verwaltung](NTFY35.md), den [Nachtlauf mit Wartungsvergleich](BETA36.md) und die [Vorschau der zehn geschützten Serverwerte](NACHTLAUF37.md). Die Datei VERSION benennt die Paketversion. Die Erweiterungen im Quellpaket sind in der [Funktionsübersicht](INTEGRATION31.html) und der [Nachprüfung der 18 Punkte](INTEGRATION32.html) aufgeführt. Die Anleitungen beschreiben [Kataloge und eigene Aufnahmen](PARITY32-KATALOG.md), [Beets](PARITY32-BEETS.md), [Sperrlisten](PARITY32-ARR.md) sowie [Anmeldung und Docker-Netz](PARITY32-ZUGANG.md). Für die veröffentlichte Beta gibt es alternativ die [fertige Compose-Datei auf GitHub](https://github.com/christophzepp/books-and-audio/releases/download/v0.1.0-beta.41/compose.yaml).

## Separater Funktionstest

[Anleitung zum isolierten Testbetrieb](TESTBETRIEB33.md) und [Stand der 17 Punkte](INTEGRATION33.html). Das Testprojekt erhält keine Datenverzeichnisse aus einem laufenden Stack. Zum Prüfen des Pakets im entpackten Ordner ausführen.

```sh
docker compose -p books-audio-test -f compose.test33.yaml run --build --rm probe
```

## Erststart für einen neuen Server

Das Server-ZIP enthält die Startvorlage zusätzlich als `compose.yaml`. Im entpackten Ordner genügt für eine neue Instanz der folgende Befehl.

```sh
docker compose up -d --build
```

Der Projektname ergibt sich dabei aus dem Ordnernamen. Für den Einrichtungscode anschließend im selben Ordner `docker compose exec books-audio cat /admin-state/web-auth/setup-token` verwenden. Bei einem späteren Umzug denselben Namen mit `-p` angeben. Den folgenden alternativen Startweg auf derselben Instanz nur mit dem bisherigen Projektnamen verwenden.

## Alternative mit festem Projektnamen

Das vollständige Quell-ZIP in ein eigenes Verzeichnis entpacken. Im Ordner mit `Dockerfile`, `compose.server.yaml`, `admin_static/` und `third_party/` ausführen. Für einen bestehenden Stack zuerst den Abschnitt zur Übernahme lesen.

```sh
docker compose version
docker compose -p books-audio -f compose.server.yaml config --quiet
docker compose -p books-audio -f compose.server.yaml up -d --build
docker compose -p books-audio -f compose.server.yaml ps -a
```

Der Dienst `init` richtet die Datenvolumes ohne Netzwerkzugriff ein und endet erfolgreich mit Status 0. Anschließend startet `books-audio` mit der Oberfläche und den Hintergrundprozessen. Sobald der Dienst `healthy` meldet, einmalig den Einrichtungscode auf dem Server anzeigen.

```sh
docker compose -p books-audio -f compose.server.yaml exec books-audio cat /admin-state/web-auth/setup-token
```

[Books & Audio lokal öffnen](http://127.0.0.1:8790), den Code eingeben und das Administratorkonto mit einem eigenen Passwort einrichten. Mit der ersten erfolgreichen Einrichtung verschwindet die Codedatei. Neue Instanzen beginnen mit leerer Bibliothek und pausiertem Abgleich. Der Gesundheitscheck lässt sich jederzeit mit folgendem Befehl ausführen.

```sh
docker compose -p books-audio -f compose.server.yaml exec -T books-audio python runtime22.py --health
```

Bei einem Fehler die letzten Meldungen mit `docker compose -p books-audio -f compose.server.yaml logs --tail 40 init books-audio` prüfen. Bei einer Schlüssel- oder Volume-Warnung zuerst Projektname und Sicherung abgleichen.

## Zugriff im Heimnetz

Anfangs ist die Oberfläche über die lokale Adresse des Servers erreichbar. Für den Zugriff von einem anderen Gerät kann man auf diesem Gerät einen SSH-Tunnel zum Server öffnen und anschließend ebenfalls `http://127.0.0.1:8790` verwenden. Benutzername und Servernamen anpassen.

```sh
ssh -N -L 127.0.0.1:8790:127.0.0.1:8790 benutzer@medienserver.lan
```

Alternativ im Projektordner eine eigene `.env` anlegen und den Startbefehl wiederholen. Die folgenden Werte sind ein Beispiel für direkten Zugriff über die LAN-IP des Servers.

```dotenv
BOOKS_AUDIO_BIND=192.168.1.50
BOOKS_AUDIO_HOST=192.168.1.50
BOOKS_AUDIO_PORT=8790
BOOKS_AUDIO_MEMORY=1024m
```

`BOOKS_AUDIO_BIND` ist die tatsächliche IP-Adresse einer Serverschnittstelle. `BOOKS_AUDIO_HOST` ist der Browsername oder die IP ohne Protokoll und Pfad. Bei einem abweichenden Browsernamen etwa `medienserver.lan` eintragen. Im Beispiel lautet die Browseradresse `http://192.168.1.50:8790`. Der interne Port bleibt 8790. Für die Anmeldung über einen vorhandenen HTTPS-Reverse-Proxy den ursprünglichen Host-Header weiterreichen und `BOOKS_AUDIO_COOKIE_SECURE=1` setzen. Den direkten HTTP-Zugang auf vertrauenswürdige Netze begrenzen.

## Dockge und bestehende Installationen

Dockge kann denselben Quellordner als Stack benutzen. Dort muss der vollständige Build-Kontext vorhanden sein. Für einen **neuen** Stack den Inhalt von `compose.server.yaml` als Dockge-Konfiguration `compose.yaml` verwenden. Im separaten Server-ZIP sind beide Dateien identisch. Beim Bezug über Git enthält die bisherige `compose.yaml` noch das ältere Mehrcontainerprofil. Dort für eine Neuinstallation gezielt die Servervorlage wählen. Eine bestehende eigene Konfiguration vor Änderungen sichern. Nach Änderungen des Quellcodes den Stack neu bauen. Ein Image-Pull allein aktualisiert diesen lokalen Build nicht.

**Für die Übernahme eines bisherigen Standardstacks** den tatsächlichen Projektnamen aus `docker compose ls -a` anstelle von `books-audio` bei jedem Aufruf mit `-p` einsetzen. Vorher mit der bisherigen Compose-Datei die Dienste anhalten und alle fünf Volumes gemeinsam sichern. Die Namen der alten Volumes mit `docker volume ls --filter label=com.docker.compose.project=books-audio` kontrollieren und dafür ebenfalls den tatsächlichen Namen einsetzen. Der lokale Build verwendet unter demselben Projektnamen auf demselben Docker-Host dieselben fünf Standardvolumes.

| Volume | Inhalt |
|---|---|
| `config` | Basiskonfiguration, verschlüsselte Zugänge und Schlüssel |
| `web_key` | Passender Schlüssel für die Verwaltung |
| `web` | Administratorkonto und Ersteinrichtung |
| `state` | Synchronisationsstände, Nachweise, Module und Warteschlangen |
| `control` | Freigaben, Verwaltungsaufträge und der zuletzt gewählte Pausenstatus |

Auf demselben Datensatz nur eine Instanz starten. Bei abweichenden Bind-Mounts, externen Datenbanken, eigenen Netzwerken, freigegebenen Medien oder aktivierten Zusatzdiensten die bestehende Konfiguration einschließlich der zugehörigen Schlüssel beibehalten und gezielt um den lokalen Build ergänzen. Ein falscher Projektname erzeugt leere Volumes. Das Setup einer unerwartet leeren Installation abbrechen und die Zuordnung prüfen. Auf eine bestehende Produktion mit freigegebenem Registry-Image können zusätzliche Identitätsprüfungen zutreffen. Diese bleiben aktiv, bis der lokale Build über die vorgesehene Freigabe geprüft wurde.

## Aktualisierung und Erweiterungen

Für ein Update die vollständige neue Quelle in einen frischen Ordner entpacken, eigene Einstellungen übernehmen und im neuen Verzeichnis mit demselben Projektnamen den Startbefehl mit `--build` wiederholen. Die Initialisierung prüft vorhandene Schlüssel und Konfiguration. Der Abgleich behält die zuvor gewählte Pause. Anschließend Anmeldung, Verbindungen und Gesundheitsstatus prüfen. Bei einer Rückkehr zur vorherigen Version den zu dieser Version gehörenden gesicherten Datenbestand verwenden. **`down -v` und das Löschen von Volumes zerstören die persistenten Daten.**

Die beiliegenden Ergänzungen für [Musikquellen](compose.sources29.yaml), [Buchquellen](compose.sources30.yaml) und [Zusatzdienste](compose.services26.yaml) sind optional. Sie bleiben beim normalen Start inaktiv. Im Server-ZIP verlangen die Ergänzungen für externe Netzwerke und Hostpfade jeweils explizite Angaben. Nur benötigte Dienste und Freigaben übernehmen. Die Anleitung zu [Tidarr](BETA30.md) beschreibt den Prüfmodus. Prowlarr kann der zentrale Verteiler bleiben.

Die Grundvorlage enthält weder Hoststeuerung noch Medienfreigaben. Der Zugriff auf Bibliotheken, die Wartungsbrücke und bereits vorhandene Dienstkonten erfordert passende Zugänge und gezielte Freigaben. Hinweise dazu stehen in [Betrieb](BETRIEB.md), [Dockge](DOCKGE.md), [Hostbrücke](HOST22.md) und [Zusatzdienste](DIENSTE26.md). Ohne diese Angaben bleiben betroffene Aktionen gesperrt. Es werden keine Serververzeichnisse erraten.
