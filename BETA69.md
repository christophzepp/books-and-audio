# Books & Audio · Beta 69

## Erster Durchlauf

1. Öffne **Probleme und Reparaturen → Prüfregeln und Berechtigungen**. Wähle für **Nachtlauf** und **Musik, Bücher und Podcasts** zunächst **Beobachten**. Beide Quellen sind beim Update aus. Sie lesen die gespeicherten Zustände. Die Video- und Katalogprüfung behält ihr Medienfenster.
2. Unter **KI → Funktionsprüfung** siehst du die 55 Aufgaben. Prüfe je Aufgabe die Verbindung und das Modell, die erlaubten Datenarten und die Ersatzmodelle. Ein Bereichsstandard kann die Modellauswahl vorgeben. Die 15 neuen Aufgaben beginnen ohne Datenfreigabe. Für die Fallanalyse muss die Datenart „Diagnose, Hinweise und Status“ sowohl am Profil als auch an der Aufgabe freigegeben sein. Titel, Künstler und Reihen werden nur bei zusätzlicher Freigabe für Metadaten übermittelt.
3. **Prüfen → Funktionstest vorbereiten** zeigt ein erfundenes Beispiel und die vorgesehenen Ziele. Erst **Funktionstest jetzt ausführen** fragt die freigegebenen Anbieter an. Das kann Kosten verursachen. Das Ergebnis wird getrennt von tatsächlichen Anfragen geführt. Ein erfolgreicher Modelltest belegt weder die Erreichbarkeit von Lidarr noch den Abschluss einer Sicherung.
4. Wähle in den Prüfregeln **KI-Bewertung → Auf Anfrage** für einzelne Bewertungen. Mit **Automatisch** werden offene Befunde der aktiven Bereiche innerhalb der eingestellten Auftragsgrenze bewertet, auch im Modus „Beobachten“. **Aus** und **Keine neue Anfrage** lösen keine neue Fallbewertung aus. Die ohnehin eingerichteten Import- und Synchronisationsregeln gelten unabhängig davon.

## Welche Daten die Aufgaben verbinden

| Bereich | Eingang und Prüfung | Ergebnis |
| --- | --- | --- |
| Video | Dateigröße, erkannte Spuren, Laufzeit, Dekodierung, Fehlerklasse | Getrennte Aufgaben für Prüfung, Containerreparatur und Ersatz. Der Austausch erfordert die bisherigen Rechte, eine eindeutige Quelle und die Zielprüfung. |
| Katalog | Arr-Dienst, Jellyfin, NFO, führender Katalog und Sprachen | Eigene Diagnose für Untertitel. Eine angenommene Anforderung wartet auf den tatsächlichen Katalogbeleg. |
| Musik | Importfälle, Qualitätsmessung, bestätigte Einzelkorrekturen und vorhandene Fingerabdrücke | Die Einzelvorschau zeigt Modell, Konfidenz, Cache und akustische Treffer, soweit sie vorliegen. Eine Audioauffälligkeit allein belegt keinen Defekt. |
| Hörspiele | Staffel, Ausgabe, Katalognummer, Folgennummer im Titel und Ordner, Dateibestand | Ähnliche Hinweise werden gruppiert. Unter **Hörspiele & Kataloge → Folgen und Lücken** lässt sich ein einzelner aktueller Hinweis mit KI prüfen. |
| Bücher und Podcasts | Gespeicherte Abgleichberichte, Katalogwachstum, Konfliktklasse, beteiligte Dienste und Zustellbelege | Die Diagnose erteilt keine Kontofreigaben und schreibt keine Hör- oder Lesestände. |
| Nachtlauf und Server | Aktiver Zeitplan, belegte Phasen, Reserven, SnapRAID, Kopia, Docker, ntfy und Dienstüberwachung | Auftrag, Annahme und bestätigter Abschluss bleiben unterscheidbar. Nicht verfügbare Hostdaten bleiben offen. |

## Von der Meldung zum Ergebnis

**Probleme und Reparaturen** zeigt je Fall Aufgabe, Messwerte, bisherige Entscheidungen und die letzte Ausführung. **KI-Aufgabe öffnen** führt zur passenden Einstellung. Eine Diagnose bekommt nur die ausgewählten Datenarten. Interne Schlüssel, Pfade, Rohprotokolle, Prüfsummen und akustische Rohdaten gehören nicht zum Modellauftrag. Die lokale Cache-Zuordnung berücksichtigt Fall, Belege und Regelstand. Bei einer zwischenzeitlichen Änderung verwirft die Übersicht die verspätete Antwort.

Vorübergehende Fehler erlauben in der Automatik höchstens zwei Wiederholungen, frühestens nach fünf und zehn weiteren Minuten, jeweils bei einer fälligen Prüfung. Fehlende Freigaben lassen sich nach der Korrektur über **KI-Bewertung anfordern** erneut prüfen. Ein erneuter KI-Versuch wiederholt keine Reparatur.

Reparaturen folgen weiterhin den Regeln des jeweiligen Moduls. Im automatischen Modus kann eine unabhängig freigegebene Maßnahme auch bei ausgefallener KI anlaufen. Bei einem Abbruch mit offenem Ausgang muss der Zielzustand vor einer Wiederholung geprüft werden. **Ergebnis mit KI prüfen** vergleicht den Befund mit der Rückmeldung. Für eine ausgeführte und bestätigte Korrektur kannst du einen Hinweis für ähnliche Fälle speichern. Unter **Bestätigte Korrekturen** lässt sich dieser Hinweis wieder entfernen. Er ändert keine Berechtigungen.

## Betrieb und Kosten

Im aktiven Wartungsplan sind eine Planprüfung und eine Auswertung der letzten 24 Stunden verfügbar. Bei automatischer Bewertung und aktivierter Nachtprüfung läuft die Tagesauswertung frühestens zur konfigurierten Tagesberichtszeit, einmal je lokalem Datum. Sie erzeugt keine zusätzliche ntfy-Meldung. Die tatsächlichen Abschlussbelege, die Medienfreigabe und die Sperren für Backup und SnapRAID bleiben maßgeblich. Eine fehlende Hostbrücke kann die Software nicht durch eine Prognose ersetzen.

Unter **KI → Verbrauch und Fehler** werden gemeldete Beträge, Schätzungen anhand deiner Tarife, Reservierungen, fehlende Preise, Fehler, Cachetreffer und geschätzte Ersparnisse getrennt. Tages- und Monatsgrenzen beziehen sich auf UTC. Eine Null als Budget schaltet diese Grenze aus. Verwende für Tarife und Anbieterbeträge dieselbe Währung. Fehlen bei einem aktiven Limit die nötigen externen Preise, kann der Aufruf gesperrt werden. Eine Schätzung ersetzt keine Anbieterrechnung.
