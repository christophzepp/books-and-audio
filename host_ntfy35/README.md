# Messwerte für die ntfy-Überwachung

Diese Linux-Komponenten sind optional. Sie ergänzen die [Hostbrücke](../HOST-NTFY35.md) auf einem Rechner mit systemd und Python ab 3.11. Sie werden bei einem Containerstart nicht installiert. Die Anwendung erhält die Ergebnisse über den vorhandenen lokalen Socket. Die folgenden Beispiele beziehen sich auf einen Beobachter mit UID 1000 und auf die angegebenen Container- und Dateinamen.

## Nachtvergleich im Benutzer-Beobachter

Wer bereits einen eigenen ntfy-Beobachter ohne Auftragssteuerung betreibt, kann ab beta.36 die tatsächlich lesbaren Hosttimer, Dienstzustände und Medienphasen vergleichen. Die Abfrage ändert keine Hostdaten. Fehlende Leserechte lassen einzelne Felder ungeprüft. Für den Vergleich sind keine neuen Gruppenrechte erforderlich.

1. Die bisherige Konfiguration und den Startbefehl sichern. Im privaten Dienstverzeichnis `observer36.py` aus diesem Ordner und `ntfy_host35.py`, `ntfy_apps35.py`, `ntfy_inputs35.py` sowie `night_host36.py` aus dem Hauptverzeichnis derselben Version ablegen. Das Dienstverzeichnis und sein vorhandener Unterordner `socket` benötigen Modus 0700, die Dateien einschließlich `host.json` Modus 0600. Eigentümer ist das unprivilegierte Dienstkonto. Die App muss den Socket mit derselben Host-UID erreichen.
2. In `host.json` auf oberster Ebene `"night36": true` **neben** `ntfy35` ergänzen. Die bestehenden Prüfungen beibehalten. Bei Kopia die bisherigen Quellen und Anzeigenamen explizit in `ntfy35.kopia.sources` und die zentralen Quellen in `summary_sources` eintragen. Der Benutzer-Beobachter unterstützt für Kopia den geschützten Bericht und für SABnzbd den lokalen Containerverlauf.
3. Als Dienstkonto im Dienstverzeichnis `/usr/bin/python3 -I -S -B observer36.py --check` ausführen. Nach erfolgreicher Prüfung den bisherigen Benutzer-Dienst stoppen, seinen Startbefehl auf `/usr/bin/python3 -I -S -B /absoluter/pfad/observer36.py` umstellen und neu starten. Den Socket-Mount beibehalten. Es darf nur ein Dienst denselben Socket bedienen.

Mit Freigabe liefert `{"op":"status"}` ausschließlich `{"night36":true}`. Der Vergleich verwendet `{"op":"night36"}` ohne weitere Felder. Beide Anfragen liefern bei fehlender oder ausgeschalteter Freigabe `{}`. Der Beobachter akzeptiert keine Start-, Stopp- oder Übernahmeaufträge. Die vorhandenen `ntfy35`-Prüfungen laufen unabhängig davon weiter.

## Einstellungen

Folgende Felder unter `ntfy35` mit der vorhandenen Hostkonfiguration zusammenführen. Bereits freigegebene Prüfungen in `enabled` beibehalten. Jede neue Datenquelle erst nach erfolgreicher lokaler Prüfung in der GUI im Modus **Nur beobachten** aktivieren.

```json
{
  "enabled": ["storage", "kopia", "sabnzbd"],
  "kernel_summary": true,
  "kopia": {
    "container": "kopia",
    "protected_summary": true,
    "discover_extra": true,
    "sources": {"/source/stacks": "Docker-Stacks"},
    "summary_sources": ["/source/stacks"]
  },
  "sabnzbd": {"container": "sabnzbd", "container_history": true}
}
```

- Unter **Datenträger und Einhängepunkte** den Filter `kernel` zulassen. Der erste Lauf liest die letzten fünf Minuten. Danach zählt der Beobachter ab dem Ende des letzten erfassten Zeitfensters. Er prüft höchstens 4097 Journalzeilen und 24 Stunden. Das Fenster endet fünf Sekunden vor dem Abruf. Bei angeschnittenen Zeitfenstern erscheint eine Warnung. Bereits gelöschte oder verspätet eintreffende Journaleinträge lassen sich nicht immer erkennen.
- Unter **Kopia-Sicherungen** kann das maximale Alter in Stunden eingestellt werden. `sources` legt erwartete Quellpfade mit Anzeigenamen fest. `discover_extra` erfasst weitere Quellen unter pseudonymen Kennungen. Für zentrale Sicherungen in `summary_sources` werden die aktive systemd-Instanz und vorhandene Versandbelege geprüft. Ein überfälliger letzter Erfolg bleibt auch während eines neuen Laufs sichtbar.
- Unter **SABnzbd-Verlauf** nach Kategorie filtern. Die Abfrage liest höchstens die letzten 200 Aufträge. Der erste Abruf setzt den Ausgangsstand. Nur neue oder geänderte Abschlüsse lösen Ereignisse aus. Mehr als 200 neue Abschlüsse zwischen zwei Abfragen können Lücken verursachen. Die lokale Variante erfordert `sabnzbd`, UID und GID 1000, `/lsiopy/bin/python3`, eine private `/config/sabnzbd.ini` und die API unter `127.0.0.1:8080/api` im Container. Sie liefert Auftragskennungen als Hash, Kategorie, Status und Zeitpunkt. Der Schlüssel, Rohmeldungen und Auftragsnamen bleiben im Container. Bei abweichenden Installationen steht die direkte API mit separater Schlüsseldatei zur Verfügung.

## Geschützte Berichte

Die Timer für Kernel und Kopia arbeiten unabhängig. Für SABnzbd ist keiner der beiden Timer erforderlich. Der optionale [Nachtlaufbericht](../NACHTLAUF37.md) hat einen eigenen Timer. Installation und Aktualisierung erfolgen auf dem Host durch die Administration aus geprüften, ausschließlich von root beschreibbaren Dateien. Die Beispiele verwenden die in den Units festgelegten Pfade.

| Dienst | Quelle und Ausgabe | Takt |
|---|---|---|
| `books-kernel35` | `collector.py` liest Kernelmeldungen und schreibt Sekunden mit Fehler- oder USB-Zählern in `/var/lib/books-kernel35/summary.json`. Nur der Dienst erhält die Zusatzgruppe `systemd-journal`. | 20 Sekunden |
| `books-meta35` | `backup_meta.py` liest als root die lokalen Kopia-Ausnahmen und Bestätigungen. `/var/lib/books-meta35/summary.json` enthält gehashte Kennungen, Zeitangaben und die Prozessidentität der zentralen Sicherung. | 30 Sekunden |

Der Kopia-Bericht erwartet root-eigene, gegen fremde Schreibzugriffe geschützte Verzeichnisse `/etc/notify-watch` und `/var/lib/stacks-backup`. Die optionalen Dateien darin heißen `kopia-retired-sources.json` (Liste stillgelegter Pfade), `snapshot-notification-receipts.json` (Snapshot-ID mit `enqueued_at` in Unix-Sekunden) und `running.json` (`started`, `owner_pid`, `invocation_id`). Die direkte Angabe von `retired_file`, `receipt_file` oder `running_file` ist mit `protected_summary` unvereinbar. Ohne diese zentrale Sicherungssteuerung kann Kopia auch ohne den Metadatenbericht arbeiten.

1. Für den Kernelbericht ein eigenes Systemkonto und eine gleichnamige Gruppe `books-kernel35` ohne Login einrichten. Die Dateien der gewählten Dienste aus diesem Verzeichnis unter `/usr/local/lib/books-kernel35/` (Python) und `/etc/systemd/system/` (Units) als root mit Modus 0644 installieren.
2. Das jeweilige Ausgabeverzeichnis mit Modus 0750 anlegen. Der Eigentümer ist beim Kernelbericht `books-kernel35`, beim Kopia-Bericht `root`. Für einen Benutzerbeobachter die ACL am jeweiligen Verzeichnis setzen. Die 1000 nur nach Prüfung der tatsächlichen Beobachter-UID übernehmen. Ein Beispiel für den Kernelbericht folgt unten.
3. Units mit `systemd-analyze verify` prüfen, `systemctl daemon-reload` aufrufen und den gewählten Dienst einmal starten. Ein erfolgreicher Einmallauf endet mit `Result=success`. Die Datei muss Modus 0640 haben und unter der Beobachter-UID lesbar sein. Dann den zugehörigen Timer mit `systemctl enable --now` aktivieren.
4. Berichte über 90 Sekunden, unplausible Eigentümer, Links und beschädigte Felder führen zu einem Prüffehler. Die Prüfung der Einhängepunkte läuft bei fehlendem Kernelbericht weiter. Vor Entfernen eines Timers die zugehörige Quelle in der Hostkonfiguration und im Überwachungsprofil umstellen.

```sh
setfacl -m u:1000:r-x,g::---,m::r-x,o::---,d:u::rwx,d:u:1000:r--,d:g::---,d:m::r--,d:o::--- /var/lib/books-kernel35
```
