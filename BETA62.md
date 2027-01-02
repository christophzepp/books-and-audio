# Books & Audio 0.1.0-beta.62

## Nachtlauf und Beobachtung

- **Docker und Dockge** vergleichen zwei vollständige, zeitlich getrennte Bestandsaufnahmen. Nur eindeutig veraltete Überwachungseinträge werden zurückgestellt. Bei erneuter Aktivität kehren sie automatisch zurück. Container und Daten bleiben erhalten.
- **Jellyfin** erhält für den eigenen Bibliotheksscan bei nachgewiesenem Fortschritt mehr Zeit. Pro Schritt kommen bis zu fünf Minuten hinzu, bei wiederholter MusicBrainz-Überlastung höchstens zwei. Die Freigabe endet spätestens nach 90 Minuten oder früher an der Grenze des Wartungsfensters. Sperren und Zeitreserven für Folgeaufgaben bleiben wirksam.
- **MusicBrainz**. Die Katalog-, Entdeckungs- und Coverabfragen von Books & Audio teilen sich auf dem Zustandsvolume einen Mindestabstand und Wartezeiten nach HTTP 429 oder 503. Eine längere Servervorgabe hat Vorrang. Frische Überlastungsmeldungen aus Jellyfin lösen ebenfalls eine Pause aus. Das Jellyfin-Plugin steuert seine eigenen Abfragen weiterhin selbst.
- **Mediendateien**. Unter **Wartung → Nachtlauf & Vorlage** zeigt ein Bericht die letzten 24 Stunden, gruppiert nach Datei. Er unterscheidet fehlende Streaminformationen, ungültige Daten und Hinweise auf unvollständige Dateien. Er wertet das lokale Jellyfin-Protokoll aus und greift dafür auf keine Mediendatei zu. Bis zu 100 Dateinamen erscheinen im Bericht. Die Hinweise lösen weder Reparaturen noch Löschungen aus.
- **Zurückgestellte Aufgaben**. Tdarr und NeutArr erhalten bei vorübergehenden Hindernissen nochmals eine Startprüfung im zulässigen Fenster. Für native Ordnerprüfungen in Lidarr, Readarr, Bookshelf und Chaptarr unterscheidet die Anzeige einen dokumentierten Erfolg von einem bloßen Endzeitpunkt. Unklare Ausführungen werden nicht doppelt gestartet.
- **Registry-Prüfungen**. Fehlgeschlagene Prüfungen von Manifest oder Version werden einzeln wiederholt. Die Wartezeit steigt von 15 Minuten auf bis zu sechs Stunden. Längere Anbietersperren werden eingehalten. Die ntfy-Ansicht zeigt den nächsten Versuch.

## Installation

Für Dockge und die Protokollauswertung muss zusätzlich zum Container der lokale [Beobachter](host_ntfy35/README.md) aktualisiert und freigegeben werden. Für die dynamische Laufzeit und Wiederanläufe benötigt der Host die passende [Nachtlaufanbindung](host_plan40/README.md). Der Container erhält keinen Docker-Socket. Die Zeitpläne und die Freigabe von Schreibvorgängen ändern sich durch das Update nicht.
