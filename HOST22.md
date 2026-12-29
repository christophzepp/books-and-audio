# Nachtlauf auf dem Linux-Host einrichten

Die Hostbrücke ist optional. Sie liefert Books & Audio aktuelle Messwerte und führt einzeln zugelassene Aufgaben aus. Der Fortschrittsabgleich bleibt davon getrennt. Ohne gültigen Hostbericht warten die neuen Musik- und Hörspielimporte sowie die geplanten Hostaktionen. Das gilt auch nachts.

**Ab Beta 36** sind [Medienvorlagen und Zeitvergleich](BETA36.md) optional verfügbar. Die Vorlage prüft die tatsächliche Aufgabenkennung, die freigegebene Aktion und das Zeitbudget. Der reine Beobachter hat keine Ausführungsrechte. Den Dienst in einem bestehenden Stack zuerst im Vergleichsmodus belassen.

## Zeitsteuerung ab Beta 41

Für einen Host mit vier statischen Wartungsdiensten steht ein separates [Hostprofil zur aktiven Zeitsteuerung](host_plan40/README.md) bereit. In diesem Profil löst ausschließlich der Zeitgeber von Books & Audio die vier Dienste aus. Die folgenden Hinweise zum Parallelvergleich gelten für den Betrieb vor einer Übergabe.

## Native Medienplanung ab Beta 40

Die Weboberfläche zeigt unter **Wartung → Ausführung auf dem Server** den Vergleichsmodus, die bestätigten Vorlagen, die Übergabeschnittstelle sowie die beiden Downloadquellen. Ein bestätigter Timerabruf bescheinigt die Verbindung. Erst ein vollständig geprüfter Plan erlaubt die Übernahme.

Der Vergleich hält vor jedem Start eine bedingte Entscheidung fest. Damit lassen sich auch mehrere aufeinanderfolgende Starts zwischen zwei Messungen prüfen. Jede Abhängigkeit braucht ihren eigenen Abschlussbeleg aus derselben Nacht. Der Beleg muss zeitlich vor dem nächsten Start liegen. Ein Wechsel der Verbindung, der Nacht, des Plans oder eine zu alte Messung macht die Vorhersage unbrauchbar. Die Nachsuche braucht zusätzlich eine schon beim Medienabschluss bestätigte Sicherung. Ein fehlender Beleg zählt nie als Übereinstimmung.

### Geschütztes Medienprofil

`host_profile40.py` bietet ein separates Profil für den nativen Nachtlauf mit 28 genehmigten Vorlagen. Es verwendet die vorhandenen lokalen Medienmodule, den exklusiven Nachtlauf-Lock und die vier Sperren für Sicherung, Speicherwartung, SnapRAID und Layoutänderungen. Die bisherigen Sicherheits-, Wiederanlauf- und Sicherungsdienste bleiben notwendig. Andere Installationen können weiterhin die allgemeine Hostbrücke nutzen.

Für dieses Profil müssen in einem root-eigenen Programmverzeichnis `/usr/local/lib/books-audio` die acht Dateien `host22.py`, `host38.py`, `host_probe22.py`, `host_activity40.py`, `host_profile40.py`, `host_watch36.py`, `media_plan36.py` und `media_adapter36.py` vorliegen. Die Datei `/etc/books-audio/manifest.json` enthält genau deren absolute Pfade und den von `/etc/books-audio/host22.json` als Schlüssel. Jeder Wert ist der zugehörige SHA-256-Dateihash. Die Konfigurationsdateien gehören root und haben Modus 0600. Programmdateien und Verzeichnisse dürfen nur durch root veränderbar sein. Bei jeder Änderung der Programmdateien oder des Plans die zulässigen Änderungen einzeln prüfen, sichern und die Prüfsummen abgleichen.

* **Vergleich** · `/usr/bin/python3 -ISB /usr/local/lib/books-audio/host_profile40.py` ohne Argumente, `owner` leer und `compare_only40` auf `true`. Eine Anmeldung am Server ist für den laufenden Dienst nicht erforderlich. Die systemd-Unit verwendet eine eigene Laufzeit- und Zustandsablage unter `/run/books-audio-host` und `/var/lib/books-audio-host`. Der bestehende Beobachter für ntfy bleibt separat erreichbar. Den Container nur mit dem Socket-Verzeichnis verbinden.
* **Hostvertrag** · Die Funktion `profile()` prüft die exakten lokalen Pfade und Programme dieses Profils sowie die freigegebenen Vorlagen. `watch36`, `night36` und `execution38` müssen aktiv sein. Die integrierte Messung heißt `live40`. Die Konfiguration `native_hashes40` enthält die geprüften SHA-256-Werte mindestens für den ursprünglichen Runner, seine NeutArr-Anbindung, den Jellyfin-Adapter und beide Wiedergabeprüfungen. Nach einer Änderung dieser Programme dürfen die Prüfsummen erst nach erneuter fachlicher Prüfung übernommen werden.
* **NeutArr** · Der Einstieg `/usr/bin/python3 -ISB /usr/local/lib/books-audio/host_watch36.py` kann die bisherige einzelne Startzeile des originalen Mediendienstes ersetzen, wenn diese ausschließlich den geprüften Runner aufruft. Zusätzliche Schutzaktionen und Nacharbeiten der Unit erhalten. Die Messung erfolgt in derselben Ausführung und mit derselben Sperre. Nur die bestätigte Übergabe mit leerer Warteschlange und passender Laufkennung zählt. Ein Ersatzbefund aus dem lokalen Journal bleibt eine Rückstellung. Keine zweite Zeitsteuerung einrichten.
* **Downloads** · Die Ports in `download_ports40` heißen `sabnzbd` und `tidarr`. Die API-Schlüssel stellt systemd als gleichnamige private Dateien über `LoadCredential` bereit. Beide Anfragen gehen ausschließlich an Loopback. SABnzbd muss eine leere aktive Warteschlange und den Zustand Idle melden. Tidarr wird über seine vollständige native Warteschlange geprüft. Unvollständige Antworten oder fehlende Zugangsdaten halten die betroffenen Suchen zurück. Die App erhält nur Zustände. Für den allgemeinen Sammler in `host_resources22.py` kann alternativ `downloads40` mit `port` und `key_file` pro Quelle verwendet werden.
* **Plattenruhe** · Optional enthält `drive_mounts40` die geprüften ext4-Einhängepunkte der Datenplatten mit ihren Dateisystem-UUIDs. `media_devices` muss dieselben Einhängepunkte enthalten. Das Profil gleicht Mountinfo, udev und die gelesenen oder geschriebenen Sektoren der jeweiligen physischen Platte ab. Bei unklarer Zuordnung oder fehlender Aktivität gilt keine Tagesfreigabe. Die Messung öffnet keine Mediendatei.
* **Jellyfin** · Für RefreshLibrary können nach Prüfung der nativen Unterstützung 300 Sekunden Bestätigungszeit für einen Abbruch statt der bisher ebenfalls gültigen 60 Sekunden genehmigt werden. Dies erfordert dieselbe Einstellung in App und Hostvorlage. Die Bestätigungszeit verlängert keine Annahmefrist für neue Aufträge.

### Wechsel nach erfolgreichem Parallelvergleich

1. Im Vergleichsmodus nach jeder sachlichen Korrektur pausieren, die bisherigen Ergebnisse über **Vergleich neu beginnen** archivieren und fortsetzen. Die App weiter beobachten, bis für alle freigegebenen Aufgaben echte passende Starts und keine widersprüchlichen Entscheidungen vorliegen. Ein erfolgreich abgeschlossener Nachtlauf, inaktive Sperren und geklärte Auftragsjournale sind erforderlich.
2. Im Leerlauf die bisherigen Definitionen und Journale sichern. Den geprüften Planhash als `owner` hinterlegen, `compare_only40` auf `false` setzen und die geänderte Konfiguration im Manifest prüfen. Den Dienst mit dem zusätzlichen Argument `--execute` und den für die freigegebenen Originalmodule erforderlichen Hostrechten betreiben. Ein eingeschränkter Beobachter mit gesperrtem Docker-Zugriff kann keine nativen Containeraktionen übernehmen. Alle zusätzlichen Rechte verbleiben auf dem Host. Die App bekommt weiterhin ausschließlich die definierte Schnittstelle.
3. Die Brücke neu starten. Einen neuen Timerbeleg aus der GUI prüfen. Erst vor der bestätigten Übergabe den originalen Timer deaktivieren und den Plan wie im Abschnitt **Vergleich, Übergabe und Rückkehr** übernehmen. Schlägt eine Prüfung fehl, auf das gesicherte Vergleichsprofil zurückwechseln und den ursprünglichen Timer kontrolliert wieder aktivieren. Timerdatei, Originalmodule, Auftragsjournal und Schutzdienste bleiben erforderlich.
4. Im nativen Profil liegt das Auftragsjournal der Hostbrücke unter `/var/lib/books-audio-host/compare.sqlite`. Der native Adapter führt sein zweites Journal unter `/var/lib/media-nightly/books-media36.json`. Bei einem ungeklärten Ergebnis beide Journale und die Dienstbelege vor einem weiteren Start prüfen. Der allgemeine Wiederherstellungsbefehl weiter unten bezieht sich nur auf das Standardjournal der allgemeinen Brücke.

## Ausführung ab Beta 38 prüfen

Unter **Wartung → Nachtlauf im Vergleich → Ausführung auf dem Server** zeigt die App die Verbindung, die auf dem Host genehmigten Aufgaben und die Übereinstimmung der Vorlagen an. **Ausführung testen** fragt über einen fest vorgegebenen Auftrag ausschließlich den Zustand von `media-nightly.timer` ab. Der Host liest dazu mit `systemctl show` die exakte Unit-Kennung und ihren Lade- und Aktivitätszustand. Ein fehlender oder fehlerhafter Timer liefert keinen Erfolgsbeleg.

Die App prüft die direkte Antwort und liest den Beleg mit derselben Auftragskennung erneut aus dem Hostjournal. Ein neuer Prüfauftrag verwendet eine neue Zufallskennung. Der Host speichert höchstens 64 Prüfbelege getrennt von den nächtlichen Aufträgen. Der Test zählt für die Übergabe nur auf der aktuellen Hostverbindung und für den unveränderten Plan, höchstens 24 Stunden. Auch ein fehlgeschlagener erneuter Test macht den vorherigen Beleg unbrauchbar. Der Test ändert weder Timer noch Medien. Die Belege für echte Starts im Parallelvergleich bleiben davon unabhängig.

### Optionaler Prüfbetrieb ohne Rootzugriff

Mit dem separaten Dienst `host38.py` lässt sich der Weg vom Browser über die Auftragswarteschlange zum Host und zurück schon vor der Installation der vollständigen Brücke prüfen. Der Benutzerprozess akzeptiert nur die Statusabfrage und den festgelegten Timerprüfauftrag. Er kann keinen Wartungsauftrag übernehmen. Voraussetzung ist ein vorhandener privater Socket-Ordner des Beobachters mit Modus `0700`. Container und Benutzerprozess müssen dieselbe numerische UID verwenden. Aus dem geprüften Quellverzeichnis als dieser Benutzer starten.

```sh
install -d -m 0700 "$HOME/.local/share/books-audio-exec38"
install -m 0600 host22.py host38.py "$HOME/.local/share/books-audio-exec38/"
/usr/bin/python3 -ISB "$HOME/.local/share/books-audio-exec38/host38.py" \
  --socket "$HOME/.local/share/books-audio-ntfy35/socket/execute38.sock" \
  --state "$HOME/.local/share/books-audio-exec38"
```

In Dockge für den Dienst mit dem vorhandenen Mount des Socket-Ordners unter `/host-bridge` den Eintrag `BA38_EXEC_SOCKET: /host-bridge/execute38.sock` unter `environment` ergänzen. Den grünen Testbeleg im Modus „Prüfbetrieb“ nur für die Verbindung verwenden. Während des Tests bleiben alle echten Nachtlaufaufträge beim bisherigen Timer. Für die spätere Übergabe den Prüfdienst beenden und den Pfad auf die vollständige Brücke umstellen.

## Voraussetzungen und Installation

Das Beispiel verwendet Linux mit systemd, Python 3.11 oder neuer samt Zeitzonendaten, Docker CLI und lokalen NVMe-Pfaden. Die Hostdateien benötigen nur die Python-Standardbibliothek. Die Brücke läuft mit Hostrechten. Programmdateien, übergeordnete Ordner, Konfiguration, Hilfsprogramme und Zustandsbelege müssen vor Änderungen durch den Container und andere Benutzer geschützt sein.

Im geprüften Quellverzeichnis als root ausführen.

```sh
install -d -m 0755 /usr/local/lib/books-audio /run/books-audio-host
install -d -m 0700 /etc/books-audio /var/lib/books-audio-host
install -o root -g root -m 0644 host22.py host38.py host_probe22.py host_resources22.py ntfy_host35.py ntfy_apps35.py ntfy_inputs35.py media_plan36.py media_adapter36.py night_host36.py host_watch36.py /usr/local/lib/books-audio/
```

Vorhandene Timer und Helfer zunächst weiterbetreiben. Die Brücke erwartet die installierten Units `media-nightly.service` und `media-nightly.timer`. Sie liest die alte Planung aus einem fortlaufend aktualisierten Nachtbericht. Wer andere Units oder Berichtsformate nutzt, braucht dafür eine passende lokale Anbindung. Die Installation richtet keinen Ersatz für fehlende Messquellen ein.

## Hostkonfiguration

`/etc/books-audio/host22.json` als root mit Modus `0600` anlegen. Das folgende Beispiel startet im Vergleichsbetrieb mit leerem `owner`. **Alle Beispielwerte an den Host anpassen**, besonders Geräte, Units, URLs, Sperrdateien und vorhandene Berichtspfade. Für eine erste Diagnose ohne Auftragsfreigabe `approved` auf `[]` setzen.

```json
{
  "zone": "Europe/Berlin",
  "gid": 1000,
  "execution38": true,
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

### Gemeinsamer Betrieb mit dem bisherigen Beobachter

Wenn unter `/host-bridge` schon der reine ntfy- und Nachtlaufbeobachter läuft, seinen Mount beibehalten. Die vollständige Brücke mit `"execution38": true` gesondert einbinden. Folgende Einträge unter den bestehenden Schlüsseln ergänzen.

```yaml
environment:
  BA38_EXEC_SOCKET: /exec-bridge/agent.sock
volumes:
  - /run/books-audio-host:/exec-bridge:ro
```

Die Bestandsaufnahme und die ntfy-Überwachung bleiben auf `BA22_HOST_SOCKET` mit dem Standardpfad `/host-bridge/agent.sock`. Die neue Verbindung ist allein für Ressourcenbelege, Freigaben, Ausführung und Auftragsrückfragen zuständig. Ist der getrennte Ausführungsdienst nicht erreichbar, bleiben neue Hostaufträge gesperrt. Eine Ausführung über den Beobachter als Ersatz gibt es nicht.

Für den nativen Nachtlauf die unter [Beta 36](BETA36.md) beschriebenen Pfade, Schutzdienste und Programme prüfen. `python3 -B night36.py --templates` erstellt die 28 Vorschläge für `approved`. Die Ausführung erfolgt über `media_adapter36.py` mit der ursprünglichen exklusiven Mediensperre. Die Freigaben müssen zu den tatsächlich verwendeten Vorlagen passen. Der Host selbst behält die Kontrolle über `owner`, Sperren, Programmdateien und Zugänge.

## Vergleich, Übergabe und Rückkehr

1. **Vergleichen.** Alten Timer eingeschaltet lassen. In der GUI aktive Aufgaben mit passenden Phasennamen, Wochentagen und Ressourcen anlegen. Die Wartungsnacht beginnt um 12 Uhr Ortszeit. Standardmäßig liegt das Importfenster bei 22 bis 0 Uhr. Für den Vergleich den Prüftakt auf 10 bis 30 Sekunden setzen. Früh genug vor dem ersten Start beobachten. Den Schutzplan für Backup, SnapRAID und Speicherwartung beibehalten. Konflikte sperren die betroffenen Ressourcen, die Brücke führt jeweils nur einen Auftrag aus.
2. **Nachweise prüfen.** Unter Wartung → Vergleich & Laufbericht muss es je aktiver Aufgabe einen passenden echten Start und für den Plan keine abweichende Entscheidung geben. Bei Fehlern Ursache beheben, Vergleich pausieren, „Vergleich neu beginnen“ und fortsetzen. Die alten Ergebnisse werden archiviert. Eine reine Wartezeit genügt nicht.
3. **Übergabe vorbereiten.** Im Leerlauf nach erfolgreichem Nachtlauf die Plan-Kennung aus „Vergleich & Laufbericht“ in `owner` eintragen. Konfiguration prüfen und `systemctl restart books-audio-host.service` ausführen. Erneut **Ausführung testen** wählen. Die Bestätigung muss vom Ausführungsdienst stammen. Bericht, Ergebnis von `media-nightly.service`, Sperren und offene Aufträge kontrollieren. Der letzte erfolgreiche Lauf muss innerhalb der letzten 48 Stunden begonnen haben.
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
