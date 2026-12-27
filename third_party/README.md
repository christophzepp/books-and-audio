# Quellennachweis für Books & Audio

Die neun Quellstände stehen mit vollständigen Git-Referenzen, Archivprüfsummen und Dateizuordnungen in [originals.json](originals.json). Unter [Funktionsvergleich](../ORIGINALMODULE.md) sind die Arbeitsabläufe und Tests dokumentiert.

## Herkunft der Dateien

| Projekt | Verwendeter Bestandteil | Herkunft und Hinweise |
| --- | --- | --- |
| Lidarr Cleaner | `imports/rules.py`, Auszüge für Warteschlange, Ausschlüsse, Dateinamen und Wiedervorlage | [Original](https://github.com/Lidarr-Helper/lidarr-cleaner/tree/0b93053a0667c30e22cab3e948e1aa9ff851eb6b) · [GPLv3](imports/lidarr-cleaner-LICENSE) |
| Importarr | `importarr/importarr/triage.py` und Teile von `agent.py`, auf die Lese- und Vorschaufunktionen des Importablaufs begrenzt | [Original](https://github.com/depau/importarr/tree/f78ad402eada94edfccf5e9846ef5727a8a791d7) · [GPLv3](importarr/LICENSE) |
| Lidarr AI Import | `imports/matching.py`, `imports/candidates.py` und die Datenstruktur in `imports/ai/base.py` | [Original](https://github.com/aschulenberg/lidarr-ai-import/tree/2a34646456006ee917c35016a80a4b9555d82e71) · angegebene Nutzungszusage |
| Powarr | Ausgewählte Bewertungs-, Zuordnungs-, Auswertungs- und Playlistfunktionen, ohne die ursprüngliche Serveranwendung | [Dateizuordnung und Änderungen](discovery/NOTICE.md) · angegebene Nutzungszusage |
| arr-mcp | Werkzeuglogik, Adapter, Konfigurationsschema, Vorlagen und Ressourcen. Eigener Einstieg in `arr-mcp/books.mjs`, angepasste Registrierung und Paketauswahl. Keine separate Verwaltungsoberfläche. | [Original](https://github.com/bardesss/arr-mcp/tree/632a4b81229d24851ab1428e269038d306d53c40) · [MIT](arr-mcp/LICENSE) |
| Beets-Flask | Fortschrittsmodell, Gruppierung, Listenpositionen, Wellenform | [Dateizuordnung](care/README.md) · [MIT](care/beets/LICENSE) |
| Beets-Lidarr-Mapper | Beets-Einstellungen und Abgleich noch offener Ordner. Das Shellskript dient als Vergleichsfall für die Python-Umsetzung im Programm. | [Original](https://github.com/sovereignalmida/beets-lidarr-mapper/tree/6480c447a5e68debf1efda7106fb5f6688c02b53) · [GPLv3](imports/beets-lidarr-mapper-LICENSE) · [ursprüngliche Hinweise](imports/THIRD_PARTY_NOTICES.md) |
| Tubifarry | Vier Muster aus dem C#-Code und eine Übertragung der benötigten Regeln nach Python | [Dateizuordnung und Änderungen](discovery/NOTICE.md) · [MIT](discovery/Tubifarry-LICENSE.txt) |
| Cleanuparr | Originalfilter und C#-Referenzfunktionen, lokale Auswertung in Python. Weitere Übertragungen aus der Clientlogik sind in [care23_profiles.py](../care23_profiles.py) dokumentiert. | [Dateizuordnung](care/README.md) · [GPLv3](care/cleanuparr/LICENSE) |

Die Dateien in `imports/THIRD_PARTY_NOTICES.md` und die Hinweise in den Quellen beschreiben teilweise den Betrieb der früheren Einzelprojekte. Books & Audio installiert Beets und FFmpeg als Werkzeuge im eigenen Container. Die Mapper-Konfiguration wird je Auftrag auf die Arbeitskopien und die genehmigten Metadatendienste zugeschnitten. Ausgewählte und angepasste Dateien sind im Quellenverzeichnis über ihre Prüfsummen erfasst. Die ursprünglichen Urheberhinweise und Lizenzdateien bleiben erhalten.

Die beiden geprüften Quellstände von Powarr und Lidarr AI Import enthalten keine eigene Lizenzdatei. Grundlage für die lokale Verwendung ist die im Auftrag genannte Erlaubnis. Vor einer öffentlichen Weitergabe sind deren Umfang und die Bedingungen der mitgelieferten Lizenzen zu klären.

## Prüfung

`python3 originals23.py --stats` im Projektverzeichnis prüft die Dateiinhalte gegen die lokale Liste. Mit `--archives ORDNER` prüft das Programm zusätzlich die kompletten Originalarchive und vergleicht unveränderte Dateien mit dem jeweiligen Eintrag im Archiv. Die Dateinamen der Archive sind die neun Schlüssel in `originals.json` mit der Endung `.tar.gz`. Für Auszüge und Übertragungen kann der Hash nur den eingebundenen Stand identifizieren. Die Funktionsprüfung erfolgt über die Tests von Books & Audio.

Die Zählung umfasst komplette unveränderte Python-, TypeScript-, JavaScript- und C#-Dateien samt Kommentaren, Typdefinitionen und Leerzeilen. Konfigurationen, Listen und Lizenztexte gehen nicht in die Zahl der Quellzeilen ein. Eigene Einstiegspunkte, erzeugte Katalogdaten, Herkunftsverzeichnisse und Dokumentation sind getrennt. Unveränderte Zeilen innerhalb angepasster Dateien werden nicht einzeln gezählt.

## Ergänzungen der sechs Arbeitspakete

Der lokale Arbeitsstand ist in [Integration und Funktionsvergleich](../INTEGRATION24.md) beschrieben. Die Zuordnungen für neu portierte Abläufe stehen in [Importe](../IMPORTS24.md), [Medienpflege](../CARE24.md) und [Empfehlungen](../DISCOVERY24.md).

* arr-mcp liefert zusätzlich die Module für Wiedergabeverlauf, Archiv, Webhooks, Bewertung und den OAuth-Prüfer. Die unveränderten Dateien und die angepassten Datenbankimporte sind im Manifest getrennt nachgewiesen. Die lokale SQLite-Anbindung, der Datenaustausch, die Berechtigungen und der Einstieg für Books & Audio sind angepasst. Das Protokoll und die Verwaltungszugänge in Python orientieren sich an den ursprünglichen Dateien unter src/api und src/core.
* Aus Cleanuparr wurden die Prüfregeln des HealthController, die Felder und Grenzen der LoggingConfig, die Statistikabfragen und die Grundzüge der Kontoverwaltung auf die Anwendung übertragen. Die Protokollrotation liegt in der Musikdatenbank.
* Die Mapper-Übernahme liest die Felder der ursprünglichen .env.example ohne Shell-Ausführung. Die Quelle Tekstowo aus beets-config.yaml ist für manuelle Prüfungen mit festem Host integriert.

Die Statistik des Manifests berücksichtigt die eingebetteten Dateien im Verzeichnis third_party. Weitere Übertragungen in den Anwendungsmodulen sind in den jeweiligen Dokumenten ausgewiesen. Weder die Zeilenzahl noch die Zahl der mitgelieferten Dateien misst die Zahl der ausführbaren Funktionen.
