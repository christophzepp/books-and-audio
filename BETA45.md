# Books & Audio 0.1.0-beta.45

Beta 45 ergänzt zwei getrennte Wege für neue Musik. Die **Lidarr-Warteschlange** erfasst abgeschlossene Downloads, deren Import in Lidarr fehlgeschlagen ist. **Ordnerwächter** prüfen weitere freigegebene Eingänge. Für jeden Weg entscheidest du einzeln, ob Books & Audio nur prüfen oder auch importieren darf. Das Update allein gibt keinen neuen Import frei.

## Musikprofil vorbereiten

Unter **Musikimporte → Lidarr, SABnzbd und Importregeln** die Musikprüfung aktivieren, Zugänge und Pfade prüfen und das Profil speichern. Vor der Übernahme die Audioprüfung und die alleinige Zuständigkeit für Fehlimporte dieses Clients und dieser Kategorie bestätigen. Der Downloadordner muss unter `/music-downloads` lesbar sein. Der Arbeitsordner in Lidarr und `/music-stage` in Books & Audio müssen auf denselben separaten Speicherort auf der NVMe zeigen.

## Ersten Lidarr-Import freigeben

1. **Automatischen Testimport vormerken** wählen und die Rückfrage bestätigen. Die Vormerkung bleibt bestehen, wenn gerade kein passender Auftrag vorliegt. Alternativ kannst du unter **Eingänge und Fehlimporte → Vorschau bereit → Nachweise anzeigen** einen Test selbst auswählen.
2. Beim automatischen Test ergänzt Books & Audio ausschließlich fehlende Titel. Der Auftrag braucht eine eindeutige Herkunft, eine passende Ausgabe und freie Zielpositionen. Konkurrierende Aufträge für dasselbe Album oder denselben Ordner verhindern die Übernahme. Der Test ersetzt keine vorhandenen Titel.
3. Erst wenn Lidarr den erfolgreichen Auftrag, passende Importhistorie und neue Trackdateien bestätigt und Books & Audio die dekodierten Tonspuren am Ziel mit den geprüften Kopien verglichen hat, startet die Automatik für eindeutige bisherige und neue Fehlimporte nach den gespeicherten Regeln. Eine unklare Rückmeldung bleibt zur Prüfung offen. Books & Audio sendet den Auftrag nicht einfach erneut.

Mit **Vormerkung aufheben** kannst du den Start widerrufen. Einen bereits übermittelten Auftrag prüft Books & Audio noch zu Ende. Die Automatik bleibt dann aus. Nach einem bestätigten Test stehen **Automatik pausieren** und **Automatik fortsetzen** zur Verfügung. Profiländerungen setzen die Testfreigabe zurück.

## Ordnerwächter einrichten

Unter **Musikimporte → Ordnerwächter für Musikimporte → Ordnerwächter laden** kannst du bis zu 16 Profile anlegen, bearbeiten oder entfernen.

| Eingang | Welche Dateien berücksichtigt werden |
| --- | --- |
| SABnzbd-Musikhistorie | Abgeschlossene Aufträge der eingestellten Musikkategorie. Das SABnzbd-Profil unter **Weitere Downloadclients und Seedregeln** einrichten und als alternatives Profil im Musikprofil auswählen. Clientname und Kategorie müssen übereinstimmen. Der Wächter übernimmt den Downloadpfad. |
| Exklusiver NVMe-Unterordner | Musikpakete und einzelne freigegebene MP3- oder FLAC-Dateien in einem eigenen Unterordner. Gib den absoluten Pfad aus Sicht von Lidarr an. |
| Tidarr mit Musikbeleg | Nur abgeschlossene Alben mit bestätigtem Lidarr-Musikauftrag. Dafür müssen die Lidarr-Quellen mit Tidarr-Zugang aktiv sein. Die gemeinsame Auftragsliste schützt die für Bücher und Hörspiele reservierten Downloads. |

- **Wächter aktiv** schaltet die Beobachtung ein. **Eindeutige Lücken automatisch importieren** gibt je Kanal einen ersten echten Lückenimport und nach dessen Bestätigung weitere eindeutige Übernahmen frei. Mit **Ordnerwächter speichern** die angezeigte Liste bestätigen. Wenn du einen Wächter entfernst, bleiben alle Quelldateien erhalten.
- **Prüfintervall** und **Mindestalter** gelten je Profil in Sekunden. Das Intervall reicht von 300 bis 604.800 Sekunden, das Mindestalter von 120 bis 604.800 Sekunden. Eine längere globale Ruhezeit bleibt wirksam.
- Vor der Übernahme müssen zwei Inventuren des Pakets im Abstand von mindestens dem eingestellten Mindestalter übereinstimmen. Änderungen beginnen die Prüfung von vorn. Nach dem Speichern der Wächter sind erneut zwei Beobachtungen nötig.
- Der Status zeigt den letzten Lauf, wartende und zurückgestellte Pakete, Bestätigungen und den letzten Hinweis. Bei geändertem Musikprofil die Eingänge laden, prüfen und erneut bestätigen.

Arbeitsordner, Bibliothek und andere reservierte Eingänge dürfen sich mit dem zu prüfenden Paket nicht überschneiden. Verlinkte Dateien bleiben außen vor. Die Importprüfung beachtet das Medienfenster und die Serversperren. Die Quellbestände bleiben erhalten. Für die einmalige Aufarbeitung eines Archivs gilt weiterhin der [Bestandslauf](BETA44.md).

## MP3-Arbeitskopien prüfen und korrigieren

Unter **Musik aus dem Downloadordner → Erkennung und Reparatur** kannst du **Belegte Fehler nur auf separaten Arbeitskopien reparieren** einschalten. Für Tag-Korrekturen durch die Ordnerwächter muss im Musikprofil zusätzlich **Fehlende Tags ergänzen** aktiviert sein.

Bei MP3-Dateien mit ID3v2.4 erkennt die Reparatur zwei genau abgegrenzte Arten von Nachspann vor dem ID3v1-Tag. Dazu zählen ein leerer Lyrics3-Block mit passender Prüfsumme und ein bestimmtes Wiederholungsmuster hinter einem Info-Datenstrom. Die Frame- und Bytezähler müssen zum vollständigen MPEG-Datenstrom passen. Nur auf der Arbeitskopie wird der belegte Zusatz entfernt. Die Prüfung vergleicht den Audiobereich und beide ID3-Tags vor und nach diesem Schritt.

Manche MP3-Dateien tragen den vollständigen Editionstitel als Album oder nennen im Interpretenfeld zusätzlich einen Gast mit `feat.`. Books & Audio kann diese Angaben auf einer separaten Arbeitskopie an den Lidarr-Katalog anpassen. Dafür müssen drei MusicBrainz-Kennungen übereinstimmen, nämlich die für die Ausgabe, die Aufnahme und den Track dieser Ausgabe. Auch Titel, Disc, Position und Laufzeit müssen passen. Bei einer anderen Ausgabe, mehrdeutigen Kennungen oder belegtem Ziel bleibt die Korrektur gesperrt.

## Update

Für Linux auf AMD64 und ARM64 ist das Image `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.45` vorgesehen. Vor dem Wechsel Konfiguration, Schlüssel und Zustand gemeinsam sichern. Das bestehende Stack-Projekt mit seinen Volumes, Pfaden und Netzwerken beibehalten. Nach dem Update den angezeigten Versionsstand, die Freigaben und die ersten Importbelege prüfen.

[Dockge und Compose](DOCKGE.md) · [Musikprofil](MUSIC22.md) · [Downloadpfade](BETA42.md)
