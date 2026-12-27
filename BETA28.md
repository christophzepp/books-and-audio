# Audioadressen automatisch aktualisieren

Manche Verlage wechseln den Dateipfad oder ändern regelmäßig einen Parameter in der Audioadresse. Books & Audio prüft für eine betroffene Folge, ob sie im selben persönlichen Podcast unter derselben eindeutigen GUID weitergeführt wird. Eine ähnliche Schreibweise, ein gleicher Titel oder eine ähnliche Laufzeit reichen dafür nicht aus.

## Einrichtung mit PinePods und PostgreSQL

Die beiden Funktionen sind unabhängig und in neuen Installationen zunächst ausgeschaltet. Sichere den bestehenden Stack mit seinen Datenbanken. Der Hauptdienst und das optionale Tracking benötigen die jeweiligen Nachweise in einem schreibgeschützt eingehängten Verzeichnis. Das [gemeinsame Profil](compose.services26.yaml) sieht dafür bereits `/tracking-proof` vor.

1. Lege auf dem Docker-Host ein geschütztes Verzeichnis für die Nachweise an. Der Benutzer des Containers muss die Dateien lesen können. Der Host schreibt sie mit Modus 0600. Verwende dieselbe UID und binde das Verzeichnis als Ganzes ein. Das ermöglicht den atomaren Austausch der Dateien.
2. Lege [pine_move_host.py](pine_move_host.py) und [tracking_guid_host.py](tracking_guid_host.py) aus derselben Version zusammen auf dem Host ab. Plane die benötigten Aufrufe z. B. alle 30 Minuten ein. Die Skripte benötigen Python ab 3.11 und lokalen Docker-Zugriff. Der App-Container benötigt weder den Docker-Socket noch Datenbankzugangsdaten.
3. Verwende für `--upstream` und `--pine-user` exakt die jeweilige PinePods-Basisadresse und den Namen des persönlichen Kontos. Die URLs für den Abgleich und das Relay können verschieden sein. Das Beispiel verwendet Shell-Variablen für diese Installationswerte.

```sh
python3 -B pine_move_host.py --relay-container book-progress-sync --db-container pinepods-db \
  --upstream "$SYNC_URL" --pine-user "$PINE_USER" --output "$PROOF_DIR/pine-moves.json"
python3 -B tracking_guid_host.py --relay-container book-progress-sync --db-container pinepods-db \
  --upstream "$RELAY_URL" --pine-user "$PINE_USER" --output "$PROOF_DIR/pinepods-guids.json"
```

4. Ergänze die gewünschten Optionen in der bestehenden Compose-Konfiguration unter `environment` und aktualisiere den Container in Dockge. Bei getrennten Containern gehört die erste Option zum Hauptdienst, die zweite zum Relay. Gib dann dem zweiten Skript mit `--relay-container` den Namen des Relay-Containers.

```yaml
BA_AUTO_PODCAST_ADDRESS: "1"
TRACKING_AUTO_ADDRESS: "1"
```

## Ablauf und Grenzen

* Der Abgleich merkt verschwundene Adressen in der Zustandsdatenbank vor. Der nächste Hostlauf fragt ausschließlich für offene Aufträge Kennungen in PinePods ab. Bei leerer Liste entfällt die PostgreSQL-Abfrage. Der Abgleich akzeptiert höchstens eine Stunde alte Nachweise aus `pine-moves.json`, prüft die aktuelle Adresse erneut und protokolliert die vorige Zuordnung in der lokalen Datenbank.
* Die bisherige persönliche Folgen-ID muss erhalten bleiben, sofern bereits eine Bindung bestand. Doppelte Kennungen, fremde Konten, eine konkurrierende Wiedergabe oder zwischenzeitliche Änderungen an früheren Höraktionen verhindern die automatische Übernahme. Neue oder geänderte Feed-Verbindungen bleiben eine separate Entscheidung.
* Der aktualisierte Host-Exporter schließt persönliche PinePods-Downloads bereits beim Datenbankabgleich aus. Eine lokale Kopie kann eine andere Fassung als der aktuelle Stream enthalten. Die Anfrage bleibt für einen späteren Abgleich vorgemerkt. Ein Update des Host-Skripts erfolgt unabhängig vom Container.
* Bei anderer Schnittfassung wird der Status über die vorhandenen Regeln geprüft. Eine notwendige Dateiprüfung läuft in der Medienwartung. Eine gezielte erneute Prüfung durch den Nutzer kann sie vorziehen. Bei laufenden Übertragungen hat deren Wiederaufnahme Vorrang.
* Das Tracking vergleicht ausstehende Ereignisse mit dem persönlichen PinePods-Stand und einer eindeutigen RSS-Folge. Frühere Bestätigungen und der Importstand bleiben bestehen. Die Automatik startet keinen erneuten Import der gesamten Historie.
* Um weitere automatische Wechsel anzuhalten, entferne die jeweilige Option und erstelle den Container mit der gespeicherten Konfiguration neu. Bereits bestätigte Adressen bleiben aktiv. Offene Widersprüche stehen weiterhin zur Prüfung bereit.
