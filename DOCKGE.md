# Books & Audio mit Dockge installieren

**Ab Beta 23** lassen sich Floppy-Tracking, Aufgaben, Kalender, Kontakte und LiveTV im gemeinsamen Container betreiben. [Anleitung zur Übernahme](DIENSTE26.md). Das unten verlinkte Standardprofil aktiviert diese Dienste nicht automatisch.

[Compose-Datei zum Kopieren](https://raw.githubusercontent.com/christophzepp/books-and-audio/main/compose.dockge.yaml) · [Docker-Image bei GitHub](https://github.com/users/christophzepp/packages/container/package/books-and-audio)

1. Lege in Dockge einen neuen Stack an, beispielsweise `books-and-audio-beta`. Füge den Inhalt der verlinkten Datei in das Feld **compose.yaml** ein.
2. Trage in der **.env** des Stacks unter `BOOKS_AUDIO_HOST` die IP-Adresse oder den DNS-Namen ein, den du im Browser verwendest. Der Wert enthält weder `http://` noch einen Pfad. Wenn Port 8790 schon vergeben ist, setze zusätzlich `BOOKS_AUDIO_PORT` auf einen freien Port.

   ```dotenv
   BOOKS_AUDIO_HOST=medienserver.lan
   BOOKS_AUDIO_PORT=8790
   ```

3. Klicke auf **Deploy**. Docker lädt das passende Image für Linux auf AMD64 oder ARM64. Der Dienst **init** richtet beim ersten Start die Volumes ein und endet mit Exitcode 0. Der Dienst **books-audio** startet Oberfläche, Abgleich und Module als getrennte Prozesse.
4. Öffne die Konsole des Dienstes **books-audio** in Dockge und führe `cat /admin-state/web-auth/setup-token` aus. Öffne im Beispiel `http://medienserver.lan:8790` und lege mit dem einmaligen Code dein Administratorkonto an.

Die neue Instanz beginnt mit leerer Bibliothek und pausierter Synchronisation. Die Anbindung von echten Medienservern benötigt in dieser Beta eine zur Installation passende Basiskonfiguration und eine wiederkehrende Prüfung der Docker-Container. Hinweise dazu stehen unten und in [BETRIEB.md](BETRIEB.md).

## Aktualisieren

**Beim ersten Wechsel von Beta 21 ist eine [Migration](MIGRATION22.md) erforderlich.** Behalte die bisherigen Volumes, Bind-Mounts, Netzwerke, Projekt- und Schlüsselzuordnungen bei. Ersetze eine angepasste Produktionsdatei nur durch den geprüften Entwurf. Die Beispiel-Compose ist für Neuinstallationen vorgesehen. Der gemeinsame Container teilt Verzeichnisrechte und Netzwerkzugriff zwischen seinen Prozessen. Die Grenzen des bisherigen Mehrcontainerbetriebs ändern sich.

### Folgeupdates mit derselben Containerstruktur

In Dockge beim bestehenden Stack **Update/Aktualisieren** wählen. Docker lädt den aktuellen Tag `ghcr.io/christophzepp/books-and-audio:beta` und ersetzt die Container. Konto, Schlüssel, Verbindungen und Fortschrittsdaten liegen in den fünf persistenten Volumes des Stacks. Verwende bei Updates denselben Stacknamen. Bei einem Update bleiben der vorhandene Schlüssel und die gewählte Sync-Pause erhalten.

Über die Kommandozeile entsprechen dem `docker compose pull` und anschließend `docker compose up -d`. Wenn du bei einer bestimmten Version bleiben möchtest, setze in Dockge `BOOKS_AUDIO_IMAGE=ghcr.io/christophzepp/books-and-audio:0.1.1-beta.29`. Jeder Container-Release enthält die dazugehörige Compose-Datei.

**rPodder und MinusPod ab Beta 27** · Unter [Podcasts](BETA27.md) lassen sich beide Verbindungen unabhängig aktivieren. Vorhandene Zuordnungen bleiben erhalten.

**Podcast-Proxy ab Beta 26** · Wenn Audiobookshelf über einen Proxy wie Minuspod lädt, kannst du in der bestehenden `config.json` auf dem Host eine [Zuordnung zum Originalfeed](TRACKING.md#podcast-proxy) ergänzen. Ohne Proxy ist keine Änderung erforderlich.

**PinePods und Nextcloud ab Beta 25** · Für den [Parallelbetrieb](TRACKING.md#parallelbetrieb-mit-nextcloud) bleiben die vorhandenen Verbindungen, das PinePods-Profil und die Floppy-Importposition bestehen. Ein bereits eingerichtetes Nextcloud-Ziel in PinePods weder trennen noch erneut speichern.

**Floppy-Lesebelege ab Beta 24** · Wenn du den [Leseexport](TRACKING.md#floppy-lesebeleg) nutzt, führe nach dem Update den bestehenden Host-Helfer `floppy_snapshot_host.py` erneut aus oder warte auf seinen nächsten geplanten Lauf. Er liest den Exporter aus dem aktualisierten Container. Der bisherige Importstand bleibt erhalten.

## Eigene Bibliotheken anbinden

Für einen produktiven **neuen** Stack erst die Basiskonfiguration nach [BETRIEB.md](BETRIEB.md) vorbereiten. Vor dem ersten Deploy lässt sie sich aus dem Stackordner einlesen. Speichere die Compose-Datei dort als `compose.yaml`. Der folgende Befehl fragt die Dienstzugänge im Terminal ab.

```sh
docker compose run --rm -v /absoluter/pfad/basis.json:/basis.json:ro init python dockge_init.py --config /basis.json
```

Danach den Stack in Dockge starten. Ergänze die erforderlichen Netzwerkverbindungen und lesbaren Medienpfade für den Worker. Die private Basiskonfiguration liegt beim Image-Stack im Volume `config` unter `current/`. Der Worker speichert den Zustand im Volume `state`. Für die Hostprüfung erwartet `watch_deployment.py --root /pfad/zum/pruefverzeichnis` dort `config/config.json` und ein beschreibbares Verzeichnis `state/`. Verknüpfe auf dem Docker-Host `config` mit dem Unterverzeichnis `current` des Konfigurationsvolumes und `state` mit dem Zustandsvolume. Die Mountpoints kannst du per `docker volume inspect` ermitteln. Der Prüfprozess muss mit denselben Dateirechten wie der Worker (UID 1000) arbeiten und die Docker-CLI ausführen können.

Für eine Sicherung den Stack stoppen und die fünf zugehörigen Volumes gemeinsam sichern. Konfiguration, Schlüssel und Zustandsdaten gehören zu derselben Installation.

## Hörspielserien einsortieren

Die [Anleitung für Hörspiele](SERIES22.md) beschreibt die optionalen Eingänge und den ersten Vergleich. Die GUI zeigt eine Vorschau je Reihe. Das bisherige Profil `hoerspiele` entfällt. Der Organizer läuft im gemeinsamen Dienst. Die schreibbare Sicht auf den Zielordner heißt `/series-write`. Die normalen Bibliothekspfade des Abgleichs bleiben schreibgeschützt.

## Zusätzliche Module

- [Hostbrücke und Wartung](HOST22.md) zuerst im Vergleichsmodus vorbereiten. Ohne bestätigte Informationen des Hosts warten die neuen Medienaufträge. Die Steuerung benötigt keinen Docker-Socket im Container.
- [Musik](MUSIC22.md) mit einem eigenen schreibbaren Arbeitsordner auf SSD und einer passenden Zuordnung in Lidarr einrichten. Für den ersten Test eine unabhängige Kopie verwenden. Alte Downloads und die aktive Bibliothek nur lesbar einbinden.
- [KI, MCP und Warteschlangen](AI22.md) sind optional. Ports für MCP und Webhooks erst nach Konfiguration der jeweiligen Zugriffsrechte veröffentlichen. Die Verwaltung im eigenen Netz belassen.
- [Wiederherstellungsprobe](RESTORE.md) und [gPodder-Relay](TRACKING.md) behalten eigene Lebenszyklen. Die optionale Probe läuft ohne Netzwerk. Ein altes Relay beim Wechsel des Hauptdienstes nicht neu initialisieren.

Für den bisherigen Tidarr-Indexer und die beiden Audio-Endpunkte gibt es eine [optionale Erweiterung mit Parallelvergleich](LIDARR29.md).
