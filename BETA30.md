# Beta 30 · Tidarr für Hörbücher und Hörspiele

Die Buchquellen in Books & Audio bieten einen Newznab-Indexer und eine SABnzbd-kompatible Auftragsverwaltung. Listenarr kann damit das offizielle Image verwenden. Jede Anwendung erhält einen eigenen Schlüssel, eine Kategorie und den Pfad, unter dem sie fertige Aufträge sieht. Die vorhandenen Musikquellen bleiben separat. Beide Profile „best“ und „lossless“ verwenden derzeit verlustfreies Audio.

## Einrichten

1. Einstellungen, Schlüssel, Datenbanken, Zuordnungen, Auftragsverlauf und Compose-Dateien der beteiligten Dienste sichern. Vor der Migration alle laufenden Übertragungen abschließen lassen. Eine Kopie der Listenarr-Datenbank getrennt testen.
2. Unter [Lidarr-Quellen](LIDARR29.md) Tidarr und bei gemeinsamer Weiterleitung SABnzbd mit ihren bisherigen Zugängen einrichten. Die Musikautomatik kann ausgeschaltet bleiben. Das fertige Downloadverzeichnis nur lesend nach `/ssd_downloads/complete` einbinden. Mit `BA_BOOK30_STAGING` lässt sich dessen Tidarr-Unterordner ändern.
3. [Compose-Ergänzung](compose.sources30.yaml) in den vorhandenen Dienst übernehmen. Port 8983 bleibt im Docker-Netz. `BA_BOOK30_BIND` enthält private, kommagetrennte eigene Netzwerkaliase. Ohne Angabe ist nur der lokale Zugriff im Container möglich. Bei mehreren Netzen je einen eindeutigen Bind-Alias nutzen, auch für `BA_LIDARR29_BIND`. Der Name aus `BA_BOOK30_HOST` muss aus jedem Clientnetz zum richtigen Container führen. Die funktionierende Musikbindung dabei erhalten. Keinen Port ins Internet freigeben.
4. Unter **Bücher & Hörbücher** das Profil öffnen. Eigenen zufälligen API-Schlüssel mit 20 bis 128 Zeichen erstellen und in beiden Anwendungen eintragen. Im Prüfmodus Verbindung und Textsuche mit einem bekannten Hörbuch testen. Die erste erfolgreiche Suche liefert dem Client ein Beispiel für seine Indexerprüfung. Filter für Sprache, Reihen, Folgen und Fassung sowie Suchintervall und Wartezeit je Profil einstellen.
5. Als Newznab-Basis `http://books-audio-quellen:8983/<dienst>` verwenden, als API-Pfad `/api`, Kategorie 3030. Die SAB-Basis lautet `http://books-audio-quellen:8983/<dienst>/sab`. Bei einem Client ohne Pfadunterstützung erkennt `/api` das Profil anhand des Schlüssels. Indexer und Client immer gemeinsam testen.
6. Erst nach Prüfung `BA_BOOK30_LIVE=1` am Host und die Livefreigabe im betreffenden Profil aktivieren. Vor der Freigabe den richtigen Zielpfad und die Zuordnung des Downloadclients prüfen. Der Prüfmodus soll keine Downloads anstoßen. Alte Automatik und neue Automatik niemals gleichzeitig für dieselben Aufträge einschalten.

## Besonderheiten der Anwendungen

| Profil | Einrichtung |
| --- | --- |
| `listenarr` | Im offiziellen Listenarr den bisherigen Newznab-Eintrag auf die Profil-URL umstellen. Den vorhandenen SAB-Client unter derselben ID auf das Gateway umstellen, wenn normale NZBs weitergeleitet werden sollen. Die bisherige SAB-Kategorie beibehalten. Den alten separaten Tidarr-Client erst nach Auftragsabgleich deaktivieren. |
| `chaptarr`, `readarr`, `bookshelf` | Separaten SAB-Client mit eigener Kategorie testen und dem Indexer fest zuweisen. Zuerst interaktive Suche verwenden. Bestehende Clients beibehalten. |
| `shelfmark` | Bei einem gemeinsamen Usenet-Client die Weiterleitung und den Pfad für beide Auftragsarten prüfen, bevor der Indexer aktiv wird. |
| `readmeabook`, `prowlarr` | Bei bestehendem Prowlarr die Indexerliste erhalten. Die Verteilung an andere Apps und die Wahl des SAB-Clients vor dem Einrichten überprüfen. Ein Wechsel des Indexer-Servers kann Einträge entfernen. |
| `bookorbit` | Bei mehreren NZB-Clients pro Auftrag den passenden Client wählen. Die Automatik erst bei eindeutiger Zuordnung verwenden. |

## Übernahme und Rückkehr

Beim Wechsel vom privaten Listenarr-Adapter dessen konsistent gesicherte `jobs.sqlite3` vor dem ersten Start im Verzeichnis `book30` unter `BA22_ROOT` bereitstellen. Die Übernahme vorhandener Tidarr-Aufträge erfolgt beim Start. Frühere reguläre SAB-IDs bei einer gemeinsamen Route gezielt über `booksab30.seed_sab` aus dem gesicherten Listenarr-Verlauf übernehmen. Datenbanken und Schlüssel gehören auf dauerhaften Speicher. Prüfen, ob Indexer, Clients, Ordner, Serien, Dateiverweise und bisheriger Verlauf nach dem Wechsel erhalten sind.

Bei Problemen die neue Auftragsannahme sperren. Neue Aufträge und zwischenzeitliche Änderungen sichern und abgleichen. Erst dann gestoppte Dienste mit den zueinander passenden Sicherungen von Datenbank, Konfiguration, Schlüsseln und Image wiederherstellen. Eine migrierte Datenbank nie direkt mit der älteren Anwendung öffnen.
