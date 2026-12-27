# Musikimporte, Wartung und Metadaten

In **Musik → Importe** öffnet die Schaltfläche für die Pflege den erweiterten Arbeitsbereich. Die Browseroberfläche und die Kommandozeile nutzen denselben Books-&-Audio-Worker, dieselben Profile und dasselbe Freigabejournal. Für die neuen Funktionen ist kein zusätzlicher Webdienst nötig.

## Einrichtung

1. Im Musikprofil Lidarr, den zuständigen Downloadclient und dessen Pfade hinterlegen. In der Container-Sicht sind `/music-downloads` und `/music-library` lesbar, `/music-stage` ist eine separate Arbeitsfläche auf der NVMe. Die Unraid-Ergänzung `compose.unraid.yaml` wird gemeinsam mit `compose.dockge.yaml` geladen. Quellpfade und Netzwerk vor dem Start an die Installation anpassen. Das Arbeitsverzeichnis als eigenen, vom Eingang unabhängigen Pfad wählen.
2. Im Pflegebereich die tatsächlich verwalteten Unterordner angeben. Solange Intervall 0 und Trockenlauf aktiv sind, läuft keine automatische Bereinigung. Vorschauen zeigen Begründung, Ort und Aktion. Eine Freigabe gilt nur für die gewählten Einträge dieser Vorschau. Die Verarbeitung prüft die Belege im Medienfenster erneut.
3. Für beabsichtigte Änderungen auf dem Datenträger sind getrennt freizugebende Bind-Mounts nötig. `/music-cleanup` muss exakt denselben Eingang wie `/music-downloads`, `/music-library-write` exakt dieselbe Bibliothek wie `/music-library` abbilden. Die Schreibmounts nur für die jeweils gewünschte Funktion hinzufügen. Sie erweitern die Rechte des gemeinsamen Containers. Die Papierkorbrückgabe benötigt einen freien ursprünglichen Namen und unveränderte Belege. Der normale Papierkorb lässt sich erst nach der eingestellten Haltefrist leeren.
4. Metadaten zunächst mit einem einzelnen Album prüfen. Eine externe Suche für Cover, Texte oder Genre separat freigeben. Änderungen am Original setzen die Schreibfreigabe, geprüfte Titelidentität, unveränderte Audiodaten und eine Rücksicherung auf der NVMe voraus. Der Abbruch stoppt zwischen den Alben. Vor einer Rücksicherung wird der aktuelle Stand erneut mit der dokumentierten Fassung verglichen.
5. Die optionale Übernahme von Altkonfigurationen liest über die Oberfläche nur die vorgegebenen Dateien in `/scripts` aus einem schreibgeschützten Mount. Geheimnisse gehören in eigene, nur vom Besitzer lesbare Dateien. Die Vorschau gibt keine Schlüssel aus. Nicht zuordenbare Einstellungen bleiben zur Prüfung erhalten.

## Bedienung im Terminal

```sh
python imports25_cli.py --help
python imports25_cli.py --cleanup --dry-run
python imports25_cli.py --clients --dry-run
python imports25_cli.py mapper --dry-run --refresh-cache
python imports25_cli.py --missing-artists --dry-run
python imports25_cli.py --pipeline --dry-run
python imports25_cli.py report --json bericht.json
```

Die Befehle verwenden die vorhandene lokale Worker-Verbindung. Für tatsächliche Änderungen gelten zusätzlich die in der GUI bestätigten Rechte und der Testimport. Ein CLI-Trockenlauf führt keine tatsächliche Bibliotheksänderung aus. Ein explizit gestarteter periodischer Lauf verwendet den gemeinsamen Arbeitsvorrat. Ein zweiter paralleler Zeitplan ist unnötig.

### Kombinierter Ablauf

`--pipeline` bereitet Aufträge, Pflege und Wiedervorlagen gemeinsam vor. Die Vorschau stellt den Datenbankstand nach der Prüfung wieder her. Erst `--confirm` merkt die in der Konfiguration zugelassenen Aktionen nach erneuter Belegprüfung zur Verarbeitung vor. `--external` erweitert den Lauf um einen Beets-Abgleich ohne Schreibzugriff auf die Bibliothek. Für die zusätzliche Tagprüfung können einzelne Ordner unter `/music-tag-roots/<Name>` separat schreibgeschützt eingebunden werden. Automatische Dateinamenskorrekturen im Eingang benötigen die eigene Freigabe und eindeutige Titel- und MusicBrainz-Daten. `mapper --archive-logs --confirm` legt die Stapelprotokolle geschützt auf der Arbeitsfläche ab.

Der eigene Webhook-Eingang lässt sich mit `python imports25_cli.py serve --port 8323` starten. Diesen Befehl nur verwenden, wenn der integrierte Eingang den Port noch nicht belegt. Voraussetzung sind das vorhandene Administrationskonto im selben `ADMIN_STATE_DIR`, `BA22_ROOT`, der zugelassene Host und eine geschützte Schlüsseldatei über `MUSIC_WEBHOOK_KEY_FILE`. Standardmäßig bindet der zusätzliche Eingang an die Loopback-Adresse.

### Nachweise und Grenzen

Nach einer Übergabe prüft der Worker das Ergebnis in Lidarr. Der Prüfzeitraum ist konfigurierbar. Ein Wert von null wartet unbegrenzt. Die gesonderte Einstellung für die sofortige Prüfung stellt eine unbestätigte Übergabe direkt zur Klärung zurück. Das Journal hält Klassifikation, Werkzeugfolge, Auswahl und Ergebnis der letzten 200 Ereignisse fest. Der Bericht zeigt daraus nur die Einträge des aktuellen Profils an. Das Modell kann bei großen Listen in begrenzten Gruppen vergleichen. Mehrdeutige Titel und widersprüchliche Ausgabe- oder Aufnahme-IDs verhindern eine automatische Übernahme.

Apprise kann lokal bis zu zwölf Ziele für Discord, Telegram, ntfy, Gotify, Pushover und Slack auswerten. Die bestehenden Netzwerk- und Hostfreigaben gelten weiter. Weitere Dienste setzen die getrennt aktivierte API-Anbindung voraus.

### Optionale Entfernung und Quellschutz

- Unter **Clientpflege** die Seedprüfung aktivieren und das Profilziel oder eine eigene Verhältnis- oder Zeitregel wählen. Die Lidarr-Regel markiert laufende Seeds in qBittorrent und Transmission unter Beibehaltung vorhandener Markierungen. Eine Löschung samt Daten erfordert eine zusätzliche Bestätigung. Sie betrifft ausschließlich gestoppte öffentliche Torrents aus qBittorrent, Transmission oder Deluge mit bekanntem, vollständig geprüftem Ziel, eindeutiger Zuständigkeit und zwei zeitlich getrennten Prüfungen. Standardabstand 60 Minuten, höchstens eine Entfernung pro Lauf.
- Die Verschiebung importierter Originale in den Papierkorb berücksichtigt optional auch Torrent-Eingänge, sobald kein konfigurierter Client mehr die Quelle beansprucht. Die separate Sofortlöschung neu gefilterter Ordner gilt ausschließlich nach zusätzlicher Freigabe und erneuter Prüfung. Sie ist unwiderruflich. Vorhandene Papierkorbeinträge behalten ihre Schutzfrist. Ein verifiziertes Teilalbum reicht für die automatische Entfernung der Quelle nicht aus. Alle enthaltenen Audiodateien müssen jeweils mit einem Titel im Importplan und einem Zielbeleg übereinstimmen. Unbekannte Dateitypen verhindern die automatische Entfernung.
- Importarr kann über `remove_release` eine Sperre vorschlagen. Nach gesonderter Aktivierung und aktueller Einzelbestätigung prüft Books & Audio Veröffentlichung, Dateiliste und Richtlinie erneut. Die Freigabe gilt fünf Minuten und einmalig für diesen Fall. Der Befehl entfernt den Eintrag aus der Lidarr-Warteschlange und sperrt die Veröffentlichung. Die Clientdateien bleiben erhalten.
- **Beets** prüft Alben vor der Dublettenentfernung darauf, dass alle Titel einer älteren Profilkopie einschließlich ihrer Dateiinhalte und Audiodaten in der jüngsten Ausgabe enthalten sind. Eine freigegebene ältere Profilkopie wird samt ihren Datensätzen nach der SQLite-Sicherung entfernt. Diese Sicherung enthält keine Audiodateien. Externe Originale, individuelle Titel und uneindeutige Fälle sind ausgeschlossen. Als Alternative zur Oberfläche zeigt `python imports25_cli.py duplicates` die verfügbaren Paare. Über `python imports25_cli.py duplicates 12 7` die Vorschau laden und erst danach mit `--drop-copy 7 --preview-key … --confirm` bestätigen.
- Unter **Importregeln** lässt sich auch der temporäre Beets-Abgleich einstellen. Zur Auswahl stehen Überspringen, Beibehalten, Ersetzen und Zusammenführen. Ersetzen verlangt eine eigene Bestätigung. Diese Auswahl betrifft nur die Arbeitskopien. Die Entfernung einer bereits im Profil abgelegten älteren Kopie bleibt eine separat zu bestätigende Aktion.
- Die Abläufe verwenden die Logik aus Lidarr Cleaner (`apps.py`, `lidarr_api.py`, `beets_step.py`) und Importarr (`importarr/agent.py`) mit zusätzlichen Schutzprüfungen in `imports25_seeding.py`, `imports25_duplicate.py`, `imports25_queue.py` und `imports25_release.py`. Die Tests `test_imports25_seeding.py`, `test_imports25_duplicate.py` und `test_imports25_release.py` verwenden isolierte Testdaten und simulierte Clientantworten.

## Übernommene Verfahren

| Basis und Quellstellen | Anpassung in Books & Audio |
| --- | --- |
| Lidarr Cleaner, Stand `0b93053a`, `config_store.py`, `main.py`, `apps.py`, `stage.py`, `cleanup.py`, `file_system.py`, `held_items.py` | `imports25.py`, `imports25_clients.py`, `imports25_files.py`, `imports25_held.py`, `imports25_legacy.py`, `imports25_cli.py`. Vorschau und Wiederprüfung für Warteschlangen, Wiedervorlagen, Slskd, Soularr, NZBGet, Bereinigung und Wiederherstellung. |
| Importarr, `takeout.py` und `agent.py` | `imports25_audio.py` ergänzt den Arbeitskopie-Import um weitere Formate. FFprobe und FFmpeg prüfen Container und Audiostream. Die ursprüngliche Fassung bleibt bestehen. Das Verfahren zur FLAC-Verbesserung bleibt gesondert abgesichert. |
| Lidarr AI Import, Zuordnung und CLI | `imports25_ai.py`, `imports25_journal.py`, `imports24_agent.py` und `imports23_matches.py`. Zusätzliche Vorschlagsgruppen, optionaler Dateinamenskontext und begrenzte Entscheidungsablage. Verwechslungen und widersprüchliche Ergebnisse bleiben offen. |
| Beets-Lidarr-Mapper, `scripts/beets_lidarr_cleanup.sh` und `beets-config.yaml` | `imports25_mapper.py`, `imports23_mapper.py` und `care24_mapper.py`. Bearbeitung lokal im Container mit dem installierten Beets, kontrollierte Plugin-Auswahl, Wiederaufnahme und Protokollierung. |
| Tubifarry, `QueueCleaner.cs`, Stand `962a07d4` | `imports25_queue.py` ergänzt Herkunfts-, Fehler-, Wiedervorlage- und Clientrichtlinien. |

Herkunft und Lizenztexte stehen in `third_party/imports` und den Dateiköpfen. Die Integration führt weder beliebigen Shellcode aus fremden Vorlagen noch einen entfernten Docker- oder Beets-Helfer aus. Bei fehlender eindeutiger Zuordnung, belegten Dateien, unbekannten Clientzuständen oder abweichenden Freigaben bleiben Einträge zur manuellen Prüfung stehen. Die Tests verwenden lokale Datenträger, temporäre Datenbanken, generierte Audiodateien und nachgebildete Dienste. Ein Echtbetrieb mit produktiven Downloads wurde dabei nicht durchgeführt.
