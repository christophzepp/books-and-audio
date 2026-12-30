# Books & Audio 0.1.0-beta.51

## Musik nach einem langen Nachtlauf

Im verwalteten Serverbetrieb kann Books & Audio bereits bekannte Musikaufträge nach Mitternacht nachholen. Das reguläre Medienfenster und die Bedingungen für den Tagesbetrieb bleiben erhalten. Die Erweiterung gilt nur für die Musikwarteschlange und die bereits freigegebene Papierkorbpflege. Neue Bibliotheksscans warten auf das reguläre Fenster.

| Zeitraum in der Serverzeitzone Europa/Berlin | Voraussetzung |
| --- | --- |
| 00:00 bis vor 01:00 Uhr | Der Lauf von 22 Uhr ist nachweislich beendet. Die Sicherung ist für 01:30 Uhr eingeplant. |
| Ab 01:00 Uhr bis zum Abschluss der Sicherung | Das Nachholfenster bleibt geschlossen. |
| Nach bestätigter Sicherung | Neue Musikaufträge können bis zur eingestellten letzten Startzeit anlaufen, standardmäßig bis vor 03:15 Uhr. Für laufende Prüfungen gilt das eingestellte Ende, spätestens 03:30 Uhr. |

Die Prüfungen berücksichtigen Wiedergaben, belegte Ressourcen, Arbeitsspeicher, Zeitplan, Mounts und geschützte Wartungsdienste. Fehlende aktuelle Nachweise geben keine Aufträge frei. In **Handlungsbedarf** sind das zusätzliche Musikfenster und fehlgeschlagene Wartungsaufträge getrennt vom allgemeinen Medienfenster erkennbar.

Die bisherigen Bedingungen für die Bereinigung gelten weiter. Ein vorgemerkter Papierkorb wird erst im Leerlauf aktiviert. Ältere Downloads außerhalb des Schreibordners bleiben erhalten. Weitere Informationen stehen in der [Anleitung zum Papierkorb](Sicherheit50.md).

## Bereinigung alter Downloads

Bei der optionalen Clientbereinigung verfällt ein Vorschlag zum Verschieben nach einer Verschiebung im selben Clientprofil. Damit kann eine alte Freigabe nach einer Wiederherstellung keine Datei erneut erfassen, selbst wenn das Dateisystem für beide Vorgänge denselben Zeitstempel liefert. Für einen weiteren manuellen Eingriff bitte die Vorschau aktualisieren. Die 24-stündige Wartezeit der Automatik bleibt bestehen.

## Datenbank und Aktualisierung

Der Dienst wartet bei vorübergehend belegter SQLite-Datenbank begrenzt auf den Beginn einer Schreibtransaktion. Er wiederholt keine bereits begonnenen Auftragsinhalte oder externen Übertragungen. Leere Warteschlangen benötigen weniger Schreibsperren. Bei einer kurzzeitig blockierten Statusmeldung bleibt die Prozessüberwachung aktiv.

Für ein [Update über Dockge](DOCKGE.md) die bisherige Konfiguration und die Zustandsvolumes sichern und beibehalten. Es werden keine neuen Schreibrechte benötigt. Eine fehlgeschlagene Sicherung oder SnapRAID-Prüfung muss separat geklärt werden.

## SnapRAID auf verwalteten Servern

Wird die Musikbibliothek zusätzlich schreibbar eingebunden, muss der Host diesen konkreten Pfad in der Prüfung der Schreibzugriffe berücksichtigen. Der Medienpfad für das Archiv bleibt schreibgeschützt. Bei der Wartung müssen die Musik-Schreibzugriffe ruhen. Auf Servern mit einem zentralen SnapRAID-Wächter kann dieser den betroffenen Dienst für den Abgleich kontrolliert anhalten und anschließend in seinen vorherigen Zustand zurückversetzen. Der Host-Zeitplan läuft dabei unabhängig weiter.

Das Docker-Image ändert keine Hostrechte. Nach einer Änderung zuerst die Inventarprüfung des Wächters ausführen und einen zusätzlichen, nicht freigegebenen Pfad im Test ablehnen lassen. Anschließend die abgeschlossene Sicherung, den tatsächlichen Abgleich und den Wiederanlauf prüfen. Ein früherer fehlgeschlagener Termin bleibt im Zeitplan als historischer Eintrag sichtbar.
