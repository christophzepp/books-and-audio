# Beets-Konsole und Python-Ausdrücke

Beide Funktionen verwenden das bestehende Books-&-Audio-Image mit Beets 2.15.0. Der Betrieb erfordert weder eine zusätzliche Installation noch einen Docker-Socket. Die Konsole ist zunächst ausgeschaltet. Vorlagen ändern ausschließlich Arbeitskopien nach einer bestätigten Importvorschau.

## Beets-Konsole · care-470

Unter **Musik → Beets-Bibliothek und Importstudio → Bibliothek öffnen → Profil und Importregeln** die Beets-Konsole aktivieren und das Profil speichern. Der Startordner ist ein benannter Eingang, etwa `Uploads`. Über **Beets-Konsole** öffnet sich die Eingabe mit lokalen Schnellaktionen. Eingabe sendet einen Befehl, die Pfeiltasten wechseln im Verlauf. „Verlauf leeren“ entfernt Eingaben und Ausgaben aus dieser Ansicht.

| Eingabe | Wirkung |
| --- | --- |
| `help`, `help list`, `version` | Befehle, Einzelhilfe und installierte Beets-Version |
| `stats`, `formats`, `duplicates` | Bestand, Audioformate und mögliche Dubletten anhand gleicher Titel, Interpreten, Alben und Positionen |
| `beet ls -a year:2020..` | Beets-Albensuche ab 2020 |
| `list -f "$track $title" "artist:The Birds"` | Treffer mit ausgewählten Feldern, 50 pro Seite. Mit `--page 2` weiterblättern. |
| `fields track`, `artist The Birds` | Feldsuche und Interpretenstatistik |
| `config`, `plugins` | Freigegebener Teil der Konfiguration und installierte Erweiterungen. Die Pluginabfrage läuft in der GUI im Medienfenster. |
| `cd Uploads`, `pwd`, `inbox` | Eingang wechseln, anzeigen und Kennungen nachschlagen |
| `import ID1 ID2` | Freie, bereits geprüfte Titel eines Albums zur Vorschau vorlegen. Die echte Übernahme erfordert die separate Bestätigung in der GUI und das Medienfenster. |

Auf dem Server kann der berechtigte Betreiber direkt im Stapelverzeichnis eine lokale Beets-Sitzung öffnen. Im mitgelieferten Server-Compose lautet der Befehl

```sh
docker compose -f compose.server.yaml exec books-audio python /app/care32_console.py
```

Bei einer als `compose.yaml` gespeicherten Dockge-Datei entfällt `-f compose.server.yaml`. `exit` oder Strg+D beendet die Sitzung. Das Programm benötigt ein interaktives Terminal, prüft das aktive Profil und nimmt die reguläre Musiksperre immer nur für einen Befehl. In der lokalen Sitzung ist der Import auf die Vorschau beschränkt. Es gibt keinen Netzwerk-Listener und keine Weiterleitung von Befehlszeilen an eine Betriebssystem-Shell. Die freie Shell von Beets-Flask ist bewusst kein Bestandteil der Browseroberfläche.

## Vorlagen · care-490

Unter **Eingänge und Zuordnung → Bearbeitung auf unabhängigen Kopien → Python-Ausdrücke für Tags** zuerst Titel markieren und „Vorlagen und Felder öffnen“ wählen. Bis zu acht Regeln können Titel, Interpret, Album, Albuminterpret, Genre, Datum, Disc- und Titelnummer bearbeiten. Im Feldfilter einen Namen suchen und per Klick in den zuletzt fokussierten Ausdruck einsetzen. Eine leere Bedingung trifft auf alle markierten Aufnahmen zu.

| Ziel | Bedingung | Python-Ausdruck |
| --- | --- | --- |
| Titel | `track > 0` | `f"{disc:02d}.{track:02d} - {title.strip()}"` |
| Interpret | `artist.startswith("The ")` | `artist[4:] + ", The"` |
| Albuminterpret | `not albumartist and len(items) == 1` | `artist` |
| Genre | `genre.lower() in ("kids", "children")` | `"Kinder"` |

Die Vorschau liest die geprüften Eingänge und zeigt alte und neue Feldwerte an. Die Felder `item` und `db_obj` sind reine Datenausschnitte. `items` bezeichnet alle markierten Titel des Auftrags. Bei MP3 und FLAC werden zusätzliche EasyTag-Felder aus der nachgewiesenen NVMe-Arbeitskopie gelesen. Fehlende Werte erscheinen als leerer Text oder als 0. Die Bitrate wird aus Dateigröße und Dauer geschätzt. Jede Regel liest denselben Ausgangsstand. Bei mehreren passenden Regeln für dasselbe Feld gilt die letzte. Explizit zum Leeren markierte Felder werden am Schluss geleert.

Bis zu 24 benannte Vorlagen pro Bibliotheksprofil lassen sich speichern, laden und entfernen. Das Speichern aktiviert keinen automatischen Import. Der endgültige Import prüft den vollständigen Auftrag einschließlich Auswahl, Tags und Regeln erneut. Für einen veränderten Auftrag ist eine neue Freigabe erforderlich.

Die Auswertung unterstützt bedingte Ausdrücke, Vergleiche, boolesche Verknüpfungen, begrenzte Rechenoperationen, Textmethoden, Indexierung, Ausschnitte, einfache Listen, Tupel und formatierte Zeichenketten mit statischer Breite. Die GUI führt Funktionen und Methoden vollständig auf. Grenzen sind 512 Eingabezeichen, 100 Syntaxknoten, 16 Ebenen, 2.048 Zeichen pro Zwischenergebnis und 500 druckbare Zeichen je Tag. Der Interpreter validiert auch nicht ausgewählte Zweige. Er erlaubt keine Importe, Definitionen, freien Attribute, Betriebssystemzugriffe, beliebigen Funktionsaufrufe oder freien Python-Programmblöcke.

## Quellen und Nachweise

- [Beets-Flask, Stand 27a7102](https://github.com/metasauce/beets-flask/tree/27a7102d0ccdaaf0547f339ac54b1f84ebf93cb0) von F. Paul Spitzner und Sebastian B. Mohr, MIT 2024. Die Lizenz liegt unter `third_party/care/beets/LICENSE`. `frontend/src/components/frontpage/terminal.tsx:41–118,137–171` liefert Aktivierungsprüfung, Sitzungszustand und Tastaturinteraktion. `backend/beets_flask/server/websocket/terminal.py:51,231–248` und `backend/beets_flask/config/config_bf_example.yaml:19` liefern Startordner und Sitzungsende. Der Port verwendet die interne authentifizierte API und feste Bibliotheksoperationen in `care32_console.py` und `care25_beets.py`.
- Beets-Flask verweist in `docs/plugins/supported-plugins.md:68` und `backend/beets_flask/config/config_b_example.yaml:24` auf das Inline-Plugin von Beets. Aus `beetsplug/inline.py:44–118` des mitgelieferten Beets 2.15.0 stammen das Konzept von Item- und Albumfeldern sowie der Metadatenkontext. Die Auswertung ist ein eigener, begrenzter Interpreter in `care32_inline.py`. Es wird kein ausführbarer Python-Code aus der GUI geladen.
- `test_care32.py` prüft die Beets-Datenbank, Tags an synthetischen Testdateien, unveränderte Originale, lokale Konsole, Sperren, Freigaben, Vorlagen und ungültige Ausdrücke. `test_care32.cjs` prüft Verlauf, Importbestätigung, Feldfilter und verzögerte Vorschau mit einer simulierten Browseroberfläche.

