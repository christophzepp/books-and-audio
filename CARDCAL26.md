# Private Aufgaben zwischen Nextcloud, OpenTodo und Vikunja

Books & Audio übernimmt den vorhandenen dreiseitigen Aufgabenabgleich. Nextcloud liefert die Listen. Auf allen drei Diensten sind Änderungen an Titel, Beschreibung, Erledigung, Fälligkeit und Priorität möglich. Die Verbindung zu den beiden Zielprojekten bleibt über die bisherige SQLite-Datenbank erhalten.

## Voraussetzungen für eine Übernahme

1. Den bisherigen Aufgabenprozess einschließlich Zeitplan stoppen und laufende Änderungen beenden lassen. Eine konsistente Sicherung von Profil, Schlüsseln und vollständigem Statusverzeichnis erstellen und prüfen. Auch die Sicherung der drei Anwendungen muss aktuell sein.
2. Für den Books-&-Audio-Benutzer eine **eigene Kopie** einrichten. Die Rechte der Originale unverändert lassen. Das Beispiel in `compose.services26.yaml` nutzt die folgenden Bind-Mounts.

| Ziel im Container | Inhalt und Rechte der Kopie |
|---|---|
| `/cardcal26/sync.json` | Vorhandene Profildatei, nur lesbar eingebunden, z. B. Modus 0400 |
| `/secrets` | Separater nur lesbarer Ordner. Ausschließlich die fünf im Profil referenzierten Dateien direkt darin, z. B. Modus 0700 und Dateien 0400 |
| `/data/private-task-sync` | Eigener beschreibbarer Mount des privaten Status, Modus 0700, Dateien 0600. Vorhandene `state.sqlite`, zugehörige SQLite-Dateien, private Spiegel und Statusdateien zusammen übernehmen. |

3. Die Kopien müssen für die Container-UID lesbar sein, im Beispiel 1000. Das Statusverzeichnis und dessen Dateien müssen dieser UID gehören. Symlinks und Mehrfachverlinkungen auf private Dateien vermeiden. Das lokale Netzwerk muss die drei konfigurierten Dienstadressen erreichen. HTTP ist für lokale Dienstnamen und private IP-Adressen vorgesehen.
4. `BA_CARDCAL26=1` startet den lokalen Steuerprozess. `SYNC_CONFIG` und `SYNC_STATE_DIR` entsprechen den Pfaden der Tabelle. `VIKUNJA_SERVICE_TIMEZONE` muss der Zeitzone des Vikunja-Dienstes entsprechen, standardmäßig `GMT`. `TASK_SYNC_INTERVAL` gibt den Anfangswert von 300 Sekunden vor.
5. In **Private Aufgaben** die vorhandenen Zuordnungen kontrollieren. Sicherung und Stopp des alten Dienstes bestätigen, **Für Prüfung aktivieren** und **Ohne Übertragung prüfen** wählen. Der alte Marker `schedule-enabled` ist rein informativ. Erst nach erfolgreicher Prüfung stehen der manuelle Abgleich und die Automatik bereit. Nach einem manuellen Probelauf in allen drei Diensten kontrollieren, dann bei Bedarf die Automatik einschalten.

Die Sperrdatei schützt Prozesse auf demselben Zustandsverzeichnis. Ein alter Dienst auf einer anderen Kopie lässt sich dadurch nicht erkennen. Niemals beide Kopien gleichzeitig betreiben.

## Profil und Schutz der Daten

Das vorhandene JSON enthält genau die drei Konten `nextcloud`, `opentodo` und `vikunja`. Je Konto werden `url`, `username` und `password_file` gelesen. OpenTodo braucht außerdem `workspace_id` und `api_token_file`, Vikunja `parent_id` und `api_token_file`. Alle fünf Schlüsselpfade zeigen direkt in den Schlüsselordner. Die Oberfläche zeigt keine Zugangsdaten.

Der Abgleich berücksichtigt eigene beschreibbare Nextcloud-Kalender ausschließlich für VTODO. OpenTodo muss den separaten privaten Arbeitsbereich und die erwartete Mitgliedschaft bestätigen. Vikunja muss das eigene Elternprojekt und die erwarteten Zugriffsrechte bestätigen. Änderungen an Konten oder Projektzuordnungen sperren die Übernahme. Bei Schlüsselrotation erst deaktivieren, den Mount prüfen und neu freigeben. Eine fehlende oder leere Zuordnungsdatenbank wird nicht automatisch neu aufgebaut.

Ein lokaler vdirsyncer-Prozess liest beim Abgleich VTODOs in den privaten Spiegel. Der Spiegel darf nie in Nextcloud zurückschreiben. Änderungen an den Diensten führt der native Kern nach Abgleich der Revisionen aus. Er liest geschriebene Aufgaben nach und behält die bisherigen Zuordnungen sowie offene Schreibbelege für die Wiederaufnahme bei. Konkurrierende Änderungen desselben Felds erfordern eine Klärung in den betroffenen Apps und danach eine neue Prüfung. Die Prüfung selbst schreibt weder Aufgaben noch deren Zuordnungen.

## Freigaben und Laufzeiten

- Das Intervall lässt sich zwischen 30 und 86.400 Sekunden einstellen. Ein erfolgreicher Lauf erneuert den Prüfnachweis für 24 Stunden. Wird bei einem regulär fälligen Lauf zunächst eine frische Prüfung nötig, wird sie vor der Übertragung ausgeführt. Bei Fehlern oder Konflikten pausiert die Automatik. Manuelle Aufträge verfallen nach zehn Minuten in der Warteschlange.
- Die Oberfläche zeigt standardmäßig nur Zähler und technische Meldungen der letzten 20 Läufe. Nur die gesondert bestätigte Detailansicht zeigt Titel, Listen, betroffene Dienste und Feldnamen des letzten Satzes. Sie enthält bis zu 200 Konflikte oder bis zu drei geprüfte Löschkandidaten. Notiztexte und Kennungen gehören nicht zur Darstellung. Die Vorschau wird getrennt verschlüsselt gespeichert, nach 15 Minuten gesperrt und vom laufenden Worker entfernt. Ein neuer Auftrag oder Deaktivieren verwirft die Vorschau sofort.
- **Löschungen sind gesperrt.** Eine Ausnahme setzt die Ansicht des aktuell geprüften Satzes und die ausdrückliche Bestätigung mit `LÖSCHUNGEN ABGLEICHEN` voraus. Sie gilt nur für die geprüfte Kombination von Liste, Aufgaben und Revisionen. Auch bei einer bestehenden alten Löschvormerkung sind zwei Abgleichläufe mit mindestens 15 Sekunden Abstand nötig. Bei manueller Betriebsart sind dafür zwei einzelne Abgleiche erforderlich.
- Eine vollständig leere betroffene Liste, mehr als drei Kandidaten, fehlende Nachweise, Änderungen zwischen Prüfung und Abgleich oder eine inzwischen geänderte Auswahl verhindern die Übernahme der Löschung. Ein verbliebener Konflikt oder geänderter Satz erfordert erneute Prüfung. Der Dienst löscht keine Projekte oder Listen.
- Deaktivieren verhindert weitere Schreibanfragen. Eine bereits übertragene Anfrage kann noch abgeschlossen werden. Nach einem Prozessabbruch werden offene Belege beim nächsten kontrollierten Lauf ausgewertet.

Vor einem Rückwechsel zuerst Books & Audio deaktivieren und den laufenden Abgleich beenden lassen. Den aktuellen Status erneut sichern. Falls bereits geschrieben wurde, vor Wiederaufnahme des alten Dienstes die aktuelle Datenbank und die drei Dienste prüfen. Eine ältere lokale Kopie kann neuere Änderungen auf den Diensten nicht rückgängig machen.

## Herkunft und Prüfung

`cardcal26_engine/engine.py`, `davio.py` und `worker.py` basieren auf dem privaten Aufgaben-Fork im bisherigen Container. Die Projektionsregeln, Sonderbehandlung für Vikunja und OpenTodo, deterministische Aufgabenkennungen, Schreibbelege und SQLite-Struktur stammen daraus. Kontobindung, Sperren, Freigaben und Berichte sind in Books & Audio eingebunden. Die frühere Weboberfläche und der alte Scheduler entfallen. Die eigenständige Kalender- und Kontaktfunktion ist separat. Hier wurde kein Quellcode aus der öffentlichen Weboberfläche von cardAndCalSyncer übernommen.

`python -m unittest -v test_cardcal26` verwendet temporäre SQLite-Datenbanken und synthetische DAV-Antworten. Die vier Szenarien des bisherigen Abnahmelaufs prüfen leere Listen, Titeländerungen aus OpenTodo, Vikunja-Notizen mit Versionskontrolle und die manuelle Auflösung eines gleichzeitigen Konflikts. Der CLI-Test führt vdirsyncer 0.21.0 mit gesperrtem Netzwerk und einem temporären Dateispeicher aus. Eine Prüfung der konkreten Serverantworten und der realen Zugriffsrechte bleibt Bestandteil der Inbetriebnahme.
