# Books & Audio 0.1.0-beta.42

## Musikimporte mit Lidarr und SABnzbd

Lidarr 3.1.6 meldet Usenet teilweise als `UsenetDownloadProtocol`. Books & Audio erkennt diese Schreibweise und prüft wartende Aufträge beim nächsten Abgleich erneut. Aktive Downloads und unbekannte Protokolle bleiben gesperrt.

Bei SABnzbd fragt Books & Audio Warteschlange und Verlauf für die einzelne Download-ID ab. So kann es auch Abschlüsse jenseits der ersten 500 Verlaufseinträge bestätigen. Bleibt die ID aktiv, fehlt ein eindeutiger erfolgreicher Abschluss oder weichen Kategorie oder Ziel ab, hält die Prüfung an.

## Pfade prüfen

Der Pfadpräfix im SABnzbd-Profil und der Eingang von Lidarr müssen auf denselben Ordner für abgeschlossene Downloads zeigen. Die Pfade dürfen in verschiedenen Containern unterschiedlich heißen. Für eine Datei unter `/downloads/complete/Musik/Album` und `/eingang/Musik/Album` sind die passenden Wurzeln `/downloads/complete` und `/eingang`. Auf beiden Seiten bleibt dann `Musik/Album` übrig.

## Aktualisierung über Dockge

1. Sichere Stack, Konfiguration, Schlüssel und Zustandsverzeichnis.
2. Aktualisiere das Image auf `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.42` oder ziehe den aktualisierten Kanal `beta`.
3. Prüfe nach dem ersten Abgleich die Musikwarteschlange und die Pfadzuordnung. Bei einer geänderten Quelle ist vor dem automatischen Import erneut ein erfolgreicher Probeimport erforderlich.

Die Freigaben für den Import, die Dateiprüfung, das Wartungsfenster und die Beschränkungen für Löschvorgänge gelten weiter. Das Update selbst löscht keine Downloads.
