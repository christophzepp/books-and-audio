# Books & Audio 0.1.0-beta.25

## PinePods und Nextcloud parallel nutzen

Mit PinePods 0.9.2 kann Books & Audio Hörstände abgleichen, während PinePods dieselben Daten mit Nextcloud synchronisiert. Die bisherige Sperre bei aktivem externem Abgleich entfällt für ein bestätigtes Nextcloud-Ziel. Floppy erhält neue Hörereignisse weiterhin über den bestehenden GPodder-Import.

PinePods übernimmt den Abgleich mit Nextcloud in beide Richtungen. Änderungen in Nextcloud können daher auch in PinePods ankommen. Für die Wiederherstellung älterer Hörstände brauchst du zusätzlich eine getrennte Sicherung.

## Update von Beta 24

1. Sichere den bestehenden Stack einschließlich Zustandsverzeichnissen, Konfiguration und Schlüsseln.
2. Aktualisiere ihn in [Dockge](DOCKGE.md) über den Tag `beta` oder mit `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.25`. Behalte die bestehenden Konten, Profile, Freigaben und Importpositionen bei.
3. Prüfe den nächsten regulären Podcast-Abgleich in Books & Audio und den letzten erfolgreichen Nextcloud-Abgleich in PinePods. Lass die eingerichteten Verbindungen bestehen. Ein erneuter Vollimport ist unnötig.

[Prüfungen im Parallelbetrieb](TRACKING.md#parallelbetrieb-mit-nextcloud)
