# Books & Audio 0.1.0-beta.44

## Musik überwachen

Der Worker wählt fällige Aufträge vor der Begrenzung der Warteschlange aus. Eine lange Dateiruhezeit verbraucht dadurch keine Wiederholungen im Sekundentakt. Bei laufenden oder eingereihten Lidarr-Befehlen prüft Books & Audio noch ungesendete automatische Aufträge innerhalb des eingestellten Wiederholungsbudgets erneut. Bereits gesendete Aufträge werden zuerst mit dem Ziel abgeglichen.

Die automatische Übernahme setzt eine erfolgreiche Probe mit dem aktuellen Importprofil und die Aktivierung in der Musikverwaltung voraus. Ein erfolgreich geprüfter Sonderimport ersetzt diese Probe nicht. Geänderte Ausgaben, fehlende Nachweise und unklare Zuordnungen bleiben in der Prüfung. Die Regeln für neue Downloads gelten unabhängig vom Archiv.

## Musikarchiv prüfen

Für eine einmalige Bestandsaufnahme im Image das Archiv schreibgeschützt als `/music-archive` und einen privaten lokalen Arbeitsordner als `/audit` einbinden. Der Bericht enthält Dateinamen und Metadaten. Die folgenden Befehle laufen im Container. Der Katalog stammt aus `music_catalog43.py`. Der laufend aktualisierte Warteschlangennachweis muss die zugelassenen Archivordner sowie belegte Ordner und Album-IDs enthalten.

```sh
python -B -m music_pool44 --root /music-archive --out /audit/archive.jsonl --all-files --sniff
python -B -m music_archive44 scan --root /music-archive --inventory /audit/archive.jsonl \
  --proof "$(sha256sum /audit/archive.jsonl | cut -c1-64)" \
  --catalog /audit/catalog.db --guard /guard/guard.json --out /audit/selection.jsonl
```

- Die Inventur nutzt einen lokalen SQLite-Zwischenspeicher neben dem Bericht. Ein erneuter Aufruf setzt die Prüfung fort. `--sha256` liest die Audiodateien zusätzlich vollständig. Für die gesamte Analyse gibt es keine 15-Minuten-Grenze.
- Mit `--sniff` erkennt die Inventur auch WavPack unter der Endung `.wvp` und weist SACD-Abbilder gesondert aus. Der reguläre Import bleibt auf die freigegebenen Titelformate begrenzt.
- Nur eine vollständige Inventur erlaubt die Vorbereitung. `music_archive44 stage` benötigt den geprüften Bericht, einen frischen Freigabenachweis mit dessen Prüfsumme, ein aktives Medienfenster, einen separaten Arbeitsordner und `--confirm`. Mit `--album` lässt sich die Probe auf ein Album begrenzen. Der Archivbestand bleibt schreibgeschützt.
- Die Arbeitskopien durchlaufen anschließend die [reguläre Musikauswahl](BETA43.md), eine Vorschau und einen Probeimport. Erst nach dem Abgleich von Ziel und Tonspur zählt ein Titel als übernommen. Ein Archivscan aktiviert keine dauerhafte Bereinigung.

## Weitere Korrekturen

Die Reparatur von FLAC-Arbeitskopien erkennt auch einen vor dem STREAMINFO-Block abgelegten Bildblock. Die OpenAI-Anbindung lässt bei GPT-6 die Temperaturvorgabe des Anbieters bestehen. Für die Albumprüfung kann `music_advice43 --openai-only` die direkte OpenAI-Verbindung voraussetzen. Audiodaten verbleiben lokal. Unveränderte Entscheidungen können aus dem Cache stammen.

Docker für Linux auf AMD64 und ARM64 ist unter `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.44` vorgesehen. [Dockge und Compose](DOCKGE.md) · [Einrichtung](README.md)
