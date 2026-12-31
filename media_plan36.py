"""Editable comparison preset for the serial media night.

No commands, paths or credentials are part of these templates. Each action needs
its own matching host approval and a native completion check. The durations are
upper bounds. The legacy runner admits work using shorter, separate reserves.
"""
from datetime import datetime, timedelta
import math


DESCRIPTIONS = {
    "neutarr_evening": "Offene Vorgänge klären und die Abendsuche bis 21:45 mit Lidarr abstimmen.",
    "neutarr_handoff": "Vor dem Hauptlauf offene NeutArr-Aufträge klären. Dabei keine neue Suche starten.",
    "ta_metadata": "TubeArchivist-Metadaten aktualisieren. Bekannte unterbrochene Aufträge nur manuell nachprüfen.",
    "ta_thumbnails": "Vorschaubilder prüfen, sobald die Indizierung vollständig beendet ist.",
    "tdarr_video": "Leerlauf prüfen und Videos unter Beachtung der Wiedergabe- und Zeitgrenzen verarbeiten.",
    "sonarr_files": "Seriendateien in Sonarr prüfen und den Abschluss des Scanauftrags bestätigen.",
    "sportarr_files": "Den freigegebenen Sportordner nach Ende laufender Sportarr-Aufträge prüfen.",
    "radarr_files": "Filmdateien in Radarr prüfen und den Abschluss des Scanauftrags bestätigen.",
    "whisparr_files": "Die erste Whisparr-Bibliothek mit der freigegebenen Scanregel prüfen.",
    "whisparr-v3_files": "Die zweite Whisparr-Bibliothek separat prüfen.",
    "lidarr_files": "Musikordner in Lidarr prüfen und externe Suchaufträge zuerst abschließen lassen.",
    "jellyfin_library": "Autopulse-Zähler bei ausreichender Zeit lesen und die Jellyfin-Bibliothek aktualisieren.",
    "bazarr_health": "Bazarr-Einstellungen prüfen und den Systemcheck höchstens einmal je Nacht auslösen.",
    "bazarr_movies": "Filmuntertitel in Bazarr vollständig erfassen.",
    "bazarr_series": "Serienuntertitel in Bazarr vollständig erfassen.",
    "bazarr_missing_movies": "Fehlende Filmuntertitel suchen und bestätigte Anbieterdrosselungen berücksichtigen.",
    "bazarr_missing_series": "Fehlende Serienuntertitel suchen und bestätigte Anbieterdrosselungen berücksichtigen.",
    "bazarr_upgrades": "Untertitel der letzten sieben Tage verbessern, sofern die Anbieter verfügbar sind.",
    "jellyfin_intros": "Introsegmente erkennen. Laufende oder ungeklärte Wiedergabe hat Vorrang.",
    "jellyfin_chapters": "Kapitelbilder bei freier Wiedergabe erzeugen.",
    "jellyfin_trickplay": "Vorschaubilder für das Spulen bei freier Wiedergabe erzeugen.",
    "jellyfin_segments": "Mediensegmente in Jellyfin extrahieren und den Abschluss prüfen.",
    "readarr_files": "Readarr-Ordner ohne Umbenennen prüfen. Reicht die Restzeit für die letzte Laufzeit und eine Statusabfrage nicht aus, wird vor dem Start zurückgestellt.",
    "bookorbit_audiobooks": "Die Hörbuchbibliothek in BookOrbit prüfen und den angenommenen Auftrag verfolgen.",
    "bookorbit_books": "Die Buchbibliothek in BookOrbit nach dem Hörbuchlauf prüfen.",
    "bookshelf_files": "Freigaben, Ordner und Importregeln vor dem Bookshelf-Scan kontrollieren.",
    "chaptarr_files": "Bekannte Bestände ohne Erstimport prüfen, wenn noch 90 Minuten verfügbar sind.",
    "neutarr_tail": "Nur bei bereits bestätigter Sicherung und abgeschlossener Medienkette bis 03:00 nachsuchen.",
}


def preset():
    """Return fresh configuration data, without changing mode, ownership or existing schedules."""
    tasks = []
    plan = dict(start="22:00", media_end="00:00", heavy_end="02:30", latest="03:15",
                end="03:30", tdarr_queue="23:15", tdarr_encode="23:50", tdarr_end="00:00",
                min_free=200, tasks=tasks)
    previous = None

    def add(name, target, action, duration, reserve, *, start="22:00", dispatch="03:15",
            finish="03:30", resources=(), independent=False, after_backup=False,
            **params):
        nonlocal previous
        # The displayed latest start is the reserve boundary. The host enforces the
        # exclusive dispatch cutoff again after any time spent waiting for native jobs.
        latest = (datetime.strptime(dispatch, "%H:%M") - timedelta(minutes=reserve)).strftime("%H:%M")
        params.update(min_start_minutes=reserve, latest_dispatch=dispatch, finish_by=finish)
        tasks.append(dict(
            id=name, kind="app", target=target, action=action, params=params,
            resources=sorted({"media-nightly", target, *resources}),
            deps=[] if independent or previous is None else [previous],
            days=list(range(7)), start=start, latest=latest, duration=duration,
            priority=100 - len(tasks), retries=0, delay=10,
            enabled=True, after_backup=after_backup,
        ))
        previous = name

    # A missing evening search must not prevent the independent 22:00 reconciliation.
    neutarr = dict(lease_seconds=45, renew_seconds=10, reconcile_open_jobs=True,
                   once_per_night=True, lidarr_sync=True, sync_before_minutes=15,
                   sync_after_minutes=4, sync_margin_seconds=30, require_state_locks=True,
                   lidarr_idle_checks=2, lidarr_check_gap_seconds=2, require_undispatched_wait=True)
    add("neutarr_evening", "neutarr", "run", 120, 1, start="19:45", dispatch="21:45",
        finish="21:45", resources=("downloads", "lidarr"), phase="evening", **neutarr)
    add("neutarr_handoff", "neutarr", "check", 3, 0, independent=True,
        phase="handoff", search=False, reconcile_open_jobs=True, require_clear_journal=True)

    # Continuation is a manual observation of a known job, never another nightly
    # launch. A host must verify the original history, instance and worker state.
    ta = dict(workers=1, idle_poll_seconds=30, poll_seconds=15, min_publish_seconds=300,
              same_instance=True, resume="manual", resume_observe_only=True,
              resume_minutes=45, resume_poll_seconds=30, resume_once=True,
              resume_original_window=True, resume_matching_history=True,
              resume_reasons="maintenance_running,operator_stop", republish=False)
    add("ta_metadata", "tubearchivist", "run", 90, 60, task="check_reindex", **ta)
    add("ta_thumbnails", "tubearchivist", "run", 60, 60, task="thumbnail_check",
        require_empty_reindex_queue=True, **ta)

    # A provider error is a veto. Only aggregate state is needed by the scheduler.
    playback = dict(playback=True, jellyfin=True, audiobookshelf=True, unknown_busy=True,
                    pause_minutes=30, idle_grace_seconds=120, max_poll_gap_seconds=120,
                    unchanged_position=True, poll_seconds=5, cancel_timeout_seconds=60)
    heavy = ("disks", "gpu", "media")
    # File count, source size and savings are bounds. Host policy can be stricter.
    add("tdarr_video", "tdarr", "run", 60, 0, dispatch=plan["tdarr_queue"], finish=plan["tdarr_end"],
        resources=heavy, encoder_end=plan["tdarr_encode"], finalization_minutes=10,
        idle_before_deferral=True, require_native_idle=True, require_process_exit=True,
        require_jellyfin_idle=True, require_verified_publication=True, min_free_gib=plan["min_free"],
        max_files=3, max_source_gib=50, cache_limit_gib=150, cache_margin_gib=10,
        min_age_hours=24, min_saving_percent=15, source_codec="h264", dynamic_range="sdr",
        **playback)

    def arr(name):
        add(name + "_files", name, "scan", 30, 15, rescan_after_refresh="aftermanual",
            min_publish_seconds=300, same_instance=True, poll_seconds=2)

    arr("sonarr")
    add("sportarr_files", "sportarr", "scan", 30, 15, scope="sport", wait_for_idle=True,
        min_publish_seconds=300, idle_poll_seconds=10, poll_seconds=5)
    for service in ("radarr", "whisparr", "whisparr-v3"):
        arr(service)

    def folders(name, *, pilot=False, long_scan=False):
        options = dict(task="RescanFolders", native_interval_minutes=1440,
                       reanchor_current_night=name != "readarr", same_instance=True,
                       min_publish_seconds=4500 if long_scan else 300,
                       rescan_after_refresh="aftermanual" if name == "lidarr" else "never")
        if name != "lidarr":
            options["rename_books"] = False
        if pilot:
            options.update(require_verified_layout=True, require_verified_indexer=True,
                           require_state_locks=True, watch_library=False, automatic_import=False)
        if long_scan:
            options.update(filter="known", initial_import=False, auto_add_authors=False)
        add(name + "_files", name, "scan", 90 if long_scan else 30, 90 if long_scan else 15,
            dispatch=plan["end"] if long_scan else plan["latest"], **options)

    folders("lidarr")

    def jellyfin(name, task, minutes, intensive=False, **params):
        if intensive:
            params.update(playback, idle_poll_seconds=30)
        else:
            params.update(poll_seconds=5, cancel_timeout_seconds=60)
        add("jellyfin_" + name, "jellyfin", "run", minutes, 5,
            resources=heavy if intensive else (), task=task, same_instance=True,
            dispatch=plan["heavy_end"] if intensive else plan["latest"],
            finish=plan["heavy_end"] if intensive else plan["end"],
            min_publish_seconds=60, **params)

    # Autopulse is a non-blocking preflight of RefreshLibrary, not a second scan.
    jellyfin("library", "RefreshLibrary", 60, autopulse="counts_only", autopulse_optional=True,
             autopulse_timeout_seconds=20, autopulse_margin_seconds=4)
    bazarr = dict(require_manual_updates=True, upgrade_days=7, min_publish_seconds=300,
                  native_frequency=876000, same_instance=True, poll_seconds=2)
    add("bazarr_health", "bazarr", "check", 15, 30, task="check_health", once_per_night=True, **bazarr)
    for scope in ("movies", "series"):
        add("bazarr_" + scope, "bazarr", "scan", 30, 30, task="full_scan", scope=scope, **bazarr)
    for scope in ("movies", "series"):
        add("bazarr_missing_" + scope, "bazarr", "run", 30, 30, task="missing", scope=scope,
            defer_on_confirmed_throttle=True, **bazarr)
    add("bazarr_upgrades", "bazarr", "run", 30, 30, task="upgrade", scope="both",
        skip_after_throttle=True, require_both_receipts=True, **bazarr)

    jellyfin("intros", "IntroSkipperDetectSegmentsTask", 45, intensive=True)
    jellyfin("chapters", "RefreshChapterImages", 45, intensive=True)
    jellyfin("trickplay", "RefreshTrickplayImages", 90, intensive=True)
    jellyfin("segments", "TaskExtractMediaSegments", 90)
    folders("readarr")
    for library, scope in ((1, "audiobooks"), (2, "books")):
        add("bookorbit_" + scope, "bookorbit", "scan", 30, 30, library_id=library,
            same_instance=True, require_idle=True, require_job_receipt=True, poll_seconds=10)
    folders("bookshelf", pilot=True)
    folders("chaptarr", pilot=True, long_scan=True)

    add("neutarr_tail", "neutarr", "run", 90, 1, start="01:30", dispatch="03:00",
        finish="03:00", resources=("downloads", "lidarr"), phase="tail", after_backup=True,
        requires_backup_at_media_end=True, **neutarr)
    return plan


READARR_RUNTIME = "deferred_readarr_previous_runtime"


def readarr_dispatch_possible(row):
    return (row.get("command_id") is not None
            or row.get("reason") == "deadline_no_safe_cancel"
            or any(row.get(k, False) is not False for k in (
                "submission_intent", "dispatch_attempted", "command_id_present", "inflight",
                "submitted", "may_be_running")))


def readarr_native_deferred(state, receipt):
    """A native scheduling decision cannot close an attempted manual submission."""
    return (state in ("deferred_native_due", "deferred_native_scheduled", "deferred_recent_native_task")
            and type(receipt) is dict and receipt.get("may_be_running") is False
            and not readarr_dispatch_possible(receipt)
            and receipt.get("stage", "readarr_rescan") == "readarr_rescan"
            and receipt.get("state", receipt.get("status")) == state
            and receipt.get("status", state) == state
            and receipt.get("scan_success_verified", False) is False
            and receipt.get("started", False) is False)


def readarr_runtime_deferred(name, receipt):
    """Only Readarr can certify this no-POST outcome before baseline capture.

    The native guard compares previous_seconds + poll_interval with the *remaining*
    budget, which may be shorter than the full 30-minute phase.
    """
    if (name != "readarr_files" or type(receipt) is not dict
            or receipt.get("state") != READARR_RUNTIME
            or receipt.get("status", READARR_RUNTIME) != READARR_RUNTIME
            or receipt.get("stage", "readarr_rescan") != "readarr_rescan"
            or receipt.get("scan_success_verified") is not False
            or receipt.get("may_be_running") is not False
            or receipt.get("started", False) is not False or readarr_dispatch_possible(receipt)):
        return False
    task = receipt.get("native_task")
    if (type(task) is not dict or type(task.get("id")) is not int or task["id"] <= 0
            or type(task.get("interval")) is not int or task["interval"] != 1440):
        return False
    duration = task.get("previous_seconds")
    return (type(duration) is int or type(duration) is float and math.isfinite(duration)) and duration > 0


def ledger_outcome(answer, name, night, now, confirmed=None, *, host_result=False):
    """Match the native coordinator's status to its dated, closed phase."""
    from zoneinfo import ZoneInfo
    if name not in ("evening","tail") or not isinstance(answer,dict):
        return "unknown"
    # The host journal adds a summary status after observing phase(). Verify
    # that label against the underlying ledger, including Lidarr deferrals.
    wrapped = answer.get("status") if host_result else None
    if wrapped in ("completed", "deferred"):
        answer = {k: v for k, v in answer.items() if k != "status"}
    delayed = False
    for key in ("lidarr_before", "lidarr_after"):
        if key in answer:
            step = answer[key]
            if (type(step) is not dict or step.get("status") not in ("completed", "deferred")
                    or step.get("may_be_running", False) is not False):
                return "unknown"
            delayed |= step["status"] == "deferred"
    reason=answer.get("state")
    evidence=None
    absent = False
    for report in (answer,confirmed) if confirmed is not None else (answer,):
        if (not isinstance(report,dict) or report.get("run_id")!=night or report.get("open_jobs")!=[]
                or report.get("may_be_running",False) is not False or report.get("status")
                or not isinstance(report.get("phases"),list)):
            return "unknown"
        if any(type(r) is not dict or r.get("phase") not in ("evening","tail") for r in report["phases"]):
            return "unknown"
        matches=[r for r in report["phases"] if r.get("phase")==name]
        # A pre-dispatch return has no ledger row. Require an independent
        # same-night read on execution, or the host's explicit no-work result
        # for the read-only comparison. Never infer a successful dispatch.
        if (not matches and evidence is None and (confirmed is not None or wrapped == "deferred")
                and reason in ("outside_window","lease_closed")
                and report.get("state",reason)==reason):
            absent=True
            continue
        if absent or len(matches)!=1:
            return "unknown"
        phase=matches[0]
        stamp=phase.get("finished")
        if (type(stamp) not in (int,float) or not 0<stamp<=now or phase.get("status") or phase.get("state")
                or (evidence is not None and evidence!=phase)):
            return "unknown"
        try:
            local=datetime.fromtimestamp(stamp, ZoneInfo("Europe/Berlin"))
        except (OverflowError, OSError, ValueError):
            return "unknown"
        if str(local.date()-timedelta(days=int(local.hour<12)))!=night:
            return "unknown"
        evidence=phase
    if absent:
        return "deferred" if wrapped in (None, "deferred") else "unknown"
    actual=evidence.get("reason")
    if reason not in ("already_finished",actual):
        return "unknown"
    if actual in ("no_further_eligible_work","window_closed"):
        outcome = "deferred" if delayed else "completed"
    elif actual in ("scene_grab_budget","lease_closed","receipt_reserve","provider_wait","sab_backlog_disk","sab_paused"):
        outcome = "deferred"
    else:
        return "unknown"
    return outcome if wrapped in (None, outcome) else "unknown"
