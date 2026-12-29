# Musik sicher aufräumen und wiederherstellen

**Musik → Papierkorb und Wiederherstellung** enthält die Freigabe, die einzelnen Dateibelege und die Rücknahmefunktionen. Der Bereich lädt beim Aufklappen. „Handlungsbedarf“ zeigt unterbrochene Aktionen, zurückgestellte Dateien und abgelaufene Fristen an. Die Übersicht verwendet die gespeicherten Zustände und öffnet keine Musikdateien.

## Freigabe während des Nachtlaufs

Falls bereits Importe vorgemerkt sind, kann die erste Freigabe für einen neuen, leeren Musikeingang auf den nächsten Leerlauf im Medienfenster warten. Die GUI zeigt den Wartezustand an. Bis dahin kann die Freigabe wieder ausgeschaltet werden. In dieser Zeit nimmt Books & Audio keine Löschbelege an. Die Automatik prüft bei leerer Warteschlange alle Freigaben und beide Verzeichniskennungen erneut. Nur danach gestartete Übernahmen kommen für den Papierkorb infrage.

## Vor der Freigabe

Verschieben und endgültiges Löschen sind getrennt und anfangs ausgeschaltet. Der normale Download-Mount bleibt schreibgeschützt. Für den Papierkorb ist ein eigener, exklusiv für abgeschlossene Musikdownloads genutzter NVMe-Unterordner erforderlich. Keine allgemeine Downloadwurzel, Bibliothek, Arbeitskopien, aktiven Torrent-Verzeichnisse oder Ordner anderer Dienste freigeben. Der Container kann über den zusätzlichen Mount technisch in diesem gesamten Unterordner schreiben. Den Ordner auf dem Host entsprechend klein wählen.

1. Zustand, Schlüssel, Stack-Konfiguration und relevante Dateien sichern. Papierkorb und Kopien aus dem Arbeitsverzeichnis separat berücksichtigen. Eine Sicherung der Datenbanken umfasst keine Audiodateien.
2. Die bestehende Compose-Konfiguration beibehalten. Das Beispiel verwendet `/opt/downloads:/music-downloads:ro`, `/opt/downloads/books-audio:/music-stage:rw` und `/mnt/storage/music:/music-library:ro`. In Dockge diese Angaben an die vorhandenen Hostpfade anpassen.
3. Einen vorhandenen Unterordner auswählen. Im Beispiel ist dies `/opt/downloads/incoming`. Er muss für die bestehende Containerkennung beschreibbar sein. Die Zusatzdatei [compose.recovery50.yaml](compose.recovery50.yaml) ergänzt den Dienst `books-audio` um den zweiten Mount. Im Quellpaket die drei oben genannten Musikpfade in `compose.server.yaml` aktivieren und anpassen. Für einen vorhandenen Dockge-Stack im Prüfkommando die eigene Compose-Datei einsetzen. Die beiden Compose-Variablen für dieses Beispiel setzen und die zusammengeführte Konfiguration prüfen.

```sh
export BA_RECOVERY50_SCOPE=incoming
export BA_RECOVERY50_SOURCE=/opt/downloads/incoming
docker compose -f compose.server.yaml -f compose.recovery50.yaml config --quiet
```

Alternativ in Dockge nur diese Einträge in die vorhandenen Abschnitte des Dienstes übernehmen. Die bisherigen Werte der beiden Abschnitte erhalten.

```yaml
environment:
  BA_RECOVERY50_SCOPE: incoming
volumes:
  - type: bind
    source: /opt/downloads/incoming
    target: /music-recovery50
    read_only: false
    bind:
      create_host_path: false
```

4. Den Stack mit dieser Ergänzung aktualisieren. Books & Audio prüft, dass der Unterordner am Lesepfad und der Schreibmount dasselbe Verzeichnis zeigen. Beim Aktivieren entsteht darin `.books-audio-trash50` mit Modus `0700`. Der Ordnerwächter ignoriert diesen Bereich. Auf demselben Unterbaum keine zweite automatische Eingangspflege einrichten.
5. Im Musikbereich den Lidarr-Zugang, die Audioprüfung und die alleinige Zuständigkeit bestätigen. Bei Nutzung des Ordnerwächters dessen Profil vorab einrichten. Für den ersten Lauf eine Datei pro Durchlauf wählen und das automatische Leeren ausgeschaltet lassen. Mit `PAPIERKORB` bestätigen. Einen neuen Import prüfen und eine Kopie testweise wiederherstellen.

## Welche Dateien kommen infrage?

- Neue, bestätigte Lückenimporte des Ordnerwächters oder der regulären SABnzbd-Verarbeitung. Der Wächter unterstützt eigene Ordner und die belegten SABnzbd- und Tidarr-Eingänge. Historische Importe, manuelle Archivläufe ohne aktuellen Clientnachweis, Upgrades, Rücknahmen und Torrents werden übersprungen.
- Jede MP3- oder FLAC-Datei muss eine eigene reguläre Datei bis 2 GiB sein. Die Quelle muss noch zum gespeicherten Dateistand passen. Arbeitskopie, Quelle und unabhängiges Lidarr-Ziel müssen denselben SHA-256-Wert haben. Geänderte Tags, reparierte Kopien, Hardlinks und symbolische Verknüpfungen bleiben vom automatischen Aufräumen ausgeschlossen. Die Prüfungen verwenden den Importbeleg einschließlich Tonprüfung und die aktuelle Zuordnung von Titel, Ausgabe, Dateinummer und Pfad.
- Im freigegebenen Medienfenster kontrolliert der Worker den Bibliotheksmount, die Aufträge in Books & Audio und Lidarr, die beteiligten Clients sowie gesperrte Pfade. Er prüft die Quell- und Zieldatei erneut vor der Änderung. Unvollständige Antworten oder ein belegtes Ziel stoppen die Aktion. KI-Vorschläge erteilen keine Löschrechte.
- Der Worker verschiebt einzelne Dateien ohne Überschreiben auf demselben Dateisystem. Ordner, Begleitdateien und die Bibliotheksdatei bleiben erhalten. Während der Aufbewahrung wird noch kein Speicherplatz frei.

## Fristen und Grenzen

| Einstellung | Vorgabe | Einstellbarer Bereich |
| --- | ---: | ---: |
| Aufbewahrung ab Verschiebung | 30 Tage | 1–180 Tage |
| Mindestabstand der automatischen Durchläufe | 900 Sekunden | 60–86.400 Sekunden |
| Dateien pro Durchlauf | 5 | 1–25 |
| Quellgröße pro Durchlauf | 512 MiB | 1–4.096 MiB |
| Pause nach aufeinanderfolgenden Fehlern | 3 | 1–5 |

Der Worker arbeitet im Leerlauf. Ohne Vormerkungen oder automatisch zu bearbeitende Fristen bleiben die Dateien unberührt. Es gibt Platz für 1.000 offene Vorgänge und die 100 zuletzt abgeschlossenen Vorgänge. Bei voller Liste pausiert die Automatik. Änderungen an Zugängen, Pfaden oder Profilen erfordern eine erneute Freigabe. **Vor einem Profil- oder Mountwechsel** offene Vorgänge abarbeiten oder wiederherstellen. Bestehende Belege bleiben an den ursprünglichen Stand gebunden. Auch beim Speichern desselben Wächterprofils entsteht eine neue Freigabekennung. Nach erneuter ausdrücklicher Freigabe und unveränderten Einstellungen können alte Papierkorbeinträge in diesem Fall nur manuell zurückgeholt werden.

## Wiederherstellen und endgültig löschen

- **Vormerkung zurückziehen** belässt die Datei im Downloadordner. **Wiederherstellen** benötigt denselben, freien ursprünglichen Pfad, eine unveränderte Kopie und die aktuelle Freigabe des Medienfensters. Das ist auch bei ausgeschaltetem Papierkorb möglich, solange der Musikdienst und seine Prüfungen aktiv sind. Nach einem gescheiterten Rückholversuch zuerst den Konflikt klären, „Erneut zulassen“ und danach „Wiederherstellen“ wählen. Diese Kopie bleibt vom automatischen Leeren ausgenommen.
- Eine kürzere Einstellung verkürzt die ursprünglich zugesagte Frist nicht. Eine längere aktuell eingestellte Frist wird berücksichtigt. Nach Ablauf kann eine einzelne Kopie mit `ENDGÜLTIG LÖSCHEN` entfernt werden. Dieselbe Eingabe bei eingeschaltetem automatischen Leeren gilt für alle fälligen und künftig fällig werdenden Kopien. Vor jedem Entfernen werden Kopie, unabhängiges Bibliotheksziel und Belegung erneut geprüft. Bei Abweichungen bleibt die Kopie erhalten. Nach dem endgültigen Löschen ist eine Wiederherstellung aus diesem Papierkorb ausgeschlossen.
- **Unterbrechung prüfen** liest nach einem Abbruch beide möglichen Speicherorte und vergleicht Datei und Nachweise. Eine offene Aktion wird nie blind wiederholt. Fehlen nach einem Löschversuch beide Dateien, bleibt der Vorgang ungeklärt, bis er ausdrücklich so abgeschlossen wird. Bei widersprüchlichem Bestand die beteiligten Pfade und Sicherungen prüfen. Die Automatik erst danach erneut freigeben.
- **Upgrade zurücknehmen** verwendet die vorhandenen, noch gültigen Vorgängerkopien und den normalen Lidarr-Prozess einschließlich der anschließenden Zielprüfung. **Metadaten zurücksetzen** stellt gesicherte Mapper-Änderungen unter den bisherigen Freigaben wieder her. Korrekturen aus der Bibliothekspflege können direkt dort zurückgenommen werden. Für einen neu hinzugefügten Bibliothekstitel ohne Vorgänger gibt es keine automatische Entfernung.

Die serverseitigen Aktionen verwenden gespeicherte Kennungen und den angezeigten Belegstand. Die Oberfläche übermittelt keine frei wählbaren Dateipfade. Das Operationsprotokoll der Musikdatenbank wird vor der Dateibewegung aktualisiert. Der Medienindex erhält ergänzend bestätigte Änderungen. Eine automatisierte Wiederherstellung nach Datenträgerverlust erfordert eine unabhängige Sicherung.
