# Kataloge und eigene Audiobibliothek · Teststand 33

## Reichweite

Lucida, Streamrip und YouTube liefern die Katalogauswahl. Zur Übernahme dienen eigene Uploads, die freigegebene Beets-Bibliothek oder ein direkt per HTTPS verbundener OpenSubsonic-Server. Die drei getesteten Übernahmen verwenden ausschließlich die unabhängige Datei des Betreibers. Der Teststand umfasst keinen allgemeinen Download von Streamingdiensten und keine Entschlüsselung. Die Katalogschnittstellen wurden mit synthetischen Antworten geprüft. Für die Bibliothek lief ein eigener lokaler HTTPS-Server mit den benötigten OpenSubsonic-Endpunkten. Ein Test gegen eine fremde Produktivinstanz oder eine vollständige Navidrome-Installation steht damit nicht in Verbindung.

Unter **Musik** die Quelle für den Katalog und OpenSubsonic aktivieren und jeweils das Übertragungsprofil bestätigen. Unter **Eigene Aufnahmen zuordnen** die Bibliothek durchsuchen, Titel auswählen und die Vorschau bestätigen. Erst dann darf der Worker im Medienfenster die Originaldatei von OpenSubsonic anfordern. **Einzelimporte** enthält die geprüften Arbeitskopien für die weitere Freigabe. Bereits zugeordnete Dateien sind in der Auswahl deaktiviert. Für dieselbe Quelle und dasselbe Profil zeigt die Oberfläche den Auftragsstand und, sofern vorhanden, die SHA-256-Prüfsumme der letzten Übernahme. Diese Prüfsumme bezeichnet die empfangenen Bytes vor einer möglichen Konvertierung.

## Zuordnung zum Original

Grundlage ist [Tubifarry, Stand 962a07d4](https://github.com/TypNull/Tubifarry/tree/962a07d4eba39cfbdbe906e503bf23f5e9066cc1/Tubifarry/Download/Clients) von TypNull. Die [Lizenz](third_party/discovery/Tubifarry-LICENSE.txt) liegt bei. Die Pfade in der Tabelle sind relativ zu `Tubifarry/Download/Clients`.

| Funktion | Geprüfte Originalstelle | Umsetzung und Nachweis |
| --- | --- | --- |
| discovery-442 · Lucida | `Lucida/LucidaMetadataExtractor.cs` 424–473, 489–524 | Album und Einzelaufnahme, Interpret, Titel, Album, Datenträger und Titelnummer. Die Suche prüft die tatsächliche Parserlogik für die verschachtelte Ergebnisliste und bindet Anbieter und Kennung. |
| discovery-536 · Streamrip | `Streamrip/StreamripDownloadManager.cs` 29–55, 74–104 und `Tubifarry/Core/Python/Scripts/streamrip_handler.py`, Funktionen `_artist`, `_album`, `_items` | Getrennte Anbieter-, Typ- und Objektkennungen, Titelanzahl, Album, Aufnahmequalität und vollständiger Abschluss der Auswahl. Die Tests verarbeiten nachgebildete Deezer-Katalogantworten durch die portierte Normalisierung. |
| discovery-618 · YouTube | `YouTube/YouTubeDownloadRequest.cs` 56–100, 212–239 | Titel und Interpret mit vorsichtiger Zuordnung des Topic-Kanals. Der Kanalname darf nur als gleichlautendes Präfix entfallen. Die Videokennung wird als Katalogbezug gespeichert. |
| Gemeinsame Dateiübernahme | `SubSonic/SubSonicDownloadRequest.cs` 64–100, 247–255, 434 ff. | Auflösung von Song und Album über die Bibliothek. Der HTTP-Test verwendet `search3`, `getAlbum`, `getSong` und `download` mit einem eigenen Testzugang und validierter TLS-Verbindung. |

## Verhalten bei Unterbrechungen

* Der Auftrag reserviert Katalogposition und Bibliothekskennung bei der Freigabe. Vor dem Abruf und bei Wiederholung werden das Quellenprofil, der Bibliothekszugang, die Übertragungsgrenzen und die Reservierungen erneut geprüft. Bei verweigertem Zugriff oder TLS-Fehler stoppt der Auftrag. Eine abgebrochene Verbindung darf innerhalb der konfigurierten Versuche erneut ab Dateianfang geladen werden.
* Eine schon vollständig empfangene Datei muss bei einem erneuten Versuch dieselbe Prüfsumme liefern. Identische Bytes unter anderer Kennung werden vor der Registrierung zurückgewiesen. Die Kontrolle umfasst die dekodierte Tonspur, die Tag-Zuordnung, angegebene FLAC-Auflösung und die gemeldete Laufzeit mit einer Sekunde Toleranz.
* Die Einträge eines OpenSubsonic-Stapels werden gemeinsam freigegeben. Bei einem Neustart während der Registrierung können vollständig vorhandene Kopien nach erneuter Prüfung ohne Netzabruf eingetragen werden. Unvollständige, ausgetauschte oder nicht mehr freigegebene Kopien bleiben zur Prüfung zurückgestellt. Es werden weder ungeprüfte Teile veröffentlicht noch Dateien auf Verdacht gelöscht. Ältere Unterbrechungen ohne den neuen vollständigen Nachweis bleiben manuell zu prüfen.

## Reproduzierbare Tests

Die Python-Tests benötigen die üblichen Projektabhängigkeiten, `cryptography`, FFmpeg, FFprobe, für den Beets-Fall eine korrekt konfigurierte Beets-Umgebung und einen freien Loopback-Port. Die Browserprüfungen benötigen Node und jsdom.

```sh
python -B -m unittest test_library33 test_library32 test_ownmedia31 test_discovery25_transfer
node --test test_library32_ui.cjs test_library33_ui.cjs
```

Der Server bindet ausschließlich an `127.0.0.1` auf einem zufällig zugewiesenen Port. Die Test-CA und das Serverzertifikat werden im temporären Verzeichnis erzeugt. Die TLS-Prüfung bleibt eingeschaltet. Netzauflösung außerhalb dieses Testservers ist gesperrt. Die Testdaten sind lokal erzeugte, eine Sekunde lange Sinustöne mit künstlichen Tags. Die Prüffälle simulieren auch einen Ausfall nach dem ersten Datenbankschreibvorgang, einen Neustart mit veränderter Kopie, ein geändertes Profil, eine verlorene Reservierung und eine unerlaubte Umleitung.
