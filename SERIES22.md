# Hörspiele, Musikempfehlungen und Bibliothekspflege

## Katalogabgleich und Wachstumsschutz

Öffne **Hörspiele & Kataloge**. Auch unter **Bücher** und **Hörbücher** gibt es einen direkten Link. Die Katalogprüfung hat ein eigenes Intervall und läuft unabhängig von der Hörspielsortierung. Beim ersten Start ist sie ausgeschaltet.

1. Wähle einen führenden Katalog und die gewünschten Ziele. Für den Abgleich von Listenarr nach Chaptarr wählst du Listenarr als Quelle und Chaptarr als Ziel.
2. Schalte den Wachstumsschutz für jeden Dienst einzeln ein. Als Ausgangswerte sind 100 neue Einträge oder 20 Prozent Wachstum innerhalb von 24 Stunden vorgesehen. Die erste erreichte Grenze löst die Sperre aus. Bei einer leeren Referenz gilt zunächst allein die absolute Grenze.
3. Speichere die Regeln und lade die **Katalogvorschau**. Kontrolliere die Bestandszahlen und Beispiele je Dienst. Bestätige nur einen überprüften, gesunden Bestand als Referenz. Eine Bestätigung übernimmt alle vorhandenen Einträge einschließlich etwaiger Altfehler. Sie gilt nur für die gewählte Verbindung und Rolle. Wechselt die Quelle, müssen auch die Ziele erneut bestätigt werden.
4. **Jetzt abgleichen** prüft die gespeicherten Regeln. Danach prüft der Hintergrunddienst standardmäßig stündlich mit maximal 25 Vorgängen pro Lauf. Einstellbar sind 5 bis 1.440 Minuten und 1 bis 100 Vorgänge. Schreibzugriffe warten auf das freigegebene Medienfenster. Die Prüfung selbst fragt Katalogdaten per API ab und durchsucht keine Medienverzeichnisse.

| Dienst | Als Quelle | Als Ziel | Bei auffälligem Wachstum |
|---|---|---|---|
| Listenarr | Hörbücher mit Katalogkennungen | Eindeutige ASIN, ohne automatische Suche oder Überwachung | Sperren und melden |
| Chaptarr, Readarr, Bookshelf | Titel mit eindeutiger Kennung | Einzelne Titel bereits bekannter Autoren nach eindeutiger Suche | Als geschütztes Ziel zusätzlich geprüfte Fehleinträge entfernen |
| Audiobookshelf, BookOrbit | Buchbibliotheken des aktiven Profils | Nur lesbar | Sperren und melden |

Die Auswahl verwendet die eingerichteten Verbindungen. Eigene API-Zugänge für die vier beschreibbaren Dienste kannst du im gleichen Abschnitt prüfen und verschlüsselt speichern. Verwende dafür HTTPS oder einen geschützten Zugang zur Oberfläche. Die Container müssen sich im Netzwerk erreichen können. Die bisherige Konfiguration mit `LISTENARR_ORIGIN`, `SERIES_CHAPTARR_ORIGIN`, `SERIES_READARR_ORIGIN`, `SERIES_BOOKSHELF_ORIGIN` und zugehörigen Schlüsseldateien bleibt verwendbar. Für Audiobookshelf hat eine explizite Verbindung des Organizers mit ihren Bibliotheks-IDs Vorrang. Ein eigener Zugang für den Katalog ersetzt keinen Zugang der Hörspielsortierung.

Der Abgleich ergänzt fehlende Titel in einer Richtung. Er entfernt keine Titel allein deshalb, weil sie in der Quelle fehlen. Er kopiert keine Mediendateien und überträgt keine Lesestände. Bei unklarer Zuordnung oder einem fehlenden Autor bleibt der Titel offen.

Bei einer auffälligen Quelle pausieren alle Zieländerungen. Ein auffälliges Ziel hält nur den eigenen Abgleich an. Für eine automatische Bereinigung müssen zwei vollständige Prüfungen dieselben neuen, automatisch angelegten, unüberwachten Titel ohne Dateien ergeben. In der bestätigten Quelle darf weder die Kennung noch der Titel vorkommen. Vor jedem Entfernen prüft Books & Audio den Titel und die Dateizuordnungen erneut. Der Auftrag betrifft nur diesen Katalogeintrag und verbietet das Löschen von Dateien. Die abschließende Kontrolle liest den Zielkatalog erneut. Bei einem unsicheren Schreibergebnis ist vor dem Fortsetzen eine neue Vorschau mit ausdrücklicher Bestätigung erforderlich.

Es werden keine internen Timer, Autoreinstellungen oder Programmdateien der angeschlossenen Dienste umgeschrieben. Ein nativer Scan kann weiterhin neue Einträge erzeugen. Das Erkennen und Korrigieren erfolgt beim nachfolgenden Abgleich.

## Betriebsanleitung für Beta 22

### Den Organizer übernehmen

1. Sichere auf der NVMe die bestehenden Volumes für Einstellungen, Zustände und Schlüssel. Behalte insbesondere die Inhalte von `SERIES_STATE` und dem Ordner von `SERIES_SETTINGS`. In der gemeinsamen Dockge-Vorlage sind das `/state/series-status` und `/state/series-control`. Übernimm beim Pfadwechsel auch `imports.sqlite`, offene Aufträge und `listenarr-conflicts.json`. Beende den bisherigen Organizer vor der Umschaltung. Der neue Prozess benutzt dessen Sperre, Warteschlange und Belege.
2. Trage in Dockge die Werte aus deiner Installation ein. Der Listenarr-Stamm bleibt `/audio-dramas`. Binde denselben Hörspielordner für den Fortschrittsabgleich unter `/audio-dramas:ro` und für Veröffentlichungen und die Bereinigung unter `/series-write:rw` ein. Setze `SERIES_DRAMA_MOUNT=/series-write`. Die beiden Pfade sind im gemeinsamen Container sichtbar. Die Prozessaufteilung ist keine Trennung der Dateirechte auf Betriebssystemebene.
3. Binde den Hostdienst und die vorhandenen Sperrdateien lesbar ein. Setze `SERIES_MAINTENANCE_LOCK_DIR=/server-locks`, wenn dort die gültigen Dateien `storage-maintenance.lock` und `snapraid-guard.lock` liegen. Unter **Wartung** müssen Hoststatus, Zeitzone und Medienfenster stimmen. Ein unbekannter oder veralteter Hoststatus blockiert die Medienarbeit auch nachts. Tagsüber können eindeutige neue Importe nur bei bestätigtem Laufwerkszustand starten. Bestandskorrekturen und manuell freigegebene Aufteilungen warten auf die Wartung.
4. Verwende für Listenarr `SERIES_LISTENARR_URL` und eine passende Konfigurations- oder Schlüsseldatei. Listenarr muss seine reguläre Vorlage `{Author}/{Series}/{Title}` und den eindeutigen Hörspielstamm behalten. Der Organizer ändert keine Autorenvorlage für Bücher oder gewöhnliche Hörbücher.
5. Richte bei Bedarf die zusätzlichen Leseprüfungen ein. Audiobookshelf verwendet `SERIES_ABS_ORIGIN`, `SERIES_ABS_KEY_FILE`, `SERIES_ABS_DRAMA_LIBRARY_ID` und `SERIES_ABS_DRAMA_ROOT`. Jellyfin verwendet `SERIES_JELLYFIN_ORIGIN`, `SERIES_JELLYFIN_KEY_FILE`, `SERIES_JELLYFIN_LIBRARY_ID`, `SERIES_JELLYFIN_USER_ID` und `SERIES_JELLYFIN_ROOT`. Die Pfade bezeichnen jeweils die Sicht des Mediendienstes. Unter **Hörspiele** erscheinen die eingerichteten Bibliotheken. Ohne zusätzliche Bibliotheks-ID entfällt die jeweilige Gegenprüfung.
6. Aktiviere die Sortierung unter **Zeitpläne**. Das Katalogintervall lässt sich zwischen 300 und 604.800 Sekunden einstellen. Die bisherige Einstellung bleibt erhalten. Empfohlen sind 3.600 Sekunden. **Hörspiele → Benennung, Reihenregeln und Quellen** enthält als Ausgangswerte 80 Titel je Durchlauf und 90 Sekunden Ruhezeit für neue Importe. Optionale eigene Uhrzeiten schränken den allgemeinen Zeitplan weiter ein.

Ein Probelauf und eine Vorschau erteilen noch keine Umzugsfreigabe. Bei der Ersteinrichtung erhält der Katalog in der Wartung eine fortsetzbare Bestandsprüfung. Der Prozess vermerkt die Ergebnisse in `series22.sqlite` auf der NVMe. Das Öffnen der Übersicht, das Testen einer Vorlage und unveränderte Bestandszeilen benötigen keine erneute Verzeichnisprüfung. Der Organizer fragt den Listenarr-Katalog weiterhin regelmäßig ab. Eigene Festplattenzugriffe des angesprochenen Dienstes sind getrennt zu messen.

### Ausnahmen prüfen und einen Umzug bestätigen

- Prüfe unter **Bestand nach Reihe** die Anzahl je Status. **Gesamter Bestand** zeigt auch Folgen, für die noch ein Download aussteht. In der **Sammelvorschau** stehen die eindeutigen Abweichungen. Die Bestätigung gilt für alle Seiten und ist bei aktivem Suchfilter gesperrt. Vor dem Umzug werden Identität, Zieldateien, Katalogreservierungen und Freigabe erneut geprüft.
- Teste die Standardvorlage `{Reihe}/[Staffel {Staffel:02}/]Folge {Nr:03} - {Titel}` unter **Vorlage an einem Beispiel testen**. Ohne Staffel entsteht unmittelbar der Folgenordner. Die Platzhalter `{Jahr}`, `{Ausgabe}` und `{Format}` benötigen entsprechende Metadaten. Eine fehlende Nummer wird zur Prüfung vorgelegt.
- Ergänze unter **Reihen und Aliase** den bestätigten Reihennamen, bei Bedarf die Serien-ID, abweichende Schreibweisen, Staffel, Lesung, Sonderordner oder eine eigene Vorlage. Einzelentscheidungen sind an den jeweiligen Titel gebunden. **Ausnahmen und Restdateien → Ausnahme bearbeiten** erlaubt die Zuweisung einer Folge, eine Sonderfolge, einen Titel ohne Nummer oder das Beibehalten des Pfads. Eine gespeicherte Ausnahme lässt sich zurücknehmen. Das löst keinen rückwirkenden Dateiumzug aus.
- **Dateien und Fassungen** gruppiert Kapitel nach Unterordner und Audioformat. Bei einem gemischten neuen Paket sind alle Gruppen einmal zuzuweisen. **Aufteilung prüfen** zeigt für jede Fassung die konkreten Ziele und übrigbleibende Dateien. Bestätige erst danach die Veröffentlichung. Sie erstellt unabhängige Kopien, prüft die Originale und protokolliert jedes Teilziel. Ein bereits in Listenarr registrierter Titel benötigt vor einer Trennung getrennte Katalogzuordnungen. Mehrere getrennte Bestellungen werden nicht automatisch zu einer Folge verschmolzen.
- **Ziel prüfen** merkt eine Wiederholung vor. Nach einem Listenarr-Umzug werden die optional eingerichteten Bibliotheken erneut gelesen. Stimmen Pfade oder Hörstände noch nicht, kontrolliere die Aktualisierung im jeweiligen Dienst und fordere danach die Nachprüfung an. Der Organizer schreibt keine Hörstände und erzwingt keinen Vollscan. Nur nachgewiesen leere, ungenutzte frühere Reihen- und Autorenordner kommen für die Bereinigung infrage. Restdateien bleiben erhalten.

### Eingänge einrichten

Wähle pro Quelle **Aus**, **Freigabe erforderlich** oder **Eindeutige Importe automatisch**. Die Ablage im Bibliothekseingang unter `.series-import/<quelle>` unterstützt Hardlinks. Der separate, schreibgeschützte Eingang unter `/series-intake/<quelle>` verwendet geprüfte Kopien. Der in der GUI erfasste Containerpfad entspricht der Sicht des Absenders. Die Zielbibliothek ist auf den Hörspielstamm beschränkt.

Für Readarr, Bookshelf und Chaptarr gilt derselbe Absenderpfad beim Webhook und bei der nativen Katalogabfrage. Wenn du z. B. `/transfer/readarr` einrichtest, muss auch der Dateipfad in Readarr dort beginnen. Aufträge mit gemischten Pfaden oder einer inzwischen geänderten Zuordnung gehen nicht in die Bibliothek. Der Organizer meldet nach einem internen Fehler erst dann Entwarnung, wenn eine Katalogprüfung erfolgreich abgeschlossen wurde.

Für Webhooks muss `SERIES_IMPORT_KEY_FILE` eine Schlüsseldatei mit mindestens 24 druckbaren ASCII-Zeichen ohne Leerzeichen bezeichnen. Verwende den internen Port 8793 und `POST /imports/<quelle>` mit Bearer-Authentifizierung oder Basic-Authentifizierung mit dem Quellnamen als Benutzer. Gib den Port nur im benötigten Netz frei. Der Empfänger quittiert vorgemerkte Ereignisse mit HTTP 202 und nicht zutreffende Ereignisse mit HTTP 204.

| Quelle | Auslöser und Prüfung |
| --- | --- |
| Listenarr | Katalogabfrage und nativer physischer Umzug mit gespeichertem Auftragsbeleg |
| Readarr, Bookshelf, Chaptarr | `readarr`, `bookshelf`, `chaptarr` über ein Download-Ereignis. Optionale native Zuordnung mit `SERIES_<QUELLE>_ORIGIN` und `SERIES_<QUELLE>_KEY_FILE` |
| Shelfmark | `shelfmark` nach dem Ordnertransfer mit `phase=post_transfer` und den finalen Dateipfaden |
| ReadMeABook | Abgeschlossene Anforderungen mit eindeutiger ASIN und autorisierter Audiobookshelf-Eingangsbibliothek über `SERIES_RMAB_ORIGIN`, `SERIES_RMAB_KEY_FILE`, `SERIES_ABS_LIBRARY_ID` und `SERIES_ABS_RMAB_ROOT` |
| Tidarr und lokaler Eingang | `tidarr` oder `local` per expliziter Abschlussmeldung. Beispiel unten. Beide Eingänge sind anfangs ausgeschaltet. |

Beispiel für einen lokalen Absender mit der voreingestellten Pfadvorlage. Die Abschlussmeldung muss alle Audiokapitel enthalten.

```json
{
  "requestId": "Beispiel-7",
  "target": "audio-dramas",
  "state": "completed",
  "files": ["/audio-dramas/.series-import/local/Autor/Reihe/7 - Titel/01.mp3"]
}
```

## Musik entdecken und Playlists erstellen

Aktiviere Empfehlungen und gegebenenfalls Wiedergabelisten in den Musikregeln. Unter **Musik → Musik entdecken und Playlists erstellen** werden die Quellen einzeln konfiguriert. Für eine eigene Instanz gibst du die Basisadresse und die angeforderte Kennung ein. Besorge die Zugriffsrechte beim jeweiligen Anbieter. Ein abgelaufenes Zugriffstoken muss ersetzt werden.

| Quelle | Eingabe oder Verwendung |
| --- | --- |
| Last.fm, ListenBrainz, Spotify | Ähnliche Künstler und beliebte Alben bei Last.fm, Playlist-MBID für ListenBrainz. Bei Spotify Playlist-ID oder [Suche](https://developer.spotify.com/documentation/web-api/reference/search) nach Titeln, Alben und Künstlern mit gültigem Zugriffstoken. Spotify-Daten sind von KI-Anfragen ausgeschlossen. |
| Deezer, Discogs, YouTube | Suchbegriff zu Künstler, Album, Titel oder Musikvideo. Deezer und [YouTube](https://developers.google.com/youtube/v3/docs/playlistItems/list) erlauben auch die Abfrage einer Playlist per ID. |
| Plex, Tautulli, Jellyfin | Suche innerhalb der konfigurierten Musikbibliothek oder des Nutzerverlaufs |
| OpenSubsonic, Qdrant | Ähnliche Titel über eine Song-ID, [Titelsuche](https://opensubsonic.github.io/docs/endpoints/search3/) oder Playlist-ID. Qdrant verwendet eine konfigurierte Collection mit Punkt-ID oder Vektor. |
| Sonarr, Radarr | Titel vorhandener Serien oder Filme als Suchvorschlag für einen Soundtrack |
| slskd, Musik-Webdienst | Eigene Übertragungen und Dateinamen aus einer [vorhandenen Suche](https://github.com/slskd/slskd/blob/master/openapi.yml) per Such-ID. Der Webdienst liefert auf `GET /search` mit `q` und `limit` eine Liste `items` mit `title`, `artist`, `album` und `id`. |

Je Abruf werden bis zu 50 Ergebnisse angeboten. Eine Auswahl bleibt bis zu 30 Minuten gültig. Ein neuer Abruf oder eine Profiländerung macht die bisherige Auswahl ungültig. Eine KI-Zweitmeinung kann die Auswahl unterstützen. **In Lidarr prüfen** verlangt vor der Aufnahme eine eindeutige MusicBrainz-Kennung, einen gültigen Bibliotheksstamm und passende Profile. Bestätigte neue Einträge werden unbeobachtet angelegt. Bei unklarer Rückmeldung zuerst den Katalog kontrollieren. Die Vorschau ist 15 Minuten gültig.

### Lidarr direkt durchsuchen und Lücken prüfen

1. Rufe im gleichnamigen Abschnitt einen Künstler oder ein Album auf. Für ein neues Album eines vorhandenen Künstlers werden dessen bestätigte Profile verwendet. Ausschlüsse von Importlisten und geschützte Künstler bleiben erhalten. Die Aufnahme erfordert eine Bestätigung.
2. Wähle alternativ die beobachteten Alben unter **Fehlende Alben** oder **Qualitätsziel verfehlt**. Die Ansicht zeigt maximal 25 Alben je Seite. Geschützte Künstler, andere Bibliothekspfade und uneindeutige Zuordnungen werden übersprungen.
3. Mit **Anbieter für dieses Album prüfen** siehst du vor der Anfrage, welche interaktiven Indexer Lidarr aktiviert hat. Ein Wechsel der Anbieter oder des Albums macht die Vorschau ungültig. Nach Bestätigung ruft die Anwendung bis zu 50 Ergebnisse über [Lidarr GET /release](https://github.com/Lidarr/Lidarr/blob/develop/src/Lidarr.Api.V1/Indexers/ReleaseController.cs) ab. Ein Download startet dabei nicht. Die für den tatsächlichen Bezug und Transfer erforderlichen Clients bleiben in Lidarr bzw. den jeweiligen Diensten konfiguriert. Eine externe Suchquelle allein stellt keinen Downloadclient bereit.
4. Voreingestellt sind drei interaktive Anfragen pro Stunde, höchstens eine je Album. **Suchlimits speichern** erlaubt 1–10 Anfragen je 300–86.400 Sekunden. Die Zählung beginnt vor dem Senden und umfasst auch Zeitüberschreitungen. Die gesonderten Grenzen für die Ersatzsuche defekter Downloads bleiben erhalten.

Die lokale M3U8 enthält eindeutig gefundene Titel aus der Lidarr-Bibliothek von bis zu acht Künstlern. Der Browser lädt sie herunter. Eine Plex-Liste wird nur nach gesonderter Vorschau mit erneut geprüften Plex-Titeln angelegt. **Tubifarry und Anbieter in Lidarr prüfen** liest die bekannten Implementierungen und Feldnamen. Ein gefundenes Schema belegt eine verfügbare Funktion. Der Nachweis eines erfolgreichen Transfers erfordert einen Test mit dem konfigurierten Anbieter. Diese Prüfung wechselt kein Image und installiert keine Plugins.

### Eigene Originale übernehmen und Aufträge prüfen

1. Öffne unter **Musik entdecken und Playlists erstellen** die Übertragungsregeln. Alle Quellen sind zunächst ausgeschaltet. Aktiviere nur Quellen, deren Dateien du übernehmen darfst. Voreingestellt sind drei Bestätigungen je Stunde und 100 MiB je Datei. Möglich sind 1–25 Bestätigungen pro 300–86.400 Sekunden, höchstens 1.024 MiB pro Datei und 25 gleichzeitig offene Aufträge. Die Grenzen des Musikprofils gelten zusätzlich.
2. Wähle im Suchergebnis bei einem einzelnen MP3- oder FLAC-Titel **Original prüfen**. Prüfe Quelle, Größe und Dateiformat und bestätige das Nutzungsrecht. Die Vorschau gilt 15 Minuten. Der Musikprozess verifiziert die Freigabe und verarbeitet im Medienfenster einen Auftrag je Durchlauf. Die Liste zeigt offene und bis zu 50 aktuelle Aufträge.
3. [OpenSubsonic](https://opensubsonic.github.io/docs/endpoints/download/) benötigt eine Berechtigung zum Abruf der Originaldatei. Vor dem Download werden die Daten aus `getSong` mit der Auswahl abgeglichen. Der Abruf erfolgt ohne Transkodierung. Die Originaldatei wird in den NVMe-Arbeitsordner übertragen. Größenabweichungen, Weiterleitungen und fehlerhafte Antworten stoppen den Vorgang.
4. Bei [slskd](https://github.com/slskd/slskd/blob/master/openapi.yml) ist die Batch-API erforderlich. Gib die ID einer bestehenden Suche ein und wähle den Titel des autorisierten Anbieters. Der vollständige slskd-Downloadstamm muss dem eingestellten Unterordner von `/music-downloads` entsprechen. Für jeden Auftrag reserviert Books & Audio einen eigenen relativen Zielpfad `books-audio/<Auftrags-ID>`. Bei unklarer Rückmeldung wird ausschließlich der Zustand der bestehenden Batch-ID geprüft. Die Übernahme erfordert eine passende Transfer-ID, denselben Absender, Dateinamen und Größe, erfolgreichen Abschluss und Dateiruhe. Bereits durch Lidarr oder einen weiteren Eingang bearbeitete Ordner sind gesperrt.
5. Für Spotify und YouTube benötigst du zusätzlich ein eigenes Originalarchiv im Profil **Musik-Webdienst**. Nur die ausgewählte Titel- oder Video-ID wird nach Bestätigung an das Archiv gesendet. Die Audiodatei muss dort separat vorliegen. Die Plattformen selbst dienen der Suche und liefern keine Audiodateien. Ein statischer HTTP-Server reicht als Archiv. Er stellt unter `/originals/<quelle>/<id>.json` einen Nachweis und unter demselben Namen mit Endung `.mp3` oder `.flac` das Original bereit. Als Quelle gilt `spotify`, `youtube` oder für Ergebnisse der eigenen Websuche `web`. Bei einem hinterlegten Schlüssel erhält das Archiv diesen als Bearer-Token. Die jeweilige JSON-Datei enthält die folgenden Felder mit tatsächlicher Bytezahl und SHA-256-Prüfsumme der Audiodatei.

```json
{"source":"web","id":"aufnahme-7","title":"Eigene Aufnahme","authorized":true,"suffix":"flac","size":2134120,"sha256":"<64 hexadezimale Kleinbuchstaben oder Ziffern>"}
```

6. Öffne unter **Metadaten und Einzelimporte mit Beets** die geprüfte Arbeitskopie und wähle **Ton und Metadaten prüfen**. Die weitere Zuordnung und die Bestätigung in Lidarr laufen über den bestehenden Einzelimport. Ein Übertragungsauftrag erteilt keine automatische Importfreigabe. Unterbrochene Arbeitskopien sind gesperrt. Kontrolliere sie vor der Entfernung.

### Ergänzende Quellen für Arbeitskopien

- **Musik → Cover und Liedtexte von externen Quellen → Einstellungen laden** zeigt zwei zunächst ausgeschaltete Freigaben. Der Abruf erfordert die separate Bestätigung der Datenweitergabe und die passende aktivierte Funktion in den Musikregeln. Ein Wechsel des Lidarr-Profils hebt die Freigabe auf.
- Das [Cover Art Archive](https://musicbrainz.org/doc/Cover_Art_Archive/API) erhält die MusicBrainz-ID der konkreten Ausgabe. Bei [LRCLib](https://lrclib.net/docs) werden Titel, Künstler, Album und Laufzeit verglichen. Du kannst einen Grenzwert von 1 bis 25 Liedtextabfragen pro Paket setzen. Bereits vorhandene Tags und lokale Begleitdateien haben Vorrang. Der Abruf ist zeitlich begrenzt. Ausfälle werden im letzten Ergebnis gezählt.
- **MetaMix** vergleicht bei einem bereits in Lidarr erfassten Künstler die über MusicBrainz verknüpften Deezer- und Discogs-Kataloge mit dem lokalen Albumverzeichnis. Richte dafür eine oder beide Quellen ein. Pro Quelle werden bis zu 100 Veröffentlichungen geprüft. Unklare Künstlerlinks bleiben offen. Fremde numerische Kennungen ersetzen keine MusicBrainz-ID. Die Aufnahme in Lidarr benötigt die reguläre Vorschau.
- **Dynamische Plex-Playlist nach Genre und Stimmung** löst das gewünschte Genre oder die Stimmung in der eingerichteten Musikbibliothek auf und zeigt bis zu 100 Treffer. Vor dem Anlegen der dynamischen Playlist werden die Kriterien und Treffer erneut geprüft. Bei widersprüchlichen Kennungen oder geändertem Ergebnis wird die Vorschau hinfällig.

## Bibliothekspflege und Speicherprognosen

Unter **Musik → Bibliothekspflege und Speicherprognosen** gibt es unabhängige Leseprofile für Sonarr, Radarr, Readarr, Lidarr, Seerr, Plex, Jellyfin und Bazarr. Speichere je Profil die Dienstadresse, den Schlüssel und bei Bedarf den Nutzer oder die Bibliothek. Lege geschützte Nutzer- und Tag-IDs fest. Diese Regeln können nur mit den von der jeweiligen API mitgelieferten Kennungen arbeiten. Die Profile sind verschlüsselt gespeichert. Eine Änderung der Verbindung oder der Schutzregeln ändert den Freigabestand für MCP.

Wähle nach dem Speichern die gewünschte Prüfung. Bei den vier Arr-Diensten berücksichtigt die Bewertung höchstens 100 Warteschlangeneinträge und 200 aktuelle Verlaufseinträge. Fehlende Download-ID, fehlender Verlauf, blockierte Importe, abweichende Qualität, Titel oder Jahre erhöhen die Prüfpriorität. Die Detailansicht nennt die Gründe. Der Wert löst keine Löschung aus. Geschützte Einträge bleiben von der KI-Zweitmeinung ausgeschlossen. Ein CSV-Export ist möglich.

**Pakete und Lücken** gruppiert die Stichprobe der Warteschlange anhand der Download-ID. Sie vergleicht Episoden mit dem verfügbaren Importverlauf und nennt unvollständige Pakete, Mehrfachzuordnungen und auffällige Dateiendungen. Fehlende Verlaufsbelege können auch durch die Begrenzung auf die jüngsten Ereignisse entstehen. Wähle die betreffenden Pakete für eine gemeinsame KI-Zweitmeinung oder eine lokal gespeicherte Entscheidung mit Begründung aus. Ein geänderter Stand erfordert eine neue Prüfung. Der Dienst führt weder vorgemerkte Löschungen noch Verschiebungen aus. Persönliche Notizen bleiben von MCP und KI ausgeschlossen. **Wochenübersicht** fasst die letzten sieben Tage mit Paketprüfungen zusammen.

**Leseprofil sichern** hinterlegt die verschlüsselte Konfiguration als lokale Sicherung auf der NVMe. **Profil wiederherstellen** tauscht beide Stände und erzeugt eine neue Profilbindung für MCP. Beim Entfernen des Profils werden Sicherung, Entscheidungen und Speicherverlauf ebenfalls entfernt. Die lokale Profilsicherung deckt keine Nutzdaten anderer Dienste ab.

Der Speicherverlauf entsteht beim Abruf der Speicherprüfung. Jeder gemeldete Datenträger erhält einen Tageswert. Ab zwei Messtagen berechnet die Ansicht aus dem Nettoverbrauch der letzten 30 Tage eine Restlaufzeit. Ohne Nettoverbrauch wird kein Erschöpfungsdatum geschätzt. Die Ansichten sind lesend. MCP erhält ausschließlich zugelassene Aktionen und ausgewählte Ergebnisfelder.

## Prüfnachweise und Abgrenzung

Die Bibliothekspflege verwendet jetzt auch die [übernommenen Funktionen von Powarr und Tubifarry](DISCOVERY23.md). Die [Werkzeuge](AI22.md#mcp-betreiben) verwenden den lokal eingebundenen Code von arr-mcp. Die [Quellenübersicht](ORIGINALMODULE.md) erklärt die Unterschiede zur ursprünglichen Beta 22.

| Prüffall | Automatisierter Nachweis |
| --- | --- |
| D04, D07, D08 · Erstprüfung, Nachtfenster, 100 unveränderte Katalogläufe, Restdateien | `test_series22.SeriesWorker.test_resumable_inventory_bulk_approval_night_and_leftovers`, `test_new_titles_run_only_when_disks_are_known_awake`, `test_quiet_period_uses_nvme_instead_of_polling_media` |
| D05, D06 · Staffeln, Aliase, Konflikte, Rücknahme, Varianten | `test_series22.Rules`, `test_all_unresolved_cases_appear_and_decisions_are_reversible`, `test_mixed_edition_split_keeps_originals_and_unknown_sidecars`, `test_split_approval_never_survives_rule_change` |
| Migration, Fremdquellen, Wiederanlauf und Hörstände | `test_series_arr.py`, `test_series_organizer.py`, `test_series_files.py`, `test_series_listenarr.py`, `test_series_publication.py`, `test_series22.py` |
| D13 · Empfehlungen, Aufnahme und Wiedergabelisten | `test_music_discovery.py` prüft alle 15 Quellen mit Beispielantworten, Vorschau, doppelte Aufträge, unklare Antworten, M3U8 und Plex |
| Tubifarry und Provider | `test_tubifarry_capability_probe_does_not_leak_api_values` |
| Weitere Anbietermodi und bestätigte Lidarr-Abfragen | `test_extended_provider_modes`, `test_existing_artist_native_profiles_and_import_exclusions`, `test_native_search_requires_live_preview_and_budget_and_never_grabs` |
| Originalübertragung an die Einzelprüfung | `test_music_transfer22.py` prüft alle fünf Quellen, Sperren, kurze Antworten, geänderte Metadaten und ausbleibende slskd-Bestätigung mit kontrollierten Antworten |
| Eigene Absenderpfade und zutreffende Entwarnung | `test_native_custom_prefix_and_changed_or_mixed_roots`, `test_internal_error_requires_completed_catalogue_for_recovery` |
| Externe Quellen, MetaMix und dynamische Plex-Regeln | `test_music_sources22.py` prüft die Freigabe je Profil, Umleitungen, Metadatenbindung, verknüpfte Kataloge und die Aktualität der Plex-Vorschau |
| Paketauswahl, Wochenübersicht und Sicherung | `test_package_groups_refresh_protection_approval_and_weekly_report`, `test_backup_restores_profile_without_reactivating_old_mcp_grants` |
| Powarr und MCP · Dienstbindung, Schutz, Speicherprognose und Export | `test_music_care.py` prüft die acht Profile, Schlüsselwechsel, erlaubte Endpunkte, CSV, Schutzregeln, Verlauf und einen lokalen HTTP-Austausch |

```sh
python -m unittest -q test_series*py test_music_discovery test_music_care test_music_sources22 test_music_transfer22
node --check admin_static/series22.js
node --check admin_static/music_discovery.js
```

Die Tests verwenden temporäre Dateien, simulierte Dienstantworten und eine lokale HTTP-Verbindung. Für die Abnahme auf einem konkreten Server bleiben die Bestandszahlen, die echten Anbieterzugänge, die beobachteten Medienzugriffe über 24 Stunden und die Hörstände nach den freigegebenen Umzügen zu prüfen. Ein freigegebener Testimport für die Musikautomatik und der Parallelvergleich für den Nachtlauf sind davon getrennt.
