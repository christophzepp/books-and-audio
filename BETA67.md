# Beta 67 · Server und Sicherungen

Öffne **Probleme und Reparaturen → Server und Sicherungen**. Die Ansicht zeigt die Rückmeldung des Hostdienstes, geprüfte Komponenten, Erreichbarkeit, Kopia-Belege und den letzten Hostauftrag. Der Vergleich prüft die Version des Hostprofils gegen die Anwendung und die SHA-256-Prüfsummen der eingetragenen Dateien gegen das Hostinventar. Für gleichnamige Einträge in `versions25.json` zählt zusätzlich die Prüfsumme der Anwendung.

## Erreichbarkeit prüfen

Hinterlege beim Start des Wartungsprozesses die festen Ziele als JSON in Compose. Beispiel für ein gemeinsames Docker-Netz mit Jellyfin

```yaml
environment:
  BA_SERVER67_CHECKS: '{"Jellyfin":"http://jellyfin:8096/health"}'
```

Der Server prüft im eingestellten Intervall bis zu zwölf HTTP- oder HTTPS-Ziele per GET aus Sicht des Containers. Verwende ausschließlich vertrauenswürdige, lesende Prüfpfade ohne Zugangsdaten, Abfrageparameter oder Fragmente. Nur 2xx gilt als Erfolg. Weiterleitungen werden nicht verfolgt. Die Ansicht zeigt den Status ohne Antwortinhalt. Für einen Test der öffentlichen Adresse muss sie als eigenes Ziel eingetragen sein. Ob sie von einem fremden Netz erreichbar ist, bleibt offen.

## Lokalen Hostdienst einrichten

Die Hostaktionen sind optional. Sie benötigen das [verwaltete Hostprofil](host_plan40/README.md) mit seiner laufenden Statusbrücke und die passende systemd-Installation. Ein Image-Update allein installiert diese Komponenten nicht.

1. Als Administrator `host67.py` unter `/usr/local/lib/books-audio/` und die Dateien `books-audio-ops67.socket` und `books-audio-ops67@.service` aus `host_plan40/` unter `/etc/systemd/system/` bereitstellen. Dateien und Verzeichnisse müssen root gehören und vor fremden Änderungen geschützt sein.
2. Unter `/etc/books-audio/approved67/` (0700) ein geprüftes `inventory.json` (0600) anlegen. Das Objekt enthält `version` wie in `VERSION` und `files`. Jeder Schlüssel in `files` ist der absolute Pfad eines freigegebenen Python-Moduls direkt in `/usr/local/lib/books-audio` oder `/usr/local/lib/media-nightly`. Als Wert gehören dazu `version` und `sha` aus einer vertrauenswürdigen Referenz.
3. Der Socket erwartet Gruppe 1000 und der Dienst standardmäßig UID 1000. Bei abweichenden Dienstkonten `SocketGroup` und die Umgebungsvariable `BA67_UID` in den jeweiligen Units abstimmen. Nach `systemctl daemon-reload` den Socket mit `systemctl enable --now books-audio-ops67.socket` aktivieren. Das Verzeichnis `/run/books-audio-host` für den Wartungsprozess schreibgeschützt als `/exec-bridge` einbinden. Der Client verwendet `/exec-bridge/ops67.sock`, abweichend `BA_SERVER67_SOCKET`. Der Container braucht dafür keinen Docker-Socket.

## Eine Datei aus Kopia zurückholen

Ein aktueller Kopia-Beleg aus der ntfy-Überwachung zeigt den letzten bekannten Sicherungszeitpunkt. Für den Nachweis einer einzelnen Datei muss ein Administrator das betreffende Dateiobjekt, seine Größe und seine Prüfsumme bestimmen. Die folgende Vorlage für `/etc/books-audio/approved67/probe-01.job.json` ist absichtlich abgelaufen. Alle Werte vor der Freigabe prüfen und ersetzen. `until` ist die Ablaufzeit in Unix-Sekunden.

```json
{
  "id": "probe-01",
  "label": "Einzeldatei aus Kopia in getrennten Ordner zurückholen",
  "kind": "restore",
  "until": 0,
  "container": "kopia",
  "object": "OBJEKTKENNUNG",
  "bytes": 12345,
  "sha": "SHA256_DER_DATEI"
}
```

Die Auftragsdatei muss root gehören. Pro Auftrag eine neue Kennung aus Kleinbuchstaben, Zahlen und Bindestrichen verwenden. Bis zu 40 Auftragsdateien werden berücksichtigt. Unter **Prüfregeln und Berechtigungen** für **Server** den Modus **Nach Freigabe** wählen und **Serverauftrag starten** bestätigen. Auch im automatischen Modus erfordert ein Hostauftrag diesen Schritt. Der Client sendet nur Kennung und Prüfsumme der freigegebenen Vorlage. Der Host kontrolliert Leerlauf, Sperren und Ausführungsstand. Nach Annahme die Ansicht aktualisieren und den Abschluss prüfen.

Der Host liest ein einzelnes Kopia-Objekt bis 2 GiB. Erst nach Größen- und Prüfsummenvergleich erscheint die Datei als `/var/lib/books-audio-ops67/probe-01/recovered`. Die produktive Datei bleibt unverändert. Bei unklarem Ausgang den geschützten Ordner und den Dienststatus prüfen. Eine reservierte Kennung ist verbraucht.

## Hostmodule aktualisieren

Ein Auftrag vom Typ `update` enthält neben `id`, `label` und `until` die Zielversion `version`, die Liste `units` und das Objekt `files`. Pro absolutem Inventarpfad sind `before` und `after` als SHA-256-Werte einzutragen. Jedes geprüfte neue Modul muss unter seiner neuen Prüfsumme im Freigabeordner liegen. Zulässig sind ein bis zwanzig vorhandene Module und die zugehörigen Dienste aus dieser Liste

- `books-audio-plan40.service`
- `books-audio-host.service`
- `books-audio-ntfy35.service`

Der Dienst prüft den Ausgangsstand und die Python-Syntax, sichert die Originale und startet die ausgewählten Dienste nach dem Austausch neu. Falls eine Prüfung während der Übernahme scheitert, versucht er die Originale und das Inventar wiederherzustellen. Ein ungeklärter Abbruch erfordert eine manuelle Kontrolle. Weitere geschützte Prüfsummen des Nachtlaufs bleiben verbindlich. Änderungen, die auch deren Anpassung erfordern, gehören in eine abgestimmte Hostaktualisierung.
