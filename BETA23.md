# Books & Audio 0.1.0-beta.23

**Vor dem Umstieg** die bisherigen Volumes, Konfigurationen, Schlüssel und Datenbanken sichern und die Wiederherstellung prüfen. Bei getrennter Oberfläche und Synchronisation zuerst die [Migration in einen gemeinsamen Container](MIGRATION22.md) vorbereiten. Die [Dockge-Vorlage](compose.dockge.yaml) richtet eine neue Installation ein. Bereits eingerichtete Stacks behalten ihre eigenen Pfade, Netze und Konten.

## Drei Dienste in der Oberfläche

- **Floppy-Zustellungen** übernimmt auf Wunsch den GPodder-Dienst für PinePods. Die Vorschau zeigt die bisherige Importposition. Bei einem bestehenden Konto den letzten Stand weiterverwenden und keine neue Vergleichsbasis anlegen.
- **CardAndCalSyncer** verwaltet den privaten Aufgabenabgleich zwischen Nextcloud, OpenTodo und Vikunja. Kalender und Adressbücher haben eigene Konten, Richtungen und Zeitpläne. Für Änderungen gibt es eine Vorschau. Löschungen bei privaten Aufgaben erfordern eine gesonderte Freigabe.
- **LiveTV-HD** verwaltet die HD-Auswahl für Jellyfin, zeigt die eingelesenen Sender und prüft auf Wunsch einzelne Quellen. Die Senderdatei bleibt außerhalb des Images.

Die [optionale Compose-Ergänzung](compose.services26.yaml) und die [Übernahmeanleitung](DIENSTE26.md) beschreiben den Wechsel. Die Erweiterungen sind im Grundprofil ausgeschaltet. Pro Datenbestand darf nur ein Abgleich aktiv sein. Die alten Dienste erst nach gesicherter Übernahme und erfolgreichem Funktionstest entfernen.

## Weitere Änderungen seit Beta 22

Die Musikverwaltung führt die Prüfung von Eingängen, Metadaten, Zuordnungen und Qualitätsprofilen mit der Behandlung fehlgeschlagener Importe zusammen. Neue Verwaltungsfunktionen ergänzen Wartung, Sicherung und Wiederherstellung. KI-Berechtigungen lassen sich pro Aufgabe einschränken. Die [Funktionsübersicht](INTEGRATION25.md) beschreibt den Stand der neun integrierten Projekte und die verbleibenden Unterschiede.

## Installation

Das Image `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.23` unterstützt Linux auf AMD64 und ARM64. Für Folgeupdates über Dockge gibt es den Tag `beta`. `tracking-beta` und `compose.tracking.yaml` sind für eine getrennte Tracking-Installation bestimmt. Die [Dockge-Anleitung](DOCKGE.md) beschreibt die Einrichtung.
