# Books & Audio · Beta 38

## Nachtlauf

Öffne **Wartung → Nachtlauf & Vorlage → Ausführung auf dem Server**. Ein Testauftrag liest den Status des bisherigen Timers und speichert eine Quittung. Books & Audio vergleicht die Antwort mit dem separat abgefragten Beleg. Die Prüfung startet weder eine Wartung noch einen Dienst. Der Beleg gehört zur aktuellen Verbindung und zum aktuellen Plan und gilt höchstens 24 Stunden.

Der Prüfdienst hat keine Medienrechte. Für den Wechsel zur echten Ausführung sind die [Hostfreigaben](HOST22.md), eine neue Prüfung am Ausführungsdienst, der vollständige Parallelvergleich und die geordnete Übergabe der Planung erforderlich. Bleiben Zweifel an einem laufenden Auftrag, dem Schutzstatus oder der passenden Freigabe, bleibt die Übergabe gesperrt. Der bestehende Beobachter kann weiter ntfy und die Nachtberichte liefern.

## Docker-Images

Ab `0.1.2-beta.38` prüft Books & Audio stabile Immich-Tags im Format `vX.Y.Z` über das [offizielle Release](https://github.com/immich-app/immich/releases/latest). Erst wenn GHCR den exakten Tag im jeweiligen Repository bestätigt, gilt die Version für Server bzw. Machine Learning als verfügbar. Die separate Prüfung des installierten Tags bleibt aktiv.

Für `ghcr.io/volschin/hibiscus-server` lässt sich im Image-Bestand optional eine lokal geprüfte Referenz hinterlegen. Prüfe zuerst die installierte Anwendungsversion und den zugehörigen Repository-Digest. Trage beide im Format `2.12.4@sha256:…` mit allen 64 Hexzeichen ein. Bei abweichendem Tag oder Digest meldet die Prüfung einen Fehler. Die zweite Prüfung vergleicht die Anwendung mit der [Herstellerseite](https://www.willuhn.de/products/hibiscus-server/download.php) und kontrolliert die Prüfsummenangabe für das Versionsarchiv. Sie belegt keine Verfügbarkeit eines Docker-Updates. Bei leerem Feld gelten wieder die normalen Registry-Abfragen.

1. In der ntfy-Verwaltung die Docker-Prüfung aktivieren. Die Filter dieser Prüfung bestimmen den Umfang.
2. Unter **Prüfungen** eine Bestandsprüfung für Docker-Images anlegen, Kategorie und Intervall wählen und speichern. Der Vorschlag beträgt sechs Stunden. Für den ersten Vergleich **Nur beobachten** beibehalten.
3. Den Bestand im Probelauf prüfen. In der automatischen Prüfung folgen die Registry-Abfragen in einzelnen Schritten. Der gespeicherte Fortschritt übersteht einen Neustart. Eine Abfragepause bei einem Anbieter blockiert andere Anbieter nicht.
4. Unter **Image-Bestand** nach Container, Image oder Ergebnis filtern. Mehrere Container mit gleichem Image teilen sich die Abfrage. Die Auswertung trennt Plattformen, hält inaktive Container sichtbar und kennzeichnet fehlende Nachweise und Prüffehler. Nur belegte öffentliche Referenzen auf Docker Hub und GHCR werden abgefragt. Die bekannten öffentlichen Weiterleitungen von LinuxServer und Stirling PDF werden ihren Registry-Zielen zugeordnet. Lokale Builds ohne öffentliche Referenz lassen sich anhand einer Änderung ihrer lokalen Image-ID verfolgen. Sie erhalten keine fiktive Versionsmeldung.

Wenn der Docker-Speicher den Repository-Digest verloren hat, kann der Hostbetreiber unter `ntfy35.compare_refs` einzelne öffentliche Vergleichsziele festlegen. Dazu den exakten Containernamen auf das vollständige normalisierte Repository samt Tag abbilden, beispielsweise `{"web":"docker.io/library/nginx:alpine"}`. Der konfigurierte Name und Tag müssen zur Containerdefinition passen. Der Vergleich per Image-ID ist in der Anzeige gekennzeichnet und bescheinigt keine Herkunft. Nach einem Tagwechsel muss die Freigabe aktualisiert werden.

Die Prüfung lädt keine Image-Schichten, ändert keine Tags und aktualisiert keine Container. Bestehende Einzelprüfungen bleiben konfiguriert. Vor dem automatischen Versand Überschneidungen der Prüfungen und alte Benachrichtigungsdienste kontrollieren.

### Ergänzung zum Hostbeobachter für Beta 38

Docker kann einem lokal mit Compose gebauten Image einen Repository-Digest zuweisen. Der aktualisierte Hostbeobachter erkennt automatisch erzeugte Namen wie `projekt-dienst` und `projekt_dienst` anhand der beiden Compose-Build-Labels des Images. Er verfolgt sie über die lokale Image-ID. Ein expliziter Registry-Pfad bleibt davon unabhängig.

Wer den Beobachter aus dem ursprünglichen Beta-38-Paket installiert hat, kann die separat veröffentlichte Datei `ntfy_host35.py` verwenden. Die bisherige Datei sichern, die Prüfsumme mit den Release-Hinweisen vergleichen und nur das Modul im Verzeichnis des Hostbeobachters ersetzen. Besitzer und Zugriffsrechte beibehalten. Nach der Konfigurationsprüfung den Beobachter neu starten und den nächsten Docker-Abruf in der Oberfläche abwarten. Die Docker-Images und die Prüfliste im App-Container bleiben unverändert.

## ntfy

Bei **Verbindung** die HTTPS-Adresse und einen Zugang für das gewünschte Thema speichern. Der Host muss die Adresse erlauben. Für den Versand reicht Schreibrecht. **Versand zusätzlich im ntfy-Speicher prüfen** benötigt außerdem Leserecht und aktivierten Nachrichtenspeicher.

| Nachweis | Bedeutung |
|---|---|
| ntfy-ID und Serverzeit | Der Server hat die Nachricht angenommen. |
| Im ntfy-Speicher bestätigt | Ein zweiter Lesezugriff hat die Nachricht anhand der Kennung und des Inhalts bestätigt. |
| Empfang per Prüfcode bestätigt | Der Benutzer hat den Code aus der Testmeldung eingegeben. Der Nachweis identifiziert kein bestimmtes Gerät. |

Unter **Kategorien** die Leseprüfung für den Test einschalten und einmal **Testnachricht senden** bestätigen. Im Beobachtungsmodus ist diese Ausnahme nur mit gespeicherter Anmeldung und Kontrollabruf möglich. Alle Abonnenten dieses Themas erhalten die Testmeldung, auch während der Ruhezeit. Unter **Versand und Verlauf** den zwölfstelligen Code innerhalb von zehn Minuten eintragen. Nach fünf Fehlversuchen erlischt der Nachweis. Das Bestätigen sendet keine weitere Nachricht.

Ein fehlender Kontrollabruf nach erfolgreicher Annahme löst keinen erneuten Versand aus. Bei unklarer Annahme das Thema vor einer manuellen Wiederholung prüfen. Alte Verlaufseinträge ohne Quittung bleiben als solche erkennbar.
