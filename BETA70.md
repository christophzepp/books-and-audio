# Books & Audio 0.1.0-beta.70

## Was sich im Alltag ändert

1. **KI-Freigaben** gelten beim manuellen Aufruf ebenso wie bei der Automatik. Ein ausgeschaltetes Dienstprofil sperrt den Aufruf einschließlich der Ausweichmodelle. Bei Vererbung gelten die gewählten Aufgabenprofile auch für Zweitmeinung und Bibliothekspflege.
2. **Wartung** zeigt auf der Startseite, unter Handlungsbedarf, in der Problemliste sowie im Tages- und Wochenbericht dieselben offenen Befunde. Prognosehinweise zählen separat. Nach einem Fehler bleibt die Entwarnung bis zum passenden Beleg aus. Der Serverzeitplan hat eine eigene Statusanzeige. Ein abgelaufener Messwert steht für einen unbekannten aktuellen Zustand.
3. **E-Books und Hörbücher** erhalten beim angewandten Abgleich einen Nachweis je Zuordnung. Nur eine erfolgreiche Übertragung oder ein bestätigter unveränderter Stand kann den passenden Fall schließen. Nach einem Update können Titel bis zur nächsten bestätigten Prüfung warten.
4. **Musik** führt bei fehlendem Lidarr-Beleg direkt zur Zielprüfung. Diese liest die Importhistorie und die Zuordnung im Ziel, ohne den Auftrag erneut zu senden. Auch ein belegter Fehlschlag beendet die Ungewissheit und wird als Fehlschlag ausgewiesen. Eine bestätigte manuelle Korrektur erscheint ohne erfundenen KI-Prozentwert.
5. **Podcasts** behalten ungeklärte Zuordnungen, Gründe und verfügbare Laufzeiten in der Diagnose, auch wenn der Push-Versand aus ist. Reguläres Warten auf das Medienfenster bleibt ohne Alarm.
6. **Hörspiele** verwenden bestätigte Nummernausnahmen für die Sortierung, Kontrollansicht und Problemliste. Bei geänderter Ausgabe oder ungültigem Nachweis ist eine erneute Prüfung nötig.
7. **Server und Zustellungen** zeigen die letzten 32 Hostaufträge mit ihren Ergebnissen. Bei Katalog-, Ordner- und Konfigurationsfehlern zählt die passende Gegenprüfung. Unter **Wartung → Meldungen** ist die letzte Zustellung je Berichtskanal sichtbar. Eine neue erfolgreiche Zustellung an dasselbe Ziel kann eine Störung beenden. Die einzelnen Fehlversuche bleiben im Verlauf. Die Annahme durch den Dienst belegt keinen Empfang auf dem Telefon.
8. **Konfigurationsarchive** enthalten auch Reparaturregeln, ntfy, private Aufgaben, DAV, Tracking, LiveTV, Musiküberwachung, Importablauf, Bibliotheksprofil und Katalogregeln. In der Kontoverwaltung zeigt **Import simulieren** getrennte Vergleiche für Einstellungen, Verbindungen und lokale Freigaben. Der Vergleich schreibt keine Einstellungen zurück. Ältere Archive sind eingeschränkt vergleichbar.

## Vor dem Wechsel

- Die Anwendung verwendet die vorhandenen Zustandsverzeichnisse. Vor einer Installation die Datenbanken samt Synchronisationsständen, Schlüssel und Hostkonfiguration separat sichern. Der verschlüsselte Einstellungsvergleich ersetzt keine vollständige Sicherung. Zugangsdaten und Freigaben müssen auf einem neuen System gesondert geprüft werden.
- Im optionalen [Serverbetrieb](host_plan40/README.md) müssen für die neuen Nachweise auch die bereits eingerichteten Hostkomponenten aktualisiert werden. Der Zeitgeber verwendet [plan40.py](host_plan40/plan40.py), die Auftragsbrücke [host67.py](host67.py). Vorgehen und Freigabegrenzen stehen in [Beta 67](BETA67.md). Ein reiner Containerwechsel aktualisiert keine systemd-Komponenten.
- Der Lidarr-Nachlauf benötigt die passenden Journaleinträge beider Prüfschritte aus demselben Dienstlauf. Fehlen diese, bleibt die Ausführung unbestätigt. Das Ende der Abendvorbereitung bestätigt keinen Mediennachtlauf. Für SnapRAID, Kopia und die Medienphasen gelten jeweils eigene Belege.
- Nach dem Wechsel den aktuellen Serverzeitplan, die letzten Hostaufträge und die Berichtskanäle kontrollieren. Für den ersten echten Nachtlauf prüfen, dass nachgelieferte Belege genau die passenden offenen Fälle schließen. Ein neuerlicher Import oder eine Testnachricht ist dafür nicht erforderlich.

## Reproduzierbare lokale Prüfungen

Im Projektverzeichnis prüft `python -B versions25.py --check` das Dateiverzeichnis. Die isolierten Gegenproben laufen mit `python -B -m unittest test_music70 test_ops70 test_sync70 test_overview70`. Die Oberflächentests im Entwicklungsprojekt verwenden Node.js und jsdom. Die Testdienste, Medienbeispiele, Zugangsdaten und Zustellbelege sind simuliert.
