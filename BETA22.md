# Books & Audio 0.1.0-beta.22 · Stand der früheren Veröffentlichung

Die folgende Beschreibung gilt für den damaligen Stand. Den aktuellen Abgleich mit den Originalquellen findest du in [Integration der neun Projekte](ORIGINALMODULE.md).

## Was sich beim Wechsel ändert

Der Dienst **books-audio** betreibt die Weboberfläche, den bisherigen Abgleich, den Hörspiel- und Musikimport, die Wartung und die KI in getrennten Prozessen. Gemeinsam nutzen sie standardmäßig 1 GiB Arbeitsspeicher, eine Benutzerkennung, dieselben Netze und dieselben Mounts. Ein Initialisierer für Neuinstallationen, die optionale Wiederherstellungsprobe, externe Helfer und der gPodder-Relay bleiben eigenständig. Die Prozesse erhalten keinen Docker-Socket.

Vor dem ersten Wechsel die [Migration von Beta 21](MIGRATION22.md) prüfen. Alte und neue Schreiber dürfen nie gleichzeitig dieselben Daten bearbeiten. Vorherigen Image-Digest, Compose und Konfiguration mit Schlüsseln, Freigaben, Konten, Zeitplänen und Zuständen gemeinsam sichern. [Wiederherstellungsprobe](RESTORE.md) vor dem Wechsel durchführen. Installationen mit abweichenden Dienstnamen oder anderen Mounts benötigen eine eigene Prüfung. [Neuinstallation in Dockge](DOCKGE.md)

## Schritte zur Einrichtung

1. **Abgleich** nach dem Start anhand von Konten, Hörständen, Zuordnungen, offenen Freigaben, letzter Zustellung und bisheriger Pause prüfen. Kein erneuter historischer Import nach Floppy. Die vier neuen Bereiche nutzen eine eigene Warteschlange auf dem Zustandsvolume unter `/state/automation22`. Dieses Verzeichnis in die Sicherung aufnehmen.
2. **Wartung** im Vergleichsmodus belassen. Die [Hostbrücke](HOST22.md) prüft laufende Dienste, Wiedergaben, Datenträger und fremde Sperren. Ohne aktuelle Belege warten neue Medienarbeiten. Standardmäßig liegt das Importfenster zwischen 22 und 0 Uhr in Europe/Berlin. Tagsüber sind Importe nur bei nachgewiesener Plattenaktivität möglich. Die für die Nacht bestätigte Bestandskorrektur wartet auf ihr Fenster.
3. **Hörspiele** nach [Anleitung](SERIES22.md) einrichten. Für eine Reihe mit Staffel ergibt sich beispielsweise `Beispielreihe/Staffel 01/Folge 007 - Heimkehr`. Ohne Staffel entfällt die Zwischenebene. Ausnahmen prüfen, die Vorschau bestätigen und erst dann umziehen. Cover und NFO-Dateien blockieren das Entfernen alter Ordner.
4. **Musik** über die [Eingangsprofile](MUSIC22.md) anbinden. Vor dem Aktivieren die Zuständigkeit jeder Kategorie und die Pfade zum Downloadclient und zu Lidarr abgleichen. Nach einem bestätigten Testimport kann die Automatik auch frühere, eindeutig zugeordnete Eingänge übernehmen. Bei unbestätigter Übergabe zunächst das Ergebnis klären. Der Client behält seine Originale.
5. **KI** pro Bereich und Aufgabe einrichten. Die [Anleitung](AI22.md) erläutert Modelltests, Kostenlimits, Datenfreigaben, Ersatzmodelle und Werkzeuge. Beide MCP-Zugänge bleiben bis zur Freigabe aus. Ein Entscheidungsvorschlag ersetzt keinen fachlichen Nachweis.
6. **Nachtlauf und Meldungen** mit dem echten Verlauf vergleichen. Nur bestätigte Programmvorlagen einsetzen. Beim Wechsel die bislang zuständige Zeitsteuerung erst nach überprüftem Vergleich übergeben. Stapelsicherung, SnapRAID und die eigenständige Speicherwartung bleiben beim Host. Unter Wartung die erlaubten Benachrichtigungskanäle und Berichtszeiten festlegen.

## Herkunft und Prüfumfang

Die Links fixieren die geprüften Vorbilder. Die Implementierung verwendet eigene Module, vorhandene Programme und deren Schnittstellen. Aus diesen neun Repositories wurden keine Quelldateien übernommen. Die eingebundenen Laufzeitpakete stehen in [Dockerfile](Dockerfile) und [requirements.txt](requirements.txt). Die Tabellen in den Anleitungen für [Musik](MUSIC22.md#zuordnung-der-funktionen), [Quellen](SERIES22.md#musik-entdecken-und-playlists-erstellen) und [Werkzeuge](AI22.md) erläutern Funktionsgrenzen, Tests und Voraussetzungen je Adapter.

| Vorbild und Quellstand | Bedienung | Ausführung | Reproduzierbare Tests |
| --- | --- | --- | --- |
| [lidarr-cleaner · 0b93053a](https://github.com/Lidarr-Helper/lidarr-cleaner/tree/0b93053a0667c30e22cab3e948e1aa9ff851eb6b) | Musik → Eingänge, Clients und Seedziele | music_clients, music_audio | [test_music22](test_music22.py), [test_music_batch](test_music_batch.py) |
| [importarr · f78ad402](https://github.com/depau/importarr/tree/f78ad402eada94edfccf5e9846ef5727a8a791d7) | Musik → Fehlimporte, Webhooks und manuelle Übernahme | music22, music_evidence22, music_recovery, reports22 | [test_music22](test_music22.py), [test_music_recovery22](test_music_recovery22.py), [test_music_evidence22](test_music_evidence22.py), [test_runtime22](test_runtime22.py) |
| [lidarr-ai-import · 2a346464](https://github.com/aschulenberg/lidarr-ai-import/tree/2a34646456006ee917c35016a80a4b9555d82e71) | Musik → Ausgaben und Lücken, KI-Einschätzung | music_catalog, music22, ai22 | [test_music22](test_music22.py), [test_ai22](test_ai22.py) |
| [powarr · fd876703](https://github.com/ConniptionFit/powarr/tree/fd876703ea12ba06e0500b33ff3db02fa99e5a9a) | Musik → Bibliothekspflege, Speicherprognosen, Empfehlungen und Playlists | music_care, music_discovery, music_sources22 | [test_music_care](test_music_care.py), [test_music_discovery](test_music_discovery.py), [test_music_sources22](test_music_sources22.py) |
| [arr-mcp · 632a4b81](https://github.com/bardesss/arr-mcp/tree/632a4b81229d24851ab1428e269038d306d53c40) | KI → Werkzeuge, Freigaben | mcp22, ai22 | [test_mcp22](test_mcp22.py), [test_ai22](test_ai22.py) |
| [beets-flask · 27a7102d](https://github.com/metasauce/beets-flask/tree/27a7102d0ccdaaf0547f339ac54b1f84ebf93cb0) | Musik → Metadaten, Upload und Einzelimporte | music_audio, music_batch, Beets | [test_music22](test_music22.py), [test_music_batch](test_music_batch.py) |
| [beets-lidarr-mapper · 6480c447](https://github.com/sovereignalmida/beets-lidarr-mapper/tree/6480c447a5e68debf1efda7106fb5f6688c02b53) | Musik → Ohne Zuordnung, Ordnerprüfung und Fortsetzen | music_batch, music_lidarr | [test_music_batch](test_music_batch.py), [test_music_recovery22](test_music_recovery22.py), [test_music22](test_music22.py) |
| [Tubifarry · 962a07d4](https://github.com/TypNull/Tubifarry/tree/962a07d4eba39cfbdbe906e503bf23f5e9066cc1) | Musik → Quellen, Empfehlungen, Soundtracks, Nachbearbeitung | music_discovery, music_transfer22, music_metadata, music_sources22, FFmpeg | [test_music_discovery](test_music_discovery.py), [test_music_sources22](test_music_sources22.py), [test_music_transfer22](test_music_transfer22.py), [test_music22](test_music22.py) |
| [Cleanuparr · 651a6eb6](https://github.com/Cleanuparr/Cleanuparr/tree/651a6eb6a69a9dfca5b1e743726d8d14a9797f62) | Wartung → Warteschlangen, Musik → Quarantäne | cleanup22, music_defects, host22 | [test_cleanup22](test_cleanup22.py), [test_music22](test_music22.py), [test_host22](test_host22.py) |

### Betriebsgrenzen

- Die Anwendung prüft Dienstfähigkeiten anhand der konfigurierten Schnittstelle. Ohne nachgewiesene Fähigkeit oder bei abweichender Kategorie bleibt die betroffene Aktion offen. Keine automatische Änderung des Lidarr-Images, keine freie Web-Shell und keine globalen Löschläufe über Cleanuparr.
- Tests mit Testbibliotheken, echtem Testaudio, lokalen Testservern und nachgebildeten API-Antworten prüfen den Programmablauf. Die Verfügbarkeit konkreter Konten, Medienrechte und Plugin-Versionen muss je Installation geprüft werden.
- Nach dem Wechsel den lokalen Ressourcenverlauf mindestens 24 Stunden beobachten und mit dem Ausgangszustand vergleichen. Eigene Plattenzugriffe und durch API-Aufrufe ausgelöste Zugriffe anderer Programme getrennt auswerten. Speicherspitzen, Neustarts und Verzögerung des Abgleichs mit erfassen. Der Simulationstest über 100 unveränderte Durchläufe ersetzt diese Beobachtung nicht.

## Prüfläufe

Im ausgecheckten Projekt mit Docker Compose v2 und Node.js ausführen. Für die isolierte Einrichtungsprobe einen freien lokalen Port 18790 vorsehen. Auf Rechnern ohne freie Docker-Subnetze die Probe mit `BA22_OFFLINE=1` ausführen. Sie prüft die Weboberfläche dann über die Loopback-Adresse im Container.

```sh
export BOOKS_AUDIO_IMAGE=books-audio:localcheck22
docker build -t "$BOOKS_AUDIO_IMAGE" .
docker run --rm --network none -v "$PWD:/src:ro" -w /src "$BOOKS_AUDIO_IMAGE" python -m unittest discover
node --test test_*.cjs
sh smoke-compose.sh
```

[Start und Wiederanlauf](test_runtime22.py), [Auftragssicherheit](test_operations22.py), [Hostbestätigung](test_host22.py), [Hörspielbestand](test_series22.py) und [Migration](test_migrate22.py) ergänzen die Adaptertests. Der Containerwechsel prüft die Schlüsselidentität und eine explizit geänderte Pauseneinstellung. Echte Medienpfade gehören nicht in die Testumgebung.
