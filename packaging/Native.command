#!/bin/sh
# Native macOS launcher, based on Cleanuparr's portable macOS distribution.
set -eu
umask 077
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
cd -P -- "$(dirname -- "$0")"
case "$PWD" in
    *.app/Contents/Resources/books-audio/packaging) mode=App ;;
    *) mode=Portabel ;;
esac
export BA_MAC_MODE="$mode"
python="${BA_NATIVE_PYTHON:-$(command -v python3)}"
if ! "$python" -I -B -c 'import sys; sys.exit(sys.version_info < (3,12))'; then
    echo 'Bitte Python ab 3.12 installieren und BA_NATIVE_PYTHON bei Bedarf auf den absoluten Programmpfad setzen.' >&2
    exit 2
fi
exec "$python" -I -B "$PWD/mac_native.py" "$@"
