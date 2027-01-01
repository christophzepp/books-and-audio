# Books & Audio 0.1.0-beta.59

## Nachtlauf und SnapRAID

Unter **Wartung** zeigt Books & Audio den Zeitplan, das Ergebnis des SnapRAID-Abgleichs und die nachgelagerte Lidarr-Dublettenprüfung getrennt an. „Aufruf beendet“ besagt nur, dass der Zeitplaner die Ausführung beendet hat. Bei einer bestätigten Prüfung siehst du die Zahl gleicher Dateien und der wieder gestarteten Dienste. Scheitert die Dublettenprüfung danach, bleibt der erfolgreiche Abgleich erkennbar.

Die aktualisierte Hostkomponente prüft die Abschlussbelege aus dem lokalen Zustandsverzeichnis. Bei einer Synchronisierung müssen auch das native Ergebnis und der anschließende Vergleich fehlerfrei sein. Die Anzeige liest keine Mediendateien und startet keinen Abgleich. Ein zurückgestellter Auftrag zählt nicht als bestätigter Abgleich.

Der bisherige Host bleibt kompatibel. Für die zusätzlichen Belege ist die aktualisierte Datei `host_plan40/plan40.py` auf dem Host erforderlich. Ein Image-Update ersetzt keine geschützten Hostdateien. Zeitfenster, Zugriffsrechte, Sperren und Nachholregeln bleiben bestehen.

## Downloadordner

Das Hostmodul `host_plan40/dedup_guard59.py` schützt konfigurierte Kategorieordner samt nummerierten Kopien vor der Verwechslung mit einzelnen Downloads. Ist beim ersten lesenden Abruf ein Dienst nicht erreichbar, kann die Prüfung diesen Abruf bis zu viermal innerhalb des bestehenden Zeitbudgets wiederholen. Änderungen werden nie wiederholt. Die Funktionen sind für den lokalen Dublettenprüfer bestimmt. Sie aktivieren keine Löschaufträge.

## Versionsüberwachung

Nach einem GitHub-Abfragelimit kann eine ausgelassene Release- oder Tag-Prüfung einmal vor dem nächsten regulären Termin nachgeholt werden. Die Wartefrist des Anbieters und der Mindestabstand bleiben erhalten. Bei zusammengehörigen Images kann eine bestätigte Versionsnummer innerhalb derselben Prüfung wiederverwendet werden. Jedes Image braucht weiterhin einen eigenen Manifestnachweis.

## Jellyfin und der Lidarr-Starter

Der allgemeine Jellyfin-Bibliotheksscan kann bei frühem Start bis zu 90 Minuten laufen. Im nativen Nachtlauf endet die Zusatzzeit spätestens um 23:55 Uhr. Bei späterem Start bleiben die ursprünglichen 60 Minuten und die bisherige absolute Endzeit maßgeblich. Eine kürzere Freigabe bleibt wirksam. Intro-Erkennung, Kapitel, Trickplay und Segmente haben eigene Zeitgrenzen.

Für Installationen mit einem geschützten Lidarr-Starter enthält das Paket eine gezielte systemd-Konfiguration für den Wechsel zum unprivilegierten Benutzer. Sie ist ausschließlich für diesen Starter vorgesehen. Die Installation auf dem Host und die Prüfung beider Programme im Lesemodus erfolgen getrennt vom Container-Update.
