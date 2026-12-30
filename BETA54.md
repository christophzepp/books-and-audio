# Books & Audio · Beta 54

## MP3-Qualität

Der Musikimport prüft die gesamte Folge der MPEG-Layer-III-Audioframes. Er überspringt erkannte ID3-Tags und einen vorangestellten Xing-, Info- oder VBRI-Index. Die Bitrate eines einzelnen Indexframes kann deutlich unter der der Musik liegen.

Bei konstanter Bitrate gilt der übereinstimmende Wert der Audioframes. Bei variabler Bitrate errechnet sich die mittlere Bitrate aus den Audiobytes und der tatsächlichen Zahl der Samples. Für die Profilzuordnung gelten mindestens 32 kHz und 95 bis 325 kbit/s. Das Lidarr-Profil, die Prüfung der Tonspur und der Schutz belegter Positionen gelten zusätzlich. Unvollständige oder zusammengesetzte Streams mit widersprüchlichen Kennungen bleiben zur Prüfung stehen. Die Messung selbst verändert keine Dateien.

Diese Prüfung gilt für Archiv, Downloadüberwachung, verwaiste Downloads, Warteschlange und manuelle Übernahme. WAV bleibt separat zuschaltbar.

## Katalogabfragen

Bei der Aufnahme neuer Künstler und Alben kann Books & Audio die benötigten Katalogfelder lokal und schreibgeschützt lesen. Die API bestätigt die beteiligten Künstler und Profile. Ändert sich die Datenbank während der Abfrage, prüft das Programm die relevanten Daten erneut. Schreibvorgänge erfolgen weiterhin über Lidarr. Ohne eingebundenen Katalog bleibt der API-Weg aktiv. Eine unpassende oder unlesbare eingebundene Datenbank stoppt die betroffene Freigabe.

### Optionale Einrichtung unter Linux

Die Datei `compose.catalog54.yaml` ergänzt die Standard-Compose-Datei. Bei einem eigenen Stack den Dienstnamen an den Musik-Worker anpassen. `BA_LIDARR_CONFIG` auf das lokale Verzeichnis der aktiven `lidarr.db` setzen. Der Prozess braucht Lesezugriff auf die Datenbank und die zugehörigen SQLite-Begleitdateien. Keine laufende Datenbank einzeln kopieren.

Das Beispiel blendet unter anderem `config.xml`, Protokolle und Sicherungen aus. Der Bind-Mount kann weitere Dateien aus dem Konfigurationsverzeichnis sichtbar machen. Vor dem Einsatz die lokalen Dateinamen und Verzeichnisse prüfen. Bei abweichendem Layout oder getrennten Hosts den bisherigen API-Weg verwenden. Keine Schreibrechte auf das Lidarr-Verzeichnis erteilen.
