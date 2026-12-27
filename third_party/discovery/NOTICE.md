# Übernommene Quelltexte

## Powarr

[ConniptionFit/powarr, fd876703ea12ba06e0500b33ff3db02fa99e5a9a](https://github.com/ConniptionFit/powarr/tree/fd876703ea12ba06e0500b33ff3db02fa99e5a9a/backend/app)

`powarr.py` enthält ausgewählte Funktionen und Konstanten aus `services/scorer.py`, `discovery_ranker.py`, `llm_assist.py`, `import_matcher.py`, `auto_eligible.py`, `rules.py`, `upgrade_candidates.py`, `playlist_generator.py`, `integrations/sonarr.py`, `integrations/radarr.py`, `duplicate_finder.py`, `storage_forecast.py`, `root_cause.py`, `youtube_filter.py` und `llm_match_log.py`. Die Abschnitte sind im Modul markiert. Herkunft und Rechte verbleiben bei den jeweiligen Beitragenden. Im überprüften Stand ist keine eigenständige Lizenzdatei enthalten. Die lokale Integration stützt sich auf die vom Auftraggeber angegebene ausdrückliche Erlaubnis zur Codeverwendung. Den Umfang der Erlaubnis für Weitergabe und Veröffentlichung vor einer Distribution prüfen.

Für den Vergleich des bearbeiteten Moduls wurden die 13 Dateien unter `backend/app/services/` und die zwei Dateien unter `backend/app/integrations/` verwendet. Von 1.783 Zeilen im Modul sind 1.568 nicht leer. Davon kommen 1.533 zeichenidentisch in mindestens einer der 15 Quelldateien vor. Dieser einfache Zeilenvergleich zählt Kommentare, häufige Python-Anweisungen und wiederkehrende Zeilen mit. 1.362 verschiedene Zeilen stimmen überein.

Die Filter in `related_seed` und `sonic_bias` sind die reinen Auswahlschritte von `_artists_for_related_seed` und `_sonic_bias` in `playlist_generator.py`. Books & Audio stellt die zuvor abgerufenen Datensätze als Parameter bereit. Die Normalisierung der Vorlagentitel und Prüfung der Ausschlussliste verwenden `_norm_title` und `_is_blacklisted`. Das mehrzeilige Eingabeformat folgt `frontend/src/pages/Settings/MusicSettings.tsx` im selben Commit.

Die Auswahl entfernt das ORM und die Serverabhängigkeiten. Typannotationen werden verzögert ausgewertet. Gleichnamige Datums- und Importfunktionen sind eindeutig benannt, interne Importe sind durch lokale Verweise ersetzt und naive UTC-Aufrufe aktualisiert. Books & Audio übernimmt Authentifizierung, Datenprojektion, Prüfungen, Freigaben, Netzwerk, Persistenz und Oberfläche.

## Tubifarry

[TypNull/Tubifarry, 962a07d4eba39cfbdbe906e503bf23f5e9066cc1](https://github.com/TypNull/Tubifarry/tree/962a07d4eba39cfbdbe906e503bf23f5e9066cc1/Tubifarry)

Copyright (c) 2026 TypNull. Die MIT-Lizenz liegt vollständig als [Tubifarry-LICENSE.txt](Tubifarry-LICENSE.txt) bei.

`tubifarry.py` übernimmt vier reguläre Ausdrücke aus `Metadata/Converter/BitrateRules.cs`. Die Regelpriorisierung, das Formatmodell, die Suchplanung, die Auswahl aus slskd und die Anfragen an Metadatenanbieter wurden anhand der jeweiligen C#-Implementierung in Python umgesetzt. Maßgeblich sind `AudioFormat.cs`, `SearchSniperTask.cs`, `Notifications/ReplayGain/ReplayGainSettings.cs`, die Dateien der jeweiligen Indexer unter `Indexers/` sowie die Importlisten unter `ImportLists/`. Books & Audio verwendet weder die .NET-Laufzeit noch einen separaten Plugin-Dienst.

## Erweiterungen der Musikverwaltung

[DISCOVERY24.md](../../DISCOVERY24.md) ordnet die zusätzlichen Anfragen, Regeln, Portierungen und Verwendung der Originalquellen den Modulen zu. Die oben beschriebenen Zeilenvergleiche beziehen sich ausschließlich auf das dort benannte Modul.
