# Books & Audio 0.1.0-beta.60

## Musikimporte

Bei einem abgeschlossenen Fehlimport kann Books & Audio die Aufnahmen einzeln mit dem lokalen Lidarr-Katalog abgleichen. Als Belege dienen die tatsächlichen Tags, die Laufzeit, die vorhandenen Kennungen und bei Freigabe akustische Fingerabdrücke. KI-Hinweise unterstützen die Suche. Eine Antwort des Modells allein reicht für den Import nicht aus.

Der Abgleich berücksichtigt nur freie Positionen auf überwachten offiziellen Ausgaben. Identische Tonspuren können eine verschobene Titelnummer erklären, wenn die Abfolge vollständig und die Zielzeit exakt ist. Unterschiedliche Tonspuren für denselben Platz bleiben zur Prüfung stehen. Die Übernahme kopiert und prüft das Ergebnis. Der Download bleibt erhalten. Bei einem ungeklärten Versand bleibt der nächste Import gesperrt.

Voraussetzungen sind ein schreibgeschützter Eingang und Katalog, bestätigte Automatik, Import- und Tagrechte sowie eine gültige Quellenkonfiguration. Ein geändertes Überwachungsprofil erfordert die erneute Bestätigung der Musikverarbeitung. Der reguläre Zeitplan bleibt erhalten. Für einen ausdrücklich angeforderten Einzelabgleich unterstützt der Worker `python -m music_queue60 --openai-only --manual-window AUFTRAGS_ID` im Leerlauf. Erst `--apply` übernimmt bestätigte freie Positionen.

## Hörspiele

Der Abgleich erkennt bestehende Reihenpfade, Kurzformen, Nummernbereiche und belegte Sonderausgaben. Die Zuordnung bezieht sich auf den Katalog. Fehlende Dateien bleiben separat sichtbar. „Pfad behalten“ gilt nur für die bestätigte Folge am selben Ort. Überschneidungen zwischen Ordnern bleiben gesperrt. [Hörspielregeln](SERIES22.md)

## Wartung und Meldungen

* Der Host prüft bei fehlender flüchtiger systemd-Historie die Start- und Abschlussbelege aus dem Journal. Die bisherigen Kopia-Nachweise und Sperren bleiben erforderlich.
* Für einen vorbereiteten Stackwechsel lassen sich die erwarteten Containerwechsel zeitlich begrenzt zuordnen. Ein fehlender oder fehlerhafter Wiederanlauf bleibt meldepflichtig.
* Berichte nennen Ursachen und nächste Schritte. Eine eindeutig doppelt gemeldete Musikquelle aus SABnzbd und Lidarr zählt einmal. Eigenständige Fehler bleiben sichtbar.

Die Hostfunktionen benötigen die entsprechenden Hostdateien und den Ereigniswächter. Ein Docker-Update allein ändert diese geschützten Komponenten nicht. [Dockge und Sicherung](DOCKGE.md)
