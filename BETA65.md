# Books & Audio 0.1.0-beta.65

## Nachtlauf

Unter **Wartung → Nachtlauf → Laufzeit und Abhängigkeiten** zeigt das verwaltete Hostprofil den erwarteten Abschluss, die verbleibende Zeit und gefährdete Schritte. Die Prognose umfasst die 25 Medienphasen zwischen 22 Uhr und 03:30 Uhr Berliner Zeit. NeutArr am Abend und die Nachsuche nach Kopia haben eigene Zeitfenster. Sie erscheinen separat.

- Die Prognose nutzt pro Aufgabe die Dauer, die bei 80 Prozent der gemessenen Ausführungen ausgereicht hat. Ohne bestätigte Messung gilt die Obergrenze. Die Prognose kann dann deutlich zu spät ausfallen. Wartezeiten durch Wiedergabe oder Wartung bleiben ungewiss.
- Ab drei bestätigten Messungen wächst die Startreserve bei Bedarf auf die gemessene Dauer zuzüglich 20 Prozent und einer Minute. Das bestehende Mindestfenster bleibt erhalten. Der Jellyfin-Bibliotheksscan erhält zunächst mindestens eine Stunde, soweit die bisherigen Grenzen das zulassen. Bei weiterem Fortschritt kann er seine Zeit schrittweise bis zur alten Höchstgrenze von 90 Minuten verlängern.
- **Ergebnisse** unterscheidet bestätigte Aufträge, Rückstellungen, Abbrüche und offene Belege. Ein erfolgreicher Dienstaufruf allein genügt nicht. Bei einer Störung nennt die Ansicht die aus den Belegen erkennbare Ursache und eine passende Prüfung. Fehlen eindeutige Hinweise, bleibt die Ursache offen.
- **Abhängigkeiten bearbeiten** verbindet eine Voraussetzung mit einer späteren Aufgabe. Wähle beide Schritte der Reihe nach aus und speichere die Verbindung. Der Pfeil bedeutet, dass der zweite Schritt einen bestätigten Erfolg des ersten verlangt. Ein Klick auf die Verbindung entfernt sie aus dem Entwurf. Die Änderungen gelten beim nächsten Hauptlauf. Geschützte Termine, native Prüfungen und die Leerlaufkontrolle von Tdarr bleiben verbindlich.
- Vor der ersten Übergabe prüft der Ablauf Sicherung, Speicherwartung und Sperren erneut. Ein vorübergehendes Hindernis darf innerhalb des zulässigen Fensters bis zu 40 weitere Prüfungen im Abstand von 15 Sekunden auslösen. Wartet Lidarr nachweislich noch vor der ersten Übergabe auf eine externe Suche, darf die Prüfung nach 30 Sekunden einmal wiederholt werden. Die bisherige Frist bleibt bestehen. Bereits übermittelte oder unklare Aufträge werden nicht automatisch wiederholt.

## Installation

Die neue Ansicht benötigt den [aktualisierten Hostablauf](host_plan40/README.md#nachtlauf-ab-beta-65) mit `BA40_PLAN=host`. Bei einem älteren Host bleiben seine bisherigen Funktionen verfügbar. Die neue Ansicht meldet die fehlende Rückmeldung. Für den Parallelvergleich gilt weiterhin der vorhandene Aufgabenplan.
