# LiveTV HD für Jellyfin

Books & Audio stellt im privaten Docker-Netz eine M3U-Senderliste und je Sender eine HD-Masterliste bereit. Die Oberfläche bleibt hinter der bestehenden Anmeldung. Der Player holt Ton, Bilder, Untertitel und Segmente direkt von den jeweiligen Anbietern. Das Modul lädt keine Folgen oder TV-Aufnahmen auf die Medienlaufwerke.

## Einrichten und übernehmen

1. Sichere die vorhandene Senderdatei und die bisherigen Jellyfin-Einstellungen. Lass die Datei außerhalb des Repositories und binde sie in den Books-&-Audio-Container **nur lesbar** unter `/livetv/channels.json` ein. Die UID im Container benötigt Leserechte. Ein fehlender Quellpfad soll keinen leeren Ordner erzeugen.
2. Weise Books & Audio einen eigenen, eindeutigen Alias im privaten Mediennetz zu. Der mit `BA_LIVETV_BIND` konfigurierte Name muss sich aus dem Container auf genau eine seiner privaten IPv4-Adressen auflösen lassen. Veröffentliche den internen Port **nicht** auf dem Host. Nur vertrauenswürdige Clients dürfen Zugang zu diesem Docker-Netz haben. Der interne Player-Zugriff erfordert kein zusätzliches Passwort.
3. Aktiviere den Prozess mit `BA_LIVETV=1`. Bis zur manuellen Freigabe in der Verwaltung öffnet er keinen Listener und kontaktiert keine Sender.
4. Öffne **LiveTV-HD → Senderliste prüfen**. Prüfe Nummern, EPG-IDs und Sollauflösungen, wähle die Sender aus, aktiviere die HD-Auswahl und bestätige **Auswahl freigeben und übernehmen**. Klicke nach wenigen Sekunden auf **Aktualisieren**. Die manuelle Prüfung **HD-Quelle testen** ruft nur die Masterliste eines freigegebenen Senders ab.
5. Übernimm die angezeigte M3U-Adresse in Jellyfin. Ein vorhandener Senderpfad bleibt bei gleichem Alias, Port und Slug gültig. Für einen Paralleltest grundsätzlich einen anderen Alias als beim bisherigen Dienst verwenden. Erst nach der Wiedergabeprüfung den bisherigen Dienst anhalten oder den Alias wechseln.
6. Bei Bedarf **Jetzt pausieren** wählen und in Jellyfin den alten Eintrag wieder verwenden. Das Pausieren erhält Auswahl und Cache-Einstellungen. Der LiveTV-Prozess kann anschließend über die Hostkonfiguration entfernt werden.

| Variable | Vorgabe | Zweck |
| --- | --- | --- |
| `BA_LIVETV` | aus | Nur `1` startet den LiveTV-Prozess. |
| `BA_LIVETV_CHANNELS` | `/livetv/channels.json` | Absoluter Pfad zur privaten JSON-Datei. |
| `BA_LIVETV_BIND` | `livetv-hd` | Eigener Docker-Alias oder private IPv4-Adresse. |
| `BA_LIVETV_PORT` | `8080` | Interner TCP-Port von 1024 bis 65535. |
| `BA_LIVETV_EXTRA_HOSTS` | leer | Optional weitere ausdrücklich freigegebene CDN-Hostnamen, durch Kommas getrennt, ohne Wildcards, Protokoll und Pfadangaben. |

Im Player-Netz gelten `GET` und `HEAD` für `/health`, `/channels.m3u` und `/channels/<slug>.m3u8`. Eine Änderung der Quelldatei oder der zusätzlich erlaubten Hosts erfordert eine neue Freigabe. Bei Dateibindungen kann nach einem atomaren Dateiaustausch die alte Datei im Container sichtbar bleiben. In diesem Fall den Container mit der aktualisierten Dateieinbindung neu erstellen.

## Dateiformat und Verarbeitung

Die JSON-Datei enthält ein Array mit 1 bis 64 Objekten. Erwartet werden die Felder `slug` (eindeutig, Kleinbuchstaben, Ziffern und Bindestrich), `name`, `master_url` (HTTPS), `epg_id`, `channel_number` (eindeutige positive Ganzzahl), `logo` (HTTPS oder leer) und `expected_height` (Ganzzahl von 720 bis 1080). Die Verwaltungsoberfläche zeigt keine Master- oder Logo-URLs. Sie speichert den Freigabestand, die ausgewählten Slugs und die Einstellungen verschlüsselt über den vorhandenen Zustandsspeicher. Sender hinzufügen oder Quelldaten ändern ist nur über die private Datei möglich.

- Das Modul wählt die beste vollständige AVC-Variante mit 720 bis 1080 Bildzeilen. Bei gleicher Höhe entscheiden Breite, Bildrate und Bandbreite. Zugehörige Audio-, Video-, Untertitel- und Untertitelgruppen für Hörgeschädigte bleiben erhalten. Die Sollhöhe dient dem Abgleich bei der manuellen Prüfung.
- Der Arbeitsspeicher hält die Masterliste regulär 30 Sekunden, bei einem Ausfall höchstens bis zu einem Gesamtalter von 300 Sekunden. Die Reserve ist mit 0 abschaltbar. Standard-Zeitlimit für Abrufe sind 12 Sekunden. Die Systemauflösung eines DNS-Namens kann zusätzlich Zeit beanspruchen. Keine periodischen Abrufe oder Vorabdownloads.
- Abrufe erlauben nur in der privaten Datei oder explizit am Host freigegebene HTTPS-Domänen auf Port 443. Bei jeder Weiterleitung werden der Host und alle ermittelten IPv4-Adressen erneut geprüft. Die Verbindung nutzt direkt eine der geprüften öffentlichen Adressen und validiert das TLS-Zertifikat gegen den ursprünglichen Hostnamen. Maximal drei Weiterleitungen und 1 MiB pro Masterliste. Ein zusätzlicher Medienhost in der Masterliste erfordert ebenfalls eine Hostfreigabe. Logo-Adressen werden nur im Player verwendet.
- Wenn der Worker eine geänderte Liste, eine ungültige Zuordnung oder ein Bindungsproblem erkennt, schließt er den Listener und meldet das Problem. Es gibt keinen Rückfall auf eine öffentliche Adresse. Bereits beim Player laufende Segmente können nach einer Pause noch abgespielt werden.

## Grundlage und Tests

Aus der vom Betreiber bereitgestellten Originaldatei `livetv-hd/server.py` stammen die Attributauswertung, die HD-Auswahl und das Umschreiben relativer Verweise, der Cache mit Sperren je Kanal sowie die HTTP-Behandlung. Books & Audio ergänzt unter anderem die kontrollierte Netzverbindung, Quellenprüfung, Freigabe, Verwaltung und den beaufsichtigten Prozess. Keine echten Senderdaten oder Zugangsinformationen gehören in das Repository.

`python3 -B -m unittest -v test_livetv26` verwendet synthetische Wiedergabelisten und einen isolierten Zustandsspeicher. Die Tests sperren ausgehende Netzwerkverbindungen. Sie belegen keine Erreichbarkeit produktiver Sender.

Mit `node test_livetv26_gui.js` lässt sich der Ablauf der Oberfläche mit einer simulierten Browserumgebung und lokalen Testantworten prüfen. Er umfasst Vorschau, Freigabe, Einzeltest, Pause und den Schutz vor verspäteten Antworten nach dem Abmelden.
