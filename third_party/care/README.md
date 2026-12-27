# Übernommene Quellen für Musikprüfung und Bereinigung

## Beets-Flask

Aus [metasauce/beets-flask, Commit 27a7102d0ccdaaf0547f339ac54b1f84ebf93cb0](https://github.com/metasauce/beets-flask/tree/27a7102d0ccdaaf0547f339ac54b1f84ebf93cb0). Copyright © 2024 F. Paul Spitzner, Sebastian B. Mohr. Die [MIT-Lizenz](beets/LICENSE) liegt unverändert bei.

- [progress.py](beets/progress.py) entspricht bytegenau `backend/beets_flask/importer/progress.py` mit 124 Zeilen. Die Integration nutzt `FolderStatus` und `Progress`.
- [cursor.py](beets/cursor.py) enthält den Abschnitt `@dataclass / class Cursor` bis einschließlich `from_string` aus `backend/beets_flask/server/routes/library/resources.py`. Hinzu kommen Modulhinweis und erforderliche Standardimporte. Books & Audio rekonstruiert aus dem Cursor nur die Folgeseite für die feste Sortierung nach Aufnahmedatum.

- [mapping.py](beets/mapping.py) enthält die unveränderten Funktionen `__group` aus `backend/beets_flask/importer/stages.py` und `_index_mapping` aus `backend/beets_flask/importer/states.py`. Books & Audio verwendet sie für die Gruppierung nach Albuminterpret und Album sowie für die Positionszuordnung. Eine vorhandene MusicBrainz-Ausgabe ist ein zusätzliches Gruppierungsmerkmal.
- [peaks.py](beets/peaks.py) adaptiert `audio_peaks` aus `backend/beets_flask/server/routes/library/audio.py`. Die Variante vom 23.12.2026 verwendet kurze Ausschnitte mit 22.050 Hz und Spitzenbeträge in Fenstern von je 2.056 Samples. Die Standardbibliothek übernimmt die Auswertung.

## Cleanuparr

Aus [Cleanuparr/Cleanuparr, Commit 651a6eb6a69a9dfca5b1e743726d8d14a9797f62](https://github.com/Cleanuparr/Cleanuparr/tree/651a6eb6a69a9dfca5b1e743726d8d14a9797f62). Die Beiträge stammen von den Cleanuparr-Mitwirkenden. Die [GNU GPL Version 3](cleanuparr/LICENSE) liegt unverändert bei. Die in diesem Ordner verteilten Anpassungen erfolgen unter derselben Lizenz.

- Die vier Listen `blacklist`, `blacklist_permissive`, `whitelist`, `whitelist_with_subtitles` stammen unverändert aus dem Wurzelverzeichnis. Books & Audio liest sie bei Bedarf. Der strenge Modus ist ausschließlich für Vergleiche gedacht.
- [FilenameEvaluator.cs](cleanuparr/FilenameEvaluator.cs) entspricht bytegenau `code/backend/Cleanuparr.Infrastructure/Features/MalwareBlocker/FilenameEvaluator.cs`. Die Python-Portierung [evaluator.py](cleanuparr/evaluator.py) von Books & Audio vom 23.12.2026 wertet die Platzhalter der mitgelieferten Listen aus. Sie gruppiert Präfixe, Suffixe und exakte Namen für die Stapelprüfung. Eigene Regeln verwenden Shell-Platzhalter für Dateinamen. Freie reguläre Ausdrücke werden nicht ausgewertet.
- [SeedingRuleEvaluator.cs](cleanuparr/SeedingRuleEvaluator.cs) entspricht bytegenau `code/backend/Cleanuparr.Infrastructure/Services/SeedingRuleEvaluator.cs`. [seeding.py](cleanuparr/seeding.py) enthält die Python-Portierung vom 23.12.2026 einschließlich der Schwellenlogik aus `code/backend/Cleanuparr.Infrastructure/Features/DownloadCleaner/Services/SeedingRulesCleanupService.cs`. Die Portierung gibt das Prüfungsergebnis zurück. Auf ausdrückliche Bestätigung pausiert das getrennte Clientmodul einen erneut geprüften, bereits vollständigen Torrent. Bei fehlender Telemetrie und mehrdeutiger Priorität bleibt das Ergebnis offen.

- [care23_profiles.py](../../care23_profiles.py) adaptiert am 23.12.2026 die Leseprotokolle aus `code/backend/Cleanuparr.Infrastructure/Features/DownloadClient/RTorrent/RTorrentClient.cs`, `RTorrentItemWrapper.cs`, `Amule/AmuleClient.cs` und `Amule/AmuleService.cs` unter GPL Version 3. Die Python-Fassung nutzt die XML-RPC-Feldlisten, Verhältnis- und Pfadzuordnung, die amuleapi-Endpunkte und die Kategorieauswahl nach niedrigstem Index. Die Abfragen haben Größenlimits. Schreibmethoden wurden weggelassen.

Die C#-Originaldateien sind Quellnachweise. Ausgeführt werden die Python-Portierungen. Für die Integration ist kein weiterer Dienst dieser beiden Projekte erforderlich. Funktionsgrenzen und Tests beschreibt [CARE23.md](../../CARE23.md).
