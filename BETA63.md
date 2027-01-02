# Beta 63 · Videodateien prüfen und reparieren

Die Problemliste übernimmt die Dateihinweise aus der Jellyfin-Protokollauswertung von Beta 62. Einen Treffer ordnet der Worker nur über den vollständigen Pfad und dessen Protokollschlüssel zu. Für eine gezielte Prüfung kann der Betreiber im Container über `BA_VIDEO_SUSPECTS63` eine JSON-Liste absoluter Pfade hinterlegen. Die Prüfung wartet auf das freigegebene Medienfenster. Im Beobachtungsmodus bleibt es bei der Zuordnung. Für die Vollprüfung die Aufgabe bestätigen oder den Automatikmodus wählen.

## Einbindungen

* `BA_VIDEO_ROOTS63` enthält die erlaubten Verzeichnisse im Container, getrennt durch Doppelpunkte. Vorgabe ist `/data/tv:/data/movies`. Für Downloadprüfungen zusätzlich den getrennten Eingangsordner schreibgeschützt einbinden und aufnehmen.
* `BA_VIDEO_MAPPINGS63` übersetzt Dienstpfade als JSON-Objekt, etwa `{"/shows":"/data/tv"}`. Das längste passende Präfix gewinnt. Symbolische Links werden abgewiesen.
* Für die automatische Reparatur ist zusätzlich ein ausdrücklich eingerichteter Schreibpfad erforderlich. Beispiel für `BA_VIDEO_WRITES63` ist `{"/data/tv":"/video-write/tv"}`. Beide Pfade müssen dieselbe Datei auf demselben Dateisystem zeigen. Keine zusätzlichen Download-Schreibrechte vergeben. Vorher Einbindung, Sicherung und den Schreibschutz der Nachtwartung prüfen.

## Verbindungen und Rechte

Es gelten die eingerichteten Profile unter Werkzeuge. Für Jellyfin ist auch das vorhandene Nutzerprofil über `SERIES_JELLYFIN_ORIGIN`, `SERIES_JELLYFIN_KEY_FILE` und `SERIES_JELLYFIN_USER_ID` lesbar. Die Warteschlangen- und Medienpflegeprofile dienen als weitere Lesequellen. Mehrere Instanzen desselben Dienstes erfordern ein eindeutiges Profil.

Ein eigenes Videoprofil hat Vorrang. Dazu je Dienst beispielsweise `BA_VIDEO_SONARR_URL` und `BA_VIDEO_SONARR_KEY_FILE` einrichten. Unterstützt werden SONARR, RADARR, WHISPARR2, WHISPARR3, BAZARR und JELLYFIN. Schlüsseldateien schreibgeschützt einbinden. Diese ausdrücklich eingerichteten Dienstkonten können bei aktivierten Schreibregeln Änderungen vornehmen. Die Regeln für Containerreparatur und Ersatz sind getrennt und zunächst deaktiviert.

## Prüfung und Austausch

Nach zehn Minuten Dateiruhe prüft der Worker Größe, SHA-256, Container und sämtliche Bild- und Tonspuren. Null-Byte-Dateien und bestätigte Dekodierfehler werden getrennt von unsicheren Laufzeitabweichungen geführt. Wiederholt beschädigte Downloads erkennt er anhand der Prüfsumme. Ein abgebrochener Lauf erteilt keine Austauschfreigabe.

Bei reparierbaren Index- und Zeitstempelfehlern in MKV/MP4 erstellt der Worker eine Arbeitskopie ohne Neukodierung. Die Freigabe erfordert übereinstimmende Paketprüfsummen, Spuren, Kapitel und Laufzeit sowie eine vollständige Dekodierung. Ein fehlender MP4-Index ohne lesbare Spuren oder zerstörte Nutzdaten erfordern Ersatz.

Der Ersatzweg benötigt eine getrennte Arr-Warteschlange mit abgeschaltetem automatischen Import. Der Worker stellt diese Einstellung nicht um. Er sucht nur ein überwachtes Einzelziel. Ein eindeutig zugeordneter defekter abgeschlossener Download mit Abrufbeleg kann über die Arr-Warteschlange gesperrt werden. Bereits aus der Warteschlange entfernte Veröffentlichungen werden nicht allein anhand ihres Namens gesperrt. Mehrfachfolgen und Pakete bleiben zur manuellen Prüfung. Der Ersatz muss als Einzelimport akzeptabel sein, denselben Containertyp, eine plausible Laufzeit und Ton haben sowie die Vollprüfung bestehen.

Vor dem atomaren Austausch am selben Pfad sichert der Worker das Original als Hardlink und die Begleitdateien als unabhängige Kopien im versteckten Nachbarordner `.ba63-…`. Diese Sicherungen bleiben erhalten. Sie ersetzen keine externe Datensicherung. Jellyfin-Einträge und Nutzerdaten werden nicht gelöscht. Bei bekannter Jellyfin-Kennung vergleicht der Worker den zugänglichen Wiedergabestand vor und nach dem Austausch. Bei einer Abweichung bleibt der Fall offen. Eine automatische Wiederherstellung fremder Nutzerstände erfolgt nicht.

Die Abschlussprüfung vergleicht die Zielprüfsumme mit der geprüften Arbeitskopie. Unklare Übertragungen erfordern eine Nachkontrolle. Externe Suchaufträge allein schließen keinen Fall ab.
