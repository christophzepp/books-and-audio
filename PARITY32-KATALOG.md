# Musik · Zugänge, Hörproben und eigene Aufnahmen

Die neuen Funktionen sind optional. Sie benötigen keinen Installer. Du kannst die Musikverwaltung weiterhin ohne ein externes Konto benutzen.

## Einen Katalog verbinden

Öffne unter **Musik** die Katalogzugänge. Für Streamrip zuerst die Auswahl unter **Empfehlungen und weitere Quellen** speichern. Verwende für die Anmeldungen eine direkt auf dem Gerät aufgerufene lokale Adresse oder HTTPS. Rücksprungadressen müssen für den jeweiligen Client registriert sein. Sie enthalten nach der Rückkehr kurzlebige Codes. Teile sie mit niemandem.

- **TIDAL**. Gib deine Client-ID und die registrierte Adresse mit dem Pfad `/tidal31/callback` an. Du kannst den normalen Anmeldelink verwenden oder **Auf zweitem Gerät anmelden** wählen. Im zweiten angemeldeten Books-&-Audio-Fenster die Katalogzugänge neu laden und den einmalig angezeigten Code eingeben. Anschließend die TIDAL-Anmeldung öffnen und die vollständige Rücksprungadresse zum Abschluss einfügen. Der zehnstellige Code gilt zehn Minuten. Fünf Fehlversuche verwerfen die Anfrage. Der Code verbindet die beiden Bedienoberflächen von Books & Audio. Die [Anmeldung bei TIDAL](https://developer.tidal.com/documentation/api-sdk/api-sdk-authorization) verwendet den Authorization Code mit PKCE.
- **Deezer**. Ein eigenes API-Token hinterlegen. Falls der Anbieter eine Gültigkeit nennt, diese im Feld „Gültig bis“ eintragen. Das Konto wird über `user/me` überprüft. Bei Erneuerung muss die Kontokennung übereinstimmen. Zum Wechsel zuerst die Verbindung trennen. **Gespeicherten Zugang prüfen** testet den vorhandenen Zugang.
- **YouTube**. Zuerst eine Quelle mit API-Schlüssel konfigurieren. Dann unter **YouTube · eigene Playlists** den Google-Webclient mit Client-ID, Clientschlüssel und der Rücksprungadresse `/youtube32/callback` einrichten. Ausschließlich Lesezugriff für YouTube freigeben. Die Antwort muss genau einen eigenen Kanal enthalten. Nach der Anmeldung die vollständige Adresse im Formular bestätigen. Bei eingeschalteter Erneuerung speichert die Anwendung den für die Verlängerung benötigten Clientschlüssel und das Refresh-Token verschlüsselt. Sie prüft bei jeder Verlängerung wieder den Kanal. Ohne diese Option läuft die Sitzung ab. Nur die Playlistabfrage verwendet diese Anmeldung. **Kanal trennen** entfernt den lokalen Zugang. Zur vollständigen Aufhebung auch die [Google-Kontofreigabe](https://myaccount.google.com/connections) widerrufen. Details zu [Google OAuth](https://developers.google.com/youtube/v3/guides/auth/server-side-web-apps) und der [Zuordnung des Kanals](https://developers.google.com/youtube/v3/docs/channels/list).

Diese Anmeldungen dienen zum Abruf von Metadaten. Browserprofile, Cookies von Streamingdiensten und externe Dienste zur Umgehung von Zugangsprüfungen sind ausgeschlossen.

## Eigener Webkatalog

Unter **Sitzung des eigenen Musik-Webdiensts** lassen sich für einen eigenen HTTPS-Ursprung Zeitlimit, Zahl der Versuche und Dauer der Sitzungsprüfung konfigurieren. Bei vorübergehenden Verbindungsfehlern gilt die eingestellte Anzahl der Versuche innerhalb des Zeitbudgets. Bei HTTP 401, 403, 407, 429, 451 oder einer HTML-Antwort im JSON-Modus stoppt die Sitzung. Der Grund bleibt über einen Neustart erhalten. Das Leeren der zwischengespeicherten Sitzung reicht zum Aufheben der Sperre nicht aus.

Korrigiere den Zugang und wähle im Medienfenster **Sitzung prüfen und fortsetzen**. Der Dienst muss auf `GET /.well-known/books-audio-session` JSON mit `active=true`, `audience` gleich dem konfigurierten HTTPS-Ursprung und `expires` als zukünftige Unix-Zeit in Sekunden zurückgeben. Die erneute Prüfung gibt die Quelle für den nächsten Abruf frei. Bereits abgebrochene manuelle Suchen müssen erneut gestartet werden. Diese Funktion setzt einen Dienst voraus, der diesen Prüfpfad bereitstellt.

## Hörproben und Dateiübernahme

Die Hörprobenauswahl fragt nach Zustimmung Katalogmetadaten ab. Stimmen Künstler und Titel mit einer geprüften eigenen Aufnahme überein, erscheint eine lokale Hörprobe von bis zu 30 Sekunden. Mehrere verschiedene Tonspuren zum selben Titel führen zu keiner automatischen Zuordnung. Ohne Übereinstimmung bleibt der Link zum Anbieter verfügbar. Beim Ermitteln der Treffer liest die Anwendung nur gespeicherte Nachweise. Erst beim Abspielen öffnet sie die Datei.

1. Für einen Treffer aus Lucida, Streamrip oder YouTube die Katalogzuordnung zu eigenen Aufnahmen aktivieren. Uploads und Beets funktionieren weiterhin separat.
2. Für die zusätzliche Bibliothek OpenSubsonic mit direkter HTTPS-Verbindung und Zugang einrichten. Das Übertragungsprofil aktivieren und beide Quellen in den Übertragungsgrenzen freigeben.
3. Im Medienfenster beim Treffer **Eigene Aufnahmen zuordnen → Eigene Aufnahmen in OpenSubsonic suchen** wählen. Die Suche prüft höchstens zehn passende Alben oder hundert einzelne Titel. Es werden nur Metadaten angefordert. Für Alben sind bis zu 20 Titel je Auftrag aus derselben Ausgabe wählbar. Das konfigurierte Mengenlimit kann niedriger sein.
4. Eine eigene, für die Übernahme freigegebene MP3- oder FLAC-Aufnahme auswählen. Die Vorschau prüfen und die Berechtigung bestätigen. Die Vorschau gilt 15 Minuten.
5. Die Anwendung prüft Konto, Bibliothekskennung, Ausgabe und Position vor der Übernahme erneut. Die Arbeitskopie wird vollständig dekodiert und mit den Metadaten verglichen. Eine unpassende Datei hält den Auftrag vor der Registrierung an. Die weitere Freigabe erfolgt unter **Einzelimporte**. Kataloglinks werden nie als Datei-URL verwendet.

## Herkunft und Prüfungen

Die [Funktionsübersicht](INTEGRATION32.html) verlinkt je Zeile die jeweilige Originalstelle. Die Hörproben bauen auf Powarr, die Konten und Metadatenzuordnung auf Tubifarry auf. Die OpenSubsonic-Verarbeitung folgt zusätzlich den Methoden für Alben, Einzeltitel und die Warteschlange in [SubSonicDownloadRequest.cs](https://github.com/TypNull/Tubifarry/blob/962a07d4eba39cfbdbe906e503bf23f5e9066cc1/Tubifarry/Download/Clients/SubSonic/SubSonicDownloadRequest.cs). Die [Quellen- und Lizenzhinweise](third_party/discovery/NOTICE.md) gelten weiterhin. Die neuen Konto- und Bibliothekstests arbeiten mit simulierten Antworten und lokal erzeugten Tondateien. Ein erfolgreicher Zugriff auf ein konkretes Benutzerkonto ist damit noch nicht belegt.
