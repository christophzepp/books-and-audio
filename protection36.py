"""Read-only forecast of the external backup and storage timers in Berlin.

The host owns the timers, locks, recovery journals and all decisions to run.
This module accepts no host paths, commands or grants.
"""
import datetime as dt
import re
from zoneinfo import ZoneInfo


_BERLIN = ZoneInfo("Europe/Berlin")
SWITCHES = ("expect_storage_enabled", "expect_sync_enabled", "expect_tdarr_enabled")
_DEFAULTS = {
    **dict.fromkeys(SWITCHES, True),
    "backup_time": "01:30",
    "snapraid_time": "04:00",
    "retry_start": "04:15",
    "retry_end": "07:00",
    "retry_interval": 15,
    "retry_limit": 8,
    "conflict_delay": 30,
    "conflict_limit": 2,
    "weekly_scrub_day": 6,
    "full_scrub_date": "",
    "full_scrub_time": "04:00",
}

FIELDS = {
    "expect_storage_enabled": "Speicherwartung am Server erwartet",
    "expect_sync_enabled": "SnapRAID-Abgleich am Server erwartet",
    "expect_tdarr_enabled": "Tdarr-Verarbeitung am Server erwartet",
    "backup_time": "Kopia-Sicherung",
    "snapraid_time": "SnapRAID-Abgleich",
    "retry_start": "Erste Nachholprüfung",
    "retry_end": "Ende der Nachholfrist",
    "retry_interval": "Prüfabstand in Minuten",
    "retry_limit": "Nachholversuche insgesamt",
    "conflict_delay": "Wartezeit bei Änderungen in Minuten",
    "conflict_limit": "Versuche bei Änderungen",
    "weekly_scrub_day": "Wochentag der Teilprüfung",
    "full_scrub_date": "Einmalige Vollprüfung",
    "full_scrub_time": "Vollprüfung frühestens ab",
}

HELP = {
    "expect_storage_enabled": "Vergleichswert für die Speicherwartung. Die tatsächliche Freigabe erteilt der Host.",
    "expect_sync_enabled": "Vergleichswert für den Paritätsabgleich. Sperren und Timer bleiben unverändert.",
    "expect_tdarr_enabled": "Vergleichswert für die Verarbeitung. Die Leerlaufprüfung bleibt ein eigener Schritt.",
    "backup_time": "Täglich in Berliner Ortszeit. Der Host holt einen verpassten Timerstart nach.",
    "snapraid_time": "Beginn der Vorprüfung. Ein Abgleich hängt von den tatsächlichen Sperren ab.",
    "retry_start": "Frühestens 04:15 Uhr, danach zur vollen Viertelstunde.",
    "retry_end": "Exklusive Grenze bis 07:00 Uhr. Bereits laufende Arbeiten dürfen weiterlaufen.",
    "retry_interval": "15 bis 165 Minuten in Schritten von 15. Jeder Termin prüft nur den Bedarf.",
    "retry_limit": "1 bis 8 Nachholversuche. Der erste reguläre Lauf zählt separat.",
    "conflict_delay": "30 bis 165 Minuten ab der festgestellten Änderung. Danach gilt der nächste Prüftermin.",
    "conflict_limit": "1 bis 2 Versuche innerhalb des Gesamtlimits. Die längere Wartezeit bleibt bestehen.",
    "weekly_scrub_day": "0 für Montag bis 6 für Sonntag. Maßgeblich ist das Datum nach Mitternacht.",
    "full_scrub_date": "JJJJ-MM-TT oder leer. Ersetzt an diesem Datum die Teilprüfung, auch vor der Startzeit.",
    "full_scrub_time": "Berliner Ortszeit am gewählten Datum. Der Host prüft die Uhrzeit nach dem Abgleich.",
}

WATCHES = {
    "koillection-guard-review": ("Koillection · nach Abschluss",60),
    "storage-watch": ("USB, Mounts und Kernel · nach Uhrzeit",60),
    "service-watch": ("Dienstmeldungen · ab Start",60),
    "books-kernel35": ("Kernelbericht · ab Start",20),
    "books-meta35": ("Kopia-Belege · ab Start",30),
}
for name,(label,seconds) in WATCHES.items():
    _DEFAULTS[name]=seconds
    FIELDS[name]=label+" (Sekunden)"
    HELP[name]="Erwarteter Prüfzyklus auf dem Host in Sekunden. Nur für den Vergleich."


POLICIES = {
    "Laufende Kontrollen": (
        "Die Koillection-Prüfung untersucht geänderte Container auf ihre Eignung für die Speicherwartung. "
        "Ihre Wartezeit beginnt nach dem letzten Abschluss. Die Speicherüberwachung folgt der Uhrzeit. "
        "Dienstmeldungen, Kernel- und Kopia-Berichte rechnen ab dem Start der vorherigen Prüfung."
    ),
    "Externe Timer": (
        "Der Host startet Kopia täglich um 01:30 Uhr und prüft SnapRAID um 04:00 Uhr. "
        "Von 04:15 bis 06:45 Uhr prüft er alle 15 Minuten offene Aufträge. "
        "Änderungen hier gelten allein für die Vorschau. Die Hosttimer und Sperren bleiben wirksam."
    ),
    "Sicherung und Sperren": (
        "Kopia belegt die Sperren für Backup, Speicherwartung, SnapRAID und Docker-Umzug. "
        "Bei Überschneidungen entfällt der Parallelstart. Der Host kontrolliert das beschreibbare "
        "Sicherungslaufwerk, die schreibgeschützte Quelle und den Zustand der Container."
    ),
    "Datenbanken und Dienste": (
        "Vor dem Snapshot exportiert der Host PostgreSQL, MySQL und MariaDB, Redis und Elasticsearch. "
        "Er prüft SQLite-Kopien einschließlich bestätigter WAL-Daten und sichert SQLCipher separat. "
        "Buch- und Musikdienste bleiben online. Die Exporte enthalten Prüfsummen und Dateirechte."
    ),
    "Gezielte Pausen": (
        "Tdarr pausiert für die gemeinsame Kopie von Steuerung, Datenbank und Warteschlange. "
        "Dokument-Apps sichern Datenbanken und Uploads zusammen und starten danach einzeln wieder. "
        "Auch Hibiscus erhält eine geprüfte Kopie. Der Host prüft nach jeder Pause die Dienstidentität."
    ),
    "Kopia-Ergebnis": (
        "Der Host sichert Nextcloud-Appdaten und Dokument-Apps gesondert, prüft den allgemeinen "
        "Stack-Snapshot im Katalog und sichert anschließend Anytype separat. Allgemeine Nextcloud-Dateien "
        "sind ausgenommen. Fehlende Zusatzsicherungen ergeben einen Teilerfolg. Exporthinweise bleiben sichtbar."
    ),
    "Vor dem Abgleich": (
        "Eine belegte Sperre oder ungeklärte Medienarbeit verschiebt die Wartung. Boot und USB müssen "
        "30 Minuten stabil sein. Das Kerneljournal muss vollständig und höchstens 120 Sekunden alt sein. "
        "Kritische E/A-Fehler und Lücken erfordern eine ausdrückliche technische Prüfung am Host."
    ),
    "Geschützte Dienste": (
        "Der Host prüft Schreibzugriffe und Containeridentitäten. Freigegebene Player und Downloads "
        "dürfen weiterlaufen. Einmalaufträge müssen selbst enden. Bei einem ausstehenden Stopp "
        "bleibt der Wiederanlauf offen. Die Wartung erzwingt kein Beenden."
    ),
    "Parität und Integrität": (
        "Vor einem Schreibvorgang vergleicht der Host zwei Scans, prüft Datenträger, Konfiguration, "
        "vollständige Lesbarkeit der Verzeichnisse und eine Kopie der Inhaltsdaten. Nach einer "
        "vollständigen Erstsicherung der Parität reicht bei unverändertem Bestand eine saubere Prüfung."
    ),
    "Nachholen": (
        "Nur eine noch laufende Stabilitätsfrist, unklare Medienaktivität, eine belegte Sperre oder "
        "bestätigte parallele Änderungen kommen infrage. Bis 07:00 Uhr gelten höchstens acht Versuche. "
        "Bei Änderungen bleiben höchstens zwei mit mindestens 30 Minuten Abstand. Ein Zeitfenster allein "
        "ist keine Freigabe."
    ),
    "Teil- und Vollprüfung": (
        "Nach erfolgreichem Abgleich prüft SnapRAID sonntags 8 % der mehr als sechs Tage alten Blöcke. "
        "Ein belegter Versuch ohne geeignete Blöcke beendet die ISO-Woche, aktualisiert aber das Prüfalter "
        "nicht. Ein datierter Volltest ersetzt die Teilprüfung. Er wird weder wiederholt noch nachgeholt."
    ),
    "Wiederanlauf": (
        "Eine offene Transaktion hat Vorrang. Erst nach Ende von SnapRAID dürfen zuvor laufende, "
        "gezielt gestoppte Dienste mit unveränderter Identität und intakten benötigten Laufwerken "
        "wieder starten. Der Wiederanlauf behebt keine Speicherfehler und startet keinen Abgleich."
    ),
    "Wiederherstellungsprobe": (
        "Die eigene Offline-Probe prüft das registrierte Sicherungspaar von Books & Audio und Relay "
        "an temporären Kopien. Ihr Zeitplan wird separat verwaltet. Bei Tdarr dürfen Dateirechte nur "
        "in einer isolierten Wiederherstellung nach Abgleich der Inhalte, Dateitypen und Verweise "
        "übernommen werden."
    ),
}


def defaults():
    return _DEFAULTS.copy()


def _minutes(value):
    if type(value) is not str or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
        raise ValueError("Eine Uhrzeit im Format HH:MM ist erforderlich.")
    return int(value[:2]) * 60 + int(value[3:])


def validate(raw):
    if type(raw) is not dict or raw.keys() - _DEFAULTS.keys():
        raise ValueError("Unbekannte Einstellung im Schutzplan.")
    cfg = {**_DEFAULTS, **raw}
    for key in SWITCHES:
        if type(cfg[key]) is not bool:
            raise ValueError(f"{FIELDS[key]} erfordert Ja oder Nein.")
    for key, low, high in (
        *((name,1,86400) for name in WATCHES),
        ("retry_interval", 15, 165), ("retry_limit", 1, 8),
        ("conflict_delay", 30, 165), ("conflict_limit", 1, 2),
        ("weekly_scrub_day", 0, 6),
    ):
        if type(cfg[key]) is not int or not low <= cfg[key] <= high:
            raise ValueError(f"{FIELDS[key]} muss zwischen {low} und {high} liegen.")
    backup, sync, start, end = (_minutes(cfg[k]) for k in (
        "backup_time", "snapraid_time", "retry_start", "retry_end"))
    if not 255 <= start < end <= 420 or any(t % 15 for t in (start, end, cfg["retry_interval"])):
        raise ValueError("Nachholfenster zwischen 04:15 und 07:00 Uhr in Viertelstunden wählen.")
    # The preceding evening belongs to the same maintenance day.
    if (backup - 720) % 1440 >= (sync - 720) % 1440 or sync >= start:
        raise ValueError("Erst die Sicherung, danach den Abgleich und dann das Nachholen einplanen.")
    if cfg["conflict_limit"] > cfg["retry_limit"]:
        raise ValueError("Die Versuche bei Änderungen dürfen das Gesamtlimit nicht überschreiten.")
    _minutes(cfg["full_scrub_time"])
    date = cfg["full_scrub_date"]
    try:
        if date != "" and dt.date.fromisoformat(date).isoformat() != date:
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError("Das Datum der Vollprüfung als JJJJ-MM-TT angeben oder leer lassen.") from None
    return cfg


def _ticks(cfg):
    for minute in range(_minutes(cfg["retry_start"]), _minutes(cfg["retry_end"]), cfg["retry_interval"]):
        yield f"{minute // 60:02d}:{minute % 60:02d}"


def retry_slots(cfg, day, reason, *, observed, attempts=0, conflict_attempts=0,
                limited=False, not_before=None, transaction_open=False):
    """Earliest possible attempts if the same deferral immediately recurs.

    An actual pending journal, held locks and a fresh preflight remain host-only.
    Supply aware timestamps. Never infer permission from missing evidence.
    """
    cfg = validate(cfg)
    if (reason not in ("stability", "media", "lock", "concurrent_changes")
            or transaction_open is not False or type(limited) is not bool
            or type(attempts) is not int or type(conflict_attempts) is not int
            or not 0 <= conflict_attempts <= attempts < cfg["retry_limit"]):
        return []
    morning = day + dt.timedelta(days=1)
    if (not isinstance(observed, dt.datetime) or observed.utcoffset() is None
            or observed.astimezone(_BERLIN).date() != morning):
        return []
    conflict = limited or reason == "concurrent_changes" or conflict_attempts > 0
    left = cfg["retry_limit"] - attempts
    delay = 0
    if conflict:
        left = min(left, cfg["conflict_limit"] - conflict_attempts)
        delay = cfg["conflict_delay"] * 60
    earliest = observed.timestamp() + delay
    if not_before is not None:
        if not isinstance(not_before, dt.datetime) or not_before.utcoffset() is None:
            return []
        earliest = max(earliest, not_before.timestamp())
    slots = []
    for text in _ticks(cfg):
        stamp = dt.datetime.combine(morning, dt.time.fromisoformat(text), _BERLIN).timestamp()
        if len(slots) >= left:
            break
        if stamp > observed.timestamp() and stamp >= earliest:
            slots.append(text)
            earliest = stamp + delay
    return slots


def calendar(cfg, day):
    """Conditional calendar for [local noon, following noon), without live evidence."""
    cfg = validate(cfg)
    if type(day) is not dt.date or day == dt.date.max:
        raise ValueError("Ein gültiger Wartungstag ist erforderlich.")
    morning = day + dt.timedelta(days=1)
    sync = cfg["snapraid_time"]
    rows = []

    def add(time, identifier, label):
        rows.append({"time": time, "id": identifier, "label": label})

    add(cfg["backup_time"], "backup", "Kopia · Exporte und Sicherungen, verpasster Timerstart wird nachgeholt")
    enabled = cfg["expect_storage_enabled"] and cfg["expect_sync_enabled"]
    add(sync, "snapraid", "SnapRAID · Sperren und Speicher prüfen, danach bei Bedarf abgleichen"
        if enabled else "SnapRAID · Timer prüfen, laut Entwurf kein Abgleich freigegeben")
    if enabled and cfg["full_scrub_date"] == morning.isoformat():
        # This is checked at sync completion, never an independent timer.
        add(sync, "scrub-full", f"Nach Abgleich ab {cfg['full_scrub_time']} Uhr · einmalig 100 % prüfen, "
            "nur ohne bisherigen Versuch")
    elif enabled and morning.weekday() == cfg["weekly_scrub_day"]:
        add(sync, "scrub-weekly", "Nach Abgleich · 8 % der mehr als sechs Tage alten Blöcke prüfen, "
            "falls in dieser ISO-Woche noch offen")
    observed = dt.datetime.combine(morning, dt.time.fromisoformat(sync), _BERLIN)
    conflicts = retry_slots(cfg, day, "concurrent_changes", observed=observed)
    for index, text in enumerate(_ticks(cfg)):
        label = "Nachholen prüfen · nur bei offenem Auftrag"
        if index == 0:
            label += f" · Gesamtlimit {cfg['retry_limit']}"
        if conflicts and text == conflicts[0]:
            label += (f" · bei parallelen Änderungen frühestens jetzt "
                      f"(Limit {cfg['conflict_limit']}, mindestens {cfg['conflict_delay']} Min. Abstand)")
        add(text, "storage" if index == 0 else "storage-" + text.replace(":", ""), label)
    add(cfg["retry_end"], "storage-end", "Nachholfrist endet · laufende Arbeiten bleiben geschützt")
    return rows
