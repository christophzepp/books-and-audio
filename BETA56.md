# Books & Audio · Beta 56

## Automatische Bereinigung von Musik-Arbeitskopien

Wer Musik aus einem Archiv kopiert, kann nach Ende der Rücknahmefrist die zugehörigen Arbeitskopien automatisch entfernen lassen. Die Funktion ist standardmäßig ausgeschaltet. Zur Aktivierung im bestehenden Dockge-Stack beim Dienst `book-progress-sync` unter `environment` ergänzen und den Dienst neu bereitstellen.

```yaml
BA_MUSIC_STAGE_PURGE56: "1"
```

Der Musikdienst übernimmt die Prüfung im bestehenden Wartungsfenster. Er verwendet die eingestellte Aufbewahrungsfrist und bearbeitet kleine Gruppen. Ein zusätzlicher Timer ist nicht erforderlich.

Er berücksichtigt nur bestätigte Archivimporte im Kopiermodus mit einer einzelnen unabhängigen Arbeitsdatei. Vor dem Entfernen vergleicht er den gespeicherten Importbeleg, die aktuelle Zuordnung in Lidarr, den Bibliotheksindex und die Prüfsummen beider Dateien. Bei laufenden Aufträgen, Änderungen am Ziel oder fehlenden Nachweisen bleibt die Arbeitskopie erhalten. Eine unterbrochene Entfernung benötigt eine Prüfung.

Originale, bestehende Bibliothekstitel, Sicherungskopien und Downloadordner bleiben erhalten. Zum Abschalten die Variable auf `"0"` setzen und den Dienst neu bereitstellen. Bereits gelöschte Arbeitskopien lassen sich damit nicht wiederherstellen.
