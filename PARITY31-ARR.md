# Arr-Verarbeitung in Books & Audio

Die Oberfläche ist unter **Musik → Importfreigaben und Bereinigung in Arr** erreichbar. Beim Öffnen liest sie ausschließlich den lokalen Stand. Die Einstellungen gelten pro Verbindung. Alle neuen Automatiken sind zunächst ausgeschaltet. Ihre Konfiguration, Nachweise, Widerrufe und Aufträge liegen in der vorhandenen Musikdatenbank auf dem Zustandsvolume.

## Herkunft und Anpassungen

Die Pfade beziehen sich auf die lokal geprüften Originalstände. Die [Quellennachweise und Lizenzhinweise](third_party/discovery/NOTICE.md) einschließlich der MIT-Lizenz für Tubifarry bleiben erhalten. Die Algorithmen laufen in Books & Audio. Die Arr-Programme führen die dort hinterlegten Bibliotheks- und Clientaktionen über ihre regulären Schnittstellen aus.

### [Powarr fd876703](https://github.com/ConniptionFit/powarr/tree/fd876703ea12ba06e0500b33ff3db02fa99e5a9a/backend/app)

| Kennung | Original unter `backend/app/` | Umsetzung |
|---|---|---|
| discovery-023 | `api/v1/media.py` 412–458 und 706–729, `services/deleter.py` 14–110 | `arr31.delete_plan`, `erase` und `discovery24_cleanup` prüfen vorgemerkte Dateien einzeln oder stapelweise. Jede Datei braucht ihren eigenen geschützten Nachweis, eine abgelaufene Schonfrist und eine erneute Bestätigung. Das System bestätigt die Löschung über die Arr-Datei-ID und einen zweiten Abruf. |
| discovery-143 | `services/import_matcher.py` 438–455 und 1900–1950 | `arr31.is_quality_downgrade` übernimmt die Schleife des Originals über alle Dateien und ruft die übernommenen Ablehnungsregeln in `third_party/discovery/powarr.py` auf. Die Meldung aus der Warteschlange zählt nur bei leerer Kandidatenliste. `case_plan` und `reject` unterstützen alle vier Arr-Profile. Der gesonderte Schalter für die Entfernung des Arr-Eintrags erhält Clientdateien und sperrt die Veröffentlichung nicht. |
| discovery-150 | `api/v1/imports.py` 648–679 und 797–857, `integrations/sonarr.py` 126–181 | `discovery23_manual.plan` und `dispatch` nutzen die Sonarr-Dateizuordnung des übernommenen Powarr-Codes. Paarfolgen und teilweise abgedeckte Downloads werden getrennt geprüft. Die vorhandene Einzelkorrektur für Folgen bleibt verfügbar. |
| discovery-151 | `integrations/radarr.py` 99–134, gleiche Import-API | `build_radarr_files` liefert die geprüfte Dateiliste, `arr31.movement` bindet Verschieben zusätzlich an die exklusive Usenet-Quelle, Client-Historie, Dateigrößen, Verknüpfungen und vollständige Dateiliste. |
| discovery-152 | `integrations/readarr.py` 70–123, gleiche Import-API | Die Zuordnung von Autor, Buch, Ausgabe und Qualität lässt mehrere eindeutig zugeordnete Bücher desselben Pakets zu. Alle drei Adapter senden `ManualImport` an `command`, prüfen danach Verlauf und Ziel und überschreiben keine vorhandene Datei. Der Ordner wird gemäß `integrations/base.py` 89–135 bei leerer Antwort oder HTTP 500 als Ersatz verwendet. Die Download-ID muss auch im Ergebnis eindeutig sein. |
| discovery-264 | `schemas/settings.py` 554 und 566, `services/deleter.py` 14–110 | Nach der Löschung kann die Überwachung für die Staffel oder das Elternobjekt beendet oder der leere Eintrag entfernt werden. `unmonitor` kontrolliert andere Staffeln, `follow_up` nutzt `discovery25_followup`. Bereits geschützte Titel bleiben geschützt. Eine ganze Serie kann nur nach Bestätigung aller betreffenden Dateien und Leerstandsprüfung entfernt werden. |

### [Tubifarry 962a07d4](https://github.com/TypNull/Tubifarry/tree/962a07d4eba39cfbdbe906e503bf23f5e9066cc1/Tubifarry)

| Kennung | Original unter `Tubifarry/` | Umsetzung |
|---|---|---|
| discovery-322 | `Notifications/QueueCleaner/QueueCleanerSettings.cs` 14–92, `QueueCleaner.cs` 73–169 | `check_import`, `queue_plans` und `clean` übertragen die Auswahllogik und kombinieren sie mit `imports25_queue`. Nur bestätigte Aufträge desselben Clients und Indexers mit aktuellem Dateinachweis kommen infrage. Entfernen im Client erfordert zusätzlich die vorhandene explizite Freigabe und eindeutige Pfadzuordnung. |
| discovery-323 | `QueueCleaner.cs` 469–502 | Das Ereignis aus der C#-Integration wird über die reguläre Lidarr-API umgesetzt. Erst nach bestätigter Sperre darf `music_defects.replacement` eine Suche für die konkrete überwachte Ausgabe mit fehlenden Titeln auslösen. Sperrliste, Ausschlüsse, Wartezeit und beide Suchbudgets gelten. |
| discovery-329 | `QueueCleaner.cs` 147–154 und 469–502 | Historisch bis Beta 31. Ab Beta 32 gilt [Nur lokal sperren](PARITY32-ARR.md). In Beta 31 setzte die Aktion `blocklist=true`, `removeFromClient=false`, `changeCategory=false` und `skipRedownload=true`. Der Download und die Dateien bleiben im Client. Lidarr kann den fehlgeschlagenen Eintrag aus seiner eigenen Warteschlange nehmen. Die lokale API-Beschreibung in `arr-mcp/specs/lidarr.json` bietet keinen direkten Schreibzugriff auf die Sperrliste. |
| discovery-331 | `QueueCleaner.cs` 73–147 und 506–530 | Die portierten Meldungsmuster erkennen fehlende Titel und schwache Metadaten. „Jeder fehlgeschlagene Import“ erfasst auch unbekannte Fehlermeldungen, solange ein abgeschlossener Download tatsächlich `importFailed` ist. Laufende und erfolgreich importierte Einträge bleiben unberührt. |
| discovery-515 | `ImportLists/ArrStack/ArrSoundtrackImport.cs` 30–42 und 125–143, `ArrSoundtrackImportSettings.cs` 61–116, `ArrSoundtrackImportParser.cs` 67–143 und 148–254 | `source_rows`, `soundtrack`, `automated` und `add_score` übernehmen die Quellenfilter und den Ablauf mit MusicBrainz. Die bestehenden Tag-, Überwachungs- und Cache-Einstellungen bleiben wirksam. Genau eine Gruppe mit passendem Titel, Jahr, Künstler und Lidarr-Kennung darf aufgenommen werden. Eine zweite Liveprüfung bestätigt die Zuordnung vor dem Eintrag. Neue Künstler brauchen eigene Zustimmung und Profil-IDs. Keine Downloads oder automatische Überwachung. |

## Benutzung und Betrieb

1. Unter **Bibliothek, Suche und Qualität** die benötigten Dienste und Importordner einrichten. Für Löschungen einzelne Dateien prüfen und vormerken. Für einen verschiebenden Import einen passenden SABnzbd- oder NZBGet-Zugang einrichten. Fremde, unvollständige oder geteilte Quellen bleiben geschützt.
2. Unter **Importfreigaben und Bereinigung in Arr** die Regeln festlegen. Jede Speicherung widerruft offene Aufträge. Für die Lidarr-Bereinigung gelten die vorhandenen Freigaben der Importpflege einschließlich Testmodus. Eine periodische Prüfung startet erst nach dem Aktivieren der jeweiligen Option.
3. Im Medienfenster die Vorschau für maximal 20 Einträge öffnen, Auswahl und Ziel kontrollieren und den Bestätigungstext eingeben. Vorschauen verfallen nach fünf Minuten. Bestätigte, noch ausstehende Aktionen können widerrufen werden und verfallen nach 24 Stunden.
4. Der Worker verarbeitet jeweils einen Auftrag. Nach einem Abbruch mit unklarem Ausgang den Dienst und das jeweilige Protokoll prüfen. Eine ungeklärte Übermittlung wird nicht stillschweigend wiederholt. Regelmäßige Prüfungen laufen im einstellbaren Abstand von mindestens 30 Minuten. Innerhalb eines Durchgangs werden Quelleneinträge einzeln bearbeitet.

Die Regressionstests in `test_arr31.py` verwenden lokale Attrappen für alle Dienste. Ein reproduzierbarer Testlauf ist mit `python -m unittest test_arr31 test_discovery23_manual test_discovery25_batch test_discovery24.Disposal test_imports25.TestMaintenance` möglich.
