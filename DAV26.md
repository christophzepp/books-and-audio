# CardAndCalSyncer in Books & Audio

Der Standardmodus verwaltet Kalender und Adressbücher in der angemeldeten Books-&-Audio-Oberfläche. Er läuft unabhängig von den persönlichen Aufgaben. Ein eigener beaufsichtigter Prozess im gemeinsamen Container übernimmt alle DAV-Aufrufe. Es gibt keinen zusätzlichen Webserver, Port oder Anmeldedienst.

## Aktivieren

1. Kalender und Kontakte beim bisherigen Anbieter sichern. Eine eventuell bestehende zweite Synchronisierung derselben Sammlungen vor dem ersten Schreibzugriff anhalten. Zwei unabhängige Programme dürfen dieselben Paare nicht gleichzeitig verwalten.
2. Im Hauptdienst `BA_DAV26=1` setzen. `BA_DAV26_HOSTS` enthält die ausdrücklich zugelassenen HTTPS-Hostnamen für eigene DAV-Server und iCloud, getrennt durch Kommas. Ein Beispiel ist `nextcloud.example.org,*.icloud.com`. Die Ausnahme `*.icloud.com` gilt ausschließlich für die voreingestellten iCloud-Dienste und ihre nummerierten Server. Google verwendet festgelegte Google-Endpunkte. Eigene Server erfordern HTTPS auf Port 443 mit vertrauenswürdigem Zertifikat.
3. Den Hauptdienst mit den neuen Einstellungen starten. Die Seite **CardAndCalSyncer** zeigt unter den privaten Aufgaben den Standardmodus. Auf einer frischen Installation sind keine Konten angelegt und alle Zeitpläne ausgeschaltet. Es werden keine Daten aus fremden Containern automatisch übernommen. Im bereitgestellten allgemeinen Ausgangsstand gab es keine Konten oder Paare.
4. Eine vertrauenswürdige, geschützte Verbindung zur Verwaltungsoberfläche verwenden. Zugangsdaten, Anwendungskennwörter und OAuth-Werte gehören ausschließlich in die dafür vorgesehenen Felder. Betriebsdatenbank und zugehörigen Schlüssel getrennt sichern. Die Kontodaten und Vergleichsstände liegen verschlüsselt in der Betriebsdatenbank auf der NVMe. Der Schlüssel bleibt beim Hauptdienst. Es werden keine DAV-Konfigurationsdateien oder Token-Dateien im Klartext erzeugt.

## Konten verbinden

- **CalDAV und CardDAV** verwenden die Dienstadresse für Kalender oder Kontakte, den Nutzernamen und ein App-Passwort. Bei Nextcloud eignet sich etwa `https://nextcloud.example.org/remote.php/dav/`. Sammlungen müssen über die DAV-Erkennung erreichbar sein. Eine beliebige Freigabe- oder HTML-Adresse genügt nicht.
- **iCloud** verwendet die hinterlegten DAV-Adressen und ein persönliches App-Passwort. Erlaube die erforderlichen Apple-Hosts am Hauptdienst.
- **Google** benötigt eine OAuth-Desktop-Anwendung mit Client-ID und Client-Geheimnis. Ein bestehendes Aktualisierungstoken mit Kalender- und CardDAV-Freigabe kann direkt hinterlegt werden. Alternativ die Google-Anmeldung in Books & Audio vorbereiten und den Link öffnen. Nach Zustimmung wird der Browser an `http://127.0.0.1:53699/` zurückgeleitet. Am eigenen Gerät muss dieser Anschluss unbenutzt sein. Dort startet Books & Audio keinen Empfangsdienst. Die vollständige Rückleitungsadresse aus der Browserleiste innerhalb von zehn Minuten in der Verwaltungsoberfläche eingeben. Einmaliger Zustand und PKCE binden sie an das Konto. Das funktioniert nur bei von Google zugelassenem Client und freigegebenen Berechtigungen.

Mit **Kalender abrufen** oder **Kontakte abrufen** die Verbindung prüfen und die verfügbaren Sammlungen laden. Bei eigenen DAV-Servern und iCloud kann nach ausdrücklicher Bestätigung eine neue leere Sammlung angelegt werden, sofern der Server `MKCALENDAR` oder erweitertes `MKCOL` unterstützt. Bei Google die Sammlung zuerst im Konto anlegen. Ein lokales Entfernen eines Kontos oder Paars löscht keine Daten beim Anbieter. Für einen Anmeldewechsel das bisherige Paar deaktivieren, die lokalen Zuordnungen entfernen und das neue Konto ausdrücklich einrichten. Eine erneute Zuordnung benötigt eine neue Vergleichsbasis.

## Erste Übertragung

1. Zwei verschiedene Konten und jeweils eine Sammlung derselben Art auswählen. Jede Zuordnung hat eine eigene Richtung und Konfliktregel. Für weitere Sammlungen ein weiteres Paar anlegen. Eine Sammlung kann nur einem Paar angehören.
2. Mit **Einträge zählen** die Anzahlen vergleichen. Diese Prüfung liest nur die DAV-Verzeichnisse und Versionskennungen. Gleiche Anzahlen beweisen keine inhaltliche Übereinstimmung.
3. Mit **Vorschau prüfen** beide Sammlungen einlesen. Gezeigt werden die Anzahl geplanter Änderungen, Konflikte, geschützte Einträge und bis zu 50 Beispiele. Termine und Kontakte werden über ihre UID zugeordnet. Jeder Eintrag wird mit dem letzten übereinstimmenden Stand verglichen.
4. Nach Kontrolle der Richtung und Sicherungen die Freigabe ankreuzen. Die Freigabe gilt fünf Minuten und einmalig für diesen geprüften Stand. Der Worker liest vor der Übertragung erneut. Bei einem abweichenden Stand ist eine neue Vorschau erforderlich. Es werden höchstens 50 Änderungen pro bestätigtem Lauf übertragen. Bei größeren Beständen weitere Vorschauen und Freigaben durchführen.
5. Neue Einträge werden mit `If-None-Match: *` angelegt. Vor einer Änderung müssen Quelldaten, Zielversion und ein starker ETag weiterhin zutreffen. Das Ziel erhält `If-Match`. Nach jedem Schreibzugriff prüft der Worker UID und Inhalt durch erneutes Lesen. Bei fehlender eindeutiger Bestätigung den Zielstand kontrollieren.

Ein zuvor auf beiden Seiten bekannter und jetzt einseitig fehlender Eintrag bleibt offen. Der Dienst sendet keine Löschanforderungen und stellt ihn auch nicht automatisch wieder her. Konflikte können nach einer bewusst gewählten Priorität in einer manuellen Vorschau gelöst werden. Einladungen und Objekte mit Teilnehmern, Organisatoren oder Versandmethoden sind von Schreibvorgängen ausgeschlossen. Es gibt keine automatische UID-Reparatur, keine Stapellöschung und keine Diagnose mit Testeinträgen auf echten Konten.

## Zeitplan und Fehler

Jedes Paar beginnt ohne Zeitplan. Einstellbar sind 300 bis 604.800 Sekunden und vier Betriebsarten.

| Betriebsart | Verhalten |
| --- | --- |
| Ausgeschaltet | Nur manuell gestartete Prüfungen und Freigaben |
| Nur Einträge zählen | Regelmäßiger Vergleich der Anzahlen |
| Nur neue Einträge ergänzen | Neue UIDs in zugelassener Richtung anlegen |
| Ergänzen und eindeutige Änderungen übertragen | Zusätzlich einseitige Änderungen gegenüber dem gemeinsamen Stand übernehmen |

Schreibende Zeitpläne erfordern zuerst einen bestätigten manuellen Abgleich. Bei beidseitigen Änderungen bleibt der Fall auch mit einer bevorzugten Seite zur manuellen Prüfung offen. Bei mehr als 50 geplanten automatischen Änderungen bricht der Worker vor dem Schreiben ab. Nach einem Fehler im Schreib- oder Zeitplanlauf ist die Automatik des betroffenen Paars ausgeschaltet. Die zentrale Benachrichtigung meldet Fehler, offene Unterschiede und Entwarnungen ohne Kontodaten.

Abbrechen wirkt an der nächsten Prüfgrenze. Ein bereits ausgeführter Schreibzugriff lässt sich dadurch nicht zurückholen. Ein unterbrochener Auftrag wird nach Neustart nicht erneut an den Anbieter geschickt. Nach Teilübertragungen oder einer Wiederherstellung aus Sicherung immer beide Seiten prüfen. Es gibt keine verteilte Transaktion über zwei Server.

Die aktuelle Implementierung verarbeitet maximal 24 Konten, 40 Paare, 128 Sammlungen pro Konto und Art, 5.000 Objekte und 24 MiB Nutzdaten pro Seite, 2 MiB pro Objekt und 12 MiB je HTTP-Antwort. Die Verwaltungsoberfläche zeigt 20 der letzten 40 zusammengefassten Läufe. Es werden keine vollständigen vCard- oder Kalenderinhalte im Protokoll gespeichert. Titel aus der letzten Vorschau werden verschlüsselt gespeichert und für höchstens fünf Minuten angezeigt.

## Herkunft und Prüfung

Die Grundlage bilden die bereitgestellten angepassten Programmdateien aus dem CardAndCalSyncer-Image. Für den Standardmodus wurden neun Funktionen aus `store.py`, `confgen.py`, `enrich.py` und `main.py` direkt nach [dav26_engine/original.py](dav26_engine/original.py) übernommen und gegen den [öffentlichen Stand 01d63c5](https://github.com/cutzenfriend/cardAndCalSyncer/tree/01d63c5a3a9de1590c71f508f3b27b1373824661/app) verglichen. Alle neun Funktionskörper stimmen überein. Die [MIT-Lizenz von cutzenfriend](dav26_engine/LICENSE) liegt bei. Private Konfigurationen und Kontodaten sind kein Bestandteil der Übernahme.

Die getrennte Verarbeitung je Zuordnung orientiert sich an `runner.py` und `confgen.py`. Die Bestandsmessung folgt `counts.py`. Die DAV-Zugriffe nutzen die Python-Bibliothek vdirsyncer 0.21.0 mit begrenztem HTTPS-Transport. Books & Audio übernimmt Anmeldung, verschlüsselte Speicherung, Freigaben, Zeitpläne und Fehlerbehandlung. Eine alte allgemeine `cacs.json` und die vdirsyncer-Statusdateien werden nicht automatisch importiert.

`python -m unittest test_dav26` verwendet lokale DAV-Antworten und reale vdirsyncer-Speicherklassen. `node --test dav-ui26.cjs` prüft die Oberfläche mit jsdom. Die Tests verwenden keine persönlichen Konten. Echte Endpunkte, Besonderheiten einzelner Anbieter und die externe Google-Zustimmung müssen mit einem entbehrlichen Testpaar überprüft werden.
