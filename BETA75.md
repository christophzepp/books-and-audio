# Books & Audio 0.1.0-beta.75

## Podcast-Zustellung und Profilarr

Der optionale Zustellprozess im Books-&-Audio-Image übernimmt die Aufgaben des lokalen Traefik-Plugins Feedfilter. Das zusätzliche Compose-Beispiel heißt `compose.delivery75.yaml`. Der Hauptdienst bleibt ohne diesen Zusatz lauffähig.

- Audiobookshelf ruft die bestehenden privaten RSS-Adressen weiter ab. Der Zustellprozess setzt Links in XML und HTML während der Übertragung um. Audio, Cover, signierte Bildpfade und Teilabrufe bleiben unverändert. MinusPod prüft den Originalschlüssel oder die Bildsignatur.
- Die Webansicht verwendet die öffentliche Adresse. Profilarr hat einen eigenen Eingang für Host-, Origin-, API- und Sitzungsprüfungen. Der Einrichtungsweg bleibt gesperrt.
- Unter Podcasts im Bereich MinusPod zeigt „ABS-Autodownload prüfen“ mögliche Überschneidungen und Mehrfacheinträge. Dafür genügt der bestehende persönliche Audiobookshelf-Zugang. Die Prüfung ändert keine Abonnements und liefert keine Feed-Schlüssel an die Oberfläche. Ein RSS-Link allein belegt keine direkte Zustellung.
- Bei neu über MinusPod angelegten Podcasts kann Audiobookshelf den periodischen Abruf zusätzlich aktivieren. Vor dem Abschalten die direkte Übergabe und die vorhandenen Audiodateien prüfen. Die Aufbewahrung bleibt unabhängig davon einstellbar.

## Einrichtung für bestehende Traefik-Installationen

1. Compose-Dateien, dynamische Regeln und den bisherigen Filter sichern. Den Zusatz als eigenen Prozess desselben Images ins Dockge-Projekt übernehmen. Er benötigt keine Volumes, keine API-Zugangsdaten, keine Freigabe am Host und keinen Docker-Socket.
2. In der Vorlage die beiden externen Docker-Netze, eine freie feste Adresse im Podcast-Netz, Traefiks feste Adresse in diesem Netz und die Audiobookshelf-Adresse am RSS-Eingang eintragen. Die Hostlisten enthalten nur Namen, jeweils den kanonischen Namen zuerst. Der optionale LAN-Zugang zu Profilarr akzeptiert nur explizite IPv4-Adressen mit Port.
3. Traefik bleibt für TLS, den Vergleich von SNI und Host, die erlaubten Clients und die Eingangsregeln zuständig. Für RSS einen eigenen internen TLS-Eingang mit eigener strenger TLS-Option, exakter Host- und Client-IP-Regel sowie GET und HEAD verwenden. Der interne Name darf über die Webrouter nicht erreichbar sein. Zugriffsprotokoll und Tracing für signierte Adressen ausschalten. Weiterleitungsheader ausschließlich von vertrauenswürdigen Proxys akzeptieren.
4. Über drei getrennte HTTP-Dienste mit unverändertem Host an die private Prozessadresse leiten. Port 8791 ist ausschließlich für den geschützten RSS-Eingang, 8792 für MinusPod-Webanfragen und 8793 für Profilarr vorgesehen. Die festen Ziele müssen aus dem Prozess erreichbar sein. Der lokale Healthcheck auf Port 8794 prüft die drei Listener.
5. Vor dem Entfernen des Plugins gültige und ungültige Zugriffe, vollständige Feeds, interne Medienlinks, Cover, Teilabrufe und die Profilarr-Anmeldung prüfen. Erst danach die alten Middleware-Verweise, die Plugin-Registrierung und ausschließlich die zugehörigen Plugin-Dateien entfernen.

Das Update übernimmt vorhandene Einstellungen. Es aktiviert keine neuen Konten und verschiebt keine Mediendateien.
