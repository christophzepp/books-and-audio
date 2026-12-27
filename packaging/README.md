# Books & Audio lokal starten

Ohne Docker kannst du auf dem [Mac direkt starten](#direktstart-auf-dem-mac) oder den [Linux-Benutzerdienst](#nativer-benutzerdienst-unter-linux) einrichten.

## Mit Docker starten

Die Startprogramme verwenden Docker mit Linux-Containern und dem Compose-Plug-in mit Unterstützung für `up --wait`. Der erste Start baut das Image aus dem mitgelieferten Programmcode. Der Bau benötigt die Basisimages und die Paketquellen aus dem Dockerfile. Die Programme installieren selbst keine Docker-Laufzeit. Der Rechner muss einen lokalen Docker-Kontext mit Unix-Socket oder Windows Named Pipe verwenden.

Das Projekt heißt `books-audio-portable`. Es verwendet eigene benannte Docker-Volumes, keine Laufzeitdaten aus dem Paket. Die Oberfläche bindet ausschließlich an 127.0.0.1. Die Medienverzeichnisse und der Docker-Socket des Rechners werden dem Container nicht zugänglich gemacht. Das Paket startet daher eine eigene, leere Installation. Verwende für einen vorhandenen Dockge-Stack dessen bestehende Compose-Datei. Der Starter übernimmt keine fremden Daten und enthält keine Funktion zum Löschen von Volumes.

## Schnellstart

- Windows mit Docker Desktop und PowerShell 5.1 oder neuer. Im entpackten Ordner `packaging/Start.cmd` öffnen. Die lokale Skriptrichtlinie gilt weiterhin.
- macOS mit Docker Desktop. Im entpackten Ordner `packaging/Start.command` öffnen oder `sh packaging/portable.sh start` ausführen.
- Linux mit Docker Compose. Im entpackten Ordner `sh packaging/portable.sh start` ausführen.

Der erste Start bietet im Windows- und macOS-Fenster an, den einmaligen Einrichtungscode lokal anzuzeigen. Bei Bedienung über die Kommandozeile `sh packaging/portable.sh setup-code` oder unter Windows `.\packaging\portable.ps1 setup-code` verwenden. Den Code nur am eigenen Gerät unter [localhost](http://127.0.0.1:8790/) eingeben. Bei Portkonflikten vorab die Variable `BA_PORTABLE_PORT` auf einen freien Port zwischen 1024 und 65535 setzen.

Beide Skripte kennen `check`, `build`, `start`, `resume`, `stop`, `status` und `setup-code`. Für ein Update die eigenen Named Volumes sichern und `start` aus dem neuen Paket verwenden. `resume` startet das bereits gebaute Image. Vor dem Entfernen der Startprogramme mit `stop` anhalten. Die Volumes bleiben erhalten. ZIP und Installer enthalten ausschließlich den Programmstand.

## Lokale Pakete bauen

In einer sauberen Quellkopie mit Python ab 3.9 arbeiten. Vor der Weitergabe alle Dateien in `admin_static`, `third_party` sowie die Python-Module im Projektstamm prüfen. Der Paketbau kopiert diese Programmdateien. Ein neues, unbenutztes Ziel außerhalb des Projekts wählen.

```sh
python3 packaging/bundle.py ../books-audio-build
```

Der Befehl erzeugt das portable ZIP, ein entpacktes `books-audio`, einen macOS-App-Ordner, eine Vorlage für Inno Setup sowie den Arch-Paketordner.

- Die Datei `windows.iss` im Ausgabeverzeichnis mit Inno Setup 6 kompilieren. Der Installer richtet Startmenü und optional eine Desktopverknüpfung im Benutzerkonto ein.
- Unter macOS die Option `--macos-pkg` beim Bau hinzufügen. Das resultierende lokale Paket enthält eine App für /Applications. Es ist nicht signiert oder notarisiert. Vor einer öffentlichen Distribution sind eigene Signatur und Prüfung erforderlich.
- Für systemd unter Linux direkt nach dem Entpacken als normaler Benutzer `sh packaging/install-systemd.sh` aufrufen. Das Skript richtet eine eigene Kopie unter `~/.local/share/books-audio` ein und lädt die Benutzerdienste neu. Bestehende Ziele bleiben unangetastet. Anschließend den ausgegebenen Bau- und Startbefehl ausführen. Docker muss in diesem Benutzerkonto bereits eingerichtet sein.
- Unter Arch Linux im erzeugten Unterordner `arch` das PKGBUILD prüfen und als normaler Benutzer mit `makepkg` bauen. Es enthält die lokale Quellprüfsumme. Nach der Installation mit pacman stehen `books-audio start` und der Benutzerdienst bereit. Für den Dienst erst `books-audio build`, dann `systemctl --user enable --now books-audio.service` ausführen. Bei Änderung des Ports dieselbe Variable per `systemctl --user edit books-audio.service` als Environment im Abschnitt Service setzen.

### Lokales Arch-Paket mit bsdtar

Alternativ zum Bau mit `makepkg` lässt sich aus dem vollständigen Quellbaum ein Paket mit Python ab 3.12 und `bsdtar` erzeugen. Das Skript nutzt die lokale Vorlage `PKGBUILD.in` und das [ALPM-Paketformat](https://man.archlinux.org/man/alpm-package.7.en). Für die [MTREE-Dateiprüfung](https://man.archlinux.org/man/ALPM-MTREE.5.en) erzeugt libarchive das Verzeichnis mit Rechten und Prüfsummen. Der Bau benötigt weder Docker noch Root-Rechte.

    python3 -I -B packaging/arch_local.py ../arch-pakete

Im Ziel liegt ein unsigniertes `books-audio-local-…-any.pkg.tar.gz`. Der Bau prüft die Dateiliste, alle SHA-256-Werte und die Rechte. Ist `pacman` verfügbar, liest der Befehl zusätzlich die Paketinformationen damit ein. Die virtuellen Pfade unter `/build` in den Bauinformationen enthalten keine privaten Benutzernamen. Für identische Zeitstempel bei wiederholtem Bau lässt sich `SOURCE_DATE_EPOCH` setzen.

Auf Arch Linux den konkreten Paketpfad mit `pacman -Qip` und `pacman -Qlp` prüfen. Anschließend kann das vertrauenswürdige Paket gemäß den lokalen Signaturvorgaben mit `sudo pacman -U <Paketpfad>` installiert werden. Das Paket liefert den Programmcode, einen Compose-Starter und eine zunächst inaktive systemd-Benutzereinheit. Erst der Aufruf `books-audio start` baut das Docker-Image. Für Arch ist diese Paketvariante an Docker und das Compose-Plug-in gebunden. Der oben beschriebene Paketbau übernimmt die Dienstidee der [Cleanuparr-Dokumentation](https://github.com/Cleanuparr/Cleanuparr/blob/651a6eb6a69a9dfca5b1e743726d8d14a9797f62/docs/docs/installation/detailed.mdx). Das Paket ist lokal und wird nicht im AUR veröffentlicht.

## Nativer Benutzerdienst unter Linux

In einer überprüften Quellkopie bzw. im entpackten portablen Paket ausführen. Dafür werden Python ab 3.12 mit venv, Node.js ab 24 mit npm, FFmpeg und FFprobe benötigt. ReplayGain erfordert zusätzlich rsgain. Die Einrichtung erfolgt im eigenen Konto ohne sudo. Die Python-Umgebungen müssen dauerhaft an ihrem Platz verbleiben.

Die folgenden Schritte laden die Abhängigkeiten über pip und npm. Wer lokal vorbereitete Laufzeiten und den zum Lockfile passenden Produktionsordner node_modules besitzt, kann direkt mit dem Installer beginnen.

    umask 077
    runtimes="$HOME/.local/share/books-audio-tools"
    python3 -m venv "$runtimes/app"
    python3 -m venv "$runtimes/beets"
    "$runtimes/app/bin/python3" -m pip install -r requirements.txt
    "$runtimes/beets/bin/python3" -m pip install 'beets>=2,<3' pylast
    npm --prefix third_party/arr-mcp ci --omit=dev --ignore-scripts --no-audit --no-fund

Installation und Start mit den gewünschten Pfaden und einem freien Port von 1024 bis 65535 ausführen.

    runtimes="$HOME/.local/share/books-audio-tools"
    "$runtimes/app/bin/python3" -I -B packaging/native.py install \
      --beets-venv "$runtimes/beets" --node "$(command -v node)" \
      --ffmpeg "$(command -v ffmpeg)" --ffprobe "$(command -v ffprobe)" --port 8790
    systemctl --user cat books-audio-native.service
    systemctl --user enable --now books-audio-native.service
    app="$HOME/.local/share/books-audio-native/code/packaging/native.py"
    "$runtimes/app/bin/python3" -I -B "$app" health
    "$runtimes/app/bin/python3" -I -B "$app" setup-code

Der Einrichtungscode ist nur im lokalen Terminal sichtbar. Unter [127.0.0.1](http://127.0.0.1:8790/) den ausgewählten Port verwenden. Das Programm bindet nur an die lokale IPv4-Adresse. Die Synchronisation ist zunächst pausiert. Containerdaten, fremde Konten, Netzwerke, Medienlaufwerke und der Hostdienst werden nicht übernommen.

Das Ziel unter ~/.local/share/books-audio-native muss neu sein. Die Unterordner code, tools und data trennen Anwendung, Verknüpfungen zu Programmen und private Daten. Alle Schlüssel und Anwendungsstände in data vor Änderungen bei angehaltenem Dienst gemeinsam sichern. Zum Anhalten oder erneuten Starten dienen die folgenden Befehle.

    systemctl --user stop books-audio-native.service
    systemctl --user start books-audio-native.service
    journalctl --user -u books-audio-native.service --since today

Zur Vorbereitung ohne Dienstregistrierung kann anstelle von install der Befehl stage mit einem neuen absoluten Zielverzeichnis stehen. Der Installer verwendet ausschließlich lokal vorhandene Dateien. Die Option --node-modules akzeptiert einen bereitgestellten Produktionsordner direkt neben einem identischen package-lock.json. Die Option --python setzt den Pfad zum Python-Interpreter des Dienstes. Für einen isolierten Funktionstest können run und health jeweils mit --headless aufgerufen werden. Der reguläre Benutzerdienst startet mit Weboberfläche und prüft beim Start die Bereitschaft aller Prozesse.

## Herkunft

Die [Windows-Vorlage](https://github.com/Cleanuparr/Cleanuparr/blob/651a6eb6a69a9dfca5b1e743726d8d14a9797f62/installers/windows/cleanuparr-installer.iss), der macOS-Workflow `.github/workflows/build-macos-installer.yml` und die Benutzerhinweise aus `docs/docs/installation/detailed.mdx` von Cleanuparr wurden für ein lokales Compose-Projekt angepasst. [Lizenz der Vorlage](../third_party/care/cleanuparr/LICENSE). Für die ausführbaren Plattformartefakte sind die Werkzeuge der jeweiligen Plattform erforderlich.

## Direktstart auf dem Mac

Öffne in der entpackten Kopie `packaging/Native.command` oder wähle in „Books and Audio.app“ die Schaltfläche **Direkt**. Die Auswahl **Docker** verwendet weiterhin Compose. Das lokal gebaute App-Paket ist unsigniert und nicht notarisiert. Beachte die Sicherheitsvorgaben deines Macs.

1. Installiere Python ab 3.12, Node.js ab 24 mit npm und FFmpeg mit FFprobe. Die Starter suchen unter anderem in `/opt/homebrew/bin` und `/usr/local/bin`. Du kannst vor dem Start im Terminal absolute Programmpfade über `BA_NATIVE_PYTHON`, `BA_NATIVE_NODE`, `BA_NATIVE_NPM`, `BA_NATIVE_FFMPEG` und `BA_NATIVE_FFPROBE` angeben.
2. Beim ersten Start kannst du im Terminal die Einrichtung der privaten Python- und Node-Umgebungen mit pip und npm bestätigen. Ohne Zustimmung lädt der Starter nichts herunter. Wer die Pakete bereits lokal hat, kann `BA_MAC_APP_PYTHON` auf das Python-Programm der App-Umgebung, `BA_MAC_BEETS` auf die Beets-Umgebung und `BA_MAC_MODULES` auf das passende `node_modules`-Verzeichnis aus dem mitgelieferten Lockfile setzen.
3. Sobald die Prüfung bestanden ist, öffnet sich die lokale Oberfläche. Lass dir den einmaligen Einrichtungscode im eigenen Terminal anzeigen. Mit **Ctrl+C** hältst du das Programm an. Es wird kein Autostart registriert.

Unter `~/Library/Application Support/Books and Audio/` verwenden die App den Unterordner `App` und die portable Fassung `Portabel`. Jede Fassung erhält eigene Einstellungen, Schlüssel und Daten. Nur die Laufzeiten in `Laufzeiten` werden gemeinsam genutzt. Für beide gilt zunächst Port 8790. Für einen abweichenden Port setze `BA_PORTABLE_PORT` vor der ersten Einrichtung. Bei einem Versionswechsel stoppt der Starter, bevor er eine bestehende Fassung überschreiben könnte. Sichere in diesem Fall zuerst den gesamten Profilordner. Mit `BA_MAC_HOME` kannst du ein neues, separates Profil an einem eigenen absoluten Pfad anlegen.

Für den lokalen Probelauf ohne Browser oder offenen Port verwende `sh packaging/Native.command --headless --once`. Er startet die Hintergrundprozesse, prüft die Bereitschaft und hält sie anschließend an.
