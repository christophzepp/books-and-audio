# Passives Docker-Inventar für arr-090

**Medienserver und Downloadclients → Dienste im Host-Inventar finden → Docker-Inventar ohne Netzwerkzugriff**

1. **Passives Inventar laden** öffnet den gespeicherten Stand. Einen bis 16 private IPv4- und IPv6-Netzbereiche eintragen, etwa `172.18.0.0/16, fd01::/64`.
2. Im Browser einen JSON-Export aus `docker network inspect` oder eine schlanke JSON-Liste auswählen. **Export im Browser bereinigen** wertet die Datei lokal aus. Die Liste zeigt nur Adressen im angegebenen Netz. Namen und Aliase auf vertrauliche Angaben prüfen. Gewünschte Zeilen auswählen und **Bereinigte Auswahl prüfen** anklicken. Zum Server gelangen nur ausgewählte Namen, Adressen, Aliase und gegebenenfalls Port und HTTPS-Auswahl. Eine vollständige Docker-Konfiguration gehört nicht in das Inventar.
3. Alternativ **Eingebundene docker.json prüfen** wählen. Hierfür kann der Betreiber die Datei unter `/service-inventory/docker.json` schreibgeschützt bereitstellen. Intervall 0 liest sie einmalig. 60 bis 86.400 Sekunden aktivieren nach dem Speichern die regelmäßige Auswertung der Datei. Bei Lesefehlern kennzeichnet die Oberfläche den letzten gültigen Stand.
4. Eine Zeile öffnen. Für unbekannte oder mehrdeutige Namen einen Dienst mit optionalem Port und HTTPS oder ein vorhandenes Profil wählen. **Ausblenden** schließt einen Namen von den Vorschlägen aus. Mit **Automatisch** entfällt die manuelle Regel. Eine Regel gilt für den exakten Containernamen auf allen eingelesenen Schnittstellen. **Zuordnungen erneut prüfen** aktualisiert die Vorschau.
5. **Geprüftes Inventar speichern** und den Austausch des Inventars bestätigen. Der Dienst prüft die Vorschau erneut. Erst danach stehen bei neuen Diensten Profilentwürfe zur Verfügung. Beim Entwurf die Adresse prüfen und die Zugangsdaten separat im Profil hinterlegen. Ein zugeordnetes bestehendes Profil behält seine Adresse und seine Rechte. **Inventar und Regeln entfernen** lässt die Dienstprofile ebenfalls unverändert.

## Formate und Grenzen

Ein Netzwerkexport kann ein einzelnes Netzwerkobjekt oder eine Liste von Netzwerkobjekten enthalten. Aus den Einträgen unter `Containers` werden `Name`, `IPv4Address`, `IPv6Address` und gegebenenfalls `Aliases` oder `DNSNames` verwendet. Dieselbe Zuordnung gilt für zusammengehörige IPv4- und IPv6-Adressen. Ein Beispiel für eine schlanke Liste mit optionalen Feldern:

```json
[
  {"name":"heimkino","address":"172.18.1.5","aliases":["jellyfin"],"port":8096,"tls":false},
  {"name":"heimkino","address":"fd01::5","aliases":["jellyfin"],"port":8096,"tls":false}
]
```

Der Browser liest bis 4 MiB lokal, die eingebundene Datei bis 1 MiB. Pro Inventar gelten 1.000 Adressen, 16 Aliase je Adresse und 500 Regeln. Für die Übermittlung aus dem Browser gilt einschließlich der Regeln eine Grenze von 60.000 Zeichen. Bei großen Exporten empfiehlt sich die schreibgeschützt eingebundene Datei. RFC-1918-Netze und IPv6-ULA sind zulässig.

Das passive Inventar ist vom zuvor eingeführten optionalen Docker-DNS getrennt. Es verarbeitet ausschließlich bereitgestellte Daten. Es sendet keine DNS-Anfragen, ruft keine Dienste auf und verwendet weder einen Docker-Socket noch einen Netz- oder Portscan. Der Eintrag ist ein Vorschlag. Er belegt weder die Erreichbarkeit noch die Version eines Dienstes. Benutzerdefinierte Namen brauchen die Zuordnung zu einem unterstützten Diensttyp.

## Quellbezug und Tests

Aus arr-mcp wurden der [Katalog der Dienstnamen und Standardports](https://github.com/bardesss/arr-mcp/blob/632a4b81229d24851ab1428e269038d306d53c40/src/discovery/catalog.ts#L71-L285), die [private Adressauswahl](https://github.com/bardesss/arr-mcp/blob/632a4b81229d24851ab1428e269038d306d53c40/src/discovery/addresses.ts#L1-L23) sowie [Endpunktnormalisierung und Profilvergleich](https://github.com/bardesss/arr-mcp/blob/632a4b81229d24851ab1428e269038d306d53c40/src/discovery/match.ts#L17-L175) auf den dateibasierten Ablauf in `inventory31.py` und `admin_static/mcp31.js` übertragen. Zusätzlich werden unklare Zuordnungen angezeigt und explizite Regeln dauerhaft gespeichert.

Die Offline-Tests `test_inventory33.py` und `test_inventory33_ui.cjs` prüfen echte Exportstrukturen mit Testwerten, Datenminimierung im Browser, gemischte IPv4- und IPv6-Bereiche, Profilzuordnungen, Vorschauänderungen und den Austausch einer eingebundenen Datei.
