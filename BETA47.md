# Beta 47 · Bibliothekspflege

Unter **Musik → Bibliothekspflege und Mediennachweise** stehen die Wartung, die Befunde und die Rücknahme zusammen. Die Oberfläche liest beim Öffnen ausschließlich den gespeicherten Zustand. Die eigentliche Inventur ist anfangs ausgeschaltet.

## Inbetriebnahme

1. Musikmodul und Lidarr-Zugang einrichten. Für den Vergleich mit Jellyfin und Navidrome die vorhandenen Musikquellen **Jellyfin** und **OpenSubsonic** verwenden. Bei Jellyfin die Benutzer-ID und im Wartungsprofil den dort sichtbaren Musik-Stammpfad angeben.
2. Im Wartungsprofil nur eingebundene Quellen auswählen. Der Standard ist die Bibliothek unter `/music-library`. Optional kann ein unabhängiges Archiv schreibgeschützt als `/music-archive` bereitgestellt werden. Das Archiv bleibt Quelle für Vergleich und geprüfte Ersatzkopien.
3. Nachtprüfung einschalten, Dienstvergleich auswählen und das Profil speichern. Damit ist der erste Lauf für das nächste erlaubte Wartungsfenster vorgemerkt. Änderungen am Musikprofil oder an den ausgewählten Dienstzugängen erfordern eine erneute Bestätigung.
4. Zum Bearbeiten von Einzeldateien zusätzlich **Einzelkorrekturen nach Vorschau erlauben** einschalten. Hierfür müssen der vorhandene Mapper-Schreibalias `/music-library-write` und der Lesemount auf dasselbe Verzeichnis zeigen. Importfreigabe, Testlauf, Zuständigkeit, Reparaturrecht und aktive Prüfregeln bleiben erforderlich. Die Erstellung eines Profils vergibt keine Dateirechte.

## Zeitplan und Plattenzugriffe

Die Voreinstellung beginnt einen neuen Lauf frühestens 20 Stunden nach Abschluss des vorigen. Der Start setzt das zentrale Wartungsfenster und die Medienfreigabe voraus. Ein Worker-Durchlauf nimmt bis zu 25 Dateien oder Katalogaufgaben an und beginnt nach zwölf Sekunden keine weitere Einheit. Eine bereits gestartete Einzelprüfung kann länger dauern. Ordnerarbeit ist auf 150 Einheiten pro Durchlauf begrenzt. Das Profil erlaubt 1 bis 50 Prüfungen, 2 bis 120 Sekunden, 1 bis 720 Stunden Abstand und eine Mindestgröße für Titelbilder von 200 bis 3.000 Pixeln.

Alle offenen Arbeiten liegen in der Mediendatenbank. Vor jeder neuen Einheit werden die Sperren erneut geprüft. Bei Ende des Fensters bleibt die Warteschlange erhalten. Für die Erstprüfung großer Bibliotheken sind entsprechend viele Wartungsfenster einzuplanen. Noch ausstehende Importe und laufende Bestätigungen haben Vorrang.

Während der Inventur werden Verzeichnisse und Dateieigenschaften geprüft. Nur neue oder nachweislich geänderte Dateien werden auf den Zustandsspeicher kopiert und dort dekodiert. Eine technische Unklarheit kann im Medienindex gezielt erneut vorgemerkt werden. Der Ablauf folgt keinen symbolischen Verknüpfungen. Versteckte Systemordner, gesperrte Pfade und fremde Dateisysteme bleiben außen vor. Ein unerwartet leerer oder nur teilweise lesbarer Bestand darf keine massenhafte Verlustmeldung erzeugen.

## Befunde verstehen

| Befund | Nachweis und mögliche Aktion |
|---|---|
| Identische Tonspur | Vollständiger PCM-Hash, Abtastrate, Bittiefe, Kanalzahl und Samplezahl stimmen überein. Dateinamen und eingebettete Tags sind unerheblich. |
| Ähnliche Aufnahme | Chromaprint vergleicht bei MP3 und FLAC einen Ausschnitt lokaler Musik. Eine längere Übereinstimmung innerhalb von zwei Sekunden Laufzeitdifferenz liefert einen Prüfhinweis. Der Format- und Qualitätsvergleich gibt eine mögliche schwächere Fassung an. |
| Fehlender Titel | Die in Lidarr ausgewählte Ausgabe hat keine bestätigte Datei für die Position. Bekannte Aufnahmen derselben MusicBrainz-Kennung sind verlinkt. Singles, EPs und ausdrücklich als Bonus benannte Medien werden separat ausgewiesen. |
| Metadaten oder Titelbild | Vorschläge entstehen aus der eindeutig zugeordneten Lidarr-Ausgabe. Sie können vor der Freigabe bearbeitet werden. Vorhandene Mehrfachwerte werden vor Überschreiben geschützt. |
| Defekt | Eine reproduzierbare FLAC-Abweichung führt zu einem Defektbefund. Ein Zeitlimit, fehlende Codec-Unterstützung oder eine gescheiterte Dekodierung führt zur Prüfung. |
| Dienstvergleich | Die Zuordnung wird mit den vorhandenen Jellyfin- und Navidrome-Katalogen verglichen. Unvollständige Antworten erzeugen einen separaten Dienstfehler. |

Die Liste zeigt Nachweise beider Fassungen. Das Zurückstellen eines Hinweises löscht keine Datei und beeinflusst den Hörstand nicht. Kritische Befunde bleiben sichtbar. Die Suche im Medienindex und die Detailansicht öffnen keine Mediendatei.

## Änderungen und Rücknahme

Korrekturen an MP3 und FLAC lassen sich für Titel, Interpret, Album, Albuminterpret, Genre und Jahr einzeln prüfen. Für ein fehlendes oder zu kleines eingebettetes Titelbild kann eine örtliche `cover.jpg`, `folder.jpg`, `cover.png`, `folder.png` oder ein besseres eingebettetes Bild derselben bestätigten Ausgabe gewählt werden. Bildformat, Abmessungen, Dateigröße und vollständige Dekodierbarkeit werden vorab geprüft.

Ein nachweislich beschädigtes FLAC kann durch eine geprüfte Archivfassung derselben Ausgabe ersetzt werden. Dazu müssen Aufnahme-, Release- und Release-Track-ID, Dateiformat und Dauer passen. Die getrennte Vorschau zeigt beide Prüfsummen. Bereits in der Importwarteschlange isolierte Veröffentlichungen behalten den vorhandenen Lidarr-Ersatzweg mit bestätigter Sperre, Suchbudget und Wartezeit. Dubletten oder Qualitätsvermutungen lösen keine automatische Löschung oder externe Beschaffung aus.

Jede Übernahme prüft Medienfenster, Pfad, Versionsstand, Verknüpfungszahl, Sperren, Lidarr-Zuordnung und Vorschau erneut. Das Original wird unabhängig auf der NVMe gesichert. Die neue Arbeitskopie wird vollständig dekodiert. Tag- und Bildänderungen müssen die PCM-Daten unverändert lassen. Der atomare Austausch verwendet die vorhandene Mapper-Funktion und wird anschließend am Lesemount nachgewiesen. Unterstützt das Dateisystem keinen atomaren Tausch, stoppt die Übernahme.

**Sicherungen und Rücknahme** zeigt die abgelegten Originale. Die Wiederherstellung setzt den unveränderten installierten Dateistand und dieselbe Zuordnung voraus. Bei einem Abbruch steht eine reine Nachprüfung anhand der beiden bekannten Prüfsummen bereit. Sie wiederholt keinen Austausch. Sicherungen verbleiben im privaten Medienindexverzeichnis und beanspruchen Platz auf dem Zustandsspeicher.

## Kataloge nachführen

Die Prüfung liest pro Künstler die überwachten und bereits belegten Alben und kontrolliert die eindeutige Ausgabe, ihre Titel und Dateipfade. Große Künstlerlisten werden bei Überschreiten der normalen JSON-Grenze in einzelnen Objekten gelesen. Nur die geprüften IDs gelangen in die Warteschlange. Positive Jellyfin- und Navidrome-Vergleiche sind für unveränderte Belege standardmäßig 48 Stunden verwendbar.

Im Nachweis einer bestätigten Musikdatei kann im Wartungsfenster eine Aktualisierung angefordert werden. Lidarr prüft den betroffenen Ordner ohne automatische Künstleraufnahme, Jellyfin erhält den konkreten Dateipfad und Navidrome führt eine inkrementelle Bibliotheksprüfung aus. Es gilt eine Stunde Abstand je Zielordner und Dienst, bei Navidrome für die gesamte Bibliothek. Ein unklarer Versand wird nicht automatisch wiederholt. Erst der nächste erfolgreiche Vergleich bestätigt die Übereinstimmung.
