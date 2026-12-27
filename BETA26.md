# Books & Audio 0.1.0-beta.26

## Unterschiedliche Feed-Adressen für denselben Podcast

Audiobookshelf kann über einen Proxy wie Minuspod laden, während PinePods den Originalfeed abonniert. Books & Audio kann diese beiden Adressen jetzt anhand einer ausdrücklich eingerichteten Zuordnung verbinden. Titelähnlichkeiten reichen dafür nicht aus. Konto, Folge, Hörstand und Empfangsbestätigung werden weiterhin geprüft.

## Update

Sichere den bestehenden Stack mit seinen Zustandsverzeichnissen, Einstellungen und Schlüsseln. Aktualisiere ihn in [Dockge](DOCKGE.md) über den Tag `beta` oder mit `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.26`.

- **Ohne Proxy** bleibt die Konfiguration unverändert.
- **Mit Proxy** ergänze die [Zuordnung zum Originalfeed](TRACKING.md#podcast-proxy) auf dem Host für jeden betroffenen Podcast. Die bisherige Download-Adresse in Audiobookshelf bleibt bestehen.

Der [Parallelbetrieb mit Nextcloud](TRACKING.md#parallelbetrieb-mit-nextcloud) bleibt möglich. Behalte die bestehenden Verbindungen, Freigaben und Importpositionen bei.
