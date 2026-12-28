# Nachtlauf auf dem Linux-Host einrichten

Die Hostbrücke ist optional. Sie liefert Books & Audio aktuelle Messwerte und führt einzeln zugelassene Aufgaben aus. Der Fortschrittsabgleich bleibt davon getrennt. Ohne gültigen Hostbericht warten die neuen Musik- und Hörspielimporte sowie die geplanten Hostaktionen. Das gilt auch nachts.

**Ab Beta 36** sind [Medienvorlagen und Zeitvergleich](BETA36.md) optional verfügbar. Die Vorlage prüft die tatsächliche Aufgabenkennung, die freigegebene Aktion und das Zeitbudget. Der reine Beobachter hat keine Ausführungsrechte. Den Dienst in einem bestehenden Stack zuerst im Vergleichsmodus belassen.

## Voraussetzungen und Installation

Das Beispiel verwendet Linux mit systemd, Python 3.11 oder neuer samt Zeitzonendaten, Docker CLI und lokalen NVMe-Pfaden. Die Hostdateien benötigen nur die Python-Standardbibliothek. Die Brücke läuft mit Hostrechten. Programmdateien, übergeordnete Ordner, Konfiguration, Hilfsprogramme und Zustandsbelege müssen vor Änderungen durch den Container und andere Benutzer geschützt sein.

Im geprüften Quellverzeichnis als root ausführen.

```sh
install -d -m 0755 /usr/local/lib/books-audio /run/books-audio-host
install -d -m 0700 /etc/books-audio /var/lib/books-audio-host
install -o root -g root -m 0644 host22.py host_probe22.py host_resources22.py ntfy_host35.py ntfy_apps35.py ntfy_inputs35.py media_plan36.py media_adapter36.py night_host36.py host_watch36.py /usr/local/lib/books-audio/
```

Vorhandene Timer und Helfer zunächst weiterbetreiben. Die Brücke erwartet die installierten Units `media-nightly.service` und `media-nightly.timer`. Sie liest die alte Planung aus einem fortlaufend aktualisierten Nachtbericht. Wer andere Units oder Berichtsformate nutzt, braucht dafür eine passende lokale Anbindung. Die Installation richtet keinen Ersatz für fehlende Messquellen ein.

## Hostkonfiguration

`/etc/books-audio/host22.json` als root mit Modus `0600` anlegen. Das folgende Beispiel startet im Vergleichsbetrieb mit leerem `owner`. **Alle Beispielwerte an den Host anpassen**, besonders Geräte, Units, URLs, Sperrdateien und vorhandene Berichtspfade. Für eine erste Diagnose ohne Auftragsfreigabe `approved` auf `[]` setzen.

```json
{
  "zone": "Europe/Berlin",
  "gid": 1000,
  "owner": "",
  "stack_root": "/opt/stacks",
  "media_devices": ["sdb", "sdc"],
  "max_load": 6,
  "resources": "/var/lib/books-audio-host/resources.json",
  "night_report": "/var/lib/media-nightly/current.json",
  "backup_receipt": "/var/lib/stacks-backup/receipt.json",
  "probe": ["/usr/bin/python3", "/usr/local/lib/books-audio/host_probe22.py"],
  "guards": {
    "backup": "stacks-backup.service",
    "snapraid": "snapraid-sync.service",
    "storage": "storage-maintenance.service"
  },
  "locks": ["/run/lock/stacks-backup.lock", "/run/lock/snapraid.lock"],
  "checks": {
    "jellyfin": {
      "kind": "jellyfin", "url": "http://127.0.0.1:8096/Sessions",
      "token_file": "/etc/books-audio/jellyfin.key", "header": "X-Emby-Token", "prefix": "",
      "resources": ["media", "gpu"]
    },
    "audiobookshelf": {
      "kind": "audiobookshelf", "url": "http://127.0.0.1:9060/status",
      "path": ["playing"], "resources": ["media"]
    },
    "downloads": {
      "kind": "queue", "url": "http://127.0.0.1:9060/status",
      "path": ["activeDownloads"], "resources": ["disks"]
    }
  },
  "approved": [
    {
      "id": "jellyfin-check",
      "template": {
        "kind": "container", "target": "media/jellyfin", "action": "check",
        "params": {}, "resources": ["media"]
      },
      "max_minutes": 2,
      "after_backup": false
    }
  ]
}
```

- **Sperren** müssen mindestens zwei unterschiedliche vorhandene reguläre Dateien sein, auf denen die tatsächlichen Sicherungs- und Speicherprozesse exklusives `flock` halten. Die Brücke fordert während der Ausführung gemeinsame Sperren an. Leere Ersatzdateien ohne Beteiligung der anderen Dienste bieten keinen Schutz. Fehlende, aktive oder fehlgeschlagene Schutzdienste sperren Starts.
- **Messungen** benötigen die drei Namen im Beispiel. Port 9060 steht für eine vorhandene lokale Statusquelle mit etwa `{"playing":[],"activeDownloads":[]}`. Sie gehört nicht zum Lieferumfang. Je Quelle URL, optionalen JSON-Pfad und Ressourcen einstellen. `queue` und `audiobookshelf` werten eine nichtleere Liste als belegt, `boolean` erwartet einen Wahrheitswert. `jellyfin` prüft die Sitzungsliste auf `NowPlayingItem`. Ein Abruffehler markiert die betreffende Ressource als belegt. Bei Bedarf weitere Prüfungen unter `checks` hinzufügen. Optionale `host_checks` sind eine Liste aus `{"argv":["/usr/local/sbin/check-encoder"],"resources":["gpu"]}`. Nur die Ausgabe `idle` bei Exitcode 0 meldet frei.
- **Zugänge** ausschließlich über root-eigene Token-Dateien mit Modus `0600` einlesen. Standard ist `Authorization` mit Präfix `Bearer `. Zieladressen ohne Benutzername, Passwort, Abfrageparameter oder Fragment angeben. Nur vertrauenswürdige lokale Endpunkte verwenden, außerhalb des Hosts HTTPS. Die Abfragen folgen keinen Weiterleitungen.
- **Plattenruhe** erfordert die vollständige Liste der tatsächlichen Gerätenamen unter `/sys/class/block`. Nach einem Umbau oder Neustart prüfen. Der Sammler vergleicht eine Sekunde lang Sektorzähler. Tagsüber gilt der Nachweis nur bei beobachteter Aktivität aller konfigurierten Geräte. Eine laufende, momentan ungenutzte Platte bleibt dabei unbekannt. Die Messung selbst öffnet keine Mediendateien und fragt kein SMART ab.
- **Vorlagen** unter Wartung → Aufgaben anlegen und den dort angezeigten JSON-Block prüfen. Kennung, Ziel, Aktion, Parameter und sortierte Ressourcen exakt übernehmen. Jede Aufgabe braucht eine eindeutige Kennung. Den angezeigten Fingerabdruck je Kennung prüfen. Verschiedene Kennungen dürfen dieselbe Vorlage verwenden. `max_minutes` begrenzt die GUI-Laufzeit. `after_backup` auf beiden Seiten gleich setzen. `container` erwartet genau einen Container zu `Projekt/Dienst` und unterstützt `check`, `pause`, `resume`, `stop` und `start`. Die Prüfung bestätigt den Zustand „running“. Start und Fortsetzung gelten nur für dieselbe zuvor von dieser Brücke gestoppte oder pausierte Container-ID.
- Für `app` und `program` zusätzlich feste Argumentlisten `"argv":["/usr/local/sbin/media-scan"]` und `"verify":["/usr/local/sbin/verify-media-scan"]` **neben** `template` hinterlegen. Beide Programme müssen erfolgreich abschließen. GUI-Parameter werden nicht in Befehle eingesetzt. Nur eindeutig wirkungslose Fehlercodes in `no_effect_codes` eintragen. Das optionale Feld `replacement` bleibt ohne geprüften Ersatzsuchhelfer weg. Es erwartet eine feste Argumentliste mit absolutem Programmpfad, liest die Kennungen `id`, `album`, `release`, `event` über JSON auf Standardeingabe und benötigt die gleiche `id` mit `"verified":true` als Antwort. `max_replacements` ist standardmäßig 1 je Album und Veröffentlichung. Dieser separate Auftrag ist unabhängig von der Übergabe des Nachtlaufs.

### Berichte des bestehenden Nachtlaufs

Der bisherige Dienst muss seinen tatsächlichen Stand schon während der Ausführung atomar bereitstellen. Beispiel für das Datenformat mit fiktiven Zeiten.

```json
{
  "run_id": "night-example",
  "started": "2026-01-03T22:00:00+01:00",
  "status": "running",
  "phases": [
    {"name": "jellyfin-check", "started": "2026-01-03T22:01:00+01:00", "status": "running"}
  ]
}
```

Die Phase muss dieselbe Kennung wie die GUI-Aufgabe tragen. `started`, `running` und `completed` zählen mit der tatsächlichen Startzeit. Ein mit `deferred` beginnender Status zählt mit `finished` als Warten. Nur Entscheidungen der letzten 60 Sekunden werden verglichen. `unknown` oder `may_be_running: true` blockiert die Übergabe. Nach Ende Gesamtstatus `completed` oder `success` und abgeschlossene Phasen korrekt ausweisen. Den letzten Bericht nach der Übergabe lesbar halten. Keinen Erfolg simulieren.

Optionaler Sicherungsbeleg für Aufgaben nach dem Backup, etwa `{"verified":true,"snapshot_id":"example","finished":"2026-01-04T01:42:00+01:00"}`. Er gilt nur mit erfolgreichem Backup-Dienst, höchstens zwölf Stunden und für dieselbe Wartungsnacht. Alle Zeitangaben als Unix-Sekunden oder ISO-Zeit mit Zeitzone liefern. Berichte müssen reguläre root-eigene Dateien bis 1 MiB ohne Schreibrechte für Gruppe oder andere sein.

## systemd und Dockge

Drei Unit-Dateien als root unter `/etc/systemd/system` speichern.

**books-audio-resources.service**

```ini
[Unit]
Description=Books & Audio Ressourcen messen
After=network-online.target docker.service

[Service]
Type=oneshot
User=root
UMask=0077
ExecStart=/usr/bin/python3 /usr/local/lib/books-audio/host_resources22.py
TimeoutStartSec=20
```

**books-audio-resources.timer**

```ini
[Unit]
Description=Books & Audio Messwerte aktualisieren

[Timer]
OnBootSec=5s
OnUnitInactiveSec=15s
AccuracySec=1s
Unit=books-audio-resources.service

[Install]
WantedBy=timers.target
```

**books-audio-host.service**

```ini
[Unit]
Description=Books & Audio Hostbrücke
After=docker.service books-audio-resources.service
Wants=books-audio-resources.timer

[Service]
Type=simple
User=root
UMask=0077
RuntimeDirectory=books-audio-host
RuntimeDirectoryMode=0755
RuntimeDirectoryPreserve=yes
ExecStart=/usr/bin/python3 /usr/local/lib/books-audio/host22.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```sh
systemctl daemon-reload
systemctl enable --now books-audio-resources.timer
systemctl start books-audio-resources.service
/usr/bin/python3 /usr/local/lib/books-audio/host22.py --check
```

Nur bei `"probe_ok": true` und passenden Fingerabdrücken fortfahren. Der Befehl kann auch bei `false` mit Exitcode 0 enden. Aktuelle Messwerte und tatsächlich belegte Ressourcen zusätzlich prüfen. Nach 45 Sekunden ohne neue Messung verliert der Nachweis seine Gültigkeit.

```sh
systemctl enable --now books-audio-host.service
systemctl status books-audio-host.service books-audio-resources.timer
journalctl -u books-audio-host.service -u books-audio-resources.service -n 40
```

In `compose.dockge.yaml` beim gemeinsamen Anwendungsdienst den bereits vorgesehenen Eintrag unter `volumes` aktivieren. Vorhandene Mounts beibehalten.

```yaml
- /run/books-audio-host:/host-bridge:ro
```

Die App verwendet standardmäßig `/host-bridge/agent.sock`. Die Brücke lauscht nur am Unix-Socket mit Eigentümer root und Modus `0660`. Die Host-GID muss der tatsächlich zugeordneten Containergruppe entsprechen. Auch ein schreibgeschützter Mount erlaubt Anfragen an den Socket. Nur dem vorgesehenen Dienst und vertrauenswürdigen Gruppenmitgliedern Zugriff geben. Keinen Docker-Socket, zusätzlichen Netzwerkport oder privilegierten Container einrichten. Nach Hoständerungen die Brücke ausschließlich im Leerlauf neu starten und den Bericht in **Wartung** aktualisieren.

## Vergleich, Übergabe und Rückkehr

1. **Vergleichen.** Alten Timer eingeschaltet lassen. In der GUI aktive Aufgaben mit passenden Phasennamen, Wochentagen und Ressourcen anlegen. Die Wartungsnacht beginnt um 12 Uhr Ortszeit. Standardmäßig liegt das Importfenster bei 22 bis 0 Uhr. Für den Vergleich den Prüftakt auf 10 bis 30 Sekunden setzen. Früh genug vor dem ersten Start beobachten. Den Schutzplan für Backup, SnapRAID und Speicherwartung beibehalten. Konflikte sperren die betroffenen Ressourcen, die Brücke führt jeweils nur einen Auftrag aus.
2. **Nachweise prüfen.** Unter Wartung → Vergleich & Laufbericht muss es je aktiver Aufgabe einen passenden echten Start und für den Plan keine abweichende Entscheidung geben. Bei Fehlern Ursache beheben, Vergleich pausieren, „Vergleich neu beginnen“ und fortsetzen. Die alten Ergebnisse werden archiviert. Eine reine Wartezeit genügt nicht.
3. **Übergabe vorbereiten.** Im Leerlauf nach erfolgreichem Nachtlauf die Plan-Kennung aus „Vergleich & Laufbericht“ in `owner` eintragen. Konfiguration prüfen und `systemctl restart books-audio-host.service` ausführen. Bericht, Ergebnis von `media-nightly.service`, Sperren und offene Aufträge kontrollieren. Der letzte erfolgreiche Lauf muss innerhalb der letzten 48 Stunden begonnen haben.
4. **Umschalten.** Erst jetzt `systemctl disable --now media-nightly.timer` ausführen. Die Unit installiert lassen. In der GUI „Bestätigten Plan übernehmen“ wählen und „Eigene Planung“ kontrollieren. Bei Ablehnung im Vergleichsmodus verbleiben und den bisherigen Timer wieder einschalten. Vor Änderungen an aktiven Aufgaben oder Zeitgrenzen pausieren und wie in Schritt 5 in den Vergleich zurückkehren. Geänderte Vorlagen erneut auf dem Host bestätigen und den geänderten Plan vergleichen. Berichte und Meldekanäle lassen sich unabhängig davon ändern.
5. **Zurückwechseln.** „Nach Auftrag pausieren“ wählen und tatsächliche Ausführungsenden abwarten. Bei geklärtem Zustand „Zurück zum Vergleich“ wählen, `owner` leeren und die Hostbrücke im Leerlauf neu starten. Vor `systemctl enable --now media-nightly.timer` bereits erledigte Phasen und mögliche Nachholstarts kontrollieren. Den Vergleich bei Bedarf fortsetzen. „Vorherige Konfiguration laden“ stellt nur die vorherigen GUI-Einstellungen pausiert wieder her.

Bei `unknown` oder verlorener Bestätigung keine automatische Wiederholung erzwingen. Den realen Zustand der Anwendung, die Helferprotokolle, Container-IDs und beide Auftragsjournale abgleichen. Ungelöste Aufträge können weitere Starts sperren. Die GUI bietet keinen pauschalen Abschluss für unbekannte Ergebnisse. `/var/lib/books-audio-host/jobs.sqlite` und die Anwendungsdaten unter `/state/automation22` gemeinsam konsistent sichern. Weder Journale löschen noch die Brücke während eines laufenden Helferprozesses neu starten.

Die Tests `python3 -m unittest test_host22 test_operations22` prüfen im Projekt mit den Anwendungsabhängigkeiten unter anderem Messwertalter, Sperren, Vergleich, Rückkehr und Containeridentität. Sie ersetzen keinen Parallellauf auf dem tatsächlichen Host.

### Unklaren Auftrag mit lokalem Nachweis abschließen

Die GUI zeigt die Auftragskennung bei unbekanntem Ergebnis. Erst den tatsächlichen Abschluss oder die nachweislich ausgebliebene Ausführung prüfen. Bei unklarer Lage gesperrt lassen. Nach Abgleich und Sicherung beider Journale, bei pausiertem Plan, stillstehenden Helfern und gestoppter Brücke kann die Hostadministration einen existierenden `unknown`-Eintrag bestätigen.

```sh
/usr/bin/python3 /usr/local/lib/books-audio/host22.py --resolve "$AUFTRAGS_ID" done beleg-001
```

Die lokale Belegkennung verweist auf den geprüften Nachweis und darf keine vertraulichen Werte enthalten. `done` bestätigt den Erfolg. `failed` nur bei nachweislich ausgebliebener Wirkung verwenden, da anschließend ein neuer Versuch zulässig sein kann. Die Brücke wieder starten und die Rückmeldung in der GUI vor dem Fortsetzen prüfen. Ein erneuter Abschluss desselben Auftrags ist gesperrt. Die Webanwendung besitzt dieses Hostrecht nicht.
