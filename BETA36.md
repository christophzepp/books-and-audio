# Books & Audio · Nachtlauf und Wartung

Unter **Wartung → Nachtlauf & Vorlage** vergleicht Books & Audio zwei Dinge. Der Hostvergleich liest die wirksamen systemd-Termine und die Definition der Medienphasen. Der Aufgabenvergleich zeigt, wo der gespeicherte Entwurf von der mitgelieferten Vorlage abweicht. Ein grüner Vergleich der Definitionen allein belegt keinen erfolgreichen Lauf.

## Bestehenden Stack übernehmen

1. Vor dem Update Compose-Datei, Schlüssel und die zugehörigen Zustandsverzeichnisse gemeinsam sichern. Die bisherigen Volumes, Netzwerke, Freigaben und Zugriffsrechte weiterverwenden. Der Versionswechsel legt keine neuen Aufgaben in einem vorhandenen Zeitplan an.
2. Unter **Nachtlauf & Vorlage** die Zeitgrenzen und die Liste der 28 Aufgaben durchsehen. Die Übernahme ist im Vergleichsmodus möglich. Eine bestehende Aufgabe bleibt erhalten, solange ihr Ersetzen nicht ausdrücklich ausgewählt wird. Die Vorlage übernimmt die globalen Zeitgrenzen und erhöht eine niedrigere Platzreserve auf 200 GiB. Eigene Aufgaben, höhere Platzreserve, Pause, Zeitzone, Prüftakt, Benachrichtigungen und Schutztermine bleiben erhalten. Es gibt eine Rückkehr zum vorigen, dann pausierten Stand.
3. Unter **Aufgaben** Dauer, Zeitfenster, Wochentage, Abhängigkeiten, Priorität und Ressourcen bearbeiten. Die Ansicht zeigt die Grenzen des jeweiligen Originalmoduls an. Pro Aufgabe ist die dafür nötige Hostvorlage einsehbar. Änderungen an Freigaben müssen auf dem Host geprüft werden.
4. Unter **Zeiten & Vorschau** den Prüftakt, die Zeitgrenzen und die erwarteten Termine für Sicherung und Speicherwartung festlegen. Diese Angaben ändern die Vorschau und den Sollvergleich. Maßgeblich für die tatsächlich geschützten Vorgänge bleiben die Hosttimer, Sperren und Ressourcenbelege.
5. Unter **Vergleich & Laufbericht** tatsächliche Startentscheidungen prüfen. Für eine Übergabe muss jede aktivierte Aufgabe mit der aktuellen Planung mindestens einmal nachweislich übereinstimmend gestartet sein. Abweichungen, offene Aufträge oder fehlende Belege sperren die Übernahme. Ein angebrochener Vergleich darf nach Klärung pausiert und neu begonnen werden.

## Standardablauf in Berliner Ortszeit

| Termin | Aufgabe und Bedingung |
| --- | --- |
| 19:45 bis 21:45 | NeutArr-Abendsuche mit Lidarr-Abgleich, Speicherreserve und Prüfung offener Aufträge |
| 22:00 | Unabhängige NeutArr-Übergabe ohne neue Suche. Danach beginnt die Hauptkette. |
| 22:00 bis 00:00 | Normales Importfenster. Tdarr nimmt bis 23:15 an, codiert längstens bis 23:50 und schließt bis Mitternacht ab. |
| 01:30 | Separater Kopia-Timer. Ein verpasster Timerstart kann nachgeholt werden. |
| bis 02:30 | Ende intensiver Jellyfin-Arbeiten. Aktive Wiedergabe blockiert konkurrierende Aufgaben. |
| bis 03:00 | NeutArr-Nachsuche nur bei freier Umgebung und bereits zum Medienabschluss nachgewiesener Sicherung derselben Nacht |
| 03:15 / 03:30 | Letzte reguläre Vergabe und Ende der Medienarbeit. Engere Annahmegrenzen und Reserven je Phase gelten zusätzlich. |
| 04:00 | SnapRAID-Vorprüfung, bei Bedarf Abgleich und gegebenenfalls Teil- oder Vollprüfung |
| 04:15 bis 06:45 | Elf Prüfzeitpunkte im Viertelstundentakt für noch offene Speicherwartung. Die Frist endet um 07:00. |

Das voreingestellte Nachholen hat höchstens acht Versuche. Bei parallel geänderten Dateien sind davon höchstens zwei mit mindestens 30 Minuten Abstand vorgesehen. Die Vorlage erwartet eine wöchentliche Teilprüfung am Sonntag und erlaubt einen einmaligen, datierten Volltest als abweichenden Solltermin. Ein vergangener Volltest wird nicht als wiederkehrende Aufgabe übernommen.

Die weiteren fünf Takte gelten für Koillection nach Abschluss einer Prüfung, den Speicherwächter zur vollen Minute, die Dienstmeldungen und die Kernel- und Kopia-Berichte. Auch hier gehören Änderungen am tatsächlichen Timer zum Host.

## 25 Phasen der Medienkette

| Reihenfolge | Inhalt |
| --- | --- |
| 1–3 | TubeArchivist-Metadaten und Vorschaubilder, danach Tdarr mit Leerlaufprüfung auch nach Annahmeschluss |
| 4–9 | Sonarr, Sportarr, Radarr, zwei getrennte Whisparr-Instanzen und Lidarr |
| 10 | Optionaler Autopulse-Zähler und Aktualisierung der Jellyfin-Bibliothek |
| 11–16 | Bazarr-Gesundheit, Film- und Serienscans, zwei Suchen nach fehlenden Untertiteln, Verbesserungen bei verfügbaren Anbietern |
| 17–20 | Jellyfin-Intros, Kapitelbilder, Trickplay und Mediensegmente |
| 21–25 | Readarr, BookOrbit-Hörbücher und -Bücher, Bookshelf und Chaptarr |

Die sieben Nächte zeigen früheste Starts und den jeweils verbleibenden Startspielraum. Die Aufgaben laufen gemäß ihren Abhängigkeiten. Die Höchstdauer einer Aufgabe ist von ihrer Mindestreserve für die Annahme getrennt. Nur ausdrücklich nachgewiesene sichere Rückstellungen geben Nachfolger frei. Bei einem unbekannten Ausgang ist die Kette gesperrt. Es gibt keinen erneuten Start allein wegen einer fehlenden Antwort.

## Zwei Formen der Hostanbindung

**Nur lesen.** Für eine vorhandene [ntfy-Beobachtung](host_ntfy35/README.md) kann der reine Benutzerprozess `observer36.py` mit `night_host36.py` und dem Schalter `"night36": true` den statischen Hostvergleich liefern. Er kann weder Aufgaben ausführen noch die Zeitsteuerung übernehmen. Ohne Leserechte bleiben geschützte Werte ungeprüft. Eine manuelle Bestandsaufnahme ist mit `python3 -ISB night_host36.py` möglich. Der Helfer liest die effektiven Units und wertet die deklarierte Phasenliste als Daten aus. Er führt den Nachtlauf dafür nicht aus.

**Ausführung nach Freigabe.** Die [Hostbrücke](HOST22.md) kann die neuen Aufgabentypen einzeln bedienen. Sie benötigt die jeweiligen Originalmodule in `/usr/local/lib/media-nightly`, ihre eigenen Zugänge und die vorhandenen Schutzmechanismen. Ein normaler Container benötigt dafür keinen Docker-Socket. Die Brücke unterstützt pro Hostprofil die Option `"night36": true`. Für den nativen Bericht gelten `night_report` mit `/var/lib/media-nightly/active.json` und `backup_receipt` mit `/var/lib/stacks-backup/last-success.json`. Die drei Schutz-Units im Beispiel sind `stacks-backup.service`, `snapraid-guard.service` und `storage-maintenance-retry.service`. Die Leseprobe darf die vom laufenden Altsystem exklusiv gehaltene Mediensperre nicht selbst anfordern. Der Adapter nimmt die native Mediensperre für die tatsächliche Ausführung.

`python3 night36.py --templates` gibt die Freigabevorschläge der Standardvorlage aus. Eigene Änderungen erfordern die passende Anzeige aus der GUI. Die Ausgabe enthält keine Eigentümerfreigabe. Konkrete Ziele, Fristen, Ressourcen, Hilfsprogramme und native Versionskompatibilität lokal prüfen. Aufträge verwenden eine feste Schnittstelle mit der Kennung `media36`. Die Eingaben aus der GUI werden nicht als Shellbefehle ausgeführt. Änderungen an den Vorgaben der Originaldienste sind außerhalb der unterstützten Grenzen gesperrt. Für Tdarr muss die Controller-Konfiguration mindestens so streng wie die genehmigte Vorlage sein.

**Optionaler Nachweis für NeutArr.** Manche Originalversionen protokollieren einen erfolgreichen Übergabeschritt ohne Zeitpunkt. Eine Freigabe durch Schätzen aus benachbarten Phasen ist ausgeschlossen. Für kompatible Originalinstallationen kann die Administration nach Prüfung im regulären systemd-Dienst den einzelnen Start über `/usr/bin/python3 -ISB /usr/local/lib/books-audio/host_watch36.py` führen und zusätzlich `"watch36": true` im Hostprofil setzen. Dabei ursprüngliche Bedingungen, Sperren und Dienstgrenzen erhalten. Der Beobachter ruft den Originalablauf genau einmal auf, erfasst dessen tatsächliche Zeitpunkte und bindet sie an Originalantworten bzw. die Laufkennung. Eigene Wiederaufnahmen und manuelle Sonderaufrufe laufen weiter über den ursprünglichen Einstieg. Zum Zurücknehmen den ursprünglichen Start wiederherstellen und die Option entfernen. Keinen weiteren Timer anlegen.

Kopia, SnapRAID, Speicherwartung, Wiederanlauf und die Koillection-Freigabe bleiben externe Sicherheitsfunktionen. Der Vergleich vermittelt keine Rechte, sie zu stoppen, neu zu konfigurieren oder ihre Sperren zu übergehen. Die geprüften Zustände, die tatsächlich bestätigten Starts und die Vergleichsergebnisse sind getrennt zu bewerten.
