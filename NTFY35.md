# ntfy in Books & Audio

Der Bereich **ntfy** in der Hauptnavigation hat vier Seiten. Das Modul ist im Auslieferungszustand ausgeschaltet. Bestehende Benachrichtigungskanäle unter Wartung bleiben erhalten. Eine bestehende ntfy-Installation übernimmt weiterhin die Anmeldung, die Abonnements und die Zustellung an Geräte.

## Inbetriebnahme

1. Im vorhandenen Compose-Dienst die zulässigen Hostnamen ergänzen. `BA22_NOTIFY_HOSTS` gilt auch für die bisherigen Kanäle. Alle dort benötigten Ziele beibehalten. In `BA35_HTTPS_HOSTS` nur die ausdrücklich gewünschten Zertifikatsziele eintragen. Kommagetrennte Beispiele stehen unten.
2. Unter **ntfy → Verbindung** die HTTPS-Basisadresse ohne Pfad und je nach Server Benutzername und Passwort oder einen eigenen ntfy-Token eingeben. Ein optionaler GitHub-Token dient nur dem Zugriff auf GitHub. Zugangsdaten über eine geschützte Verbindung eingeben. Die Datenbank speichert die Einstellungen mit dem Anwendungsschlüssel verschlüsselt. Den bisherigen Schlüssel mit dem Zustand sichern. Die Oberfläche gibt gespeicherte Geheimnisse nicht zurück. Ein leer gelassenes Feld behält den Zugang für dasselbe Ziel. Beim Wechsel der Anmeldung werden die ungenutzten ntfy-Zugangsdaten entfernt.
3. Unter **Kategorien** Themen bearbeiten und einzeln schalten. Die Bezeichnung erscheint in der Oberfläche. Das Thema entspricht dem Abonnement. Priorität 0 übernimmt den Wert der Quelle. Tags sind kommagetrennt. Nur für die gewünschten Empfänger geschützte Themen verwenden.
4. Unter **Prüfungen** Quelle, Empfänger, Intervall und Filter festlegen. Änderungen zuerst speichern. Ein Probelauf liest die Quelle ohne Versand und ohne Änderung des regulären Vergleichsstands. Bei einer laufenden Hostprüfung nach einigen Sekunden das Ergebnis erneut abrufen.
5. Mit **Nur beobachten** über einen vollständigen Prüfzyklus vergleichen. Die letzten Entscheidungen sind unter **Versand und Verlauf** sichtbar. Bereits vorhandene Veröffentlichungen und verfügbare Updates bilden beim ersten automatischen Lauf den Ausgangsstand. Akute Probleme können sofort gemeldet werden.
6. Für einen schrittweisen Wechsel **Versand je Prüfung** wählen. Nur ausdrücklich markierte aktive Prüfungen senden automatisch. Alle anderen aktiven Quellen laufen im Vergleich weiter. Beim Wechsel der Versandfreigabe bleiben die bisherigen Vergleichsstände erhalten. Ausstehende Meldungen für eine entzogene Freigabe werden im Verlauf als verworfen vermerkt. Eine bestätigte Testnachricht an eine aktive Kategorie umgeht die Ruhezeit. **Versenden** gibt dagegen alle aktiven Prüfungen für den Versand frei.

Vor der Übergabe die Zustellung an jede verwendete Kategorie prüfen. Den alten Versand pro Quelle erst umschalten, wenn Ereignisse, Entwarnungen und Filter übereinstimmen. Gemeinsam verwendete Warteschlangen, Messdienste und Timer anderer Aufgaben bleiben erforderlich. Während der Beobachtung erfasste Ereignisse werden beim Wechsel nicht gesammelt verschickt.
6. Erst nach Vergleich von Alarm und Entwarnung die jeweilige bisherige Prüfung außer Betrieb nehmen. Weitere direkte Absender und Abonnements bleiben unabhängig. Beim Rückbau zunächst das Modul ausschalten und danach den alten Absender wieder aktivieren.

```yaml
environment:
  BA22_NOTIFY_HOSTS: "ntfy.example.org,ntfy.sh,discord.com"
  BA35_HTTPS_HOSTS: "cloud.example.org,home.example.org"
```

Das Modul verwendet die [ntfy-Schnittstelle für Nachrichten](https://docs.ntfy.sh/publish/). Ein Wechsel der Serveradresse, des Themas oder des Empfängers verwirft ausstehende Nachrichten für den betroffenen Weg. Das gilt auch beim Deaktivieren einer Prüfung oder Kategorie und beim Wechsel aus dem Versandmodus. Solche Entscheidungen erscheinen im Verlauf. Das Abschalten einer Kategorie in Books & Audio wirkt auf die hier zugeordneten Prüfungen. Es verändert keine Rechte auf dem ntfy-Server und unterbindet keine direkten Nachrichten fremder Apps.

## Welche Prüfungen laufen wo?

| Quelle | Ausführung und Auswahl |
| --- | --- |
| Books & Audio | Interne Alarme, Entwarnungen, Hinweise, Warnungen und vorhandene Tages- oder Wochenberichte. Ein bereits eingerichteter direkter ntfy-Berichtskanal mit demselben Ziel und derselben Stufe hat Vorrang. |
| GitHub | Releases mit optionalen Vorabversionen sowie Git-Tags mit Mustern wie `v2.*`. |
| Docker Hub und GHCR | Öffentlich zugängliche Images mit festem Tag. Ein freigegebener Docker-Bestand ergänzt die lokale Versionskontrolle. |
| HTTPS | Ein freigegebenes Ziel pro Prüfung. Zertifikatsgültigkeit, Resttage und HTTP-Status per HEAD ohne Weiterleitung. Für geschützte Dienste einen geeigneten Prüfpfad wählen. |
| Docker, Compose und systemd | Freigegebene Hostabfragen zu Zustandswechseln, Neustarts, Speichermangel und fehlenden Diensten. |
| Festplatten | Freier Platz auf dem Systemlaufwerk, gemeldete Einhängepunkte und Kernelereignisse. |
| Nextcloud und Debian | Lokaler Abgleich verfügbarer Updates und ausstehender Neustarts. Nach einem Probelauf einzelne Apps oder Pakete auswählen. Ohne Positivliste sind auch neu hinzukommende Einträge erfasst. |
| Kopia und SABnzbd | Ergebnisse und Alter von Sicherungen sowie abgeschlossene und fehlgeschlagene Downloads mit Quellen- oder Kategoriefiltern. |

Für die letzten vier Zeilen ab Docker, Compose und systemd siehe [Hostfreigaben](HOST-NTFY35.md) und [Updates und Ereignisquellen](RELEASES35.md). Der Hauptcontainer benötigt keinen Docker-Socket. Die Hostbrücke ist für lokale Systemmessungen erforderlich. Im reinen App-Betrieb diese Prüfungen ausgeschaltet lassen. Eine fehlende Freigabe wird als Fehler angezeigt.

## Zeitplanung

Bei gleichmäßig über den Tag verteilbaren Intervallen ist eine Startzeit wählbar. Bei 360 Minuten und 00:15 liegen die Prüfungen um 00:15, 06:15, 12:15 und 18:15 Uhr in der gewählten Zeitzone. Eine leere Startzeit beginnt sofort. Während der Zeitumstellung werden übersprungene Uhrzeiten ausgelassen und doppelte Uhrzeiten nur einmal verwendet. Bei mehreren fälligen Quellen werden die Abfragen nacheinander ausgeführt. Sperrzeiten der Anbieter haben Vorrang. Ein Probelauf ersetzt den automatischen Ausgangsstand nicht.

## Zustellung

- Server und Kategorien verwenden eine gemeinsame Zeitzone. Eine Ruhezeit kann über Mitternacht reichen. Prioritäten 4 und 5 werden auch während der Ruhezeit versendet.
- Wiederholte gleichartige Störungen einer Quelle erzeugen ab dem zweiten Fehlschlag eine Meldung und bei Wiederherstellung eine Entwarnung. Eine ausstehende Prüfung zählt nicht als Erfolg. Änderungen am Prüfziel, den Filtern oder Schwellenwerten beginnen einen neuen Vergleich.
- Der Prüfstand und die zugehörigen Meldungen werden zusammen in der vorhandenen Operations-Datenbank gespeichert. Während der Netzwerkabfrage bleibt die Datenbank frei. Bei Verbindungsaufbau-Zeitüberschreitung und HTTP 429 sind höchstens fünf automatische Versuche vorgesehen. Bei unklarer Zustellung zuerst das Abonnement prüfen und dann bewusst erneut senden oder verwerfen.
- Grenzen pro Installation sind 48 Kategorien, 256 Prüfungen und rund 63 KB Konfiguration. Der Verlauf zeigt 100 Entscheidungen. Die Warteschlange fasst 256 Nachrichten. Große Änderungsgruppen werden gebündelt. Bei voller Warteschlange den Verlauf auf blockierte Einträge prüfen. Vor einer längeren Abschaltung offene Zustellungen kontrollieren.
- Details zu den Prüfungen stehen in der [Kopia-Dokumentation](https://kopia.io/docs/reference/command-line/common/snapshot-list/) und im [Docker-Client](https://github.com/docker/cli/blob/v29.3.0/cli/command/system/inspect.go). Die Überwachung installiert keine Updates, entfernt keine Container und ändert keine Nextcloud-Apps. Websiteprüfungen lesen keine Inhalte jenseits der HTTP-Kopfdaten. Es findet kein Scan von Medienverzeichnissen statt.

