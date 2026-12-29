# Books & Audio · Beta 41

## Wartung

Die Wartungsseite zeigt im aktiven Hostprofil für jeden der vier Aufträge den letzten Zustand, die nächste Fälligkeit und die Rückmeldung des Servers. Die Medienverarbeitung lässt sich pausieren und fortsetzen. Sicherung, SnapRAID und die Wiederanlaufprüfung bleiben dabei eingeschaltet. Die Oberfläche kennzeichnet ausstehende Bestätigungen. Eine fehlende oder veraltete Rückmeldung gilt nicht als erfolgreiche Übernahme.

Die Zeitsteuerung ist eine **optionale Linux-Hostkomponente**. Ein vorbereitetes Hostprofil bestimmt die festen Startzeiten und freigegebenen Programme. Der Container kann keine beliebigen Hostbefehle starten. Quellcode, systemd-Vorlage und Voraussetzungen stehen im [Leitfaden zum Hostprofil](host_plan40/README.md). Der Ressourcenabruf verwendet eine eigene, ausschließlich lesende Schnittstelle.

Für Installationen mit anderem Zeitgeber bleibt der [bisherige Wartungsbetrieb](HOST22.md) erhalten. Das Image schaltet weder bestehende Timer ab noch installiert es Hostdienste. Bei der Übernahme darf immer nur ein Zeitgeber für denselben Auftrag zuständig sein.

## Meldungen und Medienverwaltung

- Bei Kopia und SABnzbd lassen sich Fehler beim Abruf einem eigenen ntfy-Thema zuordnen. Ereignisse aus dem Verlauf verwenden weiterhin die gewählte Fachkategorie. Für einen nachweislich gestoppten lokalen SABnzbd-Container lässt sich der Abruf bis zur nächsten Prüfung verschieben. Die Docker-Überwachung bleibt aktiv.
- Die lesende Warteschlangenprüfung erkennt zusätzliche Kategoriebezeichnungen bei Buchdiensten. Mehrdeutige Kategorien erlauben keine automatische Aktion.
- Musikverwaltung und Empfehlungen verwenden denselben standardisierten Jellyfin-Anmeldeheader. Bestehende Zugangsdaten bleiben verwendbar.

## Aktualisieren

1. Compose-Datei, Schlüssel, Zustandsverzeichnisse und Freigaben sichern. Die Wiederherstellbarkeit vor dem Wechsel prüfen.
2. Bestehende Installationen mit der unveränderten Compose-Datei aktualisieren. Das Image trägt die Kennung `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.41`. Für den laufenden Beta-Kanal bleibt `:beta` verfügbar. Die [Dockge-Anleitung](DOCKGE.md) beschreibt den Normalbetrieb.
3. Nur bei Installationen mit der lokalen Beta-40-Vorabversion die durch das neue Image ersetzten Programmdateien unter `/app` aus den Einbindungen entfernen und die reguläre Bereitstellungsprüfung wiederherstellen. Zuvor den Inhalt mit dem Release abgleichen. Bereits eingerichtete Hostdienste, den Modus `BA40_PLAN=host`, Datenpfade und Schlüssel erhalten.
4. Nach dem Wechsel die angezeigte Version, die Verbindungen und den Wartungsplan prüfen. Vorhandene Versandregeln bleiben bestehen. Keinen früheren Vergleich oder abgeschlossenen Import erneut starten.
