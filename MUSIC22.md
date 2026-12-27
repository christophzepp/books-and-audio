# Musik in Books & Audio · Entwicklungsstand Beta 22

**Die Musikautomatik ist anfangs ausgeschaltet.** Ein Abruf der Musikseite liest den gespeicherten Stand auf der NVMe. Erst ein freigegebener Testimport mit bestätigtem Ergebnis startet die Automatik. Damit werden auch eindeutige ältere Fehlimporte verarbeitet. Der reguläre Import bleibt in Lidarr. Die bestehenden Audioprüfungen im Downloadclient bleiben erforderlich.

## Inbetriebnahme

1. Im Dockge-Profil die drei Musik-Mounts auf die tatsächlichen Verzeichnisse des Hosts abbilden. Den Arbeitsordner vorab mit den passenden Benutzer- und Gruppenrechten auf der NVMe einrichten. Lidarr muss auf diesen Ordner lesend zugreifen können. Die Zugriffsrechte der beiden Prozesse und ihrer Elternverzeichnisse gehören zur Prüfung.
2. Unter **Musik → Lidarr, SABnzbd und Importregeln** die Basisadressen ohne API-Pfad, beide Schlüssel, die Kategorie und den genauen Namen des Downloadclients eintragen. Schlüssel werden mit dem Schlüssel des Verwaltungsdienstes verschlüsselt. Bei einer geänderten Adresse den passenden Schlüssel neu eingeben.
3. Die Musikprüfung aktivieren und **Warteschlange abrufen** wählen. Das liest den Status und die Warteschlange seitenweise. Der Hintergrundprozess prüft einzelne betroffene Pakete im Medienfenster. Der Ausfall eines Dienstes gilt weder als leere Antwort noch als Beleg für einen Defekt.
4. Je Fehlimport über **Nachweise anzeigen** die gewählte Ausgabe, die Eingangsdateien, bereits belegte Positionen und Lücken vergleichen. Unklare Ausgaben und gesperrte Künstler zurückstellen. Eine Anforderung an die KI ändert keine Zuordnung.
5. Die Audiovorprüfung und die Zuständigkeit nur bestätigen, wenn die Clientprüfung tatsächlich vorgeschaltet ist und kein weiterer Helfer denselben Fehlimport bearbeitet. Die beiden Schalter dokumentieren eine Betreiberbestätigung. Sie installieren oder überprüfen keine privaten Serverskripte.
6. Einen eindeutigen Kandidaten mit **Testimport und Automatik freigeben** auswählen. Die Freigabe ist an das Profil und den Dateistand gebunden. Vor der Übertragung prüft der Dienst den Auftrag und die Ausgabe erneut. Bei geändertem Stand ist eine neue Vorschau erforderlich. **Automatik pausieren** stoppt weitere automatische Übergaben. Bereits übermittelte Aufträge werden weiter geprüft.
7. Bei Problemen die Automatik pausieren. Offene Übertragungen zuerst anhand der Befehls-ID, des eindeutigen Arbeitspfads und des Lidarr-Verlaufs prüfen. Keine Wiederholung auf Verdacht. Die Rücknahme einer Qualitätsänderung erfordert eine unveränderte Zielbelegung, die frühere Kopie und eine erneute Freigabe. Die Sicherung ist für die eingestellte Frist geschützt. Erst danach lassen sich belegte Arbeitskopien eines bestätigten Imports einzeln entfernen.

| Sicht des Musikprozesses | Zugriff | Entsprechung im Dienst |
| --- | --- | --- |
| `/music-downloads` | Lesen | Eingang in Lidarr und im jeweiligen Downloadclient, mit getrennter Pfadübersetzung |
| `/music-stage` | Lesen und Schreiben | Eigener persistenter NVMe-Ordner, in Lidarr z. B. `/ssd_downloads/books-audio` |
| `/music-library` | Lesen | Musikstamm in Lidarr, z. B. `/data/music` |

Der optionale Webhook verwendet `POST /api/music/webhook` mit einem Bearer-Token aus `MUSIC_WEBHOOK_KEY_FILE`. Ein Lidarr-Ereignis löst eine neue Abfrage aus. Der Dienst übernimmt keine Pfade aus Lidarr-Meldungen. Die regelmäßige Abfrage läuft unabhängig davon.

## Weitere Eingänge und Metadaten

* In **Weitere Downloadclients und Seedregeln** pro Profil die Kategorie, den Basispfad im Client, das Seedverhältnis und die Seedstunden festlegen. Der Client muss einen abgeschlossenen und inaktiven Auftrag samt passendem Pfad belegen. Ein positiver Zeitwert setzt eine vom Client gelieferte Zeit voraus. Für die Lidarr-Hauptwarteschlange gilt genau ein Profil.
* In **Weitere Eingänge, Takeout und Ersatzquellen** lassen sich bis zu 16 getrennte Unterordner im Downloadpfad anlegen. Für einen zweiten Client dessen eigenes Profil auswählen. Gemischte Sammlungen, entpackte Takeouts und Ersatzquellen werden dateiweise verarbeitet. Der Ordner muss ausschließlich dem jeweiligen Eingang gehören. Überschneidungen, aktive Downloads, unsichere Links, unfertige Archive und konkurrierende Aufträge blockieren die Bearbeitung. Große Verzeichnisse vorab auf die im Musikprofil festgelegte Größe aufteilen. Bei Clientprofilen sind höchstens 50 passende Ordner pro Abfrage zulässig.
* Die Eingänge laufen im freigegebenen Medienfenster. Je Eingang 300 bis 604.800 Sekunden einstellen. Die NVMe-Warteschlange nimmt bis zu 250 Aufträge auf. Ein Hintergrunddurchlauf bearbeitet einen davon. Eine unveränderte Datei löst nach erfolgreich angelegter Kopie keinen weiteren Import aus, solange ihr Nachweis unter den letzten 2.000 Einträgen liegt. Der direkte Einzelpfad und bestätigte Korrekturen führen während der GUI-Anfrage keine vollständigen Dateikopien durch.
* **Metadaten und Einzelimporte mit Beets** zeigt die gespeicherten Arbeitskopien. Nach einer Prüfung die Künstler- und Album-ID aus der Katalogsuche einsetzen, die Kandidaten vergleichen oder Tags manuell bearbeiten. Bis zu 20 Kopien gemeinsam auswählen. Vor der Bestätigung zeigt die GUI die konkreten Änderungen. Für automatische Kandidaten müssen MusicBrainz-Ausgabe und Trackposition eindeutig sein. Ein erfolgreicher Testimport, die allgemeine Automatik und die zusätzliche Freigabe am Eingang sind für die automatische Übergabe erforderlich. Ersatzquellen füllen ausschließlich echte Lücken. Nach Testfreigabe oder Fortsetzung prüft der Worker auch zuvor vorgemerkte, unveränderte Eingänge. Manuell geöffnete Importvorschauen und bereits bearbeitete Kopien bleiben in der manuellen Prüfung.
* **Musikbibliothek und Quellen → Ohne Zuordnung** prüft die Liste erneut und gleicht Größe und Pfad der betroffenen Dateien ab. Bis zu 20 Ordner mit zusammen höchstens 250 Dateien in die Warteschlange übernehmen. Vor und nach der Korrektur müssen das Original und die Zuordnung unverändert sein. FFmpeg bestätigt identischen Ton. Die neue Kopie liegt unter dem NVMe-Arbeitsordner in einem eigenen Unterordner mit der angezeigten Kennung. **Korrektur zurücknehmen** entfernt diese Fassung. Der produktive Musikordner bleibt für Books & Audio schreibgeschützt. Ein gezielter Lidarr-Rescan liest erneut den ursprünglichen Ordner. **Korrigierte Kopie separat importieren** übergibt die korrigierte Fassung nach Vorschau und Bestätigung in eine echte Lücke. Das Original muss Aufnahme oder Trackposition belegen. Die korrigierten MusicBrainz-IDs müssen zur Ausgabe passen. Für das neue Ziel ist ein vorhandener und physisch getrennter Künstlerordner erforderlich. Das Original bleibt erhalten. Der Abschluss verlangt zusätzlich einen Nachweis des Zielpfads und gleichen Toninhalts.
* **Nachweise → Fehlende Titel und andere Ausgaben** kann pro Fall in einem Intervall von 900 bis 2.592.000 Sekunden prüfen. Null schaltet diese Prüfung aus. Die jeweils fünf letzten unterschiedlichen Berichte bleiben erhalten. Die zusätzliche KI-Abfrage startet auf ausdrückliche Anforderung.

Die [Tests für zusätzliche Eingänge](test_music_batch.py) prüfen alle genannten Abläufe. Dazu gehören die Übergabe aus einer Ersatzquelle, die Rücknahme einer Stapeländerung mit echten MP3- und FLAC-Dateien, der erneute Nachweis einer nicht zugeordneten Datei, eine belegte oder inzwischen anderweitig verwendete Quelle und der Diskografieabgleich bei geschlossenem Zeitfenster.

## Zuordnung der Funktionen

Öffne unter **Musik → Vom Fund bis zum Import** den passenden Arbeitsschritt. Die Karten öffnen die Prüfungen im selben Fenster. Ein Auftrag lässt sich aus dem Verlauf oder aus der Warteschlange erneut aufrufen. Unter **Herkunft und Prüfung der neun Originalmodule** kannst du die installierten Dateien direkt im Programm mit der mitgelieferten Prüfliste vergleichen.

- [Eingangsregeln, einzelne Titel, Fehlerdiagnose, KI, Beets und Lückenberichte](IMPORTS23.md)
- [Qualitätsprüfung, Empfehlungen, Warteschlangen weiterer Medienarten und Audioausgabe](DISCOVERY23.md)
- [Albumprüfung, Arbeitskopien, Aufbewahrung, Seedzeiten und Bereinigung](CARE23.md)
- [Integrierte Medienwerkzeuge und Rechte](AI22.md#mcp-betreiben)
- [Gemeinsamer Ablauf, Quellen und offene Funktionen](ORIGINALMODULE.md)

Die Beets-Konsole stellt vorgegebene Befehle auf ausgewählten Kopien bereit. Der Papierkorb bewahrt separat geprüfte, ungebundene Arbeitskopien bis zur ausdrücklichen Löschung auf. Die Aufbewahrungsfrist bestimmt den frühesten Löschzeitpunkt. Die Kopien belegen bis dahin weiterhin Speicherplatz. Die Wiederherstellung setzt eine unveränderte Datei voraus.

## Unterbrochene Aufträge

Unter **Nachweise → Auftrag und Ziel erneut vergleichen** werden Befehlsstatus, Zielbelegung und Verlauf neu gelesen. Eine veränderte Vorschau erfordert eine neue Bestätigung. Solange Lidarr noch arbeitet, bleibt der Auftrag gesperrt. Bestätigte Fehlschläge ohne Zieländerung können ohne Wiederholung abgeschlossen werden. Nach mindestens 30 Minuten kann bei unklarem Ergebnis nur das betroffene Album gesperrt bleiben. Andere Alben laufen dann weiter. Eine spätere erneute Prüfung kann die Albumsperre aufheben, sobald die erforderlichen Nachweise vorliegen. Eine unbestätigte Übertragung erteilt keine Testfreigabe.

Bei einem Abbruch vor dem Senden entfernen Import und Rücknahme ausschließlich nachweislich eigene temporäre Dateien. Die Prüfung umfasst Ordneridentität, Dateistand, Linkzahl und Prüfsumme. Geänderte, fremde oder bereits übermittelte Dateien und isolierte Defekte bleiben geschützt. **Ungesendete Kopien entfernen** prüft die Belege erneut. Bei einem abweichenden Ordnerinhalt bleibt die Bereinigung gesperrt.

Die [Wiederherstellungstests](test_music_recovery22.py) prüfen unter anderem eine abgelaufene Antwort, geänderte Ausgabe, einen bestätigten Fehlschlag, fremde Dateien, die Freigabe bereits geprüfter Zusatzeingänge und eine getrennte Neuzuordnung.

## Freigabe und Rückweg

Die [Lidarr-Vorschau](https://github.com/Lidarr/Lidarr/blob/develop/src/Lidarr.Api.V1/ManualImport/ManualImportResource.cs) und der [manuelle Import](https://github.com/Lidarr/Lidarr/blob/develop/src/NzbDrone.Core/MediaFiles/TrackImport/Manual/ManualImportService.cs) werden getrennt behandelt. Für den Abschluss müssen der Befehl, ein neues Ziel mit passender Trackdatei und das Ereignis `trackFileImported` mit Quellpfad, Zielpfad, Track-ID und Datei-ID übereinstimmen. Fehlen diese Belege, bleibt die Übertragung offen.

Die Tests `test_live_queue_shapes` und `test_nine_stale_queue_items_survive_one_pass` bilden neun synthetische Fehlimporte mit den beobachteten Belegungsarten ab. Zwei Alben sind vollständig zugeordnet, eines weist einen von zwölf Titeln auf und sechs haben keine bestätigten Titel. Sie enthalten keine privaten Titel oder Kennungen. Diese Tests bestätigen weder die Inhalte noch die Reparatur der konkreten Serveraufträge.

`test_quality_upgrade_with_verified_downgrade_and_expiry` und `test_purge_only_unchanged_owned_files_after_retention` prüfen die Rücknahme und den Schutz fremder Dateien. Die unbestätigten Originale eines Downloads und aktive Seed-Aufträge werden nicht gelöscht.

Die Abnahme auf dem Server erfordert zusätzlich den tatsächlichen Pfadvergleich beider Dienste, den Nachweis der vorhandenen Audioprüfung, einen beobachteten Testimport mit Ergebnisprüfung und die Prüfung auf konkurrierende Aufgaben. Erst damit lässt sich die Freigabe im produktiven Profil vertreten.

```sh
python -m unittest test_music22 test_music_recovery22 test_music_batch test_music_discovery test_music_sources22 test_music_care test_cleanup22 test_mcp22
node test_music22_ui.cjs
```

Für die Audiotests müssen FFmpeg und Beets im Suchpfad liegen und Mutagen installiert sein. Ohne diese Werkzeuge werden die entsprechenden Tests übersprungen. Die lokalen HTTP-Tests benötigen einen freien Loopback-Port.


## Musikmeldungen von Tidarr

Unter **Eingänge → Tidarr · nur Musikmeldungen** einen exklusiven Musikordner unterhalb des konfigurierten Downloadpfads bestätigen. Der Medienprozess liest diesen Ordner nur bei einem gemeldeten Musikauftrag und im freigegebenen Zeitfenster. Der Sender muss die fertigen Dateien in der Pfadansicht von Lidarr an den authentifizierten Musik-Webhook melden.

```json
{"source":"tidarr","state":"completed","target":"music","category":"music","requestId":"album-42","files":["/ssd_downloads/tidarr-musik/Album/01.flac"]}
```

Der Dienst überprüft den freigegebenen Eingang, die Dateiliste, Dateiruhe, Ausschlüsse, Größen und konkurrierende Aufgaben in Lidarr. Er übernimmt ausschließlich die gemeldeten MP3- und FLAC-Dateien. Die Zeitsteuerung und die Freigabe für automatische Importe gelten für diesen Eingang ebenfalls. **Meldung verwerfen** lässt die Quelldateien unverändert. Nach einer Änderung des Musikprofils muss der Eingang erneut bestätigt werden. Der Sender benötigt für eine berichtigte Dateiliste eine neue Auftragskennung. Hörspiele bleiben im separaten Hörspielimport.

## Prüfen vor der Freigabe

Unter **Nachweise** lesen **KI · Zuordnung** und **KI · Metadaten** im Medienfenster die Tags der Quellaufnahme und prüfen die Downloadhistorie. Bis zu 20 Aufnahmen lassen sich gemeinsam prüfen. Darüber eine Aufnahme auswählen. Höchstens zwölf passende Verlaufseinträge und 25 Zielpositionen pro Anfrage gehen durch die Datenfreigabe der gewählten Aufgabe. Für Tags wird die Datenklasse Metadaten benötigt, für den Verlauf die Diagnosefreigabe. Zusätzliche Werkzeugrunden folgen den KI-Einstellungen. Fehler bei der Abfrage stoppen den Vergleich. Für einzelne geprüfte Beets-Kopien verwendet **KI · Aufnahme mit Kandidaten vergleichen** die aktuelle Auswahlliste und die Historie des Albums. Diese Vorschläge ändern keine Dateien oder Zuordnungen.

Die Beets-Vorschau zeigt das eingebettete Bild oder ein fehlendes Cover aus dem bestätigten Eingangsordner. Die Suche im Cover Art Archive erfordert eine gesonderte Freigabe. Ein eingebettetes Bild bleibt erhalten. Der Dienst bindet die Freigabe an den Bildinhalt und stoppt die Übergabe, wenn sich das vorgeschlagene Cover ändert.

[Tests für die Musikmeldungen, KI-Belege und Covervorschau](test_music_evidence22.py) verwenden echte Audiodateien, lokale Bilder und simulierte Dienstantworten.
