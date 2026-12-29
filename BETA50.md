# Books & Audio 0.1.0-beta.50

Dieses Paket bündelt die fünf Entwicklungsstufen. Es lässt sich direkt aus dem Quellordner bauen. Frühere Betas müssen nicht nacheinander installiert werden.

| Stufe | Bereich | Einstieg |
| --- | --- | --- |
| [46](BETA46.md) | Musikprüfung, erneute Zuordnung und KI-Kosten | Musik sowie KI → Verbrauch und Fehler |
| [47](BETA47.md) | Bibliothekspflege und Katalogabgleich | Musik |
| [48](BETA48.md) | Gemeinsamer Medienindex auf dem Zustandsvolume | Musik |
| [49](BETA49.md) | Offene Vorgänge und Sammelfreigabe | Handlungsbedarf |
| [50](Sicherheit50.md) | Schutz, Papierkorb und Rücknahmen | Musik sowie Handlungsbedarf |

## Umstieg

Den vorhandenen Stack mit seinen Einstellungen, Schlüsseldateien und Zustandsvolumes sichern. Bei einem bestehenden Stack alle Mounts, Benutzernummern, Netzwerke und Portzuordnungen beibehalten. Das Beispiel für eine Neuinstallation ersetzt keine bestehende Compose-Datei. Der Medienindex liegt unter dem bisherigen Zustandsordner im Verzeichnis `media48/`. Die Datenbanksicherung nimmt ihn automatisch auf. Die Sicherung der Datenbanken enthält weder Mediendateien noch Arbeitskopien. Rücknahmekopien und Papierkorb separat schützen.

Neue externe KI-Aufgaben, die Pflege bestehender Titel und das Entfernen von Downloads benötigen ihre vorgesehenen Freigaben. Der Umstieg erteilt keine zusätzlichen Rechte. Die Musikquelle und die Bibliothek bleiben für die Analyse schreibgeschützt. Für Eingriffe gibt es getrennte, optionale Einbindungen. Nur für die Archivprüfung wird das gewünschte Archiv unter `/music-archive:ro` benötigt.

## Automatischer Schutz

- Der Musik-Worker vergleicht beim Start die Programmdateien mit dem beim Build erzeugten Verzeichnis. Er überprüft seinen Zustandsspeicher, das lokale SQLite-Modul oder die PostgreSQL-Verbindung und bei aktivem Musikprofil die erforderlichen Einbindungen. Diese Prüfung öffnet keine Musikdateien. Die erste erfolgreiche Prüfung merkt sich die Einbindungen. Eine neue Docker-Mount-ID allein ist unkritisch. Bei geänderter Gerätekennung oder anderem Quellordner bleibt die Automatik bis zur ausdrücklichen Bestätigung in „Handlungsbedarf“ gesperrt. Eine erfolglose Prüfung wird nach fünf Minuten wiederholt. „Handlungsbedarf“ erlaubt eine sofortige Wiederholung.
- Vor der Übergabe prüft der Worker im freigegebenen Medienfenster die Einbindung der Bibliothek. Eine erstmals leere Sammlung kann befüllt werden. Wird eine zuvor belegte Bibliothek plötzlich leer angezeigt, bleibt die Übergabe gesperrt. Vor einer erneuten Prüfung den Mount kontrollieren.
- Eine unterbrochene, eindeutig ungesendete Standardvorbereitung kann einmal vollständig neu geprüft werden. Der Worker gibt lediglich seine nachgewiesenen, unveränderten Arbeitskopien frei. Offene Sendungen werden mit Lidarr abgeglichen. Nicht bestätigte Übertragungen, geänderte Kopien und Sonderaufträge bleiben zur Klärung stehen.
- Bei fünf unterschiedlichen Aufträgen mit Wiederholungsfehler, Quarantäne oder ungeklärtem Ausgang innerhalb einer Stunde ohne dazwischen bestätigten Import pausiert die Automatik. Laufende Bestätigungen werden weiter abgeglichen. Nach Behebung der Ursache kann die Sperre in „Handlungsbedarf“ ausdrücklich aufgehoben werden. Die Grenzen des Papierkorbs gelten unabhängig davon.
- Bei überfälligen Aufträgen meldet der vorhandene Benachrichtigungsdienst eine Störung und anschließend eine Entwarnung. Die Voreinstellung beträgt 24 Stunden. In der GUI sind 1 bis 720 Stunden möglich. Regelmäßige Statusabfragen setzen die Wartezeit nicht zurück. Der Versand setzt einen eingerichteten Kanal voraus.

## Nach dem Update

Unter „Handlungsbedarf“ die Startprüfung und offene Übertragungen kontrollieren. Danach die Musikprüfung, die erlaubten KI-Ziele und die Zeitfenster prüfen. Eine Bibliotheksprüfung zunächst lesend durchführen. Vor dem Aktivieren einer Bereinigung eine einzelne geprüfte Kopie aus dem Papierkorb zurückholen und den Zielbeleg kontrollieren. Ein bestehender Hörstand wird durch diese Prüfung nicht verändert. Wird die Musikautomatik während eines Testimports pausiert, kann dessen spätere Bestätigung die Pause nicht aufheben.
