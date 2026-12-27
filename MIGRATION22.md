# Vorhandenen Stack auf Beta 22 vorbereiten

`migrate22.py` liest eine lokale Compose-Datei und erzeugt einen **Entwurf**. Es startet, stoppt oder aktualisiert keinen Dienst. Für die Prüfung werden Python 3, PyYAML und cryptography aus `requirements.txt` benötigt. Die optionalen Docker-Prüfungen laufen auf dem Host. Keinen Docker-Socket in Books & Audio einbinden.

## 1. Entwurf erstellen

Aus dem Beta-22-Quellverzeichnis mit dem tatsächlichen Stackpfad arbeiten. Als Ausgabe einen neuen privaten Ordner außerhalb der überwachten Stack- und Medienordner wählen.

```sh
python3 migrate22.py prepare \
  --compose /opt/stacks/book-progress-sync/compose.yaml \
  --out /var/tmp/books-audio-22-review \
  --compose-check
```

Der Entwurf heißt `compose.beta22.yaml`. `rollback.json` enthält Prüfsummen, Dienstnamen, Prüfergebnisse und Rückkehrhinweise. **Das Manifest enthält keine Datensicherung.** Nur einen Entwurf mit erfolgreichem Rückgabecode und Manifest verwenden. Bereits vorhandene Ausgabeordner werden nicht überschrieben. Erkennbare direkt eingetragene Schlüssel und Passwörter blockieren die Erstellung. Die Erkennung kann individuelle Geheimnisformate nicht vollständig erkennen. Die lokale YAML deshalb vertraulich behandeln und nicht hochladen.

- `--compose-check` prüft beide Definitionen mit [Docker Compose config](https://docs.docker.com/reference/cli/docker/compose/config/), dem ursprünglichen Projektverzeichnis und dessen vorhandener `.env`. Aufgelöste Variablen werden weder protokolliert noch gespeichert. `--profile '*'` schließt auch optionale Dienstdefinitionen in die Prüfung ein.
- `--merge-networks` erlaubt bei unterschiedlichen Netzen ausdrücklich die erweiterte Erreichbarkeit. Ohne die Option bricht die Vorbereitung in diesem Fall ab. Alle Prozesse des gemeinsamen Containers können die Netze der bisherigen Teilnehmer erreichen. Auch der Webdienst kann über die Containeradresse für andere Teilnehmer dieser Netze erreichbar sein. Vorher Netzteilnehmer und Bindeadressen prüfen. Die bisherige Host-Portbindung, explizite Aliase je Netz und eigenständige Zusatzdienste bleiben erhalten. Statische IP-Vorgaben und weitere individuelle Netzwerkoptionen verhindern die Zusammenführung. Nur bei `prepare` angeben. `verify` verwendet dieselbe Entscheidung aus dem lokalen Manifest.
- Der gemeinsame Container verwendet ein temporäres Dateisystem unter `/tmp` mit `rw,noexec,nosuid,nodev,size=64m,mode=1777`. Sind Worker und Oberfläche bisher jeweils auf 0,5 CPUs begrenzt, erhält der Verbund eine CPU. Zugelassene alte Python-Startbefehle der drei Prozesse werden durch `python runtime22.py` ersetzt. Abweichende Entrypoints verhindern die Zusammenführung.
- `--include-series` nur ergänzen, falls das optionale bisherige Profil „hoerspiele“ tatsächlich aktiv genutzt wurde. Ein Organizer ohne Profil wird automatisch übernommen. Seine bisherige Schreibquelle wird unter `/series-write` eingebunden. Der Sync-Pfad `/audio-dramas` bleibt schreibgeschützt. Beide Mounts befinden sich im selben Container und bilden keine Prozessisolation.
- `--host-bridge /run/books-audio-host` nur bei eingerichteter, separat bestätigter Hostbrücke wählen. Der Entwurf erteilt keine Docker-Rechte. Zusätzliche Musikpfade werden nicht eigenmächtig eingebunden.
- `--memory 1024m` legt das gemeinsame Speicherlimit fest. `--image` erlaubt den offiziellen Tag von Beta 22 oder 23 oder einen geprüften GHCR-Digest. Der mitgelieferte Standard verweist auf `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.23`. Vor dem Wechsel die Verfügbarkeit des konkreten Images prüfen.

## 2. Sicherung und Zustandsprüfung

Vor dem Einsatz alle alten Schreibprozesse geordnet anhalten. Unklare Importe zuerst abgleichen. Compose-Datei, Projektname, `.env`, bisherige Image-Digests und sämtliche Konfigurations-, Schlüssel-, Anmelde-, Zustands-, Kontroll- und Trackingdaten einschließlich benannter Volumes konsistent sichern. Den Wiederherstellungsweg prüfen. Auf einem Testsystem keine produktiven Netzverbindungen oder gleichzeitigen Schreibzugriffe auf dieselben Daten zulassen.

```sh
python3 migrate22.py verify \
  --compose /opt/stacks/book-progress-sync/compose.yaml \
  --out /var/tmp/books-audio-22-review \
  --compose-check --check-state
```

`--check-state` kontrolliert lokal die vorhandene Anmeldung, die Übereinstimmung der Schlüssel, die Entschlüsselbarkeit der Zugangsdaten, das gemeinsame Steuerverzeichnis und vorhandene SQLite-Tabellen. Die Prüfung erwartet ruhende Datenbanken ohne aktive Journale. Keine Journaldateien löschen. Für benannte Volumes sind lokale Docker-Leserechte und Zugriff auf die Datenverzeichnisse nötig. Für eine wiederholbare Bestandszählung bereits bei `prepare` nach dem Anhalten `--check-state` ergänzen. Ein späteres `verify` vergleicht dann die Zahl der Einträge mit diesem Stand. Das Verfahren prüft weder einzelne Hörstände noch die tatsächlichen Zugriffe von Docker oder die Echtheit des Images.

## 3. Wechsel und Rückkehr

In Dockge denselben Stack und Projektnamen beibehalten. Die geprüfte Definition am ursprünglichen Speicherort einsetzen, damit relative Pfade und Volumenbezeichnungen erhalten bleiben. Die alten UI- und Organizer-Container dürfen nicht parallel weiterlaufen. Den bisherigen Wiederherstellungsdienst, die Witness-Funktion und das Tracking prüfen. Nach dem Start Healthcheck, Neustartzähler, Anmeldung, Freigaben, Hörstände, Zuordnungen und Schreibrechte kontrollieren. Die bestehenden Host-Timer erst nach dem gesonderten Parallelvergleich umstellen.

Bei Problemen den neuen Stack anhalten. Bereits extern wirksame Übertragungen und Dateioperationen zuerst abgleichen. Die gesicherte ursprüngliche Definition, die vorherigen Images und bei Bedarf den passenden gemeinsamen Datenstand wiederherstellen. Dieselben Volumes unter demselben Projektnamen verwenden. Keine Volumes löschen und keinen zweiten Worker parallel betreiben.
