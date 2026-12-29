#!/bin/sh
# Exercise the same image and compose file a new Dockge stack uses.
set -eu
: "${BOOKS_AUDIO_IMAGE:?set BOOKS_AUDIO_IMAGE to the image under test}"
export COMPOSE_FILE=compose.dockge.yaml
export COMPOSE_PROJECT_NAME="books-audio-test-${GITHUB_RUN_ID:-$$}"
export BOOKS_AUDIO_BIND=127.0.0.1
export BOOKS_AUDIO_PORT=18790
series_fixture=$(mktemp -d)
export RESTORE_BACKUP_CATALOG="$series_fixture/restore-backups"
export SERIES_MEDIA_DIR="$series_fixture/hoerspiele"
export SERIES_CONFIG_DIR="$series_fixture/config"
mkdir "$SERIES_MEDIA_DIR" "$SERIES_CONFIG_DIR" "$RESTORE_BACKUP_CATALOG"
if [ "${BA22_OFFLINE:-0}" = 1 ]; then
  cat >"$series_fixture/offline.yml" <<'YAML'
services:
  books-audio:
    network_mode: none
    ports: !reset []
YAML
  export COMPOSE_FILE="$COMPOSE_FILE:$series_fixture/offline.yml"
fi
cleanup() {
  docker compose --profile restore down -v --remove-orphans
  if [ "${BA22_OFFLINE:-0}" = 1 ]; then unlink "$series_fixture/offline.yml"; fi
  rmdir "$SERIES_MEDIA_DIR" "$SERIES_CONFIG_DIR" "$RESTORE_BACKUP_CATALOG" "$series_fixture"
}
trap cleanup EXIT
check_web() {
  if [ "${BA22_OFFLINE:-0}" = 1 ]; then
    docker compose exec -T books-audio python -c 'import sys,urllib.request; body=urllib.request.urlopen("http://127.0.0.1:8790"+sys.argv[1],timeout=5).read(); assert sys.argv[2].encode() in body' "$1" "$2"
  else
    curl -fsS "http://127.0.0.1:18790$1" | grep -q "$2"
  fi
}
start_stack() {
  docker compose up -d --pull never "$@" || { docker compose logs --tail 15 init; return 1; }
  for attempt in $(seq 1 50); do
    if docker compose exec -T books-audio python runtime22.py --health; then
      return
    fi
    sleep 2
  done
  docker compose logs --tail 40
  exit 1
}
if [ "${CI:-}" = true ] || command -v node >/dev/null 2>&1; then
  # Install only in the test runner. The application image stays Node-free.
  if [ "${CI:-}" = true ] || ! node -e "require('jsdom')" >/dev/null 2>&1; then
    if [ "${BA22_OFFLINE:-0}" = 1 ]; then
      npm_config_offline=true
      export npm_config_offline
    fi
    npm ci --prefix packaging/ui-tests --ignore-scripts --no-audit --no-fund
    export NODE_PATH="$PWD/packaging/ui-tests/node_modules${NODE_PATH:+:$NODE_PATH}"
  fi
  node -e "require('jsdom')"
  node --test --test-concurrency=3 test_*.cjs test_*.js services-ui26.cjs dav-ui26.cjs
  for file in admin_static/*.js; do node --check "$file"; done
fi
start_stack
docker compose exec -T books-audio python -c 'from zoneinfo import ZoneInfo; import podcast_media_queue, series_organizer; assert ZoneInfo("Europe/Berlin").key == "Europe/Berlin"'
check_web / 'Books &amp; Audio'
docker compose exec -T books-audio python -c 'import json; assert json.load(open("/state/control/status.json"))["paused"] is True'
check_web /maintenance22.js BAmaintenance22
check_web /ntfy35.js BAntfy35
check_web /services26.js BAservices26
check_web /dav26.js BAdav26
check_web /livetv26.js BAlivetv26
docker compose exec -T books-audio python -c 'import cardcal26, cardcal26_engine.worker, dav26, dav26_engine.transport, livetv26, tracking26, runtime22, shutil; assert shutil.which("vdirsyncer"); assert not {"tracking26", "cardcal26", "dav26", "livetv26"} & runtime22.commands().keys()'
for attempt in $(seq 1 20); do
  if docker compose exec -T books-audio python -c 'import json; assert json.load(open("/state/series-status/status.json"))["status"] == "disabled"'; then
    break
  fi
  if [ "$attempt" -eq 20 ]; then docker compose logs --tail 20 books-audio; exit 1; fi
  sleep 2
done
docker compose exec -T books-audio python -c 'import os,mutagen,shutil; assert os.getuid()==1000 and not os.path.exists("/var/run/docker.sock") and shutil.which("beet"); assert os.statvfs("/installation").f_flag & os.ST_RDONLY'
docker compose --profile restore up -d --pull never --no-deps restore-check
for attempt in $(seq 1 20); do
  if docker compose exec -T restore-check python -c 'from pathlib import Path; assert Path("/result/scheduler.lock").is_file()'; then
    break
  fi
  if [ "$attempt" -eq 20 ]; then docker compose logs --tail 20 restore-check; exit 1; fi
  sleep 2
done
restore_container=$(docker compose --profile restore ps -q restore-check)
test "$(docker inspect --format '{{.HostConfig.NetworkMode}}' "$restore_container")" = none
docker compose exec -T restore-check python -c 'import os; from pathlib import Path; assert os.getuid()==1000 and os.statvfs("/backups").f_flag & os.ST_RDONLY and not Path("/var/run/docker.sock").exists()'
signature() {
  docker compose exec -T books-audio python -c 'from pathlib import Path; import hashlib; print(hashlib.sha256(Path("/keys/secret.key").read_bytes()+Path("/admin-state/web-auth/setup-token").read_bytes()).hexdigest())'
}
before=$(signature)
# Persist a real administration choice through container replacement.
docker compose exec -T books-audio python -c 'from admin_store import AdminStore; AdminStore("/state","/installation/current/secret.key").pause(False)'
start_stack --force-recreate
test "$before" = "$(signature)"
docker compose exec -T books-audio python -c 'from admin_store import AdminStore; assert not AdminStore("/state","/installation/current/secret.key").paused()'
