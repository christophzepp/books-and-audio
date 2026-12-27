# Musikimporte, Vorschau und Zustellung

## Ablauf im Musikbereich

Unter **Läufe und Einstellungen laden** gilt der Zeitplan für die Wiedervorlage der zuvor von Books & Audio erfassten Lidarr-Aufträge. Die Vorschau liest den Stand von der NVMe. Ein produktiver Lauf markiert ausschließlich fällige, unveränderte Fälle für die reguläre Neuprüfung. Ein erfolgreicher Testimport und die Musikautomatik sind Voraussetzung. Pause, Schutzpfade, Medienfenster, aktive Downloads, Wartung und Freigaben gelten weiter. Das Intervall zwischen einzelnen Schritten ist ein Mindestwert. Der gemeinsame Worker bestimmt den nächsten verfügbaren Takt.

Zeit, Zeitzone, Rhythmus, Titelfilter, Client, Höchstzahl, Fehlerverhalten und Berichtsdauer gelten für das jeweilige Profil. Bei einem Profilwechsel wird die Automatik angehalten. Die gesicherten Einstellungen lassen sich als Entwurf laden. Das Speichern geänderter Importfilter widerruft die bisherige Testfreigabe. Unter **Wiedervorlagen** lassen sich alte Zurückstellungen aus held_items.json nach Vorschau und Bestätigung in aktuelle, unveränderte Aufträge übernehmen. Der Vergleich nutzt auch die zuvor geprüften Dateieigenschaften.

**Weitere Eingänge, Takeout und Ersatzquellen** verarbeitet freigegebene Ordner rekursiv mit individuellen Intervallen und Mindestalter. Null übernimmt die globale Ruhezeit. **Nur Vorschau** ändert die Vormerkungen nicht. Der Eingangsbericht fasst die aktuell vorhandenen Aufträge und Arbeitskopien eines Profils zusammen. Der Dateibestand wird dafür nicht geöffnet. Tidarr benötigt zugehörige Abschlussmeldungen.

Die optionale Tag-Automatik ergänzt fehlende MusicBrainz-IDs auf einer Arbeitskopie. Dazu müssen Künstler, Album, Disc, Titelnummer, Titel und Laufzeit eindeutig zum Katalog und zur aktiven Ausgabe passen. Vorhandene widersprüchliche IDs, doppelte Aufnahmen, belegte Titel und unklare Editionen bleiben zur Prüfung offen. Die zusätzliche Option für die Neuberechnung nutzt Lidarr POST manualimport ausschließlich auf einer Arbeitskopie. Die Antwort muss mit Pfad, ID, Größe, Qualität, Ausgabe und Position übereinstimmen. Erst die gewöhnliche Importfreigabe veranlasst einen eigenständigen ManualImport-Befehl. Die Übermittlung und der später durch Historie und Zieldatei belegte Erfolg werden getrennt geführt.

Die Metadatenerfassung über Beets lässt sich im Profil ein- und ausschalten. Pro Aufruf sind 5 bis 300 Sekunden zulässig. Decodierung und Integritätsprüfung bleiben aktiv. Das Zeitlimit für einen offenen Zielbeleg beträgt standardmäßig 1800 Sekunden. Null wartet unbegrenzt. Bis zur Klärung blockiert ein offener Import weitere Übermittlungen.

Der optionale Künstlerscan übernimmt die Funktion rescan_artists aus Lidarr Cleaner (lidarr_api.py). Er prüft den Künstler und alle empfangenen Zielpfade erneut. Nur wenn das Medienfenster offen und Lidarr frei ist, erhält Lidarr den Befehl für diesen einzelnen Ordner. Ein ausgefallener Scan führt weder zur erneuten Übermittlung noch zur Rücknahme eines bestätigten Imports.

Konkurrierende abgeschlossene Downloads desselben Künstlers und Albums sind unter „Alle Downloads und blockierte Importe“ markiert. Der Worker prüft zuerst die höchste unterstützte angekündigte Qualität. Grundlage ist die Rangfolge aus Lidarr Cleaner (rules.quality_rank, main.file_rank und claimed_by). Eine spätere Prüfung kann weitere Lücken schließen. Manuelle Freigaben, Rücknahmen und laufende Aufträge behalten ihren Vorrang.

## Qualitätswechsel über Takeout

Nach dem Testimport kann der Worker eine einzelne MP3 derselben Ausgabe durch eine FLAC-Datei verbessern. Diese Option ist zunächst aus. Sie setzt einen Takeout-Eingang mit freigegebener Automatik, Qualitätsverbesserungen, FLAC und ein passendes Lidarr-Profil voraus. Nach Änderung der Filter ist die Testfreigabe zu erneuern. Bei aktivierter Beschränkung auf ganze Alben sind hier nur Einzeltitel mit genau einem Albumtrack zulässig.

Grundlage sind _folder_existing_track, _folder_commit_file und commit_import aus Importarr (importarr/agent.py), übertragen in imports24_upgrade.py. Die alte und neue Datei müssen Aufnahme, Veröffentlichung und Ausgabentitel durch drei MusicBrainz-IDs belegen. Die Prüfung kontrolliert die Audiokopien, die technische Qualität und erneut die aktuelle Albumbelegung. Der Worker sichert die MP3 und übergibt eine unabhängige FLAC-Kopie an Lidarr. Er löscht keine Bibliotheksdatei selbst. Erst der Abgleich der Zielkennung, des Verlaufs und der Dateiprüfsumme bestätigt den Wechsel. Bei abweichenden Bytes, etwa nach automatischer Tag-Änderung durch Lidarr, bleibt eine Prüfung erforderlich. Die Rücknahme nutzt die gesicherte MP3 und benötigt ebenfalls einen Zielbeleg.

## KI

Anbieter, Empfängerfreigaben, Datenklassen und Budget werden für jede Aufgabe geprüft. Die Zweitmeinung music.second und die Werkzeugprüfung music.importarr brauchen eigene Freigaben. Bis zu sechs zusätzliche Runden für Katalog, Künstler, Verlauf und optional Lesetags sind wählbar. Jede Runde kann Kosten auslösen. Titelzuordnung music.match und Lückenbericht music.gaps haben eigene Profile und Obergrenzen. Freigegebene Diagnosefelder enthalten lokal aufbereitete Ablehnungsgründe. Rohe Pfade und freie Fehlermeldungen gehen hier nicht an das Modell. Eine automatisierte Empfehlung bleibt an die geprüfte Ausgabe und eine freie Position gebunden. Der Lückenbericht bewirkt keine automatische Ersetzung.

## Benachrichtigungen

In **Wartung → Meldungen** gibt es bis zu zehn benannte Kanäle. Neu angelegte Kanäle sind zunächst deaktiviert. Einstellbar sind ntfy, Discord, Apprise-API, SMTP, Gotify, Notifiarr, Pushover, Telegram und eigene JSON-Webhooks. Die Stufen Info und Warnung auswählen, falls entsprechende Ereignisse zugestellt werden sollen. Der bestätigte Test sendet genau über die zuletzt gespeicherte Konfiguration des Kanals. Für jedes Ziel muss der Host in BA22_NOTIFY_HOSTS vorkommen. Ohne Konfiguration sind ntfy.sh und discord.com zugelassen. Telegram braucht api.telegram.org, Pushover api.pushover.net und Notifiarr notifiarr.com.

Ziel-URLs und geheime Felder bleiben im verschlüsselten Einstellungsspeicher. Felder mit dem Hinweis „Gespeichert“ bleiben bei leerer Eingabe erhalten. Bei einem Wechsel des Ziels Zugangsdaten neu eingeben. Nur vertrauenswürdige HTTPS-Endpunkte für vertrauliche Daten wählen. Im Apprise-Modus „Dienst-URLs“ erhält die konfigurierte HTTPS-API die enthaltenen Zugangsdaten. Im Webhook sind {title}, {message} und {image} in Zeichenketten eines JSON-Objekts möglich. Es wird kein Code ausgeführt. Die Testfälle verwenden ausschließlich lokale Testdoppel für Netzwerk und SMTP.

## CLI im bestehenden Container

Die Befehle nutzen denselben Worker und dieselben Freigaben wie die Oberfläche. Im Verzeichnis der Anwendung ausführen.

```text
python imports24_cli.py pipeline --dry-run --target Album
python imports24_cli.py pipeline --review
python imports24_cli.py resolve --limit 10
python imports24_cli.py reconcile --stored --json bericht.json
python imports24_cli.py clients
python imports24_cli.py import /eingang/eins /eingang/zwei --dry-run
python imports24_cli.py import /eingang/eins --report
```

Die Beispielpfade durch exakt freigegebene Lidarr-Ordner ersetzen. Für eine echte Vormerkung bei import, stage oder pipeline ist --confirm erforderlich. resolve fragt nur mit --ai ein freigegebenes Modell an. Ein JSON-Export überschreibt keine vorhandene Datei. Falls eine Antwort ausbleibt, vor einem erneuten Start den Auftragsverlauf prüfen.

## Offline-Prüfung

* `test_imports24_upgrade.py` erzeugt temporäre MP3- und FLAC-Dateien, prüft die unveränderte Quelle, die Rücknahmekopie und beide Zielbelege. Der Test simuliert auch einen Abbruch nach der Übergabe, damit kein zweiter Auftrag gesendet wird. Bei explizit unbeobachteten Künstlern oder Alben, unbekannten Ablehnungsgründen, Hardlinks, geänderter Quelle, abweichender Aufnahme oder falschem Künstlerordner stoppt der Qualitätswechsel.
* `test_imports24_options.py` prüft die Rangfolge für konkurrierende Downloads, Beets-Optionen, den verpflichtenden Zielbeleg und die Begrenzung des Künstlerscans.
* `test_imports24.cjs` prüft das Laden, Ändern und Speichern der Einstellungen in der Oberfläche.

## Quellen und Grenzen

* [Lidarr Cleaner, Stand 0b93053a](https://github.com/Lidarr-Helper/lidarr-cleaner/tree/0b93053a) liefert den Zeitplan und die Meldebedingung in imports24_upstream.py, die Bestandsprüfung in imports24_held.py, die Ordnererkennung und die auf eine Kopie eingegrenzte Neuberechnung in imports24_matching.py sowie die Empfängerliste in notify24.py. Lizenzdatei unter third_party/imports/lidarr-cleaner-LICENSE.
* [Importarr, Stand f78ad402](https://github.com/depau/importarr/tree/f78ad402) liefert die angepassten Werkzeugaufrufe und Audiopfaderkennung in imports24_upstream.py, die Künstlersuche in import_agent23.py und die Erkennung vorhandener Titel in imports24_matching.py. Die Neuberechnung nutzt das in lidarr.py implementierte Verfahren. Lizenzdatei unter third_party/importarr/LICENSE.
* [Lidarr AI Import, Stand 2a346464](https://github.com/aschulenberg/lidarr-ai-import/tree/2a346464) liefert Decision in imports24_upstream.py sowie die Grundlage der Konfliktauswertung, der Entscheidungsdatenbank und der CLI in imports24_matching.py, imports24_journal.py und imports24_cli.py. Im verwendeten Quellbaum liegt keine eigene Lizenzdatei. Vor externer Verteilung den Berechtigungsnachweis berücksichtigen.
* [Cleanuparr, Stand 651a6eb6](https://github.com/Cleanuparr/Cleanuparr/tree/651a6eb6) dient als Vorlage für die in Python übertragenen Kanalparameter und Nachrichtendaten aus Cleanuparr.Infrastructure/Features/Notifications. Die Bedienung erfolgt vollständig in Books & Audio.

Unterstützt werden für die geprüfte Verarbeitung weiterhin MP3 und FLAC. Die Durchläufe sind begrenzt und je Profil einzeln aktiv. Es gibt keine zweite Cleaner-Anmeldung, keine direkte Docker-Steuerung externer Beets-Prozesse und keine eigenständige Importarr-Weboberfläche. Die Tests simulieren externe API-Antworten. Der produktive Lidarr-Server und echte Empfänger wurden nicht aufgerufen.
