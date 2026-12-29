# Books & Audio · Beta 40

## Betrieb

Das Update behält die bisherige Aufgabenverteilung bei. Eine Installation des Images allein schaltet keine externen Timer oder Meldewege ab. Die [Hostanleitung](HOST22.md) beschreibt Vergleich und Übergabe. Die [Beobachteranleitung](host_ntfy35/README.md) beschreibt die lokalen Datenquellen.

### Wartung

Die Anwendung kann schnelle Phasenwechsel anhand der tatsächlichen Endzeiten auswerten. Sie verlangt eine bestätigte Übergabe vom Vorlauf zum Medienlauf und berücksichtigt die Warteschlangen von SABnzbd und Tidarr. Unbekannte Abfragen sperren die Übernahme. Laufwerke werden über vorhandene Aktivitätsdaten geprüft. Die Schutzmechanismen des vorhandenen Medienlaufs bleiben erforderlich.

Vor dem Wechsel zum ausführenden Betrieb müssen die freigegebenen Vorlagen und alle realen Entscheidungen zusammenpassen. Aktive Sicherung, Speicherwartung, SnapRAID, konkurrierende Aufgaben oder ungeklärte Laufzustände verhindern die Übergabe. Die Oberfläche zeigt den Vergleich und den aktuellen Freigabestand. Verbleibende Hostkomponenten für Sperren und Ausführung sind in die Sicherung einzubeziehen.

### Meldungen

Für jedes ntfy-Thema lässt sich **Nur schreiben** wählen. Dann entfällt der Lesezugriff zur Bestätigung im Nachrichtenspeicher. Eine Annahme durch den Server belegt keinen Empfang auf einem Endgerät. Die Einstellung ändert keine Berechtigungen auf dem ntfy-Server. Bei der Übernahme eines Meldeweges muss der alte Sender für genau diese Ereignisse getrennt werden.

Docker und systemd können den Bestand zusätzlich prüfen. Kopia unterscheidet aktuelle und historische Quellen. Ausführliche SABnzbd-Daten sind optional und erfordern eine lokale Freigabe. Die Imageprüfung kann passende lokale Nachweise verwenden. Für fehlende oder unzureichende Belege bleiben die eigenen Prüfungen erforderlich.

### Musik aus nicht mehr zugeordneten Downloads

Unter **Musik** stehen das bestehende Lidarr-Profil, die Audioprüfung, die Aufträge und der zuletzt gemeldete Prüfstand bereit. Die Massenverarbeitung erfordert eine separat gestartete, lokale Bedienersitzung. Downloads und Bibliothek für die Zuordnung nur lesbar einbinden. Der Arbeitsordner muss vom Programm und von Lidarr über dieselbe Ablage erreichbar sein. Schlüssel verbleiben in der bestehenden Konfiguration.

1. Einen konsistenten, privaten SQLite-Abzug und einen frischen Abgleich der zugehörigen Download- und Medienwarteschlangen bereitstellen. Die JSON-Datei enthält den Unix-Zeitpunkt `checked`, `complete`, die Ordnernamen `scope`, belegte Ordner `folders` und belegte Lidarr-Album-IDs `albums`. Nur einen vollständigen Abgleich als bestätigt markieren.
2. `python music_orphans40.py scan --help` erläutert die Eingaben. Die Bestandsliste und ihre Prüfsumme getrennt verwahren. Mit `diagnose` lassen sich große Pakete und nicht lesbare Metadaten gesondert untersuchen. Ergebnisse der Diagnose erteilen keine Schreibfreigabe.
3. `python music_orphan_apply40.py preview --help` zeigt die Optionen für die zweite Prüfung. Die Vorschau arbeitet auf separaten Kopien. Die Übernahme prüft Künstler, Album, Ausgabe, Belegung, Audio und Lidarr-Vorschau. Der Testimport `trial` ist an Profil und Bestandsliste gebunden. Erst nach tatsächlicher Bestätigung ist `import` für diese Liste möglich. Bei unterbrochenen Übertragungen zuerst `reconcile` verwenden. Der einfache Wiederholungsversuch darf keinen zweiten Schreibauftrag auslösen.
4. Über `verify-packages` komplette Dubletten einschließlich der Begleitdateien vergleichen. `verify` kontrolliert einzelne Dateien gegen den aktuellen Zielbestand. `clean-packages` und `clean` verlangen eine eigene Freigabe, einen schreibgeschützt eingehängten aktuellen Nachweis und gesonderten Schreibzugriff auf den abgeschlossenen Eingang. Vor jeder Entfernung den freien Zugriff auf die Quelle, Warteschlangen und verbliebene Kopie prüfen. Den Hauptdienst dauerhaft ohne Löschzugriff betreiben.

Für den manuellen Betrieb stellt der verantwortliche Host einen auf die Bestandsliste begrenzten Nachweis bereit. Der Host prüft die tatsächlichen Sperren und Übernahmen erneut, bevor er ihn aktualisiert. Keine Dauerfreigabe hinterlegen. Rückmeldungen und JSONL-Dateien können private Dateinamen enthalten und gehören ausschließlich auf den eigenen Server.
