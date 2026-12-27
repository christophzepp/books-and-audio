#!/bin/sh
set -eu
export PATH="/usr/local/bin:/opt/homebrew/bin:$HOME/.docker/bin:$PATH"
cd -P -- "$(dirname -- "$0")"
/bin/sh ./portable.sh start
if [ -t 0 ]; then
    printf 'Einmaligen Einrichtungscode hier anzeigen? [j/N] '
    read -r answer
    case "$answer" in j|J) /bin/sh ./portable.sh setup-code || echo 'Kein Einrichtungscode verfügbar.' ;; esac
fi
/usr/bin/open "http://127.0.0.1:${BA_PORTABLE_PORT:-8790}/"
