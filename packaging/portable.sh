#!/bin/sh
# Local, isolated project and named volumes for macOS and Linux.
set -eu
umask 077
cd -P -- "$(dirname -- "$0")"
action=${1:-start}
case "$action" in start|stop|status|setup-code|build|resume|check) ;; *) echo 'portable.sh start|stop|status|setup-code|build|resume|check' >&2; exit 2 ;; esac
port=${BA_PORTABLE_PORT:-8790}
case "$port" in ''|0*|*[!0-9]*|??????*) echo 'Port prüfen.' >&2; exit 2 ;; esac
if [ "$port" -lt 1024 ] || [ "$port" -gt 65535 ]; then echo 'Port 1024 bis 65535 verwenden.' >&2; exit 2; fi
export BA_PORTABLE_PORT="$port"
unset COMPOSE_PROFILES COMPOSE_PROJECT_NAME COMPOSE_FILE COMPOSE_ENV_FILES
if [ -n "${DOCKER_HOST:-}" ]; then
    case "$DOCKER_HOST" in unix:///*) ;; *) echo 'Lokalen Docker-Socket verwenden.' >&2; exit 2 ;; esac
fi
endpoint=$(docker context inspect --format '{{.Endpoints.docker.Host}}')
case "$endpoint" in unix:///*) ;; *) echo 'Lokalen Docker-Kontext auswählen.' >&2; exit 2 ;; esac
compose_local() {
    docker compose --env-file "$PWD/local.env" --project-name books-audio-portable --file "$PWD/compose.local.yaml" "$@"
}
compose_local config --quiet
case "$action" in
  check) exit 0 ;;
  status) compose_local ps --all; exit 0 ;;
  stop) compose_local stop; exit 0 ;;
  setup-code) compose_local exec -T books-audio cat /admin-state/web-auth/setup-token; exit 0 ;;
  build|start) compose_local build books-audio ;;
esac
[ "$action" != build ] || exit 0
compose_local up --detach --no-build --pull never --wait --wait-timeout 150
echo "Books & Audio · http://127.0.0.1:$port/"
echo 'Einrichtungscode einmalig mit portable.sh setup-code abrufen.'
