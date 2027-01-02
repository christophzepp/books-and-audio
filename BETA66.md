# Books & Audio · Beta 66

## Fehlgeschlagene Musikimporte

Unter **Musik → Eingänge und Fehlimporte** den betroffenen Auftrag öffnen und **Aufnahmen einzeln prüfen und übernehmen → Erneut analysieren** wählen. Die Vorschau zeigt je Titel das Ziel, die Laufzeitabweichung und den Prüfstatus. Eine bestätigte Übernahme kopiert ausschließlich die als bereit markierten Titel dieses Auftrags. Die Quelle bleibt erhalten. Bei einem offenen Versand erst den Zielbeleg prüfen.

Die Freigabe gilt einmalig für 30 Minuten. Ändern sich Auftrag, Dateien, Importprofil, Korrekturen oder Katalogzuordnung, ist eine neue Analyse erforderlich. Die Schutzprüfungen der [Einzelübernahme](BETA60.md) gelten weiter, einschließlich bestätigter Automatik und Schreibrechten für Import und Tags. Eine Tagesprüfung erfordert die separate Auswahl und einen bestätigten Leerlauf. Gesperrte, zurückgestellte oder bereits übermittelte Aufträge bleiben gesperrt.

**Erkennung korrigieren** speichert Künstler und Titel für genau die analysierte Datei anhand ihrer Datei- und Tonspurprüfsummen. Eine bestätigte Aliasregel gilt dagegen für den Künstler. Die nächste Prüfung berücksichtigt die Einträge auch bei ausgeschalteter KI. Konflikte mit vorhandenen Aufnahme-IDs, Versionsangaben und Ausschlussregeln bleiben gesperrt. Einzelkorrekturen lassen sich im Musikbereich entfernen, Künstleraliase unter **Musikerkennung** bearbeiten.

## Bibliotheken und Audioqualität

Die aktivierte Bibliothekspflege meldet Änderungen seit dem letzten bestätigten Dateistand. Nach einer Änderung der Dateisignatur prüft der nächste Wartungslauf die Datei erneut und meldet eine abweichende Prüfsumme. Eine unveränderte Tonspur wird separat ausgewiesen. Die Änderung lässt sich damit keinem bestimmten Programm zuordnen. In den Nachweisen lässt sich eine einzelne Datei auch gezielt für den nächsten Lauf vormerken.

Bei der Dekodierung von FLAC und MP3 ab 18 Sekunden und 44,1–96 kHz wertet die Prüfung bis zu zwölf kurze Klangproben des ersten Kanals aus. Eine wiederkehrende scharfe Frequenzgrenze in FLAC oder hochbitratigem MP3 ist ein Hinweis auf mögliche Hochkonvertierung. Auch gefilterte Originale können diesen Befund auslösen. Bereits zwischengespeicherte Dateien werden erst bei einer Änderung oder gezielten Nachprüfung neu ausgewertet.

Die Dublettenansicht zeigt Aufnahme-ID, Laufzeitdifferenz, Hinweise auf andere Fassungen oder Dynamik sowie technische Qualität. Nur vollständig identische dekodierte Tonspuren mit passenden Streamdaten gelten als identisch. Bei Verdacht auf Hochkonvertierung oder unterschiedliche Masterings entfällt die Qualitätsempfehlung. Diese Befunde lösen weder Austausch noch Löschung aus.

## Hörspiele und Podcasts

**Hörspiele → Folgen und Lücken** vergleicht den letzten Listenarr-Bestand nach Reihe, Staffel und Ausgabe. Die Ansicht zeigt interne Nummernlücken, doppelt belegte Nummern, Widersprüche zwischen Katalog, Titel und Ordner sowie Einträge ohne Dateien. Bereiche werden zusammenhängend gezählt. Die Prüfung ändert keine Nummern und startet keine Downloads.

Die Podcastansicht wertet den aktuellen Versionsnachweis des Hosts aus. Laut [BookOrbit](https://bookorbit.app/podcasts/set-up) sind Podcasts ab Server 4.0.0 verfügbar. [BookOrbit weist auf eine instabile API für Drittanbieter hin](https://github.com/bookorbit/bookorbit). Version 3.x unterstützt den Teilnehmer nicht. Auch ein Versionswechsel allein bestätigt keine Schnittstelle für Folgen und Hörstände. Der Podcast-Abgleich mit BookOrbit bleibt deaktiviert. Der bestehende Bücherabgleich bleibt unverändert.
