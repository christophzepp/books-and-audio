# Books & Audio · Integration der neun Projekte

**Ab Beta 23 verfügbar.** Die Arbeitsabläufe gehören zur Oberfläche von Books & Audio. Für die unten implementierten Funktionen braucht man keine laufende Installation eines der neun Hilfsprogramme. Eine vollständige Ablösung in allen Spezialfällen ist noch offen.

## Einen Import von Anfang bis Ende prüfen

1. **Musik → Vom Fund bis zum Import** öffnen. Über die vier Karten zu Eingängen, geprüften Kopien, offenen Zuordnungen oder der Warteschlange wechseln. Verbindungen, Arbeitsverzeichnisse und Zeitfenster werden gemeinsam verwendet. Das Öffnen der Übersicht startet keinen Medienscan.
2. **Importregeln, Zuordnung und fehlende Titel** öffnen. Den bestehenden Lidarr-Zugang und die zutreffende Downloadkategorie kontrollieren. Die Vorschau der Eingangsregeln auf einen abgeschlossenen Download anwenden. Vor einer automatischen Übernahme ist der Testimport erforderlich.
3. Bei einem Fehler **Zuordnung und Wiederholung** am Musikauftrag öffnen. Ursache prüfen und auf Wunsch **Mit KI vergleichen** wählen. Das Modell für die Aufgabe wird unter **KI → Aufgaben** festgelegt. Eine konkrete Albumempfehlung lässt sich zur Korrektur übernehmen. Datei und freie Titelposition auswählen. Bei abgelaufenen oder geänderten Vorschlägen erneut prüfen.
4. Über **Eingänge, Metadaten und Aufbewahrung** die Arbeitskopie prüfen. Bei Bedarf Cover, Tags, Wellenform, Hörprobe und Albumvergleich nutzen. Die Beets-Konsole stellt sieben festgelegte Abfragen bereit. Die Korrektur und die abschließende Übernahme in die Bibliothek haben getrennte Freigaben.
5. Die Audioprüfung, Zielzuordnung und Schutzregeln laufen im gemeinsamen Importprozess. Der Verlauf zeigt das Ergebnis. Bei einem unklaren Ausgang zuerst die Wirkung prüfen. Nur die fehlerhafte Veröffentlichung darf bei bestätigtem Defekt gesperrt werden.
6. Unter **Warteschlange und Bereinigung** die Treffer und die Ausnahmen prüfen. Unter **Fehlimporte und Wiederholungen** können offene Fälle gruppiert, zurückgestellt und erneut vorgelegt werden. Der Papierkorb bewahrt separat geprüfte, ungebundene Arbeitskopien bis zur ausdrücklichen Löschung auf. Die Aufbewahrungsfrist und das Speicherlimit gelten auch dort.
7. **Herkunft und Prüfung der neun Originalmodule** zeigt den geprüften Quellstand und führt direkt zu den passenden Arbeitsschritten im Programm.

## Was jeweils eingebaut wurde

| Projekt | Funktionen in Books & Audio | Offene Punkte und Grenzen |
| --- | --- | --- |
| [Lidarr Cleaner](IMPORTS23.md) | Gesamte Warteschlange innerhalb der Abrufgrenze, Filter und Ausnahmen, Inhalte abgeschlossener Downloads, Einzeltitel, Beets-Optionen, Wiederholungen und gebündeltes Neueinlesen von slskd-Freigaben | Bis 2.000 Warteschlangeneinträge. Kein pauschales Entfernen nach Dateinamen oder Wartezeit. |
| [Importarr](IMPORTS23.md) | Originale Fehlerklassen und Agentenwerkzeuge, geprüfte Zuordnung von Album und Ausgabe, Übergabe in die Titelkorrektur, Teilalben und zeitversetzte Suche nach Lücken | Die KI hat keine direkte Berechtigung zum Löschen oder Schreiben. Ergebnisse mit fehlender Evidenz brauchen eine manuelle Entscheidung. |
| [Lidarr AI Import](IMPORTS23.md) | Vergleich von Diskografie, Aufnahme-IDs und Versionen, KI-Zuordnung, Vertrauensgrenze, Budget, Wunschlisten und Berichte | Die Analyse vorhandener Titel ersetzt keine Dateien. Sehr große Wunschlisten sind auf 50.000 Einträge begrenzt. |
| [Powarr](DISCOVERY23.md) | Bewertungen, Speicherprognosen, Dubletten, Regeln, Entscheidungen im lokalen Katalog, manuelle Übergaben, KI-Trefferstatistik, Musikentdeckung und beide Arten von Playlistvorlagen | Kein Erzeugen eines externen Vektorbestands. Keine automatische Löschung oder Wiederherstellung fremder Bibliotheksdateien. |
| [arr-mcp](AI22.md#mcp-betreiben) | Ursprüngliche Werkzeugregistrierung und Adapter im eigenen Container. Bedienung über Medienwerkzeuge, Vorlagen und Ressourcen. Getrennte Kontorechte, Vorschau, Bestätigung und Protokoll. | Kein eigenständiger Konfigurationsserver. Extern bleiben direkte Änderungen gesperrt. Die 44 Werkzeugtypen sind katalogisiert, die Live-Funktion jedes Typs für jede Zielversion ist nicht nachgewiesen. |
| [Beets-Flask](CARE23.md) | Album- und Eingangsprüfung, Mehrfachupload, Gruppierung, Fortschritt, Auswahl und Vergleich, Metadaten, Audioansicht und Beets-Konsole | Bis 20 Dateien je Auswahl. Keine freie Web-Shell, Plugininstallation, vollständige Dauerwiedergabe oder Wiederaufnahme eines unterbrochenen Browseruploads. |
| [Beets-Lidarr-Mapper](IMPORTS23.md) | Katalog nicht zugeordneter Dateien, Übernahme alter Bearbeitungslisten, Beets-Abgleich von Arbeitskopien, Wiederaufnahme und gezielte Nachprüfung | Eingänge MP3 und FLAC. Weitere Formate teils als Export. Keine Umbenennung unbestätigter Originale. |
| [Tubifarry](DISCOVERY23.md) | Anbieterabgleich, Listen, Soundtracks, Suche und Zeitplanung, slskd, Konvertierungsregeln, Album- und Titel-ReplayGain, Cover und Liedtexte | Einige Anbieter liefern ausschließlich Metadaten. Zusätzliche Spezialproxies, Streamrip und selbstaktualisierende Zusatzprogramme fehlen. |
| [Cleanuparr](CARE23.md) | Originalfilter, Zähler und Ausnahmen, Schutz vor kollidierenden Aufträgen, Cross-Seed-Prüfung, Seedregeln, gezielte Sperren und begrenzte Ersatzsuche | rTorrent und aMule sind lesend angebunden. Für weitere Arr-Instanzen dient die Prüfung der Diagnose. Die automatische Sperr- und Ersatzlogik bezieht sich auf Lidarr. |

## Gemeinsame Oberfläche und Laufzeit

- **Books & Audio** plant, prüft und protokolliert die Arbeit. Die bisherigen Medienziele, Clients und freigegebenen Metadatenanbieter behalten ihre Aufgaben. Beispielsweise verwaltet Lidarr seine Bibliothek und Plex speichert freigegebene Playlists. Die neun Hilfsdienste brauchen weder Zugangsdaten noch eine eigene Oberfläche. Alte parallele Schreibaufträge sollten vor einem Praxistest für dieselbe Kategorie ausgesetzt werden.
- **Speicher und Zeitfenster.** Betriebsdaten und Arbeitskopien sind für die NVMe vorgesehen. Der Lesefortschritt hat weiter seinen eigenen Takt. Der Host muss die tatsächlichen Pfade und das Signal für laufende Platten bereitstellen. Auf dem produktiven Server sind Standby-Verhalten, Speicherverbrauch und Konkurrenz mit der nächtlichen Wartung noch zu messen.
- **Werkzeuge.** Beets und FFmpeg werden im Image ausgeführt. Die TypeScript-Werkzeuge werden über Node 24 als interner Prozess aufgerufen. Er kommuniziert über Ein- und Ausgabe und verwendet den MCP-Speichertransport. Es gibt keinen zusätzlichen öffentlichen Port für den eingebundenen Code. Der optionale vorhandene MCP-Zugang von Books & Audio bleibt auf neuen Installationen deaktiviert.
- **Schreibzugriffe.** Von 44 registrierten Werkzeugtypen sind 19 lesend und 25 mit Änderungen verbunden. Die verfügbaren Werkzeuge hängen von den eingerichteten Zielsystemen ab. Die GUI prüft vor einer Änderung Profil, Rechte, Ziel und die neu berechnete Wirkung. Eine Freigabe ist einmalig und maximal zwei Minuten gültig. Bleibt die Antwort aus, kann der Nutzer das Ergebnis in **KI → Werkzeuge → Medienserver und Downloadclients → Offene Übertragungen** klären. Der direkte Lidarr-Import verweist dabei auf den Musikauftrag und dessen Audioprüfung.

Bei der Abfrage von Warteschlange und Systemzustand in der GUI ergänzt Books & Audio den letzten lokalen Prüfstand des passenden Lidarr-Zugangs. Eine unveränderte offene Zuordnung lässt sich direkt aus dem Ergebnis öffnen. Die Ansicht zeigt die letzten gespeicherten Beobachtungen mit Zeitstempel getrennt von der aktuellen Antwort. Den Musikauftrag kann nur die Oberfläche öffnen. Bei einem verknüpften Prüfprofil erhält ein für diese Abfrage freigegebenes MCP-Konto zusätzlich den lokalen Prüfstatus und je nach Werkzeug bis zu 30 passende Prüfereignisse. Beim Wechsel der Profilkennung wird die Zuordnung erneut geprüft.

## Originalcode und Herkunft

Die [Quellenliste](third_party/originals.json) bezieht sich auf neun Archive mit zusammen 4.748 Dateien. Die Messung im Paket weist **177 unveränderte Quelldateien mit 59.095 Zeilen** aus. 58.447 dieser Zeilen entfallen auf arr-mcp einschließlich generierter Typen. Die Zählung umfasst außerdem 142 Zeilen C# als Vergleich für die Python-Umsetzung der Cleanuparr-Regeln. Zusätzlich sind 28 Auszüge, Portierungen oder angepasste Dateien einschließlich Paketdefinitionen sowie zwölf unveränderte Daten- und Lizenzdateien erfasst. Eine Zeilenzahl sagt nichts über die funktionale Vollständigkeit aus.

[Herkunft, Änderungen und Lizenzen](third_party/README.md) erklären die Dateizuordnung. Für Powarr und Lidarr AI Import lag in den untersuchten Ständen keine eigene Lizenzdatei vor. Der lokale Stand beruht auf der im Auftrag genannten Erlaubnis. Vor einer öffentlichen Distribution sind die Weitergaberechte und Lizenzbedingungen zu prüfen.

## Nachweise und Betrieb

Die Python-Tests verwenden temporäre Datenbanken, generierte Testaufnahmen, nachgebildete Dienstantworten und lokale HTTP-Testserver. Die JavaScript-Tests prüfen die Bedienung. Der separate Test [originals-ui23.cjs](originals-ui23.cjs) öffnet die Oberfläche mit dem Python-Backend, sperrt DNS beim Rendern, lädt die Prüfsummen, prüft einen unbestätigten Auftrag und öffnet aus zwei fehlgeschlagenen Importen die korrekte Datei.

Für einen lokalen Test werden Python mit den Abhängigkeiten aus `requirements.txt`, FFmpeg, Beets, Bash und Node 24 mit npm benötigt. Den Browserablauf zusätzlich mit jsdom 26 im Suchpfad von Node ausführen. Für die optionale Last.fm-Anbindung verwendet das Container-Image das [Debian-Paket python3-pylast](https://packages.debian.org/trixie/python3-pylast).

```sh
npm ci --prefix third_party/arr-mcp --omit=dev --ignore-scripts --no-audit --no-fund
python3 originals23.py --stats
python3 -B -m unittest discover
node --test test_*.cjs
PYTHON=python3 node originals-ui23.cjs
node context-ui23.cjs
```

Der vollständige Vergleich mit den festgelegten Quellarchiven ist über `python3 originals23.py --archives ORDNER --stats` reproduzierbar. Die Archive sind für den Betrieb entbehrlich. Der Stand ist lokal entwickelt. Die Prüfung des Docker-Builds auf beiden Zielarchitekturen, das Einspielen einer isolierten Sicherung, die Live-Prüfung der Anbieter und der Betrieb unter dem Speicherlimit des Servers stehen noch aus. Bestehende Dienste und Daten wurden bei der Entwicklung nicht geändert.
