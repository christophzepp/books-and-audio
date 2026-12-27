## Books & Audio 0.1.0-beta.28

* **Geänderte Podcast-Adressen** lassen sich anhand des persönlichen PinePods-Katalogs und einer eindeutigen Folgenkennung automatisch zuordnen. Das funktioniert auch bei mehreren aufeinanderfolgenden Wechseln.
* **Hörstände bleiben geschützt.** Eine fehlende Meldung an der neuen Adresse setzt keinen Fortschritt zurück. Bei abweichenden Fassungen bleibt die Übertragung auf den bestätigten Status beschränkt. Automatische Dateiprüfungen folgen dem Wartungszeitfenster.
* **Floppy** kann ausstehende Aktionen bei eindeutiger Übereinstimmung von PinePods und RSS über die neue Adresse erhalten. Widersprüche bleiben zur Prüfung offen.

Beide Automatiken sind optional und benötigen aktuelle Nachweise des Hosts. [Einrichtung und Grenzen](https://github.com/christophzepp/books-and-audio/blob/v0.1.0-beta.28/BETA28.md) · [Dockge](https://github.com/christophzepp/books-and-audio/blob/v0.1.0-beta.28/DOCKGE.md) · `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.28`.

## Books & Audio 0.1.0-beta.27

Unter **Podcasts** kannst du rPodder und MinusPod einrichten, die Verbindungen testen und das Abrufintervall festlegen.

* **rPodder** vergleicht neue Höraktionen mit PinePods. Der optionale beidseitige Abgleich beginnt mit einem Ausgangsstand. Bisherige Höraktionen werden nicht erneut als gehört importiert. Bei widersprüchlichen Änderungen bleibt die Folge zur Prüfung offen.
* **MinusPod** vergleicht die Proxy-Feeds von Audiobookshelf mit den Originalen in PinePods. Du entscheidest in einer Vorschau, welche Zuordnungen dazukommen. Bestehende Freigaben bleiben erhalten.
* **PinePods 0.9.2** prüft die gespeicherte Höraktion unabhängig von der Abrufzeit. Bereits bestätigte Abschlüsse werden beim Wiederanlauf erkannt. Für das erneute Anhören folgen Zurücksetzen und Teilfortschritt als zwei getrennt geprüfte Schritte.

Die Verbindungen sind optional. PinePods und Nextcloud können parallel weiterlaufen. [Einrichtung und Prüfungen](https://github.com/christophzepp/books-and-audio/blob/v0.1.0-beta.27/BETA27.md) · [Dockge](https://github.com/christophzepp/books-and-audio/blob/v0.1.0-beta.27/DOCKGE.md) · `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.27`.

## Books & Audio 0.1.0-beta.26

**Podcast-Proxy** · Wenn Audiobookshelf über Minuspod oder einen anderen Proxy lädt, kann Books & Audio den Podcast jetzt gezielt dem Originalfeed im persönlichen PinePods-Konto zuordnen. Die Feed-Adressen in den Apps und die Nextcloud-Verbindung bleiben unverändert.

Für jede Zuordnung prüft Books & Audio die Audiobookshelf-Bibliothek, die Podcast-ID und die genaue Proxy-Adresse. Die Prüfungen von Konto, Folge, Hörstand und Empfangsbestätigung bleiben bestehen.

Beim [Dockge-Update](https://github.com/christophzepp/books-and-audio/blob/v0.1.0-beta.26/DOCKGE.md) auf `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.26` ist die [Zuordnung auf dem Host](https://github.com/christophzepp/books-and-audio/blob/v0.1.0-beta.26/TRACKING.md#podcast-proxy) optional. Ohne Proxy bleibt die Konfiguration unverändert.

## Books & Audio 0.1.0-beta.25

**PinePods 0.9.2** kann parallel mit Books & Audio und Nextcloud synchronisieren. Books & Audio prüft den internen GPodder-Server und das aktive Nextcloud-Ziel desselben PinePods-Kontos. Floppy behält seinen bisherigen Importstand.

PinePods gleicht Änderungen mit Nextcloud in beide Richtungen ab. Für ältere Stände brauchst du zusätzlich eine unabhängige Sicherung.

Für das [Dockge-Update](https://github.com/christophzepp/books-and-audio/blob/v0.1.0-beta.25/DOCKGE.md) auf `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.25` die vorhandenen Verbindungen und Profile beibehalten. Der [Parallelbetrieb](https://github.com/christophzepp/books-and-audio/blob/v0.1.0-beta.25/TRACKING.md#parallelbetrieb-mit-nextcloud) benötigt keinen neuen Vollimport.

## Books & Audio 0.1.0-beta.24

Bei nachträglich geänderter Laufzeit prüft Books & Audio einen bereits bestätigten Abschluss anhand der damals gesendeten Sekunden. Dafür müssen Folge, Hörposition, Zeitpunkt und Empfangsbestätigung weiterhin übereinstimmen.

**Floppy-Lesebelege** können eine bereits zugestellte Folge auch bei abweichender Audio-Adresse über ihre eindeutige Kennung (GUID) im selben Feed bestätigen. Konto, Importposition, Hörzeitpunkt und Hörstand in Sekunden werden unabhängig geprüft. Bei Mehrdeutigkeit bleibt die Zustellung offen. Die Prüfung verändert weder Freigaben noch den Hörverlauf.

Nach dem [Dockge-Update](https://github.com/christophzepp/books-and-audio/blob/v0.1.0-beta.24/DOCKGE.md) auf `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.24` den [Floppy-Lesebeleg](https://github.com/christophzepp/books-and-audio/blob/v0.1.0-beta.24/TRACKING.md#floppy-lesebeleg) über den bestehenden Host-Helfer aktualisieren oder den nächsten geplanten Export abwarten. Alte Exporte bleiben lesbar. Ein erneuter Import ist nicht erforderlich.

## Books & Audio 0.1.0-beta.23

**Vor dem Umstieg** die bisherigen Volumes, Konfigurationen, Schlüssel und Datenbanken sichern und die Wiederherstellung prüfen. Bei getrennter Oberfläche und Synchronisation zuerst die [Migration in einen gemeinsamen Container](https://github.com/christophzepp/books-and-audio/blob/v0.1.0-beta.23/MIGRATION22.md) vorbereiten. Die [Dockge-Vorlage](https://github.com/christophzepp/books-and-audio/blob/v0.1.0-beta.23/compose.dockge.yaml) richtet eine neue Installation ein. Bereits eingerichtete Stacks behalten ihre eigenen Pfade, Netze und Konten.

### Drei Dienste in der Oberfläche

- **Floppy-Zustellungen** übernimmt auf Wunsch den GPodder-Dienst für PinePods. Die Vorschau zeigt die bisherige Importposition. Bei einem bestehenden Konto den letzten Stand weiterverwenden und keine neue Vergleichsbasis anlegen.
- **CardAndCalSyncer** verwaltet den privaten Aufgabenabgleich zwischen Nextcloud, OpenTodo und Vikunja. Kalender und Adressbücher haben eigene Konten, Richtungen und Zeitpläne. Für Änderungen gibt es eine Vorschau. Löschungen bei privaten Aufgaben erfordern eine gesonderte Freigabe.
- **LiveTV-HD** verwaltet die HD-Auswahl für Jellyfin, zeigt die eingelesenen Sender und prüft auf Wunsch einzelne Quellen. Die Senderdatei bleibt außerhalb des Images.

Die [optionale Compose-Ergänzung](https://github.com/christophzepp/books-and-audio/blob/v0.1.0-beta.23/compose.services26.yaml) und die [Übernahmeanleitung](https://github.com/christophzepp/books-and-audio/blob/v0.1.0-beta.23/DIENSTE26.md) beschreiben den Wechsel. Die Erweiterungen sind im Grundprofil ausgeschaltet. Pro Datenbestand darf nur ein Abgleich aktiv sein. Die alten Dienste erst nach gesicherter Übernahme und erfolgreichem Funktionstest entfernen.

### Weitere Änderungen seit Beta 22

Die Musikverwaltung führt die Prüfung von Eingängen, Metadaten, Zuordnungen und Qualitätsprofilen mit der Behandlung fehlgeschlagener Importe zusammen. Neue Verwaltungsfunktionen ergänzen Wartung, Sicherung und Wiederherstellung. KI-Berechtigungen lassen sich pro Aufgabe einschränken. Die [Funktionsübersicht](https://github.com/christophzepp/books-and-audio/blob/v0.1.0-beta.23/INTEGRATION25.md) beschreibt den Stand der neun integrierten Projekte und die verbleibenden Unterschiede.

### Installation

Das Image `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.23` unterstützt Linux auf AMD64 und ARM64. Für Folgeupdates über Dockge gibt es den Tag `beta`. `tracking-beta` und `compose.tracking.yaml` sind für eine getrennte Tracking-Installation bestimmt. Die [Dockge-Anleitung](https://github.com/christophzepp/books-and-audio/blob/v0.1.0-beta.23/DOCKGE.md) beschreibt die Einrichtung.

## 0.1.0-beta.22 – Hörspielreihen, Musikimporte, Wartung und KI

**Vor dem Upgrade von Beta 21 die [Migrationsanleitung](https://github.com/christophzepp/books-and-audio/blob/v0.1.0-beta.22/MIGRATION22.md) lesen.** Die Dockge-Vorlage vereint Oberfläche, Synchronisation und neue Module in einem Container. Alle Prozesse teilen sich die eingebundenen Netze, Verzeichnisse und standardmäßig 1 GiB RAM. Vorher sichern und Wiederherstellung prüfen. Bestehende individuelle Compose-Dateien brauchen eine eigene Migration.

- **Hörspiele** nach Reihen und optionalen Staffeln ordnen. Ausnahmen lassen sich als Regeln speichern. Änderungen am Altbestand brauchen eine bestätigte Vorschau. Restdateien werden zur Prüfung angezeigt.
- **Musik** über Lidarr und zusätzliche Eingänge prüfen. Nach einem bestätigten Testimport kann die Automatik Lücken schließen und Qualitätsverbesserungen derselben Ausgabe übernehmen. Tags, Cover, optionale Audiobearbeitung, Playlists und kontrollierte Ersatzsuche nutzen eigene Prüfungen.
- **Wartung** mit Zeitfenstern, Ressourcensperren, Abhängigkeiten und Berichten. Der Nachtlauf startet im Vergleichsmodus. Für die automatisierten Medienarbeiten sind aktuelle Belege der [Hostbrücke](https://github.com/christophzepp/books-and-audio/blob/v0.1.0-beta.22/HOST22.md) nötig.
- **KI** je Aufgabe mit eigenem Modell, Kostenlimit und vorab zugelassenen Ersatzanbietern. MCP ist anfangs ausgeschaltet. Ungeklärte Vorgänge bleiben zur Prüfung stehen.
- **Einschränkungen** betreffen den Zugriff auf Dienstschnittstellen und die Berechtigungen der jeweiligen Installation. Spotify- und YouTube-Kennungen können eigene, autorisierte Originaldateien zuordnen. Cleanuparr führt über diesen Adapter nur globale Testläufe aus. Zugangsdaten und private Serverkonfigurationen sind nicht enthalten.

[Funktionszuordnung und Tests](https://github.com/christophzepp/books-and-audio/blob/v0.1.0-beta.22/BETA22.md) · [Dockge](https://github.com/christophzepp/books-and-audio/blob/v0.1.0-beta.22/DOCKGE.md) · [gPodder-Relay](https://github.com/christophzepp/books-and-audio/blob/v0.1.0-beta.22/TRACKING.md)

Das Docker-Image `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.22` ist für Linux auf AMD64 und ARM64 vorgesehen. Für fortlaufende Updates dienen die Tags `beta` und `tracking-beta`. Die Datei `compose.yaml` enthält den Hauptdienst. Die Datei `compose.tracking.yaml` ist für den separaten Trackingdienst bestimmt.

## 0.1.0-beta.21 – Weniger Speicherbedarf beim Podcast-Abgleich

Der Worker prüft PinePods-Kataloge seitenweise und behält die ausführlichen Daten der zugeordneten Folgen. Auch doppelte und fehlende Audio-Adressen werden weiterhin im gesamten Feed erkannt. Nach jedem Buch- und Podcastdurchlauf gibt der Worker die dafür angelegten Zwischenspeicher frei. Der Docker-Healthcheck liest den letzten Status mit der Python-Standardbibliothek. Bestehende Installationen können ihre bisherigen Healthcheck-Befehle weiterverwenden.

## 0.1.0-beta.20 – Geänderte Podcast-Adressen und regelmäßige Wiederherstellungsproben

- Unter **Floppy-Zustellungen** lässt sich eine geänderte Audio-Adresse für eine einzelne, nachgewiesene Folge prüfen und freigeben. Die nächste inkrementelle gPodder-Abfrage kann den schon gespeicherten Hörstand zustellen.
- Unter **Zeitpläne** lassen sich regelmäßige Wiederherstellungsproben einrichten. Die Probe liest eine abgeschlossene Sicherung von Hauptdienst und Trackingdienst in einer isolierten Umgebung. Fehler können über ntfy gemeldet werden.

## 0.1.0-beta.19 – Folgentitel bei offenen Zustellungen

Die Liste offener Floppy-Zustellungen zeigt Titel und Podcastnamen aus dem aktuellen PinePods-Bestand. Fehlt dort eine Angabe, übernimmt die Anzeige den Wert aus dem ursprünglichen Hörereignis.

## 0.1.0-beta.18 – Offene Zustellungen und Wiederherstellungsprobe

- Die Podcastansicht bündelt offene Floppy-Zustellungen. Zu jeder betroffenen Folge lassen sich der letzte Versuch, der Grund und der nächste mögliche Schritt nachsehen. Die optionale Benachrichtigung berücksichtigt tatsächliche Floppy-Abrufe.
- Das gPodder-Relay merkt offene Hörereignisse in SQLite vor. Bereits bestätigte Ereignisse bleiben im Verlauf und werden bei der Auswahl für den nächsten Abruf übersprungen. Ein ausstehendes Abrufpaket bleibt bis zu seiner Bestätigung wiederholbar.
- Eine isolierte Wiederherstellungsprobe prüft die Sicherungen von Hauptdienst und Relay. Sie kontrolliert unter anderem Verbindungsprofile, Schlüssel, gespeicherte Freigaben und Fortschritte sowie den letzten bestätigten gPodder-Abruf. Ein Prüfbericht kann in der Übersicht angezeigt werden.

## 0.1.0-beta.17 – Zustellung an Floppy und Anfangsstände

- In der Podcastliste zeigt die Zustellhistorie den zuletzt beobachteten PinePods-Stand und den letzten Übergabeschritt an Floppy. Die Suche umfasst auch Folgen ohne lokalen Download.
- Ein optionaler, kontogebundener Leseabgleich kann den passenden Hörvorgang in Floppy bestätigen. Die GUI nennt den Zeitpunkt der Prüfung. Alte Importstände bleiben beim Update erhalten.
- Bei abweichenden ersten Buch- oder Hörbuchpositionen zeigt die GUI die Werte der beteiligten Dienste und die Übertragungsrichtung. Der Worker liest die Stände vor der Übernahme erneut. Wer zwischenzeitlich weiterliest, erhält eine neue Vorschau.

## 0.1.0-beta.16 – Medienzugriffe und Bibliothekspflege

- Der Worker merkt sich unveränderte strukturelle Zuordnungskonflikte. Auch der Hörspiel-Organizer stellt wiederkehrende Listenarr-Zielkonflikte zurück. Geänderte Katalogdaten, eine manuelle Prüfung und das Wartungsfenster ermöglichen den nächsten Versuch.
- Der gPodder-Abgleich führt den letzten Abrufstand auf dem Zustandsvolume. Er berücksichtigt überlappende Zeitstempel und verspätete Aktionen. Der Trackingdienst für Floppy behält seinen eigenen Importstand.
- Die neue Seite **Medienzugriffe** zeigt Prüfungen nach Zeitpunkt, Titel und Anlass sowie API-Beobachtungen. Hinzu kommen wahlweise passive Linux-Messwerte für ausgewählte Medienfestplatten und importierte Messungen des Serverwächters. Beide Quellen werden getrennt dargestellt.
- Fehlende Bücher und Hörbücher lassen sich nach einer Vorschau gezielt aus dem aktiven Abgleich nehmen. Die Erkennung neuer Titel bleibt aktiv.

## 0.1.0-beta.15 – Hörspielimporte auf mergerfs

Der Hörspiel-Organizer unterstützt Medienpools, auf denen Hardlinks funktionieren und der exklusive Verzeichniswechsel mit `EINVAL` scheitert. Vor der Freigabe einer Folge prüft er die beteiligten Dateien. Bereits belegte Ziele mit abweichendem Inhalt führen zu einem Konflikt.

Docker-Image für AMD64 und ARM64 `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.15`. [Betrieb und Importwege](SERIES.md)

## 0.1.0-beta.14 – Podcast-Dateiprüfungen ab 22 Uhr und Hörspielserien

- Automatische Dateiprüfungen für PinePods landen pro betroffener Folge in der SQLite-Datenbank des Workers auf der SSD. Das voreingestellte Wartungsfenster läuft von 22 bis 0 Uhr in Europe/Berlin. Pro Durchlauf können bis zu drei Folgen geprüft werden. Ein Neustart erhält die Vormerkungen und die bereits in diesem Fenster begonnenen Prüfungen.
- Bestätigte Bücher, Hörbücher und Podcastfolgen behalten ihren bisherigen Abfragetakt. Vor einer Fortschrittsübertragung liest der Dienst die aktuellen Stände der Teilnehmer erneut. Eine vorgemerkte Prüfung speichert keinen zu übertragenden Hörstand.
- Für eine festgelegte BookOrbit-Instanz kann der Hostprüfer offizielle Container-Updates anhand von Registry, Compose-Zuordnung und Datenmount erkennen. Der Worker prüft das Konto und die Bibliothekswurzeln über die API.
- Bei einer freigegebenen BookOrbit-Instanz zeigt **Verbindungen → BookOrbit-Konto und Bibliotheken** das bisherige und das geprüfte neue Konto samt Bibliothekspfaden an. Der Wechsel erfordert die ausdrückliche Freigabe der geprüften Auswahl. Die Buchzustände werden je Konto und Bibliotheksauswahl getrennt geführt.
- Die Seite **Zeitpläne** bündelt die Einstellungen für den Fortschrittsabgleich, die Bucherkennung, die Dateiprüfungen und das Intervall der Hörspieleinsortierung. Sie zeigt die Anzahl der vorgemerkten Podcastfolgen und den letzten Lauf des Einsortierers.
- Der zusätzliche Dienst `series-organizer` sortiert abgeschlossene Hörspielimporte nach Serie und Folge. Die Medien bleiben für den Fortschritts-Worker lesbar. Der Einsortierer erhält eigene Schreibrechte für die Hörspielablage. Die Einrichtung und die unterstützten Importwege stehen in der [Hörspiel-Anleitung](SERIES.md).

Docker-Image für AMD64 und ARM64 `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.14`. Für laufende Dockge-Updates dient weiterhin der Tag `beta`. [Einrichtung in Dockge](DOCKGE.md#hörspielserien-einsortieren)

## 0.1.0-beta.13 – Unveränderte Importfehler ruhen lassen

- Stabile EPUB-Ausgaben, deren Inhalt nicht automatisch übernommen werden kann, erhalten einen dauerhaften negativen Nachweis auf der NVMe. Unveränderte Ausgaben werden nicht regelmäßig erneut geöffnet. Aktuelle Konto-, Mount- und API-Dateiidentitäten bleiben Voraussetzung; geänderte Quellen entwerten gezielt ihren Nachweis.
- Unter **Bücher → Offene E-Book-Importe** lassen sich Fehler einsehen und einzelne Dateien oder alle offenen Importe ausdrücklich erneut prüfen. Eine Einzelprüfung behält die Nachweise, Wartezeiten und Hinweise anderer Kandidaten bei. Bestehende Zuordnungen, Fortschritte und Freigaben bleiben erhalten.
- Vorübergehende Importausfälle verwenden eine über Neustarts erhaltene, exponentiell wachsende Wiederholungswartezeit: standardmäßig 300 bis 86.400 Sekunden. Anfang und Obergrenze sind konfigurierbar; eine dauerhafte Inhaltsablehnung wird nur bei geänderter Quelle oder einer ausdrücklichen Prüfung wiederholt.
- Buchzuordnungen werden für erste Beobachtungen einmal je Durchlauf validiert und indiziert. Tatsächliche Übertragungen und Journalwiederaufnahme prüfen weiterhin aktuelle Originalzuordnungen, Pausen, Freigaben und Fortschritte. Gleichzeitige Änderungen bleiben durch den aktuellen Vergleich vor Schreibvorgängen geschützt.
- Podcastübertragungen entwerten die Beobachtungen der betroffenen Folge und Teilnehmer, statt unabhängige Kataloge erneut zu laden. Interne Indizes vermeiden zusätzliche vollständige Katalogkopien. Die benötigten API-Abfragen hängen weiterhin von Serien, Seiten und tatsächlichen Änderungen ab; frische Schreibprüfungen und Rücklesen bleiben erhalten.
- Die begrenzten NVMe-Caches verwalten neue Einträge mit inkrementeller Größen- und Verdrängungsverwaltung unter einer gemeinsamen Verzeichnissperre. Normale Schreibvorgänge benötigen keinen erneuten vollständigen Cache-Verzeichnisdurchlauf. Nach Neustarts oder erkannten externen Verzeichnisänderungen wird die Verwaltung neu aufgebaut; die Prüfung einzelner Nachweise bleibt erhalten.
- Es werden keine neuen regelmäßigen Medienvollprüfungen eingeführt. Ein Dateiaustausch außerhalb der Mediendienste bei unveränderten API-Metadaten bleibt bis zu einer ausdrücklichen oder bereits konfigurierten optionalen Integritätsprüfung unbemerkt.

Docker: `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.13` oder `beta`, für Linux AMD64 und ARM64. Verbindungen, Freigaben, Hörstände und Dockge-Mounts bleiben kompatibel. [Einstellungen und Grenzen](BETRIEB.md#importprüfungen-und-größere-bestände-ab-beta-13).

## 0.1.0-beta.12 – Fortschritte übertragen, Mediennachweise behalten

- Reine Hör- und Lesestandsänderungen verwenden dauerhaft bestätigte NVMe-Nachweise: keine erneute lokale Dateiprüfung, EPUB-Inhaltslesung oder Audio-Laufzeitmessung allein wegen einer Fortschrittsübertragung. Dies gilt für Podcasts, E-Books und native Hörbuch-/Mitlese-Ausgaben.
- Aktuelle Konto-, Quellen-, API-Dateiversions-, Mount- und Fortschrittsprüfungen bleiben vor und nach Schreibvorgängen erhalten. Der ursprüngliche physische Prüfzeitpunkt wird durch Cachetreffer und neue API-Beobachtungen nicht erneuert.
- Fehlende Nachweise werden vor neuen Übertragungen gezielt aufgebaut. Bei offenen Journalen wird ohne passenden Nachweis angehalten; es gibt keinen physischen Fallback und keinen ungeprüften Wiederholungsversuch. Ausdrückliche Dateiprüfungen lesen weiterhin die Originaldatei und entwerten bekannte fehlerhafte Nachweise.
- EPUB-Indizes bleiben standardmäßig bis 1 GiB und 4.096 Einträge auf der NVMe erhalten, statt nach 64 Einträgen verdrängt zu werden. Beide Grenzen sind konfigurierbar; der RAM-Cache bleibt klein. Ein Test hält 1.000 Indizes über einen Neustart ohne Medienlesung verfügbar.
- Ein außerhalb der Mediendienste vorgenommener Dateiaustausch ohne API-Metadatenänderung wird erst bei einer ausdrücklichen oder optional zeitgesteuerten Integritätsprüfung erkannt. Fortschrittsübertragungen suchen nicht mehr nach solchen versteckten Inhaltsänderungen.
- Regressionen prüfen tatsächliche Transfers in beide Richtungen, Abschließen, Zurücksetzen, Neustarts und Journalwiederaufnahme bei verbotenem Medienzugriff sowie fortbestehende Konflikt- und Identitätskontrollen.

Docker: `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.12` oder `beta`, für Linux AMD64 und ARM64. Verbindungen, Freigaben, Hörstände und Dockge-Mounts bleiben kompatibel. [Betrieb und Grenzen](BETRIEB.md#fortschrittsübertragungen-ab-beta-12).

## 0.1.0-beta.11 – Dauerhafte Nachweise und Sammelabfragen

- Bestätigte Podcast-Dateizuordnungen und Medienordner werden dauerhaft im privaten Zustandsverzeichnis gespeichert. Unveränderte Nachweise verfallen nicht nach 15 Minuten und bleiben bei einem Containerneustart erhalten. Das Zustandsverzeichnis gehört auf die NVMe/SSD.
- Nur geänderte Folgen, relevante Konten, Quellen oder Mounts entwerten ihre Nachweise. Eine neue Folge, eine Titeländerung oder eine Änderung eines anderen Medientyps führt nicht mehr zur erneuten Prüfung des gesamten Bestands.
- E-Books und native Hörbuch-/Mitlese-Ausgaben verwenden ebenfalls dauerhafte, gezielt gebundene Prüfnachweise. Unveränderte Ausgaben benötigen keine erneute EPUB-Inhaltslesung, Hashberechnung oder BookOrbit-Dateiübertragung.
- Beobachtungen bündeln Audiobookshelf-Folgen, persönliche Fortschritte, PinePods-Kataloge und GPodder-Aktionen sowie Jellyfin-Bestände pro Durchlauf. Getestet mit 1.000 Folgen: zwei ABS-Anfragen, zehn PinePods-Anfragen inklusive Paginierung und eine Jellyfin-Bestandsabfrage. Unerwartete PinePods-Metadatenformate verwenden weiterhin einzelne geprüfte Abfragen.
- Wiederverwendete Nachweise sind historische Beobachtungen. Tatsächliche Übertragungen, offene Journale, neue Zuordnungen und explizite Prüfungen verwenden aktuelle Originalprüfungen. Hörstände, Freigaben und Identitätsregeln werden nicht durch Cacheeinträge ersetzt.
- Der Cache ist begrenzt; fehlende oder beschädigte Einträge werden gezielt neu aufgebaut. Neue Zähler zeigen dauerhafte Treffer und gebündelte API-Abfragen. Dateien, die außerhalb der Mediendienste verändert werden, bleiben ohne API-Änderung bis zur tatsächlichen Verwendung oder einer manuellen/optional zeitgesteuerten Prüfung unbemerkt.

Docker: `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.11` oder `beta`, für Linux AMD64 und ARM64. Bestehende Verbindungen, Freigaben, Hörstände und Dockge-Mounts bleiben kompatibel. [Betrieb und Messung](BETRIEB.md#dauerhafte-mediennachweise-ab-beta-11).

## 0.1.0-beta.10 – Weniger Podcast-Dateiprüfungen

- Bereits geprüfte lokale Podcast-Dateizuordnungen werden bei unveränderten API-, Konto- und Mountidentitäten im Arbeitsspeicher wiederverwendet. Die Gültigkeit endet spätestens nach 15 Minuten und wird durch Cachetreffer nicht verlängert.
- Der Cache umfasst automatisch erkannte Audiofassungen, bestätigte manuelle Zuordnungen und persönliche Feed-Routen. Er erzeugt keine neue Laufzeitmessung und verändert keine gespeicherten Freigaben oder Hörstände.
- Geänderte Quellmetadaten, Konten oder Mountgenerationen, ein Neustart, fehlende Identitätsnachweise und zurückspringende Uhren erzwingen eine erneute lokale Prüfung. Vor tatsächlichen Statusänderungen und beim Wiederaufnehmen offener Übertragungen wird der Cache umgangen.
- Zusätzliche RAM-Zähler unterscheiden direkte Podcast-Dateiprüfungen von Cachetreffern. Sie messen Programmoperationen, keine physischen Festplattenzugriffe.
- 1.431 Tests bestanden, einschließlich 100 unveränderter Beobachtungen ohne Pfadauflösung, Dateiattributabfrage oder Dateiöffnung, fester Ablaufzeit und Schutz vor Dateiaustausch während einer Prüfung.

Docker: `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.10` oder `beta`, für Linux AMD64 und ARM64. Bestehende Verbindungen, Freigaben, Hörstände und Dockge-Mounts bleiben kompatibel. Der separate Floppy-Trackingdienst benötigt für diese Optimierung kein Update.

## 0.1.0-beta.9 – Weniger Zugriffe auf Medienplatten

- Unveränderte, bestätigte E-Book-Stände werden zuerst über die aktuellen API- und Mountidentitäten verglichen. Ohne Änderungen entfallen Dateiöffnung, vollständiges Hashing und Indexaufbau; offene Übertragungsjournale und echte Änderungen werden weiterhin geprüft.
- EPUB-Positionsindizes werden als geprüfte, versionsgebundene JSON-Daten unter `state/ebook-index-cache` wiederverwendet, auch nach Containerneustarts. Der Cache ist begrenzt und ersetzt keine aktuelle Prüfung der Originaldatei vor einer Übertragung.
- Medienordner teilen einen Prüfstand mit standardmäßig 15 Minuten Gültigkeit. GUI-Aktualisierungen führen keine eigenen Ordnerdurchläufe mehr aus. Mount- und relevante Konfigurationsänderungen entwerten den Prüfstand; tatsächliche E-Book-Dateioperationen und manuelle Medienprüfungen kontrollieren die betroffenen Pfade erneut.
- Neue EPUB-Dateien werden erst nach stabiler Metadatenbeobachtung vollständig gelesen. Gültige negative Podcast-Wartefristen werden vor lokalen Pfadprüfungen ausgewertet; positive Bereitschaft und fällige Messungen behalten ihre bisherigen Prüfungen.
- Unveränderte GUI-Snapshots werden nicht ständig neu geschrieben. Der Lebensnachweis bleibt höchstens 60 Sekunden alt; dauerhafte Übertragungsjournale und die 150-Sekunden-Grenze für Deploymentnachweise bleiben erhalten.
- Zusätzliche Integritätsprüfungen mit optionalem UTC-Zeitfenster und Speichergrenzen sind unter `io_policy` konfigurierbar. RAM-Zähler zeigen Inhaltslesungen, Indexaufbauten, Cachetreffer und übersprungene Prüfungen. [Einrichtung und Messung](BETRIEB.md#medienzugriffe-ab-beta-9).
- 1.413 Tests bestanden, darunter 100 unveränderte Abgleiche ohne zusätzliche Inhaltslesungen oder Indexaufbauten sowie Änderungen während Übertragungen, Mountwechsel, beschädigte Caches und umgeleitete Pfade.

Docker: `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.9` oder `beta`, für Linux AMD64 und ARM64. Bestehende Verbindungen, Freigaben und Fortschritte bleiben erhalten. Ein separater Tracking-Stack muss für diese Optimierung nicht neu erstellt werden.

## 0.1.0-beta.8 – Statusfreigaben während des Weiterhörens

- Eine bestätigte Freigabe des PinePods-Status „angefangen“ bleibt vor der Planerstellung bei reiner PinePods-Sekundenbewegung und deren abgeleiteten Revisionen verwendbar. Die Statuswerte aller Teilnehmer und sämtliche übrigen Rohdaten müssen unverändert sein. Der bisherige Vergleich konnte eine Freigabe direkt nach dem Weiterhören erneut sperren.
- Die Zuordnung zu Medien und Konten sowie die bestätigte Laufzeitversion bleiben gebunden. Zurücksetzen, Abschließen und verschwundene Hörstände werden weiterhin erkannt. Die strikten Prüfungen bei bereits geplanten Übertragungen und deren Rücklesekontrolle bleiben erhalten.
- Bestehende Freigaben bleiben nur verwendbar, wenn ihr ursprünglicher Prüfnachweis noch zu den gespeicherten Ausgangsdaten passt. Es werden keine alten Fortschritte neu importiert und keine Sekunden zwischen verschiedenen Audiofassungen umgerechnet.

Docker: `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.8` oder `beta`, für Linux AMD64 und ARM64. Das Update betrifft den Hauptdienst; der getrennte Trackingdienst kann auf Beta7 weiterlaufen. Bestehende Verbindungen, Freigaben und Fortschritte bleiben erhalten.

## 0.1.0-beta.7 – PinePods als zuverlässigere Quelle für Floppy

- Der optionale Trackingdienst kann den nativen, kontogebundenen PinePods-Abschlussstatus und Hörfortschritt lesen. Damit erreichen auch Änderungen aus der originalen PinePods-Oberfläche den Import, wenn PinePods dafür keinen GPodder-Aktionseintrag erzeugt. Die geprüfte native Schnittstelle ist PinePods 0.9.0.
- Die erste vollständige native Bestandsaufnahme erzeugt keine Hörvorgänge aus der bisherigen Bibliothek. Bestehende Installationen behalten ihren Importstand und können einzeln geprüfte, bisher fehlende Folgen einmalig über `recovery_ids` übernehmen. Es gibt keinen pauschalen Wiederimport der Historie.
- Spätere Änderungen werden dauerhaft gespeichert und bis zur Importbestätigung erneut angeboten. Ein neuer alter Katalog erzeugt allein keine Hörvorgänge. Bestätigte eigene Sync-Aktionen werden nicht als zweite Quelle gezählt; eine echte Änderung des nativen PinePods-Hörstands bleibt übertragbar.
- Vor der Übergabe prüft der Dienst die genaue RSS-Folgenidentität. Nicht eindeutig auflösbare Ereignisse bleiben zur späteren Prüfung erhalten, statt ungeprüfte Ersatz-Metadaten an Floppy zu schicken. Der authentifizierte, lesende Endpunkt `/status` trennt Quellprüfung, offene Ereignisse und Transportbestätigung; er ersetzt keine Kontrolle der gespeicherten Floppy-Historie.
- Originale PinePods-, Audiobookshelf- und Floppy-Versionen bleiben verwendbar. Floppy bleibt eine Hörhistorie: Das Zurücksetzen einer Folge in PinePods löscht keinen früheren Floppy-Hörvorgang.
- Der separate Docker-Tag `tracking-beta` und die zusätzliche Release-Datei `compose.tracking.yaml` erlauben Updates des Tracking-Stacks über Dockge. Die bisherigen Verbindungen, Freigaben und Fortschritte des Hauptdienstes bleiben kompatibel. Für diese Tracking-Änderung muss ein laufender Hauptdienst auf Beta6 nicht neu erstellt werden.

Docker: `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.7`, für Linux AMD64 und ARM64. Laufende Updates: `beta` für den Hauptdienst und `tracking-beta` für den optionalen Trackingdienst. Native Prüfung und Migration müssen gemäß [TRACKING.md](TRACKING.md) ausdrücklich eingerichtet werden; bestehende Konfigurationen ohne `native_source` bleiben im bisherigen Aktionsmodus.

## 0.1.0-beta.6 – Zuverlässigere Prüfungen und Wiederaufnahme

- Bei reinen BookOrbit-Metadatenrevisionen wird nach Prüfung der Medienidentität auch die Jellyfin-Vergleichsbasis aktualisiert. Bereits veraltete Basen benötigen einen passenden historischen Revisionsnachweis. Hörstände bleiben erhalten; geänderte Medien und offene Übertragungen werden weiterhin geschützt.
- Unabhängige Container- und Ordnerprüfungen laufen parallel. Ein interner Lauf-Lock und atomare Veröffentlichung verhindern Kollisionen überlappender Prüfungen. Der ursprüngliche Prüfzeitpunkt und die Gültigkeitsdauer bleiben unverändert; abgelaufene Nachweise geben keinen Abgleich frei.
- Die GUI ermöglicht eine gezielte erneute Prüfung zuvor freigegebener Podcast-Statuszuordnungen nach einer Identitätsänderung. Vorschau und verbleibende Sperren werden vor einer möglichen Freigabe angezeigt.
- Bei fehlender Serververbindung erscheint eine verständliche Meldung mit Hinweisen auf Serveradresse und Netzwerkverbindung statt „Load failed“.

Docker: `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.6` oder `beta`, für Linux AMD64 und ARM64. Bestehende Dockge-Stacks, Verbindungen, Freigaben und Fortschritte bleiben kompatibel.

## 0.1.0-beta.5 – Automatische Wiederaufnahme beim Podcast-Abgleich

- Bereits bestätigte Feed-Wechsel gelten auch für neue Folgen mit exakt passender Audio-Adresse im selben persönlichen PinePods-Abonnement. Original-Apps und Abonnements werden nicht verändert.
- Bestehende Hörereignisse unter früheren Adressen, unterschiedliche Ausgaben und doppelte Zuordnungen werden ausdrücklich berücksichtigt. Es gibt keine Zuordnung allein anhand des Titels.
- Gültige Laufzeitmessungen gehen durch spätere Wiederholungsversuche oder Wartezeiten nicht mehr verloren. Statusübertragungen benötigen weiterhin einen frischen Nachweis.
- Vollständige Audioprüfungen erhalten einen begrenzten Abstand von 15 Minuten statt einer pauschalen 24-Stunden-Sperre. Bereits gespeicherte Tagespausen werden automatisch korrigiert.
- 15 neue Regressionstests prüfen Feed-Wechsel, fremde Konten, alte Hörereignisse, doppelte Zuordnungen und erhaltene Messnachweise.

Docker: `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.5`, für Linux AMD64 und ARM64. Bestehende Dockge-Stacks und gespeicherte Fortschritte bleiben kompatibel.
