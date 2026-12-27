#!/bin/sh
# Install a user unit only when invoked from an unpacked, clean portable package.
set -eu
umask 077
cd -P -- "$(dirname -- "$0")/.."
if [ ! -f packaging/bundle-version.txt ] || ! cmp -s VERSION packaging/bundle-version.txt; then
    echo 'Bitte aus dem entpackten portablen Paket ausführen.' >&2
    exit 2
fi
if [ "$(id -u)" -eq 0 ]; then echo 'Ohne sudo im Benutzerkonto installieren.' >&2; exit 2; fi
unit_root=${XDG_CONFIG_HOME:-"$HOME/.config"}/systemd/user
unit="$unit_root/books-audio.service"
target="$HOME/.local/share/books-audio"
for file in "$target" "$unit"; do
    if [ -e "$file" ] || [ -L "$file" ]; then echo "Ziel ist bereits belegt: $file" >&2; exit 2; fi
done
mkdir -p "$unit_root" "$HOME/.local/share"
mkdir "$target"
cp -R . "$target/"
install -m 0644 "$target/packaging/books-audio.service" "$unit"
systemctl --user daemon-reload
printf '%s\n' 'Benutzerdienst bereit. Erster Start mit den beiden folgenden Befehlen.' \
    'sh "$HOME/.local/share/books-audio/packaging/portable.sh" build' \
    'systemctl --user enable --now books-audio.service'
