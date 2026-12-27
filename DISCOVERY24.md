# Musik, Hörverlauf und Medienpflege

Alle beschriebenen Arbeitsschritte laufen in Books & Audio. Die Oberfläche verwendet die bestehenden Musikaktionen und die gemeinsame Auftragsverarbeitung. Der Betrieb benötigt keine zweite Powarr- oder Tubifarry-Instanz. Zum Lesen und Schreiben in einen Zielkatalog ist die jeweilige Schnittstelle des Zielsystems erforderlich.

## Inbetriebnahme

1. Musik und Empfehlungen aktivieren. In den Musikquellen die tatsächlich verwendeten Kataloge und Endgeräte eintragen. Schlüssel bleiben im bisherigen verschlüsselten Speicher. Suchabfragen und Verläufe können persönliche Angaben enthalten.
2. Unter „Mein Hörprofil und persönliche Empfehlungen“ die eigenen Benutzernamen oder Kontonummern für Last.fm, ListenBrainz, Plex oder Tautulli auswählen. Die Quellenreihenfolge entscheidet bei zeitgleichen Treffern. „Abgleich simulieren“ liest die Quellen, „Abgleichen“ führt zusammen, „Verlauf nachladen“ fragt frühere Ereignisse ab. Die lokale Aufbewahrung ist auf 10.000 Ereignisse begrenzt.
3. Für persönliche Empfehlungen Last.fm einrichten und den Versand von Künstlernamen bestätigen. Deezer, ListenBrainz Labs und Neuerscheinungen über MusicBrainz sind einzeln zuschaltbar. Ohne gespeicherten Zeitplan entsteht kein regelmäßiger Abruf. Ein Wechsel des Dienstprofils pausiert den Plan. Neuaufnahmen in Lidarr erfordern die ausdrückliche Bestätigung der Vorschau und bleiben unbeobachtet. Die Vorschau prüft IDs, Zielordner und Mengenlimits.
4. Albumkataloge von Deezer, Discogs und Last.fm direkt vergleichen. Die Anbieterpriorität reicht von 0 bis 50. Bei identischen Namen können verschiedene Ausgaben vorliegen. Eine Albumprüfung in Lidarr bleibt ein eigener Schritt. Suchcaches sind standardmäßig aus, im Arbeitsspeicher auf 32 Abfragen insgesamt und auf der NVMe auf 32 Abfragen je Quelle begrenzt. Zeitgesteuerte Listen umgehen sie.
5. Regelmäßige Importprüfung pro Dienst über „Prüfplan laden“ einrichten. Die Aufgaben `music.match` und `music.second` sind separat wählbar. Für eine unabhängige Zweitmeinung in den KI-Profilen ein anderes Modell zuweisen. Ein Modellurteil erteilt keine Freigabe. Die Prüfungen laufen im Medienfenster, verarbeiten begrenzte Stapel und dokumentieren Ursachen und Bewertungen. Bei wiederholten KI-Fehlern pausiert nur die jeweilige KI-Prüfung des Dienstes. Fehlergrenze und Dauer können angepasst werden.
6. Bei einer Playlist zuerst einen Entwurf erzeugen, die Auswahl prüfen und die Plex-Verwaltung freigeben. Die Automatik erstellt eigene Listen und ergänzt sie. Das Entfernen ausgeschiedener Listenverweise ist eine eigene Option. Bei manuellen Änderungen oder ungeklärten Antworten stoppt die Automatik. Das Löschen einer verwalteten Liste erfordert eine frische Bestätigung und betrifft nur die Liste.
7. Für Originaldateien den Anbieter und gegebenenfalls den erlaubten Medienserver festlegen. Jede Übernahme erfordert eine eigene Bestätigung. Nicht vertraute Ziele, Weiterleitungen, veränderte Belege und verschlüsselte Streams werden abgewiesen. Übertragungen landen zur Prüfung im Arbeitsbereich. Bei Albumexporten sind Lautheit, Spitzenmodus, Schutz vor Übersteuerung, einheitliche vorhandene Werte, Messdauer und für Opus die R128-Tags einstellbar. Quellen bleiben unverändert.

8. Bei einem bestätigten Albumexport dürfen AAC (ADTS oder M4A), WAV, Opus und weitere Formate wie AIFF, ALAC und Vorbis als Eingänge zu den Vorgaben MP3 und FLAC hinzugewählt werden. FFprobe prüft das tatsächliche Format. Eine verlustbehaftete Quelle darf kein verlustfreies Ziel erzeugen. Das Hochsetzen von Bittiefe oder Datenrate wird begrenzt. Die Quelldatei bleibt erhalten.
9. Unter „Neue Einträge aus gespeicherten Abfragen“ eine gültige Abfrage aufklappen. „Automatischer Export als M3U8“ schreibt nach Vorschau und Bestätigung in `playlist-exports/<Quellenname oder Unterordner>/<Kennung>.m3u8` auf der NVMe. Relative Pfade verwenden die in Lidarr konfigurierten Medien- und Arbeitsverzeichnisse. Nur eindeutige Titel oder Alben werden übernommen, höchstens zwölf Interpreten und 500 Titel je Liste. Bei unveränderten Daten bleibt die Datei unangetastet. Fehlende, manuell veränderte oder leere Ergebnisse unterbrechen die Aktualisierung. Beim Entfernen der Abfrage kann die eigene unveränderte Datei nach ausdrücklicher Bestätigung entfernt werden.

## Warteschlangen und Empfehlungen

„Offene und abgegangene Importe“ speichert bis zu 500 lokale Fälle pro Dienst für maximal 90 Tage. Namen werden verschlüsselt. Nach zwei vollständigen Abrufen mit mindestens zehn Minuten Abstand wird ein weiterhin fehlender Fall als abgegangen markiert. Große oder unvollständige Antworten lösen keinen Abschluss aus. Fehlende Einträge können gesammelt bestätigt, behalten und wieder geöffnet werden. Keine dieser Aktionen entfernt Downloads in Arr. Die lokale Statistik zeigt Arbeitsstände und Fehler, sie zählt einen Abgang nie als Importerfolg.

Das Importarchiv liest auf Anforderung je Dienst bis zu 500 Ereignisse ein und behält die jüngsten 1.000 eindeutigen Meldungen. Bei einem Profilwechsel werden die früheren Einträge nicht im neuen Profil angezeigt. Bei Sonarr untersucht die optionale Paketprüfung bis zu 500 angeforderte Veröffentlichungen und zwanzig Serien je Durchlauf. Sie überspringt aktive Downloads und berücksichtigt ausgestrahlte Episoden laut Sonarr. Zielabdeckung, absolute Anime-Zählung, Rückblick und Intervall sind einstellbar. „Prüffund verwerfen“ gilt nur für die konkret fehlenden Episoden. Eine veränderte Lücke erscheint erneut. Der Bericht startet keine Downloads und ordnet keine Dateien neu zu.

Im Empfehlungsarchiv kann die aktuelle Filterauswahl auf früheren Ergebnissen getestet werden. Ein erneuter Abruf mit frischen Katalogdaten erfordert die separate Freigabe. Die Sieben-Tage-Bilanz berücksichtigt die archivierten Läufe und die über die Sammelauswahl bestätigten Aufnahmen.

## Entfernen einer einzelnen Mediendatei

Die zusätzliche Berechtigung unter „Einzeldateien prüfen und Entfernung freigeben“ ist standardmäßig aus. Sie gilt für die aktuelle Kombination der eingerichteten Profile und betrifft echte Dateien. Vor der Aktivierung die Zugriffsrechte der verwendeten Arr-Schlüssel sowie externe Sicherungen und Torrents prüfen. Eine erfolgreiche Antwort belegt keinen Papierkorb oder tatsächlich freigegebenen Speicher.

Die manuelle Einzelprüfung vergleicht den gemeldeten Pfad und die Größe mit der konkreten Datei-ID des Zielsystems und berücksichtigt Schutzregeln, Warteschlangen, Wiedergaben sowie eingerichtete Seerr- und Bazarr-Verbindungen. Ein Prüfwert allein genügt nicht. Auf die Vorschau folgen Vormerkung, Schonfrist, erneute Prüfung, Texteingabe und letzte Bestätigung. Widerrufen der Berechtigung verwirft alle Vormerkungen. Eine unbestätigte Serverantwort bleibt im Verlauf und löst keine Wiederholung aus. Die optionale KI-Zweitmeinung kann diese Aktion weder bestätigen noch ausführen.

## Herkunft der Funktionen

Die festgehaltenen Revisionen und Rechte stehen in [third_party/discovery/NOTICE.md](third_party/discovery/NOTICE.md). Die Integration übernimmt Teile der ursprünglichen Python-Algorithmen und portiert ausgewählte C#-Funktionen nach Python. Anbindung, lokale Speicherung, Freigaben und Oberfläche folgen den Regeln von Books & Audio.

| Grundlage | In Books & Audio |
| --- | --- |
| Powarr `backend/app/services/listening.py` | `discovery24_listening.py` übernimmt Zeitfenster, Quellenpriorität und Zusammenführung. SQLite ersetzt die Datenbanksitzung des Originals. |
| Powarr `integrations/listenbrainz.py`, `services/discovery_engine.py`, `services/embeddings.py` | `discovery24.py` und `discovery23_powarr.py` nutzen die Anfragen, relative Bewertung der Ähnlichkeit und das bestehende Ranking. Ollama und Qdrant erhalten erst nach Bestätigung Katalogdaten. |
| Powarr `services/deletion_preview.py`, `integrations/plex.py`, `bazarr.py`, `seerr.py`, `sonarr.py` | `discovery24_cleanup.py` und `discovery24_plex.py` übertragen Dateivorschau und Playlist-Verwaltung unter Beschränkung auf bestätigte Einzeldateien und selbst erzeugte Listen. |
| Powarr `backend/app/services/import_funnel.py` | `discovery24_queue.py` enthält die Aggregation `_group_stats` und die Zuordnung `_tracked_state` mit eigenen Datenobjekten und dienstgebundenen Statuswechseln. |
| Powarr `backend/app/services/malformed_audit.py` und `import_matcher.py` | `discovery24_packs.py` übernimmt `pack_scope_episodes` und die Paketbezeichnungen mit Anpassungen für Zeitangaben, Schutzregeln und Warteschlangen. |
| Powarr Importbewertung in `third_party/discovery/powarr.py` | `discovery24_imports.py` bündelt Bewertungen, Zeitpläne und Fehlerhistorie. |
| Tubifarry `Metadata/Proxy/MetadataProvider`, `Notifications/ReplayGain/ReplayGainSettings.cs` | `discovery24_metadata.py` verwendet Optionen für Seiten, Client-Kennung, Speicherart, Priorität und Treffergrenze. `discovery23_gain.py` setzt Lautheitsoptionen mit FFmpeg und Mutagen um. |
| Tubifarry `Metadata/Converter/AudioConverter.cs`, `Notifications/PlaylistExport/PlaylistExportService.cs`, `PlaylistExportSettings.cs` | `discovery24_audio.py` und `discovery24_m3u.py` übertragen die Formatwahl und die Priorität von Titel- und Albumdaten auf geprüfte lokale Arbeitskopien und private Wiedergabelisten. |
| Tubifarry `Download/Clients`, `Indexers`, `ImportLists` | `music_transfer24.py`, `discovery23_sources.py` und `music_discovery24.py` verarbeiten Verweise auf zugelassene Originale, slskd-Suchvorlagen, ListenBrainz-Listen und Soundtrack-Filter. |

## Grenzen und Prüfung

Die Integration ersetzt noch nicht alle Funktionen. Insbesondere fehlen eine vollständige Streamrip-Implementierung, die Anmeldung bei allen kommerziellen Plattformen, die gesamte Lucida-Automatik, automatische Installationen von Fremdprogrammen, die freie Wahl beliebiger Cachepfade und Änderungen an Opus-Headern. Die zusätzlichen Direktquellen unterstützen nur ausdrücklich zugängliche MP3- oder FLAC-Dateien mit passenden Nachweisen. Streaming-Anbieter sind keine allgemeine Quelle für Originaldateien. Ein Katalogtreffer beweist keinen Zugriff auf die Audiodatei. Große Alben mit mehr als 20 Titeln, automatische Massenlöschungen und ungeprüfte Künstleraufnahmen bleiben ausgeschlossen.

Die Tests verwenden simulierte HTTP-Antworten, temporäre Datenbanken, Arbeitskopien und für die Klangprüfung synthetisches Audio mit FFmpeg. Es wurden weder echte Bibliotheken noch persönliche Wiedergabeverläufe oder Produktivzugänge verwendet.

```sh
python -B -m unittest test_discovery24_packs test_discovery24_m3u test_discovery24_audio test_discovery24 test_music_transfer24 test_music_discovery test_music_transfer22 test_discovery23 test_discovery23_native test_discovery23_playlists test_discovery23_manual
node --test test_discovery23.cjs test_music_sources22_ui.cjs
```
