# Lidarr-Quellen in Books & Audio

Beta 29 bringt die bisher separat betriebenen Funktionen des Tidarr-Indexers und der Audiofreigabe in den gemeinsamen Container. Die fünf Python-Module liegen in `lidarr29_engine/`. Die Downloads und das Einlesen in die Bibliothek bleiben bei den eingerichteten Clients und Lidarr. Die optionale Importautomatik von Books & Audio bleibt unabhängig davon ausgeschaltet, solange sie keinen eigenen Auftrag hat.

Die Korrekturfassung `0.1.1-beta.29` weist abgebrochene HTTP-Antworten zurück, wenn trotz fehlender Bytes bereits ein formal gültiger Inhalt vorliegt. Eine unvollständige Warteschlange darf keine neue Einreichung freigeben.

## Musik → Lidarr-Quellen

Unter **Quellen und Vergleich einstellen** lassen sich Verbindungen, Schlüssel, Ländercode, parallele Audioprüfungen (1–4), Wiederholungssperre (0–168 Stunden) und das Vergleichsintervall ändern. Leere Schlüsselfelder behalten den gespeicherten Wert. Ein Adresswechsel braucht den passenden Schlüssel. Die zulässigen Ursprünge gibt der Host mit `BA_LIDARR29_LIDARR_ORIGINS`, `BA_LIDARR29_TIDARR_ORIGINS` und `BA_LIDARR29_SAB_ORIGINS` als kommaseparierte Basisadressen inklusive Port vor. Für Schlüsseldateien die jeweilige Bindung mit `BA_LIDARR29_LIDARR_URL` bzw. `BA_LIDARR29_TIDARR_URL` festlegen. Standard sind die internen Dienstnamen aus der GUI. Der SAB-Schlüssel dient ausschließlich dem Vergleich.

Im Livebetrieb lassen sich Land, Wiederholungssperre und Parallelität für den nächsten Neustart vormerken. Dadurch wird kein laufender Transfer durch das Speichern abgebrochen. Für einen Wechsel der Gegenstellen oder Schlüssel zuerst kontrolliert auf die bisherigen Quellen zurückschalten und den Vergleich erneuern. Die Profildaten werden verschlüsselt gespeichert. Der Host benötigt seine Konfigurationsdateien und den bisherigen Schlüssel auch nach einer Wiederherstellung.

## Einrichtung und Vergleich

1. Compose, Einstellungen, Datenbanken, Studiozustand und alle drei Lidarr-Einträge sichern. Das optionale [Compose-Beispiel](compose.sources29.yaml) in den vorhandenen Dienst einfügen. Den Namen der Netzverbindung anpassen, falls das Mediennetz bereits im Stack vorhanden ist. Keine Ports nach außen veröffentlichen. Die Download-SSD bleibt ausschließlich lesbar. Fehlende Bind-Quellen müssen vor dem Start eingerichtet sein.
2. Unter `$BA22_ROOT/lidarr29` getrennte, konsistente SQLite-Kopien von `grabs.sqlite3` und `checks.sqlite` sowie die ursprüngliche `existing.json` bereitstellen. Für laufende Datenbanken die SQLite-Backup-API verwenden. Die Zuordnung der ursprünglichen Quellnummern 8080 und 8081 bleibt bestehen. Den Studio-Ordner im Vergleich nur lesbar einbinden. Ausgewählte Suchpaare als `probes.json` in den Zustandsordner legen, z. B. `[["Interpret","Album"]]`. Bis zu sechs Suchpaare werden über die üblichen Katalogdienste geprüft.
3. Das Profil in der GUI aktivieren. Der Vergleich nutzt ausschließlich Loopback und lesende Anfragen. Es gibt keine neuen Download-Links im Vergleichsergebnis. Das Intervall 0 startet nur manuell. Für den geschützten alten Audio-Endpunkt muss der Host aktuelle Referenzdaten aus Lidarr bereitstellen. Der Anwendungscontainer erhält keinen Docker-Socket. Den folgenden Aufruf im Quellverzeichnis auf dem Host mit den eigenen Pfaden, der Profilrevision und geschützten Schlüsseldateien ausführen.

```sh
python3 lidarr29_probe.py --target "$STATE/lidarr29" --revision "$REVISION" \
  --tidarr-key-file "$TIDARR_KEY_FILE" --sab-key-file "$SAB_KEY_FILE"
```

Der Host speichert nur Anzahl und Prüfsumme der relevanten Auftragsmerkmale. Die Referenz muss bei der Prüfung jünger als fünf Minuten sein. Bei automatischen Vergleichen entsprechend regelmäßig erneuern. Abgelaufene, fehlerhafte und unvollständige Ergebnisse verhindern die Umschaltung. Ein leerer Verlauf benötigt zusätzlich einen isolierten Dateitest. Dazu `lidarr29_replay.py` in beiden jeweiligen Images ohne Netzwerk, mit temporärem `/state` und FFmpeg ausführen. Die Argumente lauten `original /guard` mit dem ursprünglichen Code und `integrated /app` mit dem neuen Image. Die JSON-Ergebnisse je Quelle als `{"sab":{"old":…,"new":…},"tidarr":{"old":…,"new":…}}` zusammenführen und als Datei mit `--replay` mitgeben. Der Test berührt keine echten Mediendateien.

4. **Parallelvergleich starten** und den Bericht prüfen. Album- und Freitextsuche müssen echte Treffer liefern. Für beide Clients werden Reihenfolge, Kennungen, Namen, Kategorien, Fehler, Status und Importpfade verglichen. Übertragungsrate und Restzeit bleiben außen vor. Zusätzlich Warteschlange, Doppelreservierung, Fehlerfälle, externe Aufrufer und die serverseitigen Freigaben überprüfen.
5. Prüfe in Lidarr unter **Einstellungen → Download-Clients → Remote-Pfadzuordnungen** die Regeln des bisherigen Hosts. Wenn der Client einen abweichenden Pfad liefert, lege vor der Umschaltung eine zusätzliche Regel für den neuen Host an. Übernimm den entfernten und lokalen Pfad unverändert. Kontrolliere an einem abgeschlossenen Auftrag, ob Lidarr unter dem neuen Pfad dieselben Daten lesen kann. Behalte die bisherigen Regeln für den Rückwechsel.
6. Nur nach erfolgreichem Vergleich innerhalb von zehn Minuten `python lidarr29.py --permit` im Anwendungscontainer ausführen. Das Ergebnis ist die profilgebundene Hostfreigabe `BA_LIDARR29_APPROVAL`. Bei leeren Warteschlangen, ohne laufende Übergaben und nach erneutem Abgleich der Datenbanken die Freigabe mit `BA_LIDARR29_LIVE=1` konfigurieren. Die gemeinsame Studio-Datenbank muss nun für den Indexer beschreibbar sein. Der Ordner für Mediendownloads bleibt schreibgeschützt. Erst den neuen Listener aus dem Lidarr-Netz prüfen, dann bestehende Lidarr-Einträge unter Erhalt der IDs aktualisieren.

| Gegenstelle | Interner Host | Port | API-Pfad |
|---|---|---:|---|
| Newznab-Indexer für Tidarr | books-audio-quellen | 8980 | bisherigen API-Pfad beibehalten |
| SABnzbd mit Audioprüfung | books-audio-quellen | 8981 | /api |
| Tidarr mit Audioprüfung | books-audio-quellen | 8982 | /api/sabnzbd/api |

7. Alle drei Verbindungen in Lidarr prüfen. Netzwerkzuordnung, Buch- und Podcast-Abgleich, die weiteren integrierten Dienste und die Studiosuche kontrollieren. Bei Abweichungen die ursprünglichen Einträge und die gesicherte Compose-Konfiguration wiederherstellen. Sobald neue Downloadaufträge über die neuen Quellen gelaufen sind, müssen vor einem Rückwechsel deren Reservierungen und Prüfbelege übernommen werden. Erst nach bestandener Kontrolle die beiden alten Container entfernen. Die gemeinsame Studio-Datenbank, Schlüssel, Hostwerkzeuge, Sicherungen und Medien bleiben erhalten.
