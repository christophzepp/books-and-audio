# Books & Audio · Teststand 34

Dieses Paket setzt den lokalen Teststand 33 fort. Es enthält die Anwendung, die Compose-Dateien und einen separaten Probelauf. Die Versionsdatei nennt weiterhin die zugrunde liegende Beta 30. Für diesen Stand wurden weder ein GitHub-Release angelegt noch ein Server umgestellt.

## Von der Empfehlung zur Importvorschau

1. Unter **Musikimporte → Bibliothek, Suche und Qualität → Mein Hörprofil und persönliche Empfehlungen** das Hörprofil und den Zeitplan laden.
2. Unter **Frühere Empfehlungen und Aufnahmen** einen Lauf öffnen. Künstler auswählen und ihre Hörproben prüfen. Für jeden der bis zu zwölf aufbewahrten Läufe bleibt eine eigene Auswahl mit höchstens zehn Künstlern und ihrer Reihenfolge gespeichert.
3. Über **Gespeicherte Hörproben öffnen** lässt sich die Auswahl wiederherstellen. Das lädt die vorhandenen Metadaten. Die Wiedergabe startet erst auf ausdrückliche Anforderung. Die gewählte Quelle muss weiterhin zum Hörprofil passen, und der Vorschlag muss gültig sein.
4. **Diese Künstler im Vorschlag markieren** setzt die Häkchen für die aktuelle Auswahl. **Sammelaufnahme prüfen** zeigt die mögliche Aufnahme in Lidarr. Fehlende MusicBrainz-Kennungen werden angezeigt. Erst die gesonderte Bestätigung löst die Aufnahme aus.

Ein neuer Lauf oder ein geänderter Hinweis im Zeitplan überschreibt keine andere Auswahlliste. Eine vorhandene Einzelwarteschlange wird bei übereinstimmendem Profil und gültigem Vorschlag weiter gelesen. Änderungen im zweiten Browserfenster erkennt die aktuelle Oberfläche beim Speichern oder Leeren. **Gespeicherte Auswahl laden** holt dann den aktuellen Stand. Das bewusste Speichern eines neuen Hörprofils ersetzt wie bisher das Empfehlungsarchiv.

## Quellen und Anmeldungen

**Katalogzugänge und eigene Aufnahmen → Quellen einrichten und Kataloge durchsuchen** springt direkt zur Katalogauswahl. Bei Streamrip, YouTube und dem eigenen Webkatalog führt **Katalogzugänge öffnen** zurück zur Anmeldung. Nach einer Änderung in einem anderen Fenster den gespeicherten Stand neu laden. Die GUI fragt vor dem Verwerfen der lokalen Eingaben nach.

Der Abschluss einer Geräteanmeldung gehört zum konkreten TIDAL-Vorgang. Ein schon verbundenes Konto reicht dafür nicht aus. Ein Abbruch lässt bisherige Suchergebnisse erhalten. Der Wechsel eines Kontos verwirft die betroffene Suche. Zugangsdaten und Rücksprungadressen gehören weder in Protokolle noch in Supportanfragen.

## Importe und Metadaten

- Bei der Übernahme eigener Aufnahmen aus OpenSubsonic bleiben vollständig empfangene Titel nach einem vorübergehenden Abbruch für den erneuten Versuch verfügbar. Eine angebrochene Datei wird neu geladen. Das Programm prüft dabei Freigabe, Reservierung, Dateinachweis und Speichergrenzen. Erst ein vollständig bestätigter Stapel wird registriert.
- Eine fehlgeschlagene Vormerkung ohne übernommene Dateien lässt sich nach Bestätigung aufheben. Veränderte Zwischenkopien werden zur Prüfung zurückgestellt.
- Die Beets-Vorschau berücksichtigt Datumsänderungen und den Albumtyp. Mehrere Interpreten und Genres bleiben bei anderen Tagänderungen erhalten. Die Anwendung prüft die geschriebenen Tags, doppelte Titelpositionen und kollidierende Dateinamen für Liedtexte.
- PostgreSQL verwendet beim Speichern des Hörprofils und geplanter Listen eine gemeinsame Schreibsperre. Die Änderung benötigt keine neue Datenbankstruktur.

## Isolierter Test

Im entpackten Verzeichnis `books-audio` mit Docker Compose v2 starten.

```sh
docker compose -p books-audio-test34 -f compose.test33.yaml run --build --rm probe
```

Der Imagebau benötigt Netzwerkzugriff für die Abhängigkeiten. Der Probelauf verwendet synthetische Töne, temporäre Daten und lokale Testserver. Der Testcontainer veröffentlicht keine Ports und bindet keine Verzeichnisse des laufenden Stacks ein. Die bisherigen Dateinamen des Testsystems bleiben für vorhandene Abläufe erhalten. Weitere Informationen stehen in der [Anleitung zum Probelauf](TESTBETRIEB33.md).

Für den Teststand wurden der entpackte Python-Probelauf, lokale PostgreSQL-Tests sowie GUI-Tests mit simulierten Anbietern vorgesehen. Die Tests im Paket sind eine Auswahl der Entwicklungsprüfungen. Der Probelauf enthält keine produktiven Zugangsdaten.
