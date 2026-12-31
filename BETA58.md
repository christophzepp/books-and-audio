# Books & Audio 0.1.0-beta.58

## Jellyfin und Nachtwartung

Beginnt eine Wiedergabe unmittelbar vor der Intro-Erkennung, kann Books & Audio die konkurrierende Arbeit verschieben und den Nachtlauf fortsetzen. Dazu muss der Jellyfin-Adapter bestätigen, dass kein Auftrag mehr laufen kann. Bei unklarer Übertragung, fehlenden Nachweisen oder einem fehlgeschlagenen Abbruch greift weiterhin die Sperre.

Eine bei der Intro-Erkennung blockierte Nacht kann nachträglich als erledigt mit Verschiebungen angezeigt werden. Dafür prüft der Host einen gesonderten Nachweis für genau diesen Lauf, alle neun nachgeholten Arbeiten und die zeitliche Reihenfolge der Jellyfin-Aufgaben. Das ursprüngliche Protokoll bleibt erhalten. Der Nachweis zählt nur für die betroffene Nacht und gibt keine Aufgaben der folgenden Nacht frei.

Die Wartungsansicht prüft den Zeitpunkt der Hostdaten nach ihrem Empfang. Ein Sekundenwechsel während der Abfrage verursacht so keine falsche Meldung über fehlende Vergleichsdaten.

## Aktualisierung

Vor dem [Dockge-Update](DOCKGE.md) die Konfiguration, Schlüssel und Zustandsverzeichnisse sichern. Bei externer Wartungssteuerung zusätzlich die geprüften Hostmodule `media_adapter36.py`, `host_probe22.py` und `night_host36.py` samt zugehörigen Prüfsummen aktualisieren. Das Container-Update ersetzt keine geschützten Hostdateien. Ein Nachweis für frühere Wartungsaufgaben setzt die Prüfung der tatsächlichen Ergebnisse auf dem jeweiligen Server voraus.
