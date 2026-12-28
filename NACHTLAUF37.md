# Nachtlauf prüfen und Serverwerte übernehmen

Unter **Wartung → Nachtlauf & Vorlage** zeigt Books & Audio den letzten gemeldeten Lauf mit Phase, Grund und offenen Aufträgen. Die Tabelle darunter vergleicht den Server mit dem Entwurf. Die Messzeit gehört zum Bericht auf dem Server. Ein Neuladen der Oberfläche verlängert seine Gültigkeit nicht.

| Bereich | Werte | Im Entwurf ändern |
|---|---|---|
| Speicherwartung | Freigabe und Wochentag der Teilprüfung | Zeiten & Vorschau |
| SnapRAID | Freigabe für den Abgleich | Zeiten & Vorschau |
| Tdarr | Freigabe | Zeiten & Vorschau |
| Tdarr | Dateizahl, Quellgröße, Cache, freie Reserve, Mindestalter und Mindestersparnis | Aufgaben → Tdarr |

1. Im Vergleichsmodus die Vorlage und insbesondere die native Tdarr-Aufgabe prüfen. Bei einem eigenen Zeitplan vorher entscheiden, ob gleichnamige Aufgaben ersetzt werden dürfen.
2. Der Knopf **Serverwerte in Entwurf übernehmen** erscheint bei Abweichungen, wenn alle zehn Angaben vollständig, gültig und ohne Rundung darstellbar sind. Vor der Bestätigung zeigt die Oberfläche die Änderungen. Beim Speichern liest der Dienst den Bericht erneut. Änderungen am Entwurf oder an den Messwerten erfordern eine erneute Prüfung.
3. Die Übernahme ändert nur den Entwurf. Die Schalter für die Serverfreigaben sind Sollwerte. Änderungen an Hostrechten, Timer-Konfiguration und an der tatsächlichen Freigabe der Speicherwartung bleiben der Serveradministration vorbehalten. Die Übernahme startet weder eine Prüfung noch einen Import. Ein alter einmaliger Volltest wird nicht neu terminiert.

## Messdienst für geschützte Dateien

Für den [Hostbeobachter](host_ntfy35/README.md) mit aktivierter Option `night36` gibt es eine getrennte, lesende Messung. Sie benötigt keine Docker-Berechtigung. Sie liest lokal die Tdarr- und SnapRAID-Einstellungen sowie den aktuellen Nachtlaufbericht. Der Container erhält weder die Originaldateien noch Zugang zu einem privilegierten Ausführungsdienst.

* Die Administration installiert die geprüfte `night_host36.py` als root unter `/usr/local/lib/books-night37/` und beide Units `host_ntfy35/books-night37.service` und `host_ntfy35/books-night37.timer` unter `/etc/systemd/system/`. Nur root darf Dateien und übergeordnete Verzeichnisse ändern. In der Service-Unit oder einer lokalen Ergänzung unter `[Service]` muss `Group=` auf die private Gruppe des Beobachters gesetzt sein. Die ausgelieferte Gruppe `root` gewährt dem Benutzerbeobachter keinen Zugriff. Den Benutzer nicht in die Gruppe root aufnehmen.
* Beide Units mit `systemd-analyze verify` prüfen, systemd neu laden und den Dienst einmal testen. Bei Erfolg den Timer aktivieren und nach einem weiteren Durchlauf die Messzeit kontrollieren. Die Datei `/run/books-night37/summary.json` hat Modus 0640, ihr Laufzeitverzeichnis 0750. Der Timer erneuert sie alle 30 Sekunden. Fehlen Angaben oder ist der Bericht älter als 60 Sekunden, bleibt die Übernahme gesperrt.
* Die identische Fassung von `night_host36.py` im Verzeichnis des Beobachters mit Modus 0600 unter dessen Benutzer installieren. Nach Prüfung des Beobachters den Benutzer-Dienst neu laden und die Zeitangabe sowie die zehn Werte in der Oberfläche kontrollieren. Beim Entfernen zuerst die Option im Beobachter ausschalten. Der Messdienst hat keine Zuständigkeit für den bestehenden Nachtlauf-Timer.

## Rückstellungen und Abbrüche

Der Readarr-Adapter des Hosts kann einen zusätzlichen Ordnerscan vor dem Start zurückstellen, wenn die vorherige Laufzeit samt Statusabfrage nicht mehr in die Restzeit passt. Books & Audio prüft dazu den Beleg für die native Tagesaufgabe, die Laufzeit und den fehlenden Startversuch. Der Scan zählt als zurückgestellt. Die nächste unabhängige Phase darf fortfahren.

Ein bereits übermittelter Auftrag mit ungewissem Ergebnis bleibt gesperrt. Vor einer Klärung sind Identität, Ende, Folgeaufträge, Warteschlange und laufende Sperren auf dem Host zu prüfen. Ein abgeschlossener Folgeauftrag belegt keinen erfolgreichen Scan. Das ursprüngliche Ergebnis des Nachtlaufs bleibt im Verlauf erhalten. Auch für NeutArr müssen der Laufbericht und die Abschlussbelege zur selben Nacht und Phase gehören.
