# Beets-Ausdrücke für Titel und Alben

## care-490 · Vorschau und Import

Unter **Musik → Beets-Bibliothek und Importstudio → Bibliothek öffnen → Eingänge und Zuordnung → Bearbeitung auf unabhängigen Kopien → Python-Ausdrücke für Tags** die Aufnahmen auswählen, „Vorlagen und Felder öffnen“ und bei jeder Regel den Geltungsbereich festlegen. Bestehende Regeln ohne Bereich gelten weiterhin pro Titel.

| Geltungsbereich | Ausdruck | Ergebnis |
| --- | --- | --- |
| Für jeden Titel | `f"{disc}.{track:02d} - {title.strip()}"` | Nummerierte Titel |
| Einmal je Album | `", ".join(sorted({name for i in items for name in i.artists if name}, key=str.casefold))` | Eindeutige Interpreten, alphabetisch |
| Einmal je Album | `sorted(items, key=lambda x: (x.disc, x.track))[0].title` | Titel der ersten Position |
| Einmal je Album | `f"{album} · {sum(t.length for t in items) / 60:.1f} min"` | Gesamtdauer der Auswahl in Minuten |
| Einmal je Album | `max((x.year for x in items if x.year), default=0)` | Neuestes bekanntes Jahr oder 0 |

Die Schaltfläche „Albumregel für beteiligte Interpreten“ fügt ein bearbeitbares Beispiel ein. Albumregeln lesen die übereinstimmenden Felder einer Auswahl und erhalten unter `items` die einzelnen Titel. Bei Teilalben zählen nur markierte Aufnahmen. Unterschiedliche Albumtitel, Albuminterpreten oder MusicBrainz-Ausgaben in der Auswahl sperren die Albumregel. Fehlen durchgängig identifizierende Albumdaten, bleibt der Auftrag ebenfalls gesperrt. Die Prüfung deckt erkennbare Widersprüche ab. Ohne MusicBrainz-Kennung können gleich benannte Ausgaben anhand dieser Felder ununterscheidbar sein.

Die Vorschau aktualisiert sich während der Eingabe. Übernehmen erfordert die separate Bestätigung des Auftrags. Auch ein geänderter Geltungsbereich erfordert eine neue Vorschau. Die Regeln lesen einen gemeinsamen Ausgangsstand. Für dasselbe Ziel gilt die letzte zutreffende Regel. Die vorhandene Option zum Leeren von Feldern wird danach angewendet.

## care-470 · Katalog prüfen

Bei aktivierter Beets-Konsole die ID über `list` oder `list -a` nachsehen. „Vorlagenhilfe“ zeigt beide Formen an. Die gleichen Befehle funktionieren in der lokalen Konsole aus [PARITY32-BEETS.md](PARITY32-BEETS.md).

```text
inline item 12 'title.upper()'
inline album 3 'sum(i.track for i in items)'
inline album 3 '", ".join(sorted({i.artist for i in items}))'
```

Der Beets-Prozess erhält nur den Typ der Abfrage und eine numerische Kennung. Er liest den Katalog in einer Transaktion. Der Ausdruck bleibt in Books & Audio. Die Abfrage verändert keine Tags oder Dateien. Bei einer Titelabfrage enthält `items` keine weiteren Titel. Bei einer Albumabfrage liefert Beets die zugehörigen Katalogeinträge. Die bestehenden Zeichenbeschränkungen der Konsole gelten weiter. Vergleichsoperatoren wie „größer als“ sind deshalb im Regeleditor nutzbar.

## Technische Grenzen und Herkunft

- [Beets-Flask 27a7102](https://github.com/metasauce/beets-flask/tree/27a7102d0ccdaaf0547f339ac54b1f84ebf93cb0) benennt Inline in `docs/plugins/supported-plugins.md:68` und `backend/beets_flask/config/config_b_example.yaml:24`. In Beets 2.15.0 definiert `beetsplug/inline.py:44–118` die Titel- und Albumfelder sowie `db_obj` und `items`. Dieses Datenmodell bildet die Grundlage der Anpassung. Der Konsolenzugang folgt Beets-Flask `frontend/src/components/frontpage/terminal.tsx:41–118,137–171`. Siehe auch das Lizenzverzeichnis `third_party/care/beets/`.
- 66 lesbare Feldnamen einschließlich Aliasnamen und acht Mehrfachfeldern. Die konkreten Werte hängen vom Dateiformat und dem Inhalt des Katalogs ab. Schreibziele bleiben Titel, Interpret, Album, Albuminterpret, Genre, Datum, Disc- und Titelnummer.
- `care32_inline.py` interpretiert eine begrenzte Teilmenge. Unterstützt sind unter anderem Listen-, Mengen- und Generatorausdrücke mit Filtern, einfache Sortierschlüssel einschließlich einparametriger Lambda-Ausdrücke für `sorted`, `min` und `max`, `all`, `any`, `sum`, statisch formatierte Zeichenketten und fest definierte Feldzugriffe. Generatoren werden begrenzt materialisiert. `any` und `all` brechen bei eindeutiger Entscheidung ab. Die Auswertung stabilisiert die Reihenfolge von Mengen über Prozessgrenzen.
- Höchstens 80 Titel oder Elemente pro Sequenz, zwei Schleifen je Comprehension und 6.000 Auswertungsschritte je Ausdruck. Die bisherigen Text- und Baumgrenzen gelten weiter. Keine allgemeinen Funktionsdefinitionen, freien Objektzugriffe, Importe, Betriebssystembefehle oder dynamische Codeausführung. Die volle Python-Laufzeit des Original-Plugins und eine freie Browser-Shell bleiben ausgeschlossen.
- `test_care33.py` vergleicht 13 fest eingebaute harmlose Beispiele gegen das originale Beets-Plugin in einer isolierten lokalen Testumgebung. Es prüft außerdem künstliche FLAC-Aufnahmen, echte Beets-Katalogabfragen, Regelübernahme, Schutzgrenzen und geänderte Freigaben. `test_care33.cjs` prüft das Verhalten des Editors mit einer simulierten Oberfläche. Der Referenzvergleich ist auf die Tests begrenzt.

