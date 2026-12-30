# Books & Audio 0.1.0-beta.52

## Musikerkennung für bisher unerkannte Titel

Die Ordnerüberwachung, Lidarr-Warteschlange, manuelle Prüfung, Sammelverarbeitung und Archivprüfung verwenden dieselbe Musikerkennung. Das Modell kann auch ohne bisherige Suchtreffer Künstler, Aliase und Titel vorschlagen. Diese Angaben helfen bei der Suche. Für einen Import gelten weiterhin die Belegungs-, Ton- und Katalogprüfungen. Eine reine Vorschau verändert die Bibliothek nicht.

Unter Musik im aktiven Profil KI und Fingerabdrücke einschalten. Das Modell und seine Freigaben werden unter KI bei der Musikzuordnung festgelegt. Dateinamen benötigen eine eigene Freigabe in der Importpflege. Ohne diese Freigabe bleiben die Namen lokal. Eine Aliastabelle verbindet abweichende Schreibweisen mit einem Künstler. Nur eindeutige direkte Zuordnungen sind zulässig.

Der lokale Chromaprint-Vergleich erkennt bereits untersuchte Tonproben. Bei zu kurzen oder nicht lesbaren Proben bleibt die Metadatenprüfung möglich. Optional lassen sich in der Oberfläche ein eigener AcoustID-Anwendungs- und Nutzerschlüssel hinterlegen. Erst nach Aktivierung werden Dauer und Fingerabdruck an AcoustID gesendet. Die KI erhält keine Musikdateien und keine vollständigen Pfade.

## Archivprüfung im Worker

Die Befehle unter `python -m music_archive44` verwenden den schreibgeschützten Archivpfad, einen aktuellen Schutzbericht, das freigegebene Medienfenster und lokale Prüfsummen. Die Hilfe der jeweiligen Unterbefehle listet alle Argumente auf.

* `recognize` verarbeitet das Inventar gruppenweise. Mit `--names` werden freigegebene Dateinamen berücksichtigt. `--openai-only` verhindert die Verwendung anderer Anbieter. `--refresh` veranlasst eine neue Modellabfrage. Jede Gruppe hat eigene Zeit- und Budgetgrenzen. Es gibt keine 15-Minuten-Grenze für die Gesamtanalyse. Nach einer Unterbrechung lassen sich offene Zeilen in einem neuen Teilinventar fortsetzen.
* `resolve` prüft die Vorschläge gegen einen lokalen Lidarr-Katalogabzug. Belegte Titel, unklare Versionen und fehlende Zuordnungen werden getrennt ausgewiesen.
* `apply` prüft ausgewählte Titel vorab. Erst mit `--confirm` kann eine unabhängige Arbeitskopie in eine freie Position der aktiven offiziellen Ausgabe gelangen. Eine niedrigere Qualität muss gesondert zugelassen werden. Der Worker prüft Quelle, Ziel und die dekodierten Audiodaten. Ungewisse Aufträge bleiben zur Nachkontrolle gesperrt.

Archivdateien und vorhandene Bibliothekstitel bleiben erhalten. Die Erkennung erteilt keine zusätzlichen Löschrechte. Die neuen Einstellungen liegen im bestehenden Zustandsvolume. Vor einem Update den Zustand einschließlich der Schlüssel sichern und die vorhandenen Einbindungen beibehalten.
