# Lokaler Zugang und Dienste im Docker-Netz

Beide Erweiterungen sind zunächst ausgeschaltet. Bestehende Konten, Netzfreigaben, Verbindungsprofile und Zeitpläne bleiben erhalten.

## Powarr · discovery-005

Unter **Benutzerkonto → Sitzung und Netzwerk** lässt sich das Anmeldepasswort für den lokalen Betrieb abschalten. Dafür muss der Verwaltungsprozess selbst auf `127.0.0.1` lauschen, etwa mit `ADMIN_HOST=127.0.0.1`. Der Aufruf muss direkt über diese Adresse oder `localhost` und den tatsächlichen Port erfolgen. Eine lokale Portfreigabe eines auf allen Adressen lauschenden Containers erfüllt diese Bedingung nicht.

1. Nur auf einem dedizierten Einzelplatzrechner aktivieren. Alle Programme und Benutzer im selben lokalen Netzwerk-Namensraum können diesen Anschluss erreichen. Keine Weiterleitung, Tunnel oder Reverse-Proxys zu diesem Anschluss einrichten. Eine transparente Weiterleitung ohne Herkunftshinweise lässt sich am Ziel nicht sicher von einem lokalen Programm unterscheiden.
2. Proxy-Netze, Anmelde-Header und passwortlose Netzfreigaben leeren. Automatischen Netzzugang und ausschließliche OpenID-Anmeldung ausschalten. **Ausschließlich lokaler Zugang ohne Anmeldepasswort** auswählen und die Einstellungen bestätigen. Zum Speichern das aktuelle Passwort und gegebenenfalls den zweiten Faktor eingeben.
3. Das Speichern beendet alle Sitzungen. Ohne zweiten Faktor meldet die Oberfläche den lokalen Benutzer beim Aufruf an. Mit zweitem Faktor verlangt sie den Code. Nach dem Abmelden bleibt die aktuelle Seite abgemeldet. Die vorhandenen Prüfungen von Herkunft, CSRF, Sitzung und Sicherheitsänderungen gelten weiterhin.
4. Zum Rückweg die Option abwählen und erneut mit Passwort und gegebenenfalls zweitem Faktor speichern. Bei geänderter Bindung, geändertem Konto oder neuem Passwort gilt die alte Freigabe nicht mehr für den nächsten Zugang. Zur Wiederherstellung ist die normale Passwortanmeldung weiterhin vorhanden.

Die Sitzung ist an den direkten Anschluss einschließlich Host und Port gebunden. Die Zugangseinstellung speichert eine Kennung aus Kontoname und individuellem Salt. Der Passwortwert und der zweite Faktor bleiben im vorhandenen Kontospeicher.

**Adaption** von [Powarr, Verwaltung und Deaktivierung](https://github.com/ConniptionFit/powarr/blob/fd876703ea12ba06e0500b33ff3db02fa99e5a9a/backend/app/api/v1/auth.py#L14-L96) und [Auswertung der Anmeldewege](https://github.com/ConniptionFit/powarr/blob/fd876703ea12ba06e0500b33ff3db02fa99e5a9a/backend/app/services/auth.py#L212-L234) in `identity25.py`, `admin_account24.py`, `admin_web.py` und `admin_static/account25.js`. Die globale anonyme Freigabe und das Abschalten des zweiten Faktors aus Powarr sind bewusst ausgenommen.

## arr-mcp · arr-090

Unter **Medienserver und Downloadclients → Automatische Erkennung im privaten Netz → Freigabe und Ergebnisse laden** lässt sich Docker-DNS zusätzlich zu den bisherigen Dateien auswählen.

1. Die regelmäßige Aktualisierung aktivieren und Docker-DNS auswählen. Einen bis zwölf bekannte Dienstnamen im gemeinsamen Docker-Netz ausdrücklich freigeben. Docker kann unbekannte Namen an seinen übergeordneten DNS-Server weiterleiten.
2. Den privaten Bereich des Docker-Netzes im CIDR-Format und das Intervall von 60 bis 86.400 Sekunden angeben. Beide Freigaben bestätigen und speichern. Sofortige Aktualisierungen sind über **Erneut einlesen** möglich.
3. Treffer prüfen. Der Standardport aus dem Katalog ist ein Vorschlag. Die Erkennung prüft keine Softwareversion und stellt keine Verbindung zum Dienst her. Die Auswahl öffnet einen Profilentwurf. API-Schlüssel und die endgültige Adresse müssen im Profil geprüft und gespeichert werden. Die Erkennung ändert bestehende Profile auch bei abweichenden DNS-Antworten nicht.
4. Das Ausschalten der Diensteliste löscht die gespeicherten Ergebnisse und die Namensauswahl. Vorhandene Profile bleiben bestehen.

`inventory31.py` und `admin_static/mcp31.js` verwenden den vorhandenen Katalog aus `inventory25.py` und die bestehende Zeitsteuerung von `mcp22.tick`. Docker-DNS setzt `127.0.0.11` als einzigen eingetragenen Resolver im Container voraus. Für private IPv4-Netze werden A-Einträge aufgelöst, für IPv6-ULA-Netze AAAA-Einträge. Es laufen maximal drei Abfragen pro Durchlauf gleichzeitig, mit einem DNS-Versuch je Name und sechs Sekunden Gesamtlimit. Der freigegebene Netzbereich filtert die Antworten. Freitextnamen, die Durchsuchung von IP-Bereichen, Portprüfungen und der Docker-Socket bleiben ausgeschlossen.

**Adaption** aus arr-mcp anhand der [Diensterkennung](https://github.com/bardesss/arr-mcp/blob/632a4b81229d24851ab1428e269038d306d53c40/docs/config-ui.md#L160-L180), des [Dienstkatalogs](https://github.com/bardesss/arr-mcp/blob/632a4b81229d24851ab1428e269038d306d53c40/src/discovery/catalog.ts#L71-L285), der [Adressprüfung und begrenzten Namensauflösung](https://github.com/bardesss/arr-mcp/blob/632a4b81229d24851ab1428e269038d306d53c40/src/discovery/addresses.ts#L1-L143) und der [Zuordnung vorhandener Verbindungen](https://github.com/bardesss/arr-mcp/blob/632a4b81229d24851ab1428e269038d306d53c40/src/discovery/match.ts#L52-L175).

## Prüfung

`test_access32.py` und `test_access32_ui.cjs` prüfen Anmeldung, Bestätigung, Zweitfaktor, Schutz bei Adress- und Passwortwechseln, Rückweg, Freigaben, Zeitsteuerung, IPv4 und IPv6, Zusammenführung und Fehlerfälle. Die Tests verwenden simulierte HTTP-Anfragen und einen nachgebildeten DNS-Resolver. Sie stellen keine Verbindung zu einem produktiven Dienst her.
