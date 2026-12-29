# Books & Audio 0.1.0-beta.43

Das Docker-Image `ghcr.io/christophzepp/books-and-audio:0.1.0-beta.43` unterstützt Linux auf AMD64 und ARM64. Dockge kann den Hauptdienst über das Tag `beta` aktualisieren. Vor dem Wechsel Konfiguration, Schlüssel und Zustand gemeinsam sichern. Die bisherigen Volumes bleiben erhalten.

## Musik aus dem Downloadordner

Unter **Musik → Musik aus dem Downloadordner** lassen sich Sammelordner, Schreibvarianten, lokale Tonproben und Reparaturen einzeln steuern. Der letzte Bericht trennt vorgemerkte Titel von bestätigten Importen. Das Speichern der Optionen löst keinen Import aus.

- Books & Audio gruppiert zusammengehörige Dateien nach Album und gleicht Titel, Position, Laufzeit, Kennungen und die in Lidarr gewählte Ausgabe ab. Ein Wechsel der Ausgabe bleibt eine manuelle Entscheidung.
- Lokale Chromaprint-Proben von bis zu 45 Sekunden können auf widersprüchliche Zuordnungen hinweisen. Weder die Proben noch die Audiodateien gehen an einen externen Erkennungsdienst.
- Auf einer unabhängigen Arbeitskopie kann der Dienst belegbare FLAC-Füllblockfehler, eine fehlende FLAC-Prüfsumme und bestimmte redundante MP3-Nachspann-Tags korrigieren. Er prüft Ton und Metadaten erneut. Widersprüche bleiben gesperrt. Die Reparaturfunktion gilt auch für neue Lidarr-Importe.
- Für mehrdeutige Albumgruppen mit einem konkreten Katalogeintrag verwendet der optionale KI-Vergleich das für Lidarr freigegebene Profil der Aufgabe `music.match`. Anbieter, URL, Modell, API-Schlüssel, erlaubte Daten und Budget gelten auch hier. Die KI erhält begrenzte Metadaten. Ihre Vorschläge erteilen keine Schreibfreigabe.
- Es gibt keine 15-Minuten-Grenze für die Gesamtanalyse. Der Musikprozess meldet Fortschritt bei der Verarbeitung. Einzelaufrufe, Sicherheitsnachweise und Wartungsfenster bleiben begrenzt. Ein fehlender oder abgelaufener Warteschlangennachweis stoppt die betroffene Freigabe.

## Bestandslauf im Docker-Image

Der Bestandslauf ist ein Betreiberauftrag. Für die eigenen Downloadpfade muss der Host regelmäßig eine vollständige, schreibgeschützt eingehängte Warteschlangenübersicht liefern. Dazu gehören die Erfassungszeit `checked`, `complete`, die zugelassenen Ordnernamen `scope`, belegte Ordner `folders` und aktive Lidarr-Album-IDs `albums`. Nur tatsächlich geprüfte und freigegebene Eingänge in den Umfang aufnehmen. Die Mediendateien bleiben lesend eingebunden. Für Protokolle und Arbeitskopien separate private Pfade auf der SSD verwenden.

1. `music_catalog43.py --source … --out …` exportiert die benötigten Katalogfelder aus einer lesbaren Lidarr-Datenbank in eine neue SQLite-Datei. Der Export enthält keine Zugangskonfiguration.
2. `music_orphans40.py scan --expanded` erstellt die Bestandsliste. `music_batch43.py select` prüft die Liste mit ihrem SHA-256-Wert, vergleicht lokale Tonproben und erstellt Auswahl, Entscheidungsprotokoll und Zusammenfassung. Die Fingerabdruckdatenbank lässt sich für unveränderte Dateien wiederverwenden.
3. `music_advice43.py --manifest … --proof … --guard … --catalog … --out … --all` prüft die passenden Gruppen derselben Bestandsliste. Zum Fortsetzen dieselbe Liste und dasselbe private Ergebnisprotokoll angeben. Ohne `--all` gilt ein begrenztes Aufrufkontingent. Die Freigaben und Kostenlimits gelten immer.
4. `music_orphan_apply40.py` verarbeitet die Prüfsumme der **Auswahl**. Nach `preview` folgen `trial --confirm` und erst nach Zielbestätigung `import --confirm`. Bei unklarer Rückmeldung mit `reconcile --confirm` nachprüfen. Der Import ergänzt ausschließlich freie Positionen. Er legt keine Künstler an und löst keine Suche aus. Die erweiterte Auswahl ist für Löschaufträge gesperrt.
5. `music_batch43.py report` führt die Auswahl und das Entscheidungsprotokoll mit tatsächlichen Importbelegen zusammen. Für die KI-Übersicht zusätzlich `--advice` und `--advice-proof` angeben. Nur Titel mit bestätigter Zieldatei, Aufnahmezuordnung und Tonvergleich werden gezählt.

Für jeden Schritt zeigt `python <Programmdatei> --help` die Pfadparameter. Die vollständige Bestandsliste und das KI-Protokoll enthalten private Metadaten und gehören außerhalb des Webverzeichnisses und der Downloads.

## Nachtrag zum Quellpaket

Das zusätzliche Archiv `Books-Audio-0.1.0-beta.43-Nachtrag.zip` enthält zwei nach dem ersten Image geprüfte Erweiterungen. Das ursprüngliche Image und der Release-Tag bleiben unverändert.

- Auf einer isolierten FLAC-Arbeitskopie kann der Import einen vorangestellten Bildblock unmittelbar hinter STREAMINFO verschieben. Beide Blöcke bleiben bytegleich. Die unabhängige FLAC-Prüfung, der Tonvergleich und die Lidarr-Vorschau bleiben Pflicht.
- `music_advice43.py --all --openai-only` verlangt ein geprüftes, für Metadaten freigegebenes OpenAI-Profil am offiziellen Endpunkt. Bei einem Proxy, zusätzlichen Datenfeldern, einem zweiten Modell oder einer Ausweichroute stoppt der Vergleich vor der Übertragung. Beim Anbieterwechsel eine neue Berichtsdatei verwenden. Das bisherige Protokoll bleibt als Nachweis erhalten.

Für die KI-Prüfung das Modell in der Aufgabe für den Lidarr-Ausgabenvergleich wählen und testen. Den Projektschlüssel nur über die geschützte Verbindungsverwaltung hinterlegen. Die KI erhält eine begrenzte Auswahl an Titelangaben und Laufzeiten. Lokale Dateipfade, Audiodateien und Zugänge bleiben außerhalb der Modellanfrage.

## Zweiter Nachtrag für GPT-6

Das Quellpaket `Books-Audio-0.1.0-beta.43-Nachtrag-2.zip` umfasst beide Nachträge. Für GPT-6 überlässt Books & Audio die Temperatur dem Modell. Das gilt auch beim Verbindungstest. Im ursprünglichen Docker-Image unterstützt der Aufruf der Musikaufgaben GPT-6.3 Astra mit der Temperatur 1. Die separate Testschaltfläche dieses Images verwendet einen anderen Vorgabewert und kann daher HTTP 400 melden.
