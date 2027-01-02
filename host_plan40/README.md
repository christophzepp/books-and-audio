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

## Kopia-Nachweis ab Beta 60

Der lesende Hostdienst prüft die Sicherung weiterhin anhand des vollständigen, root-eigenen Belegs in `/var/lib/stacks-backup/last-success.json` und der erfolgreichen, inaktiven Unit `stacks-backup.service`. Die Zeitstempel von `systemctl show` haben Vorrang. Ein einzelner fehlender oder widersprüchlicher Zeitstempel sperrt die Bestätigung.

Sind beide Zeitstempel leer, prüft `host_live40.py` zusätzlich die strukturierten Meldungen von systemd im aktuellen Boot seit lokaler Mitternacht. Der Dienst liest nur die Metadaten von PID 1 für diese Unit. Die drei Ereignisse für Start, erfolgreiche Deaktivierung und Auftragsabschluss müssen dieselbe Aufruf-ID haben. Die Auftragsnummer von Start und Abschluss muss übereinstimmen. Ein weiterer Versuch, ein unklarer Zustand oder fehlender Zugriff auf das Journal lassen den Nachweis offen. Die Sicherung muss innerhalb einer Minute nach dem Start begonnen haben. Zwischen dem Abschluss im Beleg und dem erfolgreichen Auftragsende dürfen höchstens drei Minuten liegen. Der Hostdienst liest den Unit-Zustand anschließend erneut.

Die Grenze um 12 Uhr Berliner Zeit bleibt bestehen. Ein Abschluss vom Vormittag gibt keinen Auftrag der folgenden Nacht frei. Bei einem Update beide Module `host_probe22.py` und `host_live40.py` gemeinsam mit ihren Prüfsummen im lokalen Hostmanifest ersetzen. Es sind keine neuen Startabhängigkeiten, Timer oder Rechte der Anwendung nötig.

## Geplanter Dienstwechsel mit Dockge

`books_audio_roll60.py` ist ein optionaler Filter für einen bestehenden lokalen Docker-Ereigniswächter mit dauerhaftem Statusspeicher. Die Namen in `SERVICES` beschreiben ein bestimmtes Hostprofil mit drei Compose-Diensten. Die Beispieldatei für neue Installationen hat andere Namen. Der Filter wird vom Anwendungscontainer weder installiert noch aufgerufen.

1. Vor dem Wechsel alle drei laufenden Container, ihre Compose-Zuordnung, die Healthchecks sowie das geplante neue Image prüfen. Ein privilegierter Installationsschritt legt im geschützten Verzeichnis `/run/books-audio-roll60` eine root-eigene `permit.json` mit Modus 0600 an. Sie enthält `issued` in Unix-Nanosekunden, `boot`, die bisherigen und neuen Image-IDs `source` und `target` sowie unter `old` je Containername die vollständige `id` und `started` aus Docker. Nur die leere Datei `start` gehört UID und GID 1000 und hat Modus 0600. Das Verzeichnis gehört root und hat Modus 0711.
2. Direkt vor dem Stoppen schreibt das Wechselprogramm die geprüfte neue Image-ID einmalig ohne Zeilenumbruch in `start`. Dafür bleiben 15 Minuten ab Ausstellung. Ein Stoppen wird nur innerhalb von 90 Sekunden nach diesem Signal anerkannt. Ein fehlender oder ungültiger Nachweis belässt die normale Alarmierung.
3. Der Wächter prüft mit `removed` einen bereits entfernten alten Container mit Exitcode 143 und mit `transition` direkt beobachtete Übergänge. Vor dem Zurückstellen einer Meldung speichert er eine ausstehende Kontrolle. OOM, unerwartete Exitcodes, ein erhöhter Neustartzähler oder ein fehlgeschlagener Healthcheck bleiben meldepflichtig.
4. Bei jedem regelmäßigen Abgleich `reconcile` unter derselben Sperre wie die Ereignisverarbeitung aufrufen. Das geprüfte Zielimage muss unter einer neuen ID mit korrekten Compose-Labels laufen. Die beiden Dienste mit Healthcheck müssen `healthy` sein. Für den Wiederherstellungsprüfer zählt der laufende Zustand. Fehlt der Nachweis nach sechs Minuten oder wird die Freigabe ungültig, meldet der nächste Abgleich den unbestätigten Wechsel. Eine Prüfpflicht im dauerhaften Speicher übersteht den Neustart des Wächters.

Die zusätzlichen lokalen Tests starten keine Dienste und senden keine Benachrichtigungen.

```sh
python3 -B -m unittest test_backup60 test_roll60
```

## Dynamisches Bibliotheksfenster und Nachholung ab Beta 62

Die Bibliotheksprüfung behält ihre freigegebene Obergrenze von 90 Minuten. Ein früher Start nutzt wie bisher höchstens die freigegebene Zeit. Beim Start um 22:32:12 Uhr gilt zunächst die Grenze 23:55 Uhr. Nur wenn der selbst gestartete Auftrag weiterhin läuft und Jellyfin neue Fortschrittswerte bestätigt, kann er bis höchstens 00:02:12 Uhr laufen. Jede Verlängerung braucht eine neue Steigerung in den letzten zwei Minuten. Lücken von über 90 Sekunden, Rücksprünge und unplausible Werte zählen nicht. Bei MusicBrainz-Überlastung beträgt ein Schritt zwei Minuten, sonst fünf. Die letzte Verlängerung wird auf die verbleibende Zeit gekürzt. Fehlende Bestätigung der Sperren verhindert zusätzliche Zeit. Nach Mitternacht bleiben Reserven für Sicherung und GPU-Aufgaben erhalten. Für einen fremden Auftrag gelten die bisherigen Grenzen und der schreibgeschützte Beobachtungsmodus.

Vor dem ersten Start kann Tdarr bei einer Wiedergabe bis zu 150 Sekunden auf eine freie Umgebung warten. Eine erneute Zulassungsprüfung erfolgt nur nach bestätigtem Leerlauf ohne Startabsicht, Verarbeitung oder Veröffentlichung. Die Wartezeit zählt zur bisherigen Stunde. NeutArr prüft eine vorübergehende Sperre vor der ersten Übergabe höchstens zwei Minuten erneut. Die ursprünglichen Zeitfenster, der Kopia-Nachweis, der Abgleich der laufenden Aufträge und das Journal gelten weiterhin. Bleibt die Arbeit gesperrt oder ist das Fenster geschlossen, prüft der nächste reguläre Termin den offenen Bedarf. Ein abgebrochener oder bereits übermittelter Auftrag wird in derselben Nacht nicht automatisch erneut gesendet.

Nach der Medienkette prüft der Ablauf bei zurückgestellten Ordnerscans die eigenen Dienstpläne von Lidarr, Readarr, Bookshelf und Chaptarr über lesende API-Aufrufe. Nur ein zeitlich zugehöriger, eindeutig erfolgreicher, geplanter Gesamtauftrag bestätigt den Erfolg. Ein Ende ohne Befehlsbeleg steht in der Oberfläche gesondert. Die Zusatzbelege verändern weder den ursprünglichen Laufstatus noch die Abhängigkeiten oder die Freigabe weiterer Arbeiten. Unter „Nachtlauf“ erscheinen die Laufzeitgrenzen und die Entscheidungen zur Nachholung.

### Abnahme auf einem bestehenden Host

1. Im Leerlauf die aktiven Modulstände, die geschützte JSON-Konfiguration mit ihren Prüfsummen und den Zeitplan sichern. Den Medienablauf und seine Timer unverändert lassen.
2. Auf Arbeitskopien der bisherigen Adapter mit `patch --dry-run -p1 < runtime62.patch` die exakten Änderungen an `runner.py`, `jellyfin_adapter.py` und `night_host.py` prüfen. Bei abweichendem Quellstand jede Änderung einzeln abgleichen. Die beiden Python-Module `night_budget62.py` und `brainz62.py` der gleichen Version ergänzen. `host_probe22.py` im Verzeichnis der Hostbrücke ebenfalls aktualisieren.
3. Die geprüften Module in `native_hashes40`, im Hostmanifest und den Pins für den Medienablauf nachführen. Taskvorlagen, Höchstdauer, andere Schutzprofile und die Datei `clock.json` bleiben unverändert. Die Zeitsteuerung für den Dateitausch nur im Leerlauf kurz pausieren.
4. Vor und nach der Installation die geschützten Module mit `python3 -ISB` importieren, alle Prüfsummen und die Freigaben kontrollieren. Nach dem Wechsel die Zeitsteuerung und die lesende Hostbrücke neu starten. Die aktuelle Planantwort, den Hoststatus mit dem Feld `night62` und die unveränderten Termine prüfen. Bei einer Abweichung die gesicherten Versionen mit den bisherigen Prüfsummen zurückspielen. Keine Medienaufgabe zur Installation auslösen.

Die Regressionstests laufen mit `python3 -m unittest test_night_budget62 test_library_window59 test_probe36 test_media_adapter36`. Die Simulation unterscheidet die gewährte Laufzeit vom tatsächlichen Erfolg einer künftigen Mediennacht.

## Nachtlauf ab Beta 65

Die ergänzende Planung verwendet das verwaltete Profil mit dem nativen Ablauf aus Beta 62. Das Anwendungsimage installiert weiterhin keine Hostprogramme.

1. Im Leerlauf die bisherigen Module, das Manifest, die Konfiguration, die Pins und den Planstand sichern. Auf einer Arbeitskopie des nativen Ablaufs `patch --dry-run -p1 < runtime65.patch` prüfen. Der Patch betrifft ausschließlich `runner.py`. Bei einem abweichenden Stand die Änderungen einzeln prüfen.
2. Den geprüften Ablauf zusammen mit [night65_host.py](../night65_host.py) im root-eigenen nativen Modulverzeichnis und [host_probe22.py](../host_probe22.py) in der Hostbrücke installieren. Die Hashwerte der nativen Dateien in `native_hashes40`, den Hostdateien im Manifest und den Medien-Pins aktualisieren. Dazu die Zeitsteuerung nur im Leerlauf kurz anhalten. Die 28 Freigaben, Dienstbefehle und `clock.json` bleiben unverändert.
3. Vor dem Wiederanlauf unter dem isolierten Python des Hosts prüfen, dass `tuple(p[0] for p in runner.PHASES) == runner.n65.ORDER` gilt und `runner.n65.policy()` die gewünschten Verbindungen liefert. Die optionale Datei `state/control/night65.json` hat Modus 0600 und gehört UID 1000. Fehlt die Datei, gelten nur die ursprünglichen Voraussetzungen. Ungültige Dateien sperren den Hauptlauf. Die Eingabe erlaubt höchstens 64 zusätzliche, vorwärts gerichtete Verbindungen. Sie enthält weder Zeitgrenzen noch Programmaufrufe und kann keine Hostfreigabe erweitern.
4. Zeitsteuerung und lesende Hostbrücke mit geprüften Pins wieder in Betrieb nehmen. In der Statusantwort `night65`, die bisherigen Termine und den unveränderten Uhrstand prüfen. Bei Abweichungen die gesicherten Versionen zusammen mit den bisherigen Prüfsummen wiederherstellen. Keine Medienaufgabe zur Installation auslösen.

Der Host betrachtet die letzten 32 Laufdateien im lokalen Zustandsverzeichnis. Für die Schätzung zählen höchstens 28 verschiedene Nächte der letzten 35 Tage. Doppelte Nächte, fortgesetzte Läufe, bloß beobachtete Jellyfin-Aufträge, fehlende Erfolgsbelege und unsichere Dateien liefern keine Laufzeitmessung. Die zusätzliche Anzeige übermittelt nur Aufgabennamen, Kategorien, Kennzahlen und Zeiten. Sie gibt keine Dienstantworten, privaten Pfade oder aktiven Sitzungen aus.

Lokale Tests ohne Dienstaufruf laufen mit `python3 -B -m unittest test_night65 test_night_budget62 test_managed40 test_probe36 test_host_live40`.
