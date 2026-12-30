# Books & Audio 0.1.0-beta.53

## WAV-Dateien mit früheren ID3-Varianten

Die Musikprüfung erkennt auch ältere PCM-WAV-Dateien mit eingebetteten ID3-Blöcken, die bisher als ungetaggt erscheinen konnten. Sie liest die Aufnahmekennung für die Katalogsuche aus. Archivprüfung, Einzelimport, Sammelimport und die Überwachung neuer Downloads verwenden dieselben Prüfungen für solche Dateien.

Bei der Reparatur entsteht eine eigene Arbeitskopie. Das Archiv und die Downloadquelle bleiben dabei unverändert. Die Reparatur gleicht die Aufnahme-ID ab und prüft vor der Übergabe die Prüfsumme der Quelldatei, die dekodierten Audiodaten, Kanalzahl, Abtastrate, Bittiefe und Samplezahl. Bei widersprüchlichen Kennungen oder unsicherem Dateiaufbau bleibt der Titel zur Prüfung stehen. Die Reparatur rekonstruiert keine fehlenden Tondaten.

Unter **Musik** lässt sich WAV zusätzlich zu MP3 und FLAC als Importformat auswählen. Die Auswahl bisheriger Profile bleibt beim Update erhalten. Für einen erweiterten automatischen Import gelten die Freigabe des geänderten Profils, der Testimport und die Berechtigung für Reparaturen. Bereits vorhandene Titel werden durch eine KI-Empfehlung allein nicht ersetzt.

[Zur Musikerkennung und Katalogprüfung](BETA52.md)

## WAV für die Automatik freigeben

Eine bereits getestete MP3-/FLAC-Automatik kann WAV einzeln hinzunehmen. `python -m music_activation53` prüft das aktive Profil und den letzten geeigneten, von Lidarr bestätigten WAV-Import. Der Befehl zeigt die Vorschau. Erst `python -m music_activation53 --confirm REVISION` schaltet WAV für dieses Profil frei. Eine veraltete Vorschau, fehlende Rechte oder ein unvollständiger Tonvergleich verhindern die Freigabe. Die Oberfläche zeigt den freigegebenen Umfang und den zugehörigen Auftrag.

## Zusätzliche Katalogprüfung

Die Archivprüfung kann über `music_candidates53.plan` einen zweiten Lidarr-Metadatenexport einbeziehen. Sie vergleicht offizielle, vollständige Titellisten mit Kennungen, Dateinamen, KI-Hinweisen und Laufzeiten. Für alternative Veröffentlichungen muss die Aufnahme übereinstimmen. Eine MusicBrainz-Abfrage übermittelt nur öffentliche Kennungen. Fehlgeschlagene Abfragen geben keine Titel frei.

Die Vorschau für eine Katalogergänzung und ihre Bestätigung sind zwei getrennte Aufrufe von `music_candidates53.execute` unter der Importsperre. Für neue Künstler ist deren MusicBrainz-Kennung ausdrücklich zu bestätigen. Neue Alben bleiben unbeobachtet. Die Anlage löst keine Suche aus. Wenn Lidarr die Antwort verliert, muss der Katalog vor einer erneuten Übertragung geprüft werden. Der eigentliche Import prüft die aktive Ausgabe und die freie Titelposition erneut.
