# Optionale Zeitsteuerung für Linux-Hosts

Dieses Profil richtet sich an Hosts mit einem bereits eingerichteten, geprüften Nachtlauf unter systemd. Das Docker-Image aktiviert und installiert keine Hostkomponenten. Ohne `BA40_PLAN=host` gilt die bisherige [Hostanbindung](../HOST22.md). Beide Verfahren dürfen nie gleichzeitig Aufträge für denselben Zeitraum auslösen.

## Komponenten

- `plan40.py` und `books-audio-plan40.service` bilden den Zeitgeber. Er startet nur vier fest vorgegebene, lokal genehmigte Dienste. Die Ausführungsprogramme einschließlich ihrer Medienprüfungen, Sperren, Sicherungen und Wiederanläufe stellt der Betreiber bereit.
- [host_live40.py](../host_live40.py) liefert ausschließlich aktuelle Ressourceninformationen am lokalen Socket. Es benötigt die passenden Hostmodule, ein lokal geprüftes Manifest, die Freigabe der 28 Vorlagen, die nativen Wiedergabeadapter und systemd-Zugangsdaten für die Downloadabfragen. Für dieses Profil bleiben `compare_only40` intern auf `true` und `owner` leer. Damit besitzt der Auskunftsdienst keine Startbefugnis.
- [managed40.py](../managed40.py) im Anwendungscontainer liest den Status und schreibt die gewünschte Medienpause. Die Anwendung erhält weder einen Docker-Socket noch Zugriff auf die geschützten Arbeitsprogramme.

## Unterstütztes Profil

| Dienst | Ortszeit Europe/Berlin | Verhalten |
|---|---|---|
| media-nightly | 19:45 und 22:00 | Vorlauf und Medienphase, gemeinsam pausierbar |
| stacks-backup | 01:30 | Letzten verpassten Termin seit der Inbetriebnahme nachholen |
| snapraid-guard | 04:00 | Schutzauftrag |
| storage-maintenance-retry | 04:15 bis 06:45 alle 15 Minuten | Prüfung auf nötigen Wiederanlauf |

Zeiten, Zeitzone, Dienstnamen und Programmaufrufe sind im geprüften Hostprofil festgelegt. Die Oberfläche kann den Medienlauf pausieren und fortsetzen. Sie ändert keine Startbefehle und kann die drei Schutzaufträge nicht deaktivieren. Bei einer fehlenden oder ungültigen Plandatei bleibt nur der Medienlauf pausiert. Das setzt voraus, dass die Hostprüfung selbst erfolgreich ist.

## Vor einer Übergabe prüfen

1. Bisherige Timer, Dienste, Freigaben, Zugänge, Sperren, Status und letzte Ausführung sichern. Die vier statischen One-shot-Dienste unter `/etc/systemd/system` müssen den Aufrufen in `COMMANDS` entsprechen. Für einen abweichenden Host zuerst Pfade, Eigentümer, Zeitzone und Dienstverträge einzeln prüfen. Die Beispieldateien enthalten keine persönlichen Schlüssel oder Installationseinstellungen.
2. Dieses Profil erwartet die App-Daten auf dem Host unter `/opt/stacks/book-progress-sync/state`. Stack-, State- und Control-Verzeichnis gehören UID und GID 1000 und verwenden Modus 0700. Die Datei `control/plan40.json` verwendet 0600. Vorfahren oberhalb des Stacks müssen root gehören und vor fremden Schreibzugriffen geschützt sein. Die Anbindung benötigt `BA38_EXEC_SOCKET=/exec-bridge/agent.sock` und den schreibgeschützten Mount `/run/books-audio-host:/exec-bridge:ro`. Den separaten Beobachtersocket erhalten.
3. Der Zeitgeber erwartet seinen Code unter `/usr/local/lib/books-audio/plan40.py` und zwei root-eigene Dateien mit Modus 0600 unter `/var/lib/books-audio-plan40`. Die lokale `policy.json` enthält für jeden Dienst unter `pins` die geprüften absoluten Pfade und SHA-256-Werte von Unit, ausführbarer Datei und sämtlichen Ergänzungen. Unter `drops` stehen die jeweiligen Ergänzungspfade in systemd-Reihenfolge. Die `clock.json` hält den Zustand je Termin fest. Nur bei der Ersteinrichtung ohne alten Stand mit `seed(int(time.time()))` initialisieren. Bei Updates beide Dateien sichern und erhalten.
4. Eine Übergabe erfolgt ausschließlich nach bestätigter Funktionsprüfung im Leerlauf. Vor dem ersten Start konkurrierende Zeitgeber und den früheren Vergleichsaufruf aus der aktiven Konfiguration entfernen. Auch deaktivierte alte Timerdateien blockieren das Profil. Die Anwendung muss im aktiven Wartungsmodus mit `BA40_PLAN=host` arbeiten. Anschließend den Zeitgeber und die Rückmeldung in der Wartungsansicht kontrollieren. Die App akzeptiert einen Status bis 75 Sekunden nach der Erfassung.
5. Bei einem Abbruch nach Reservierung eines Termins das Ergebnis im Dienstprotokoll prüfen. Einen unbestätigten Start nicht blind wiederholen. Vor einer Rückkehr zunächst den neuen Zeitgeber anhalten, laufende Aufträge und bereits erledigte Termine abgleichen und erst dann frühere Zeitgeber wiederherstellen.

Die mitgelieferten Tests laufen aus dem Projektverzeichnis ohne echte Dienstaufrufe.

```sh
python3 -B -m unittest test_plan40 test_host_live40
```

## Ergebnisanzeige ab Beta 59

Der Planer liest abgeschlossene Vorgänge in `/var/lib/storage-maintenance` und `/var/lib/snapraid-guard` auf dem Zustandslaufwerk. Er liefert nur einen zeitlich passenden, geprüften Beleg für den letzten regulären Termin um 04:00 Uhr. Ein späterer Nachholversuch ist ein eigener Vorgang. Fehlt der Beleg, bleibt der Abschluss offen. Der Zustand von `lidarr-dubletten.service` ist unabhängig. Exit 0 kann auch eine Vertagung bedeuten.

Wer einen lokalen Dublettenprüfer verwendet, kann die beiden Funktionen aus `dedup_guard59.py` im isolierten Worker verwenden. `protected_category(name, reserved)` prüft den ersten Pfadteil gegen die vollständige Menge der mit `casefold()` normalisierten Eingangsordner. Die Prüfung muss vor der Gruppierung einzelner Downloads stattfinden. `initial_snapshot(read, error_type, deadline, stats)` ist nur für die erste, rein lesende Bestandsaufnahme vorgesehen. Es erwartet eine monotone absolute Frist in Sekunden und wiederholt nur den Fehlercode `clients_unavailable`. Bei einem Timeout, einer geänderten Warteschlange oder einer bereits begonnenen Änderung bleibt der Abbruch verbindlich. Die vorhandenen Dateiprüfungen bleiben erforderlich.

Die Funktion in `library59.py` berechnet die Grenze für den allgemeinen Jellyfin-Scan im nativen Ablauf. Die Berechnung verwendet Mitternacht des betreffenden Nachtlaufs in Berliner Zeit. Die Vorlage, die Freigabe und das Zeitbudget des nativen Programms müssen übereinstimmen.

`lidarr-dubletten-59.conf` ist ein optionaler systemd-Zusatz für den geschützten Starter mit fest vorgegebenen Programmen und festem Zielkonto. Er beschränkt die Linux-Capabilities dieses Starters auf den Wechsel von Benutzer und Gruppen. Vor dem Einsatz die vorhandene Unit und den Starter prüfen. Das Zielkonto muss nach dem Wechsel unprivilegiert sein, ohne wirksame oder vererbbare Umgebungs-Capabilities. Diesen Zusatz nicht bei einem allgemeinen Python-Dienst oder Container verwenden.
