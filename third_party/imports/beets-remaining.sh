#!/usr/bin/env bash
# GPL-3.0, sovereignalmida/beets-lidarr-mapper 6480c447 scripts/beets_lidarr_cleanup.sh
# Comparison fixture. Lines 62–63 adapted to an isolated test directory.
set -eu
export LC_ALL=C
TODO_FILE=beets_todo.log DONE_FILE=beets_done.log FAILED_LOG=beets_failed.log
comm -23 <(sort "$TODO_FILE") <(sort -u -o "$DONE_FILE" "$DONE_FILE"; sort -u -o "$FAILED_LOG" "$FAILED_LOG"; cat "$DONE_FILE" "$FAILED_LOG" | sort -u) > beets_remaining.log
remaining=$(wc -l < beets_remaining.log)
