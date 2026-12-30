# Books & Audio 0.1.0-beta.53

## WAV-Dateien mit früheren ID3-Varianten

Die Musikprüfung erkennt auch ältere PCM-WAV-Dateien mit eingebetteten ID3-Blöcken, die bisher als ungetaggt erscheinen konnten. Sie liest die Aufnahmekennung für die Katalogsuche aus. Archivprüfung, Einzelimport, Sammelimport und die Überwachung neuer Downloads verwenden dieselben Prüfungen für solche Dateien.

Bei der Reparatur entsteht eine eigene Arbeitskopie. Das Archiv und die Downloadquelle bleiben dabei unverändert. Die Reparatur gleicht die Aufnahme-ID ab und prüft vor der Übergabe die Prüfsumme der Quelldatei, die dekodierten Audiodaten, Kanalzahl, Abtastrate, Bittiefe und Samplezahl. Bei widersprüchlichen Kennungen oder unsicherem Dateiaufbau bleibt der Titel zur Prüfung stehen. Die Reparatur rekonstruiert keine fehlenden Tondaten.

Unter **Musik** lässt sich WAV zusätzlich zu MP3 und FLAC als Importformat auswählen. Die Auswahl bisheriger Profile bleibt beim Update erhalten. Für einen erweiterten automatischen Import gelten die Freigabe des geänderten Profils, der Testimport und die Berechtigung für Reparaturen. Bereits vorhandene Titel werden durch eine KI-Empfehlung allein nicht ersetzt.

[Zur Musikerkennung und Katalogprüfung](BETA52.md)
