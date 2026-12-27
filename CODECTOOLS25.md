# Audioprogramme auf dem Host bereitstellen

Das Docker-Image liefert FFmpeg, FFprobe und rsgain mit. Ohne zusätzliche Einstellungen verwendet Books & Audio weiterhin die Installation im `PATH`. Ein vorhandenes `BA_FFMPEG_DIR` oder `BA_RSGAIN_DIR` verweist wie bisher direkt auf installierte Programme.

## Optionale Automatik

Der Betreiber schaltet den automatischen Bezug der nativen Programme getrennt für das FFmpeg-Paar und für rsgain frei. Die Einstellungen stammen ausschließlich aus der Prozessumgebung. Die Weboberfläche, Aufträge, KI-Antworten und Katalogdaten können weder Bezugsorte noch Prüfsummen vorgeben.

1. Für jede Gruppe einen eigenen, persistenten, ausführbaren Ordner auf der NVMe bereitstellen. Der Ordner muss dem unprivilegierten Dienstkonto gehören und Modus `0700` haben. Alle übergeordneten Ordner müssen dem Dienstkonto oder root gehören und gegen Schreibzugriff anderer geschützt sein. Eine Ausnahme sind root-eigene Verzeichnisse mit Sticky-Bit. Symlinks im Pfad sind unzulässig. Mehrere Worker benötigen dasselbe Dienstkonto und ein lokales Dateisystem mit `flock` und atomarem Umbenennen.
2. Vertrauenswürdige, feste Versionen für die Architektur und Laufzeit des Workers wählen. Die **einzelnen unkomprimierten ausführbaren Dateien** müssen direkt über HTTPS auf Port 443 bereitstehen. Für FFmpeg und FFprobe dieselbe Ausgabe wählen. Die SHA-256-Werte jeweils aus einer unabhängig geprüften Freigabe übernehmen, zum Beispiel aus einer signierten Prüfsummenliste. Die Prüfsumme bindet die exakten Bytes. Sie ersetzt die Prüfung der Herkunft durch den Betreiber nicht.
3. Nur die benötigten Gruppen in der Worker-Umgebung setzen. Alle folgenden Adressen und Prüfsummen sind Platzhalter und müssen vor dem Aktivieren ersetzt werden.

```dotenv
BA_FFMPEG_AUTO_DOWNLOAD=1
BA_FFMPEG_DIR=/opt/ba-tools/ffmpeg
BA_FFMPEG_URL=https://artefakte.invalid/linux-arm64/7.1.1/ffmpeg
BA_FFMPEG_SHA256=<64 Hexzeichen für ffmpeg>
BA_FFPROBE_URL=https://artefakte.invalid/linux-arm64/7.1.1/ffprobe
BA_FFPROBE_SHA256=<64 Hexzeichen für ffprobe>

BA_RSGAIN_AUTO_DOWNLOAD=1
BA_RSGAIN_DIR=/opt/ba-tools/rsgain
BA_RSGAIN_URL=https://artefakte.invalid/linux-arm64/3.8/rsgain
BA_RSGAIN_SHA256=<64 Hexzeichen für rsgain>
```

4. Den Worker mit der neuen Umgebung starten. Beim ersten Bedarf richtet er die gewählte Gruppe ein. Alternativ lädt `python -m codec25_tools` im App-Verzeichnis mit derselben Umgebung und Dienstkennung alle aktivierten Gruppen vorab. Das empfiehlt sich für zeitkritische Importe und ist für reine PinePods-Installationen erforderlich. Die isolierte Podcastprüfung startet selbst keinen Download und erhält ausschließlich den lokalen Suchpfad für das geprüfte FFprobe.

## Betrieb und Grenzen

* Der Abruf akzeptiert direkte HTTPS-Antworten mit Status 200, gültigem Zertifikat und bis zu 256 MiB je Programm. Er folgt keinen Weiterleitungen, liest keine Proxy- oder Anmeldedaten aus der Umgebung und akzeptiert keine URL-Zugangsdaten, Query-Parameter, Archive oder Installationsskripte. Verbindung und Lesevorgang haben Zeitlimits von 5 und 15 Sekunden. Während der Übertragung prüft der Worker an jeder Blockgrenze ein Gesamtbudget von 180 Sekunden.
* Der Worker prüft **alle** Dateien einer Gruppe auf natives Format und Prüfsumme, bevor er die Ausführung erlaubt. Er verlangt einen erfolgreichen Versionsaufruf pro Programm innerhalb von 15 Sekunden. Erst dann schaltet er die Generation per Umbenennung frei. Die Versionsprobe prüft die Startfähigkeit. Die genaue Ausgabe wird über die festgelegten Bytes identifiziert. Der Betreiber stellt benötigte dynamische Bibliotheken selbst bereit.
* Eine Sperre koordiniert konkurrierende Worker. Bei einem Fehler wartet dieselbe Generation 15 Minuten bis zum nächsten Versuch. Eine unvollständige oder manipulierte vorhandene Generation führt zu einer Prüfung durch den Betreiber. Der Dienst überschreibt sie nicht. Ein bereits geprüfter Dateistand wird im Prozess anhand von Geräte- und Dateikennung, Größe, Änderungszeiten und Rechten wiedererkannt.
* Neue Prüfsummen erzeugen ein neues Unterverzeichnis. Für einen Rückwechsel die alten Werte wiederherstellen und die Worker neu starten. Alte Generationen bleiben erhalten und können nach dem Beenden aller darauf zugreifenden Prozesse separat durch den Betreiber entfernt werden. Zum Rückwechsel auf das Image sowohl die automatische Bereitstellung als auch die jeweiligen Verzeichniseinstellungen entfernen.
* Die Automatik setzt Linux oder macOS sowie einen Worker mit dem Modul `codec25_tools.py` und den genannten Umgebungswerten voraus. Die nativen Paketstarter mit eingeschränkter Prozessumgebung verwenden weiter ihre vorinstallierten Programme. Das mitgelieferte Docker-Image, die Paketstarter und bestehende Mounts bleiben unverändert.

## Herkunft und Test

Die Python-Umsetzung übernimmt die Prüfreihenfolge, Installationssperre, erneute Prüfung unter der Sperre und Wiederholungsfrist aus [TypNull/Tubifarry, Stand 962a07d](https://github.com/TypNull/Tubifarry/tree/962a07d4eba39cfbdbe906e503bf23f5e9066cc1/Tubifarry/Core) aus `FFmpeg/FFmpegInstallation.cs` und `FFmpeg/FFmpegBinaryDownloader.cs`. Die Versionsprobe orientiert sich an `Rsgain/RsgainInstallation.cs`. Die Release-Suche und systemweite Paketinstallation entfallen. Die [MIT-Lizenz von TypNull](third_party/discovery/Tubifarry-LICENSE.txt) liegt bei.

`python -m unittest test_codec25_tools` testet die Einrichtung mit inaktiven Testbytes, nachgebildeten HTTP-Antworten und simulierten Prozessaufrufen. Es finden keine externen Abrufe und keine Installation echter Programme statt.
