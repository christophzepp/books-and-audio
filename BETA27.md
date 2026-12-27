# rPodder und MinusPod einrichten

Der [gemeinsame Dockge-Stack](DOCKGE.md) bietet unter **Podcasts** zwei getrennte Verbindungen. Die Einstellungen liegen verschlüsselt im bestehenden Steuerverzeichnis. Für die Wiederherstellung werden der zugehörige Schlüssel und der Zustand einschließlich der Verbindungsdaten benötigt. Rufe die Verwaltung zum Eintragen von Passwörtern über eine geschützte Verbindung auf.

## rPodder

1. Öffne **rPodder → Verbindung einrichten**. Trage die Serveradresse ohne API-Pfad, den Benutzernamen und das Passwort des persönlichen rPodder-Kontos ein.
2. Prüfe die Verbindung. Zum Vergleichen genügt der Lesemodus. Wenn du Änderungen in beide Richtungen übertragen möchtest, aktiviere das Kontrollkästchen und bestätige beim Speichern.
3. Der nächste reguläre Podcast-Lauf ermittelt den Ausgangsstand. Erst danach lösen Änderungen Übertragungen aus. Für neue Abos wird ebenfalls ein Ausgangsstand erfasst. Der erste Schreibvorgang kann in rPodder das Gerät `books-audio` anlegen.

Books & Audio vergleicht gemeinsam abonnierte RSS-Feeds über die exakten Feed- und Audiodateiadressen. Die Hauptquelle PinePods bleibt mit dem eigenen GPodder-Server und auf Wunsch Nextcloud verbunden. Auch Hörstände außerhalb der lokalen Download-Auswahl lassen sich über die beiden APIs abgleichen. Der reguläre Podcast-Lauf muss mindestens eine zugeordnete Folge melden. Die Dateien werden für diesen Vergleich nicht geöffnet.

Beim ersten Durchlauf oder nach Neuaktivierung wird kein alter Hörverlauf überspielt. Der Vergleich nutzt danach den Serverzeitpunkt von rPodder, erkennt wiederholte Antworten und prüft auf beiden Seiten den aktuellen Hörstand. Die Erfassung der PinePods-Hörstände erfolgt seitenweise. Unklare Änderungen, gesperrte Folgen und abweichende Laufzeiten bleiben zur Prüfung offen. Ein explizites Zurücksetzen kann übertragen werden. Fehlt ein Eintrag, wird daraus kein Zurücksetzen abgeleitet. Pro Prüfung werden bis zu acht Rückfragen zu geänderten Folgen samt etwaigen Schreibvorgängen bearbeitet. Bei unklarer Antwort prüft der nächste Lauf den tatsächlichen Stand, ohne dieselbe Änderung blind erneut zu senden.

## MinusPod

1. Erstelle in MinusPod unter **Einstellungen → Daten und Sicherheit → Sicherheit** einen eigenen API-Token für Books & Audio. Halte ihn privat.
2. Trage in Books & Audio unter **MinusPod** die Adresse der API-Instanz, die öffentliche Basisadresse für RSS ohne Feednamen oder Schlüssel und den Token ein. Prüfe und speichere die Verbindung.
3. Öffne die Vorschau. Prüfe die Podcastnamen und die Anbieter der Originalfeeds, wähle die passenden Einträge aus und bestätige sie. Die Vorschau gilt zehn Minuten. Beim Bestätigen liest Books & Audio den aktuellen Stand erneut.

Ein Vorschlag setzt die vollständige Feedadresse aus Audiobookshelf und genau einen passenden Originalfeed im persönlichen PinePods-Konto voraus. Frühere Zuordnungen auf dem Host haben Vorrang. Die Adressen der Apps bleiben unverändert. Books & Audio kann für MinusPod nur die Erreichbarkeit und Feedliste abfragen. Die Wiedergabe und die Verarbeitung der Episoden bleiben in den bestehenden Apps.

## Intervall und Pause

Standardmäßig wird alle 900 Sekunden geprüft. Das Intervall lässt sich pro Verbindung zwischen 300 und 86.400 Sekunden einstellen. Die Prüfung beginnt im nächsten fälligen Podcast-Lauf. Die globale Pause stoppt den automatischen Abgleich beider Verbindungen. Das Abschalten einer einzelnen Verbindung löscht keine Medien, Abos oder freigegebenen Feed-Zuordnungen.
