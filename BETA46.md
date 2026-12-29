# Musikimporte mit lokaler Prüfung und KI-Unterstützung

Der Funktionsstand 46 ist Teil des gemeinsamen Updates. Er ergänzt die [Ordnerwächter und Testimporte](BETA45.md). Bisherige Freigaben bleiben beim Update erhalten. Die erweiterte Prüfung beginnt nach deiner Bestätigung.

## Einrichten

1. Prüfe unter **Musik** zuerst die Verbindung zu Lidarr, die Downloadprofile, die aktivierten Dateiformate und die [Eingangsordner](BETA45.md). Aktiviere die Automatik nur für die gewünschten Eingänge. Ein Wächter im Beobachtungsmodus meldet weiterhin nur die Inventur.
2. Aktiviere unter **Erkennung und Reparatur** die gewünschten Verfahren. Für Korrekturen an MP3-Metadaten muss auch das Ergänzen von Tags im Musikprofil erlaubt sein.
3. Wähle in **KI** für die Musikzuordnung Anbieter und Modell. Eine eigene Einstellung für Lidarr hat Vorrang. Prüfe das Modell und bestätige die zulässigen Datenarten. Die Pipeline benötigt Metadaten. Für Fehlerkategorie und Trefferzahlen kann zusätzlich die Diagnose freigegeben werden. Schalte für diese Aufgabe keine zusätzlichen Werkzeuge ein. Die zweite Meinung erfordert ein anderes, ebenfalls geprüftes und freigegebenes Modell.
4. Lege in **KI** die Preisangaben und gewünschten Tages- und Monatsgrenzen fest. Beachte zusätzlich das Tageslimit des einzelnen Anbieters. Abgerechnet wird nach UTC. Die Anzeige trennt gemeldete Anbieterbeträge, anhand der Tokenzahlen berechnete Beträge, Reservierungen und unbekannte Preise. Die vollständige Übersicht umfasst auch Ersatzmodelle und Fehlversuche.
5. Öffne **Musik → Musik automatisch prüfen und zuordnen → Prüfregeln und Verlauf laden**. Aktiviere die gewünschten Verfahren, setze die erste Wiedervorlage auf 300 bis 604.800 Sekunden und bestätige die Rechte für das aktuelle Musikprofil. Der Vorschlag von 21.600 Sekunden entspricht sechs Stunden. Nach einer Änderung des Musikprofils oder der Eingänge die Rechte neu prüfen und bestätigen.

| Recht | Wirkung |
| --- | --- |
| Reparatur | Bekannte Defekte auf unabhängigen Arbeitskopien korrigieren. |
| Namenskorrektur | Albumtitel und Künstlerangabe auf MP3-Kopien angleichen, wenn drei MusicBrainz-Kennungen und die übrigen Trackdaten die Ausgabe belegen. Das Benennungsschema der Bibliothek bleibt in Lidarr. |
| Import | Ordnerwächtern und der regulären Lidarr-Automatik die Übernahme im Medienfenster erlauben. Die bestehenden Erstimport- und Zielprüfungen bleiben erforderlich. |
| Album hinzufügen | Vollständige, eindeutig belegte offizielle Alben, EPs und Singles bereits überwachter Künstler überwacht in Lidarr anlegen. Es wird keine Suchaktion gestartet. |

Die gespeicherten Rechte gelten auch bei ausgeschalteter Neubewertung. Für Löschfreigaben, Rücknahme und Sicherungen gibt es **Papierkorb und Wiederherstellung**. Die Analyse löscht keine Quelldateien. Der [Archivlauf](BETA44.md) behält seine eigenen Freigaben.

## Ablauf und Grenzen

- Neue Musik aus einem eigenen Unterordner, der SABnzbd-Musikkategorie oder einem bestätigten Tidarr-Musikauftrag muss zwei stabile Inventuren bestehen. Für Tidarr gelten die Buchreservierungen weiter. Aktive Downloads, verlinkte oder ausgeschlossene Dateien und der Papierkorb bleiben geschützt.
- Die Prüfung vergleicht die vollständige Tonspur einer separaten Kopie mit den vorhandenen Belegen. Ein lokaler Chromaprint-Vergleich arbeitet mit bis zu 45 Sekunden. Sehr kurze oder gleichförmige Ausschnitte können dafür ungeeignet sein. Identische Ausschnitte, identisches PCM und belegte Zielpositionen werden getrennt ausgewertet. Ähnlichkeit allein kann weder eine Übernahme noch eine Löschung freigeben.
- Bei unklarer Zuordnung sucht die Anwendung im Lidarr-Bestand passende aktive Ausgaben. Bei eingeschalteter Katalogprüfung kann Lidarr außerdem nach einem fehlenden Album gefragt werden. Vor der Neuanlage müssen unter anderem die vollständige Trackzahl, fortlaufende Positionen, übereinstimmende Ausgabenkennung, eindeutige Track- und Aufnahme-IDs, freigegebene Profile und fehlende Ausschlüsse feststehen. Eine unklare Antwort auf die Neuanlage führt zu keiner automatischen zweiten Anlage. Nach bestätigter Anlage werden die Trackdaten beim nächsten Prüflauf erneut aus Lidarr gelesen.
- Die KI bewertet ungeklärte Fälle mit den freigegebenen Metadaten. Audio, lokale Pfade und interne Kennungen gehen nicht an das Modell. Die Antwort muss sich auf angebotene Kandidaten beziehen. Im Automatikmodus kann eine eindeutige Empfehlung ab 95 Prozent die nächste Lidarr-Vorschau auf einen Künstler eingrenzen. Bei vorgeschriebener zweiter Meinung müssen beide Modelle zustimmen. Alle Prüfungen von Ausgabe, Position, Sperren, Qualität und Ziel bleiben erforderlich. Bei fehlender Freigabe, Anbieterausfall oder erreichtem Budget bleiben eindeutige lokale Prüfungen verfügbar.
- Fehlgeschlagene reguläre Lidarr-Importe werden im Medienfenster erneut betrachtet. Nur vollständig belegte, abgeschlossene Aufträge können in die reguläre Vorprüfung zurückkehren. Isolierte Dateien, nicht abgeschlossene Übertragungen und Aufträge mit unklarem Versandstatus werden dabei nicht erneut versendet.
- Wiederholte Fehler verlängern den Abstand bis höchstens sieben Tage. Die Wartezeit beginnt pro Paket. Es gibt keine globale 15-Minuten-Grenze für die Sammlung. Unveränderte Eingänge verwenden vorhandene Fingerabdrücke und den KI-Antwortcache. Ein geändertes Modell, andere Freigaben oder ein anderer Eingabestand lösen eine neue Bewertung aus.

## Manuell eingreifen

Im Verlauf erscheinen betroffene Quellen, Veröffentlichungen und Fehlerarten. **Erneute Prüfung vormerken** plant eine neue Prüfung im zulässigen Zeitfenster. **Ausgabe immer manuell prüfen** hält passende Fälle derselben Quelle zurück. **Bevorzugen** speichert eine vorliegende eindeutige Katalogausgabe für die erneute Vorschau. Die Regel ist an Quelle, Künstler, Album, MusicBrainz-Ausgabe und Profil gebunden. Unter **Gespeicherte Entscheidungen** kann sie wieder entfernt werden.

Ein Ordnerimport gilt erst nach bestätigter Lidarr-Historie, Zielbelegung und Vergleich der Tonspur als abgeschlossen. Scheitert anschließend nur die Speicherung eines lokalen Belegs, wird dieser getrennt nachgeholt. Die Übertragung an Lidarr wird dabei nicht wiederholt.

## Lokale Prüfung

Die Tests verwenden erzeugte Prüftöne, simulierte Dienstantworten und temporäre Verzeichnisse. Sie benötigen keine echten Zugangsdaten, Medienbestände oder externen KI-Aufrufe.

```sh
python -m unittest test_music_pipeline46 test_music_watch45 test_music_watch_sources45
node test_music_pipeline46_ui.cjs
```
