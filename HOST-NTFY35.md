# Lokale Serverprüfungen für ntfy

Die Hostbrücke liefert Messwerte. Books & Audio übernimmt Filter, Vergleich, Meldungsverlauf und Versand. Die Webanwendung erhält weder einen Docker-Socket noch Zugriff auf das Kerneljournal. Die Prüfungen sind bei einer Neuinstallation ausgeschaltet. Jede Prüfung benötigt eine Freigabe auf dem Host und eine aktivierte Überwachung in der Anwendung.

## Installation und Freigabe

Die Voraussetzungen, Dateirechte und den vorhandenen Unix-Socket der [Hostbrücke](HOST22.md) beibehalten. Die folgenden Dateien aus derselben Programmversion in das geschützte Programmverzeichnis installieren. Für einen vorhandenen Hostdienst vorher die bisherige Version und die Konfiguration sichern.

```sh
install -o root -g root -m 0644 host22.py ntfy_host35.py ntfy_apps35.py ntfy_inputs35.py /usr/local/lib/books-audio/
```

### Image-Abgleich mit Docker und containerd

Für Beta 35 steht im [GitHub-Release](https://github.com/christophzepp/books-and-audio/releases/tag/v0.1.1-beta.35) zusätzlich die korrigierte Hostdatei `ntfy_host35.py` bereit. Für eine vorhandene Beta-35-Hostbrücke diese Datei nach Sicherung der alten Fassung im Programmverzeichnis der Hostbrücke ersetzen und nur den Hostdienst neu starten. Beim nächsten Docker-Durchlauf übernimmt die Anwendung die neuen Kennungen. Das veröffentlichte Container-Image und die lokalen Einstellungen bleiben unverändert.

Der Beobachter prüft, ob die Docker-ID einem bestätigten Manifest desselben Repositorys entspricht. Dann vergleicht Books & Audio genau dieses Manifest mit dem Registry-Index oder dem zur Plattform gehörenden Manifest. Bei klassischen Docker-IDs vergleicht es weiterhin die Image-Konfiguration. Der Vergleich funktioniert ohne Download von Image-Schichten.

### Hostkonfiguration

Der folgende Ausschnitt ergänzt die bestehende root-eigene Datei `/etc/books-audio/host22.json`. Nur tatsächlich gewünschte Prüfungen unter `ntfy35.enabled` aufnehmen. Alle Namen sind Beispiele. Für die Systemprüfung werden Linux, systemd und Python ab 3.11 vorausgesetzt. Docker, Docker Compose v2, Debian APT und Nextcloud werden nur für ihre jeweiligen Prüfungen benötigt.

```json
{
  "ntfy35": {
    "enabled": ["docker", "systemd", "disk", "storage", "debian", "nextcloud"],
    "nextcloud_container": "cloud-web",
    "images": true,
    "discover_compose": false,
    "services": {
      "library/web": "library-web",
      "library/db": ""
    },
    "mounts": {
      "Archiv": {
        "path": "/mnt/example",
        "fstype": "ext4",
        "mode": "rw"
      }
    },
    "maintenance_receipts": []
  }
}
```

Den vorhandenen Hostdienst nach Prüfung der Konfiguration neu laden bzw. neu starten. Dabei darf kein Hostauftrag laufen. Zur Erprobung in der GUI **Nur beobachten** wählen. Die Hostprüfungen einzeln aktivieren und nach dem ersten abgeschlossenen Lauf die erkannten Namen sowie Filter kontrollieren. Zum Umstieg auf echten Versand die bisherige Benachrichtigung je Quelle erst nach einem erfolgreichen Parallelvergleich abschalten. Zwei unabhängig sendende Programme können denselben Vorfall melden.

Für Kopia und SABnzbd stehen zusätzlich `kopia` und `sabnzbd` zur Auswahl. Die zugehörigen lokalen Konfigurationen liegen unter `ntfy35.kopia` und `ntfy35.sabnzbd`. Für die direkte SABnzbd-API verwendet die Hostbrücke eine eigene geschützte Schlüsseldatei. Das optionale [lokale Profil für Kernel, Kopia und SABnzbd](host_ntfy35/README.md) kann den Verlauf innerhalb des SABnzbd-Containers abrufen. Damit bleibt der API-Schlüssel dort. Die separaten Linux-Dienste liefern nur gekürzte Belege.

## Verhalten der Prüfungen

| Schlüssel | Auswahl in der GUI | Verhalten |
|---|---|---|
| `docker` | Containername oder `projekt/dienst` | Erfasst Docker-Status, Healthchecks, Neustartzähler, Speichermangel und fehlende Dienste. In einem Durchlauf werden zusammengehörige Ursachen pro Container zu einer Meldung gebündelt. |
| `systemd` | Unit-Name | Beobachtet fehlgeschlagene Units und zuvor laufende Dienste. Ein erfolgreicher Einmalauftrag wird nicht als beendeter Dauerbetrieb gemeldet. |
| `disk` | `system` | Prüft den freien Anteil des Dateisystems unter `/var/lib`. Standardmäßig wird unter fünf Prozent gewarnt. |
| `storage` | Name des Mounts, `kernel` | Prüft Dateisystem und Zugriffsmodus aus der Mount-Tabelle des Kernels. Mit dem optionalen Feld `uuid` wird die Gerätekennung mit dem lokalen UUID-Verweis abgeglichen. Der Kernelbericht enthält nur Zähler für kritische Speicherfehler und USB-Warnungen. |
| Kopia | Quellenname | Erkennt überfällige, fehlende und fehlerhafte Sicherungen. Das Höchstalter ist in Stunden einstellbar. |
| SABnzbd | Kategorie | Vergleicht die letzten 200 Aufträge. Der erste Lauf merkt sich den Bestand. Folgeläufe melden neue Abschlüsse, Fehlschläge und Statuswechsel. |
| `debian` | Paketname, `reboot-required` | Liest den lokalen Paketbestand mit `apt list --upgradable` und den Neustartmarker. Der Zeitplan für das Aktualisieren der APT-Paketlisten bleibt beim Host. |
| `nextcloud` | App-ID | Führt als `www-data` im freigegebenen Container ausschließlich `php occ app:list --output=json` und `php occ app:update --showonly` ohne Rückfragen aus. Die Updateprüfung kann den von Nextcloud konfigurierten App-Store kontaktieren. Es erfolgt keine Installation. |

Eine leere Einschlussliste umfasst alle verfügbaren Einträge. Ausschlüsse haben Vorrang. Die Filter arbeiten in der Anwendung nach der Messung. Fehler bei der Abfrage lösen keine Entwarnungen für den überwachten Dienst aus.

### Docker und Compose

Eine Wiederherstellung wird erst nach einer vorherigen Störung und einem bestätigten Zustand `healthy` gemeldet. Bei Diensten ohne Healthcheck ist ein laufender Container ausreichend. Die Meldung weist ausdrücklich darauf hin. Bei `starting` bleibt ein offener Vorfall bestehen. Ein neu angelegter Container übernimmt den Neustartzähler seines Vorgängers nicht.

Die manuelle Liste `services` prüft auch erwartete Dienste, für die noch kein Container existiert. Die Zuordnung erfolgt über die Compose-Labels. Der optionale Name nach dem Schlüssel erlaubt eine zusätzliche Zuordnung über den Containernamen. Fehlende Dienste werden erst nach zwei vollständigen Bestandsabfragen gemeldet. Erfolgreich beendete Hilfscontainer ohne automatische Neustartregel lösen keinen Ausfall aus. Speichermangel und erhöhte Neustartzähler bleiben auch bei Wartung sichtbar.

Optional liest `discover_compose` die Compose-Dateien der direkten Unterordner des vorhandenen `stack_root` mit `docker compose config --format json --no-env-resolution`. Dies setzt eine passende Compose-Version voraus. Nur für vertrauenswürdige lokale Projekte ohne externe Includes aktivieren. Docker wertet die Projektdateien mit Hostrechten aus. Automatische Erkennung ignoriert Dienste mit Profilen und mit null Replikaten. Für Sonderfälle die manuelle Liste verwenden. Nur Projektnamen, Dienste und optionale Containernamen werden zwischengespeichert. Änderungen der Hauptdatei oder von `.env` lösen eine Neuauswertung aus. Bei Änderungen an zusätzlich eingebundenen Dateien die Hauptdatei aktualisieren. Der Aufbau eines großen Bestands kann mehrere Durchläufe dauern.

Mit `images` werden lokal belegte Docker-Hub- und GHCR-Referenzen mit passendem RepoDigest sowie Plattform und Image-ID für die GUI ermittelt. Die Image-Metadaten werden pro ID fünf Minuten wiederverwendet. Der Host ruft keine Registry auf. Ein Registry-Vergleich wird erst über eine eigene Freigabe in der Anwendung gestartet. Lokale Builds ohne Registry-Nachweis bleiben außen vor. Die Zuordnung zu einem öffentlichen Registry-Anbieter bedeutet nicht, dass ein Repository öffentlich lesbar ist.

### Wartung, Sicherung und SnapRAID

Eigene Pausen der Hostbrücke gelten für dieselbe Container-ID und dasselbe Compose-Ziel höchstens zwölf Stunden. Laufende externe Sicherungen und Speicherwartungen können über maximal acht lokale JSON-Belege in `maintenance_receipts` eingebunden werden. Jeder Eintrag ist ein absoluter Dateipfad in einem geschützten Verzeichnis. Die Datei muss regulär sein, root gehören und darf weder per Symlink eingebunden noch von Gruppe oder anderen Benutzern beschreibbar sein. Die Grenze sind 128 KiB pro Beleg.

Das Beispiel zeigt das erwartete Format. Zeiten werden in Unix-Sekunden angegeben. Es handelt sich um fiktive Werte, die der Wartungsdienst zur Laufzeit selbst einsetzen muss.

```json
{
  "kind": "backup",
  "result": "running",
  "started": 1800000000,
  "deadline": 1800007200,
  "owner_pid": 1234,
  "owner_start": 456789,
  "containers": [
    {
      "id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "target": "library/web",
      "cold_copy": false
    }
  ]
}
```

* `kind` ist `backup`, `storage` oder `snapraid`. Ein laufender Auftrag braucht eine gültige Frist von höchstens 24 Stunden, einen lebenden root-Prozess und dessen Startzeit in Ticks aus Feld 22 von `/proc/PID/stat`. Container-ID und Compose-Ziel müssen exakt übereinstimmen.
* Ein Stopp mit Exitcode 143 ist ausschließlich bei ausdrücklich hinterlegter Kaltkopie mit `cold_copy: true` vorgesehen. Andere unerwartete Exitcodes werden gemeldet. Bei `result: "success"` und `finished` als Unix-Zeit gilt eine Bereitschaftsfrist von 90 Sekunden für bereits laufende Container. Ein weiterhin gestoppter Dienst bleibt sichtbar.
* Wurde ein systemd-Fehler schon durch einen ausführlichen Wartungsbericht zugestellt, können `confirmed: true`, `unit` und die 32-stellige hexadezimale `invocation` im Beleg die doppelte Nachricht für genau diesen Lauf verhindern. Ohne passenden Beleg bleibt die Meldung aktiv.

Die frühere produktive Überwachung bezieht ihre Wartungsbelege aus separaten geschützten Helfern. Vor der Abschaltung dieser Überwachung muss der Host tatsächlich passende Belege für externe Läufe erzeugen und der Parallelvergleich deren Wirkung bestätigen. Ohne diese Anbindung kennt die Brücke ausschließlich die eigenen Stopps und Pausen.

## Grenzen und Überprüfung

Die Prüfung läuft asynchron auf Anfrage. Der Agent startet höchstens einen laufenden Auftrag je freigegebener Quelle. Die Anwendung fragt ausstehende Resultate später ab. Ausgaben lokaler Befehle sind auf 4 MiB begrenzt, Antworten des Hostagenten auf weniger als 260.000 Byte. Rohprotokolle, Container-Umgebungsvariablen und Zugangsschlüssel gehören nicht zur Antwort.

Docker-Ereignisse werden zwischen zwei Prüfungen nachgelesen. Docker hält nur einen begrenzten Ereignisverlauf vor. Bei vielen Ereignissen können kurzlebige Vorfälle fehlen. Der komplette Containerbestand wird bei jedem erfolgreichen Durchlauf unabhängig geprüft. Für Docker und Kernelereignisse werden höchstens 24 Stunden nachgeholt. Die erste Kernelprüfung umfasst fünf Minuten. Bei mehr als 1.000 Journalzeilen im Messfenster erscheint ein Lückenhinweis. Gleichartige Kernelmeldungen werden für fünf Minuten gebündelt. Kritische Speicherfehler nach USB-Warnungen eskalieren sofort.

Die lokalen Regressionstests verwenden simulierte Hostdaten und führen weder Containerbefehle noch Paketänderungen aus.

```sh
python3 -B -m unittest test_ntfy_host35 test_ntfy_apps35 test_host22
```
