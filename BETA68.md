# Beta 68 · Probleme und Reparaturen

**Probleme und Reparaturen** bündelt [Videoprüfungen](BETA63.md), [Katalogabweichungen](BETA64.md) und [Servermeldungen](BETA67.md). Die Übersicht zeigt für jeden Bereich den letzten Prüfzeitpunkt und ob der Lauf vollständig war. **Aktualisieren** lädt den gespeicherten Stand und die aktuelle Hostmeldung. **Prüfung vormerken** plant alle aktiven Bereiche neu ein. Bereits erlaubte automatische Maßnahmen können dann anlaufen.

Die gemeinsame Ausgabe enthält auch [Laufzeitprognosen und Abhängigkeiten für die Wartung](BETA65.md) und [Einzelimporte, Qualitätsprüfungen und Hörspielhinweise](BETA66.md).

## Erste Prüfung

1. **Prüfregeln und Berechtigungen** öffnen. Bei der ersten Einrichtung stehen Mediendateien und Server auf **Beobachten**, Kataloge und KI auf **Aus**. Alle vier Änderungsrechte sind ausgeschaltet.
2. Bei Bedarf Kataloge auf **Beobachten** stellen und führenden Katalog sowie Audio- und Untertitelsprache wählen. Als Voreinstellung gelten Sonarr/Radarr, deutscher Ton und englische Untertitel. Prüfintervalle sind von 5 bis 1.440 Minuten einstellbar. Voreingestellt sind 60 Minuten und 12 Aufträge je Bereich und Lauf. Medien- und Katalogprüfungen warten auf das freigegebene Medienfenster und den Importzugriff.
3. Einen Befund öffnen und unter **Nachweise und Verlauf** die letzten Beobachtungen, die bisherigen Versuche und den Grund prüfen. Die Karte nennt außerdem Vorschlag, Risiko, Zeitbedarf und Kostenhinweis. Die Angaben dienen der Orientierung.
4. Für einzelne Maßnahmen **Nach Freigabe** wählen. Änderungen am Videocontainer, Ersatz, Untertitelsuche und Metadatenpflege jeweils getrennt erlauben. Die Dienstrechte und Dateifreigaben gelten zusätzlich. Nach dem Speichern der Regeln den aktuellen Befund prüfen und gegebenenfalls **Maßnahme freigeben** wählen. Ohne eindeutige oder unterstützte Aktion bleibt der Fall zur manuellen Prüfung.
5. Unter **Behoben** den Abschluss kontrollieren. Bei einer Unterbrechung kann **Ergebnis offen** erscheinen. Prüfe vor einer erneuten Freigabe zuerst den Bestand im betroffenen Dienst. Ein bereits ausgeführter Austausch soll so nicht doppelt erfolgen.

**Automatisch** kann auch vorhandene offene Befunde bearbeiten. Die Einzelgenehmigung ist an Befund und Regeln gebunden. Geänderte Regeln stellen bereits freigegebene oder wartende Maßnahmen auf manuelle Prüfung zurück. **Zurückstellen** pausiert den aktuellen Befund. Ein geänderter Nachweis kann einen neuen Prüfbedarf auslösen. Hostaufträge benötigen immer eine eigene Bestätigung.

## KI-Bewertung

Unter **KI** für die Aufgabe `maintenance.repair` den gewünschten Anbieter und das Modell konfigurieren. Anschließend unter **Probleme und Reparaturen** die KI-Bewertung auf **Auf Anfrage** stellen. Mit **KI-Bewertung anfordern** sendest du eine gekürzte Beschreibung mit Bereich, Befund, Status, Aktion und Vorschlag an den eingerichteten Anbieter. Darin können Mediennamen vorkommen. Bei externer Verarbeitung die Datenfreigabe und das Kostenlimit vorab prüfen.

Im Modus **Automatisch** sind Anfragen auch beim Beobachten eines Bereichs möglich. **Keine neue Anfrage** lässt vorhandene Bewertungen sichtbar. Die Erklärung mit Modell und gegebenenfalls Konfidenz ist eine Entscheidungshilfe. Die KI kann keine Freigabe erteilen. Die Reparaturregeln funktionieren auch bei ausgeschalteter KI.

## Verlauf und Meldungen

Die Liste zeigt 40 Einträge pro Seite. Sie behält bis zu 1.500 Fälle mit je 16 Verlaufsschritten. Bei vollem Speicher weichen zuerst die ältesten behobenen Fälle. Sind alle offen, meldet der Lauf eine unvollständige Prüfung. Unveränderte Befunde erzeugen keinen weiteren identischen Prüfeintrag. Bestätigte, fehlgeschlagene oder unterbrochene Reparaturen werden an die vorhandene Meldungsfunktion übergeben. Die Zustellung hängt von der [ntfy-Konfiguration](NTFY35.md) ab.

Weitere Änderungen dieser Ausgabe betreffen [Nachtlauf und Abhängigkeiten](BETA65.md) sowie [Musik, Hörspiele und Podcasts](BETA66.md).
