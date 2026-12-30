# Books & Audio · Beta 55

Bei der manuellen Neuzuordnung in der Lidarr-Warteschlange prüft Books & Audio, ob die ausgewählte Quelldatei seit der Bestätigung verändert wurde. Das gilt auch bei identischer Dateigröße und identischem Zeitstempel.

Die Dateiliste liest keine zusätzlichen Tonspuren ein. Erst die bestätigte Einzeldatei erhält einen SHA-256-Nachweis. Beim Erstellen der Arbeitskopie vergleicht Books & Audio diesen Nachweis mit der ohnehin berechneten Prüfsumme. Weicht sie ab, verwirft der Dienst die unbestätigte Arbeitskopie. Das Original bleibt erhalten.

Offene manuelle Zuordnungen aus älteren Versionen ohne Inhaltsnachweis müssen einmal neu ausgewählt werden. Bestehende Bibliothekstitel und bestätigte Importbelege bleiben erhalten. Die [Bitratenprüfung und die Katalogabfragen aus Beta 54](BETA54.md) bleiben aktiv.
