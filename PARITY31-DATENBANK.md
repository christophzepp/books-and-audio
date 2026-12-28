# Optionale Datenbank für Aufträge und Fachmodule

SQLite ist die Voreinstellung. Für den regulären Serverstart sind weder eine eigene Datenbank noch ein Migrationsbefehl erforderlich. Das Musikmodul zeigt den aktiven Speicher unter **Katalogzugänge und eigene Aufnahmen**.

Die Einträge `discovery-009` und `care-355` orientieren sich an [Powarr, Verwaltung der Datenbanksitzungen](https://github.com/ConniptionFit/powarr/blob/fd876703ea12ba06e0500b33ff3db02fa99e5a9a/backend/app/database.py) und [Cleanuparr, getrennte Schemata je Aufgabenbereich](https://github.com/Cleanuparr/Cleanuparr/blob/651a6eb6a69a9dfca5b1e743726d8d14a9797f62/code/backend/Cleanuparr.Persistence/Providers/PostgresDatabaseProvider.cs). Die Python-Umsetzung in `postgres25.py` und `pgmodules31.py` verwendet dieselben Zugänge für Aufträge, Freigaben, Musik, Medienpflege, KI und Hörspielserien. Die vier zusätzlichen Module haben zusammen 41 Tabellen. Die getrennten Datenbanken der Quellsysteme, die Beets-Bibliothek und die Synchronisationsdateien bleiben eigenständig.

## Freiwilliger Wechsel bei angehaltenen Diensten

1. Alle Prozesse und sonstigen Instanzen mit Zugriff auf diesen Zustand stoppen. Alle Volumes einschließlich Schlüssel, Konfigurationen und Datenbanken zusammen sichern. Eine leere, eigene PostgreSQL-Datenbank mit Rechten zum Erstellen der erforderlichen Schemata bereitstellen.
2. Die Verbindungsangaben in einer geschützten Datei schreibgeschützt in den Container einbinden. `BA_POSTGRES_DSN_FILE` muss auf die Datei zeigen. Für TCP gelten ein einzelner Host und `sslmode=verify-full` mit vertrauenswürdigem Zertifikat. Ein lokaler Unix-Socket ist ebenfalls möglich. Den bisherigen Projektnamen, `BA22_ROOT`, `ADMIN_KEY_FILE` und alle Datenvolumes beibehalten.
3. Im Verzeichnis der richtigen Compose-Datei die folgenden Befehle einzeln ausführen. Die Beispiele setzen `compose.yaml` und den bereits verwendeten Projektnamen voraus. Nur bei vorhandenen SQLite-Aufträgen `from-sqlite` verwenden. Bei einer tatsächlich neuen Datenbank ohne `operations.sqlite` stattdessen `new` verwenden. Bei bereits migrierten zentralen Aufträgen mit `check` beginnen.

```sh
docker compose run --rm --no-deps books-audio python postgres25.py from-sqlite
docker compose run --rm --no-deps books-audio python postgres25.py check
docker compose run --rm --no-deps books-audio python pgmodules31.py migrate
docker compose run --rm --no-deps books-audio python pgmodules31.py check
```

Die Migration erzeugt die vier Schemata gemeinsam in einer Transaktion und vergleicht die übernommenen Zeilen. Unbekannte Tabellen, abweichende Spalten, ungültige Zuordnungen oder eine andere Instanz stoppen den Wechsel. Die ursprünglichen SQLite-Daten bleiben unverändert. Zugangsdatei, Instanzzuordnung und Modulzuordnung bilden eine Einheit. Im Fehlerfall die Ausgabe prüfen und die zusammengehörige Sicherung verwenden. Keine Zuordnungsdatei von Hand löschen. Erst nach bestandener Prüfung die Dienste wieder starten.

## Export für die Wiederherstellung

Bei gestoppten Workern kann der Betreiber die fünf Datenbanken mit `docker compose run --rm --no-deps books-audio python pgmodules31.py export --output /state/export-sqlite` in ein neues, zuvor unbenutztes Verzeichnis auf dem Zustandsvolume schreiben. Für eine Rückkehr eine separate Wiederherstellungsumgebung mit den passenden Schlüsseln, den übrigen gesicherten Volumes, den exportierten SQLite-Daten und SQLite-Konfiguration verwenden. Der Export enthält keine Mediendateien. Er ersetzt keine vollständige Serversicherung.

Die Tests in `test_pgmodules31.py` und `test_postgres25.py` verwenden eine temporäre PostgreSQL-Instanz. Sie prüfen unter anderem die Erkennung vertauschter oder fehlender Zuordnungen, Fortsetzung der ID-Vergabe nach gelöschten Einträgen, Dubletten, Rücknahme, Belegspiegelung und den Export.
