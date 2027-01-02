"""NVMe-backed recovery of failed Lidarr imports. Writes require a verified trial."""

import pgmodules31
import music_auto45
import music_activation53
import music_blocks32 as blocks
import contextlib
import csv
import fcntl
import io
import json
import os
from pathlib import Path, PurePosixPath
import secrets
import sqlite3
import time

from music_audio import (
    IMPORT_AUDIO as AUDIO,
    RULE,
    Defect,
    Review,
    Retry,
    mounted,
    opened,
    stamp as file_stamp,
    copy_checked,
    digest,
    edit_copy,
    inventory,
    relative,
    sha256_file,
    verify_copy,
)
from music_lidarr import Lidarr, command, compare_audio, origin, positive

DOWNLOADS = Path('/music-downloads')
LIBRARY = Path('/music-library')
STAGE = Path(os.environ.get('BA_MUSIC_STAGE', '/music-stage'))
if not STAGE.is_absolute() or STAGE == Path('/') or '..' in STAGE.parts:
    raise ValueError('Absoluten Pfad für das Musik-Arbeitsverzeichnis angeben.')
DEFAULT = dict(
    enabled=False,
    url='',
    sab_url='',
    client='SABnzbd',
    source='',
    category='music',
    inbox='/ssd_downloads',
    sab_path='/ssd_downloads',
    library='/data/music',
    stage='/ssd_downloads/books-audio',
    interval=600,
    quiet=120,
    retries=[30, 120, 600],
    max_tracks=60,
    max_mb=2048,
    tolerance_ms=2000,
    exclude=['karaoke', 'cover version', 'remix', 'live version', 'radio edit', 'hörspiel'],
    protected_tags=[],
    formats=['flac', 'mp3'],
    upgrades=True,
    tags=True,
    cover=True,
    lyrics=False,
    gain=False,
    convert=False,
    gate_confirmed=False,
    sole_owner=False,
    block_defects=True,
    searches=1,
    search_delay=3600,
    stalled=3600,
    playlist=False,
    recommendations=False,
    retention_days=30,
)
RANGES = dict(
    searches=(0, 5),
    search_delay=(300, 86400),
    interval=(30, 86400),
    quiet=(30, 86400),
    max_tracks=(1, 250),
    max_mb=(32, 16384),
    tolerance_ms=(0, 5000),
    stalled=(60, 604800),
    retention_days=(1, 365),
)
PENDING = ('sending', 'sent', 'uncertain')
FINAL = ('closed', 'held', 'verified', 'quarantine', 'stopped', 'gone', 'finished')


def target_token70(ident, config, sent_at, work):
    # Command IDs may only become known after a timeout. Use the immutable local
    # submission instead. Normalize timestamps across SQLite and PostgreSQL JSON.
    return digest([ident, config, str(sent_at), work])


def target_profile71(cfg):
    """Only scheduling may differ. Do not extend write, trial or cleanup grants."""
    return digest({k: v for k, v in cfg.items()
                   if k not in ('interval', 'quiet', 'retries', 'search_delay', 'stalled')})


def same_target71(db, config):
    return bool(config) and (config == digest(db.config) or
        db.get('music71.scope.' + config) == target_profile71(db.config))


def missing_index71(job, db=None):
    if db is not None:
        return bool(music_activation53.index_state72(db, job))
    return (job.get('status') == 'verified' and not job.get('purged') and not job.get('media52')
            and (job.get('archive52') is True or 'queue60' in job))


class Store:
    def __init__(self, db):
        self.db = db
        db.executescript("""
        CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, status TEXT, updated INTEGER, data TEXT);
        CREATE INDEX IF NOT EXISTS music_status ON jobs(status, updated);
        CREATE TABLE IF NOT EXISTS journal(id TEXT, at INTEGER, status TEXT, reason TEXT);
        CREATE TABLE IF NOT EXISTS proofs(key TEXT PRIMARY KEY, result TEXT);
        """)
        self.config = DEFAULT | self.get('config', {})
        music_activation53.bind(self)

    def get(self, k, default=None):
        row = self.db.execute('SELECT v FROM meta WHERE k=?', (k,)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, k, v):
        if k in ('config', 'tested'):
            music_activation53.revoke(self)
        if k == 'config' and self.config != v:
            # One immutable proof per former profile, including pre-71 jobs.
            # No credentials or per-job rewrites are needed.
            self.put('music71.scope.' + digest(self.config), target_profile71(self.config))
        # A pause revokes a prior one-shot even after profile restoration.
        if k == 'auto' and v is False:
            # A manual trial confirmed before a pause cannot reactivate it later.
            self.put('pause50', secrets.token_hex(16))
        if k == 'tested' or (k == 'auto' and v is False):
            self.db.execute('DELETE FROM meta WHERE k=?', (music_auto45.KEY,))
        self.db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (k, json.dumps(v)))

    def job(self, key):
        row = self.db.execute('SELECT data FROM jobs WHERE id=?', (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def jobs(self, where='1', args=(), limit=200, offset=0, order='updated DESC'):
        for (data,) in self.db.execute(
            'SELECT data FROM jobs WHERE ' + where + ' ORDER BY ' + order + ',id LIMIT ? OFFSET ?',
            (*args, limit, offset),
        ):
            yield json.loads(data)

    def save(self, job, status, reason):
        stamp = int(time.time())
        previous = job.get('status')
        changed = (previous, job.get('reason')) != (status, reason)
        # Pre-70 jobs may have no pipeline case or saved marker. Keep a compact
        # receipt for each acknowledged transition, atomic with the job itself.
        terminal = ((status == 'verified' and job.get('receipt')) or
                    (status == 'closed' and (job.get('resolution') or {}).get('outcome') == 'closed'))
        hold = 'held:' + str((job.get('row') or {}).get('albumId'))
        with (contextlib.nullcontext() if self.db.in_transaction else self.db):
            if not self.db.in_transaction:
                self.db.execute('BEGIN IMMEDIATE')
            owner = self.get(hold) if terminal or status == 'held' else None
            if status == 'held' and job.get('sent_at') and job.get('body'):
                if owner not in (None, job['id']):
                    raise Review('Andere Übertragung für dieses Album offen')
                self.put(hold, job['id'])
            elif terminal and owner == job['id']:
                self.put(hold, None)
            acknowledged = terminal and (previous in ('uncertain', 'held') or owner == job['id'])
            saved = dict(job, status=status, reason=reason, updated=stamp)
            self.db.execute(
                'INSERT OR REPLACE INTO jobs VALUES (?,?,?,?)', (job['id'], status, stamp, json.dumps(saved))
            )
            if previous == 'verified' and status == 'verified' and job.get('index_recovered71') and job.get('media52'):
                ident = target_token70(job['id'], job.get('config'), job.get('sent_at'), job.get('work'))
                self.put('music70.receipt.' + digest(['index71', ident]), status)
            if acknowledged:
                token = target_token70(job['id'], job.get('config'), job.get('sent_at'), job.get('work'))
                self.put('music70.receipt.' + token, status)
            if changed:
                self.db.execute('INSERT INTO journal VALUES (?,?,?,?)', (job['id'], stamp, status, reason))
        job.update(status=status, reason=reason, updated=stamp)

    def pending(self):
        return self.db.execute(
            "SELECT COUNT(*) FROM jobs WHERE status IN ('sent','sending','uncertain')"
        ).fetchone()[0]


@contextlib.contextmanager
def database(ctx, write=True):
    path = Path(ctx['root'])
    path.mkdir(parents=True, mode=0o700, exist_ok=True)
    with (path / 'music.lock').open('a') as lock:
        if write:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Review('Eine Musikprüfung läuft bereits') from None
        with contextlib.closing(pgmodules31.open_db(path / 'music.sqlite', isolation_level=None)) as con:
            store = Store(con)
            store.index_root = path
            yield store


def configure(db, payload, ctx):
    old = db.config
    cfg = old.copy()
    if not payload.keys() <= set(DEFAULT) | {'key', 'sab_key'}:
        raise Review('Unbekannte Musikeinstellung')
    for k, v in payload.items():
        if k not in DEFAULT:
            continue
        if type(v) is not type(DEFAULT[k]):
            raise Review('Falscher Typ für ' + k)
        if k in RANGES and not RANGES[k][0] <= v <= RANGES[k][1]:
            raise Review('Wert außerhalb des Bereichs für ' + k)
        if isinstance(v, str):
            if k in ('url', 'sab_url'):
                v = origin(v) if v else ''
            elif k == 'source' and v == '':
                pass
            elif k in ('inbox', 'sab_path', 'stage', 'library'):
                relative(v, '/')
            elif not v.strip() or len(v) > 120 or not v.isprintable():
                raise Review('Ungültiger Name')
        if isinstance(v, list):
            if len(v) > 50:
                raise Review('Zu viele Einträge')
            if k in ('retries', 'protected_tags'):
                if not all(type(n) is int and 0 < n <= 86400 for n in v) or (
                    k == 'retries' and not (1 <= len(v) <= 8 and min(v) >= 30)
                ):
                    raise Review('Ungültige Wartezeiten oder Tag-IDs')
            elif not all(isinstance(n, str) and 0 < len(n) < 80 and n.strip() for n in v):
                raise Review('Ungültige Filterliste')
            elif k == 'formats' and (not v or not set(v) <= {'flac', 'mp3', 'wav'}):
                raise Review('Als Format MP3, FLAC oder WAV wählen')
        cfg[k] = v
    for prefix in ('', 'sab_'):
        key = payload.get(prefix + 'key')
        if key:
            if not isinstance(key, str) or not key.isascii() or not key.isprintable() or len(key) > 1024:
                raise Review('Ungültiger API-Schlüssel')
            cfg[prefix + 'secret'] = ctx['seal'](key)
        elif old[prefix + 'url'] != cfg[prefix + 'url']:
            cfg.pop(prefix + 'secret', None)
    if cfg['source']:
        source = db.get('clients', {}).get(cfg['source'])
        if (
            not source
            or cfg['client'] != cfg['source']
            or source['category'] != cfg['category']
            or source['kind'] in ('soularr', 'slskd', 'rtorrent', 'amule')
        ):
            raise Review('Ein eindeutiges Clientprofil mit identischem Namen und Kategorie auswählen')
        cfg['source_profile'] = source
    else:
        cfg.pop('source_profile', None)
    if cfg['enabled'] and not (cfg['url'] and cfg.get('secret')):
        raise Review('Lidarr-Adresse und API-Schlüssel fehlen')
    if cfg != old:
        if db.pending() and target_profile71(cfg | {'enabled': True}) != target_profile71(old | {'enabled': True}):
            raise Review('Übermittelte Aufträge zuerst abgleichen')
        from imports23 import profile_change

        profile_change(db, old, cfg)
        monitor = db.get('monitor45')
        if monitor:
            db.put('monitor45', dict(monitor, scope=None))
        db.put('auto', False)
        db.put('tested', None)
        db.put('last', 0)
        db.put('config', cfg)
        db.config = cfg


def _canonical_protocol(row):
    """Lidarr 3.1.6 also emits this exact name. Leave other protocols untouched."""
    if row is not None and row.get('protocol') == 'UsenetDownloadProtocol':
        return dict(row, protocol='usenet')
    return row


def queue_record(row):
    fields = (
        'id',
        'title',
        'downloadId',
        'downloadClient',
        'outputPath',
        'status',
        'trackedDownloadState',
        'albumId',
        'artistId',
        'size',
        'sizeleft',
        'timeleft',
        'indexer',
        'protocol',
    )
    out = {k: row.get(k) for k in fields}
    if out.get('status') == 'completed':
        out['timeleft'] = None
    out['warnings'] = [str(x.get('title', ''))[:300] for x in (row.get('statusMessages') or [])[:8]]
    return _canonical_protocol(out)


def identity(cfg, row):
    return digest([cfg['url'], cfg['client'], row['downloadId'], row.get('albumId'), row.get('artistId')])


def ready(cfg, row):
    from music_clients import TORRENT

    protocol = 'torrent' if cfg.get('source_profile', {}).get('kind') in TORRENT else 'usenet'
    return (
        row.get('downloadClient') == cfg['client']
        and row.get('status') == 'completed'
        and row.get('sizeleft') == 0
        and row.get('trackedDownloadState') == 'importFailed'
        and _canonical_protocol(row).get('protocol') == protocol
        and row.get('albumId')
        and row.get('artistId')
    )


def poll(db, api, now):
    cfg = db.config
    status = api.get('system/status')
    if status.get('appName') != 'Lidarr' or not str(status.get('version', '')).startswith('3.'):
        raise Review('Lidarr-Version nicht für diese API geprüft')
    rows = api.queue()
    locks = blocks.active(db)
    keys = set()
    for source in rows:
        if source.get('downloadClient') != cfg['client'] or not source.get('downloadId'):
            continue
        row = queue_record(source)
        key = identity(cfg, row)
        if key in keys:
            duplicate = db.job(key)
            if duplicate['status'] not in (*PENDING, *FINAL):
                db.save(duplicate, 'review', 'Mehrfache Download-ID im selben Ziel')
            continue
        keys.add(key)
        job = db.job(key) or {'id': key, 'created': now, 'progress': now}
        if job.get('status') in (
            *PENDING,
            'verified',
            'quarantine',
            'stopped',
            'held',
            'closed',
            'preparing',
        ) or job.get('prep_error'):
            continue
        # A previous beta could leave an otherwise complete Usenet download waiting.
        # Re-evaluate that state even when only the interpretation of the protocol changed.
        previous = _canonical_protocol(job.get('row'))
        if (
            previous == row
            and job.get('config') == digest(cfg)
            and job.get('status') not in ('gone', 'waiting')
        ):
            continue
        if previous != row:
            job['progress'] = now
            job['attempts'] = 0
        job.update(row=row, config=digest(cfg))
        job.pop('arr25_mapping', None)
        job.pop('plan', None)
        job.pop('input_snapshot', None)
        job.pop('input_files', None)
        if blocks.matches(locks, row):
            db.save(job, 'stopped', blocks.REASON)
        elif ready(cfg, row):
            db.save(job, 'new', 'Abschluss gemeldet, Dateiprüfung im Medienfenster vorgemerkt')
        elif row['status'] != 'completed' and now - job['progress'] > cfg['stalled']:
            db.save(job, 'review', 'Kein Fortschritt im eingestellten Zeitraum')
        else:
            db.save(job, 'waiting', 'Download läuft oder Lidarr ist noch zuständig')
    for job in db.jobs(
        "status IN ('new','waiting','review','retry','trial','ready','approved','finished')", limit=2500
    ):
        if job['id'] not in keys:
            db.save(job, 'gone', 'Nicht mehr in der letzten vollständigen Warteschlange')
    import cleanup22

    cleanup22.observe(db, getattr(api, 'ctx', {}), rows, now)
    from imports23 import census

    census(db, rows, now)
    db.put('version', status['version'])
    db.put('total', len(keys))
    db.put('last', now)


def folder_of(row, cfg):
    from imports24 import guard

    excluded=guard(cfg,row['outputPath'])
    if excluded:
        raise Review(excluded)
    folder = relative(row['outputPath'], cfg['inbox'])
    for a, b in ((row['outputPath'], cfg['stage']), (cfg['stage'], row['outputPath'])):
        if PurePosixPath(a).is_relative_to(b):
            raise Review('Arbeitsverzeichnis und Eingang überlappen sich')
    return folder


def require_window(ctx):
    if ctx.get('progress43'):
        ctx['progress43']()
    if not ctx['media_allowed']():
        raise Review('Wartet auf das Medienfenster oder auf die Freigabe der Laufwerke')


def refresh(api, cfg, row, *, first_trial=False):
    row = _canonical_protocol(row)
    queue = list(api.queue())
    rows = [r for r in queue if r.get('downloadId') == row['downloadId']]
    if len(rows) != 1 or queue_record(rows[0]) != row or not ready(cfg, row):
        raise Review('Download inzwischen geändert, mehrfach vorhanden oder nicht mehr betroffen')
    if first_trial:
        music_auto45.check_queue(row, queue)
    if not (cfg['sole_owner'] and cfg['gate_confirmed']):
        raise Review('Zuständigkeit und vorhandene Audioprüfung zuerst bestätigen')
    if cfg.get('source'):
        from music_clients import require_complete

        require_complete(cfg, api.ctx, cfg['source_profile'], row)
    else:
        api.active_sab(row)
    api.check_idle()


def prepare(db, job, folder, entries, ctx):
    import music_sources22
    import discovery25_beets
    from music_recovery import begin_work, remember

    cfg = db.config
    mounted(STAGE)
    token = secrets.token_hex(16)
    work = STAGE / token
    work.mkdir(mode=0o750)
    job.update(work=token, evidence=[], backups=[])
    job['before50'] = job.get('status')
    begin_work(job, work)
    db.save(job, 'preparing', 'Unabhängige Arbeitskopien und Toninhalt prüfen')
    paths = []
    actions = {a['file']: a for a in job['plan']['actions']}
    external = music_sources22.prepare(db, ctx, job, job['plan'])
    from music_batch43 import policy
    from music_repair43 import repair_copy
    import music_pipeline46
    repairs = policy(db)['repairs'] and music_pipeline46.allowed(db, 'repair')
    for i, (name, stamp) in enumerate(sorted(entries.items())):
        if ctx.get('progress43'):
            ctx['progress43']()
        ext = Path(name).suffix.lower()
        if ext not in AUDIO:
            continue
        path = work / f'{i:04d}{ext}'
        raw = copy_checked(DOWNLOADS, folder / name, path, stamp)
        remember(job, path, raw)
        db.save(job, 'preparing', job['reason'])
        key = digest([RULE, job['id'], raw, 'wav53'] if ext == '.wav' else [RULE, job['id'], raw])
        cached = db.db.execute('SELECT result FROM proofs WHERE key=?', (key,)).fetchone()
        fixes = {}
        selected = name in actions and repairs and not cached
        try:
            if selected and ext == '.flac':
                fixes = repair_copy(path, raw, job)
            if selected and ext == '.wav':
                fixes = repair_copy(path, raw, job,
                                    expected_recording=actions[name]['tags']['musicbrainz_trackid'])
            try:
                proof = json.loads(cached[0]) if cached else verify_copy(path)
            except Review:
                if not selected or ext != '.mp3':
                    raise
                fixes = repair_copy(path, raw, job)
                if not fixes:
                    raise
                proof = verify_copy(path)
        except Defect:
            if fixes:
                raise Review('Arbeitskopie nach Reparatur nicht lesbar') from None
            job['defect'] = {'name': name, 'copy': path.name, 'hash': raw}
            raise
        # A repaired copy is never a proof for an unmodified source.
        if not cached and not fixes and not proof.get('legacy_wave53'):
            db.db.execute('INSERT OR REPLACE INTO proofs VALUES (?,?)', (key, json.dumps(proof)))
        if name not in actions:
            if not path.is_symlink() and path.stat().st_nlink == 1 and sha256_file(path) == raw:
                path.unlink()
            continue
        if ext == '.mp3':
            from music_bitrate54 import quality_name
            quality_name(path)
        item = actions[name]
        if proof.get('legacy_wave53'):
            raise Review('WAV-Reparatur nicht bestätigt')
        original_tags = proof['tags']
        try:
            compare_audio(item, proof, cfg)
        except Review:
            if not (cfg['tags'] and repairs and music_pipeline46.allowed(db, 'rename') and ext == '.mp3' and not item.get('old_id')):
                raise
            proof, correction = music_auto45.edition(path, job, item, proof, cfg, ctx)
            fixes.update(correction)
            compare_audio(item, proof, cfg)
        edits = {} if fixes.get('canonical45') else edit_copy(
            path, item, cfg, proof, DOWNLOADS, folder, entries, external=external.get(str(item['track'])),
            writer=discovery25_beets.select(db, job['plan'].get('mbid'), raw),
        )
        remember(job, path, sha256_file(path))
        db.save(job, 'preparing', job['reason'])
        job['evidence'].append(
            {
                'track': item['track'],
                'old': original_tags,
                'changes': edits,
                'repairs43': fixes,
                'original': raw,
                'stamp50': stamp,
                'pcm': proof['pcm'],
                'copy': job['prep']['files'][path.name]['hash'],
                'path': path.name,
            }
        )
        if item.get('old_id'):
            rel = relative(item['old'], cfg['library'])
            old = work / ('old-' + str(item['old_id']) + Path(rel).suffix)
            with opened(LIBRARY, rel) as fd:
                stamp_old = file_stamp(os.fstat(fd))
            sha = copy_checked(LIBRARY, rel, old, stamp_old)
            remember(job, old, sha)
            db.save(job, 'preparing', job['reason'])
            if old.stat().st_size != item['old_size']:
                raise Review('Größe der zu ersetzenden Aufnahme stimmt nicht')
            try:
                old_proof = verify_copy(old)
            except Defect:
                raise Review('Bestehende Datei muss geprüft werden') from None
            if (
                old_proof['rate'] > proof['rate']
                or old_proof['channels'] > proof['channels']
                or old_proof['bits'] > proof['bits']
            ):
                raise Review('Keine eindeutige technische Qualitätsverbesserung')
            compare_audio(item, old_proof, cfg)
            job['backups'].append({'old': item['old'], 'copy': old.name, 'hash': sha, 'stamp': stamp_old})
    if inventory(DOWNLOADS, folder, cfg) != entries:
        raise Review('Bestand während der Audioprüfung geändert')
    for item in job['plan']['actions']:
        proof = next(p for p in job['evidence'] if p['track'] == item['track'])
        paths.append(str(PurePosixPath(cfg['stage']) / token / proof['path']))
    return command(job['row'], job['plan'], paths)


def process(db, api, ctx, job):
    from music_recovery import album_open

    cfg, row = db.config, job['row']
    if job.get('work'):
        raise Review('Vorheriges Arbeitsverzeichnis vor neuem Versuch prüfen')
    album_open(db, row['albumId'])
    if job.get('config') != digest(cfg):
        raise Review('Regeln geändert, neue Prüfung erforderlich')
    require_window(ctx)
    blocks.check(db, row, api=api)
    folder = folder_of(row, cfg)
    album_info = api.album(row)
    summary = api.snapshot(album_info)
    job['snapshot'] = summary
    if not summary['missing'] and not cfg['upgrades']:
        return db.save(job, 'finished', 'Alle Titel dieser Ausgabe vorhanden')
    try:
        entries = inventory(DOWNLOADS, folder, cfg)
    except FileNotFoundError:
        if not summary['missing']:
            return db.save(
                job, 'finished', 'Alle Titel dieser Ausgabe vorhanden. Download nicht mehr verfügbar.'
            )
        raise Review('Download fehlt. Tatsächliche Kataloglücken bleiben sichtbar.') from None
    plan = api.plan(row, entries, album_info)
    job['input_snapshot'] = digest(entries)
    job['input_files'] = sorted(name for name in entries if Path(name).suffix.lower() in AUDIO)
    prior = job.get('plan', {}).get('revision')
    approved = job.get('status') in ('trial', 'approved')
    trial = job.get('status') == 'trial'
    job['plan'] = plan
    if trial and job.get('consent50') != db.get('pause50'):
        return db.save(job, 'ready', 'Testfreigabe nach Pause erneut bestätigen')
    if plan['issues']:
        if plan.get('triage') == 'env':
            ctx['notify']('music-environment-' + job['id'], 'Lidarr meldet ein Speicher- oder Zugriffsproblem beim Import.', 'critical')
        elif not approved and plan.get('independent60'):
            import music_queue60
            if music_queue60.fallback(db,api,ctx,job):
                return
        return db.save(job, 'review', plan['issues'][0])
    if not plan['actions']:
        return db.save(
            job,
            'review' if plan['missing'] else 'finished',
            'Offene Lücken' if plan['missing'] else 'Kein Import nötig',
        )
    auto = db.get('auto') and db.get('tested') == digest(cfg)
    first_trial = not (approved or auto) and music_auto45.candidate(db, job)
    import music_pipeline46
    if not approved and (auto or first_trial) and not music_pipeline46.allowed(db, 'import'):
        auto = first_trial = False
    if (approved and prior != plan['revision']) or not (approved or auto or first_trial):
        return db.save(job, 'ready', 'Vorschau bereit, Freigabe erforderlich')
    if db.pending():
        raise Review('Vorherigen Auftrag abgleichen')
    import safety50
    safety50.library(db, ctx)
    refresh(api, cfg, row, first_trial=first_trial)
    job[music_auto45.KEY] = first_trial
    body = prepare(db, job, folder, entries, ctx)
    require_window(ctx)
    refresh(api, cfg, row, first_trial=first_trial)
    if api.plan(row, inventory(DOWNLOADS, folder, cfg))['revision'] != plan['revision']:
        raise Review('Belegung oder Vorschau während der Prüfung geändert')
    for item in job['evidence']:
        path = STAGE / job['work'] / item['path']
        if path.is_symlink() or path.stat().st_nlink != 1 or sha256_file(path) != item['copy']:
            raise Review('Arbeitskopie verändert')
    for backup in job['backups']:
        require_window(ctx)
        with opened(LIBRARY, relative(backup['old'], cfg['library'])) as fd:
            if file_stamp(os.fstat(fd)) != backup['stamp']:
                raise Review('Bestehende Datei seit der Sicherung geändert')
        if sha256_file(STAGE / job['work'] / backup['copy']) != backup['hash']:
            raise Review('Rücknahmekopie nicht mehr gültig')
    require_window(ctx)
    safety50.library(db, ctx)
    if not approved and not music_pipeline46.allowed(db, 'import'):
        raise Review('Automatische Übernahme nicht freigegeben')
    if first_trial:
        music_auto45.reserve(db, job, body)
    job.update(body=body, trial=trial or first_trial, sent_at=int(time.time()))
    db.save(job, 'sending', 'Vor dem Senden dauerhaft vorgemerkt')
    response = api.call('command', data=body)
    job['command'] = positive(response['id'])
    db.save(job, 'sent', 'Übermittelt, warte auf Auftrag, Historie und neue Trackdateien')


def reconcile(db, api, ctx, job, now):
    from imports24 import options, rescan_after_import
    settings = options(db)
    if not same_target71(db, job.get('config')):
        raise Review('Geändertes Lidarr-Zielprofil. Ursprüngliches Profil prüfen und wiederherstellen.')
    issue = music_activation53.index_state72(db, job)
    if issue and issue != 'index_missing':
        raise Review('Medienindex nicht lesbar oder widersprüchlich. Keine Zuordnung geändert.')
    reindex = bool(issue)
    if reindex and not job.get('command'):
        raise Review('Ursprünglicher Kopierauftrag nicht belegt')
    if not job.get('command'):
        job['command'] = api.recover(job['body'], job.get('sent_at'), job=job)
        if not job['command']:
            return db.save(job, 'uncertain', 'Keine eindeutige Antwort, keine doppelte Übermittlung')
    if api.verify(job):
        if job.get(music_auto45.KEY):
            music_auto45.physical(job, ctx, db.config)
        if job.get('archive52') or 'queue60' in job:
            from music_import52 import finalize71

            finalize71(api, ctx, job)
            if reindex:
                job['index_recovered71'] = True
        elif job.get('manifest40') or job.get('monitor45'):
            from music_orphan_apply40 import physical

            physical(api, job, lambda: require_window(ctx))
        job['expires'] = max(now, job.get('verified40', 0)) + db.config['retention_days'] * 86400
        # A crash between the target receipt and downstream bookkeeping must
        # not lose the work, or cause a second Lidarr command.
        with (contextlib.nullcontext() if db.db.in_transaction else db.db):
            if not db.db.in_transaction:
                db.db.execute('BEGIN IMMEDIATE')
            db.save(job, 'verified', 'Trackdateien und Importhistorie bestätigt')
            if not reindex and (db.get('pipeline46') or db.get('recovery50')):
                receipts = db.get('receipt50', {})
                receipts[job['id']] = [now,['recovery','pipeline']]
                db.put('receipt50', receipts)
            if job.get('monitor45'):
                import music_watch45
                music_watch45.verified(db, job)
            if job.get('trial') and job['config'] == digest(db.config):
                activate = (music_auto45.may_activate(db, job)
                            and (job.get(music_auto45.KEY) or job.get('consent50') == db.get('pause50')))
                db.put('tested', job['config'])
                db.put('auto', activate)
                if activate:
                    for (key,) in db.db.execute("SELECT id FROM jobs WHERE status='ready'").fetchall():
                        db.save(db.job(key), 'new', 'Testimport bestätigt, erneute Prüfung vor Übermittlung')
        # A legacy index patch is local bookkeeping only, not a second import.
        if reindex:
            return
        # Auxiliary receipts must never turn a proven external import into a resend.
        import safety50
        safety50.record(db, ctx, job, now)
        from imports24_journal import mark_applied
        mark_applied(db,job['id'])
        from imports23 import takeout_verified

        takeout_verified(db, job, now)
        from imports23_shares import mark_verified

        mark_verified(db, job, now)
        if job.get('rescan23'):
            from imports23_mapper import reimport_verified

            reimport_verified(db, job, now)
        elif settings['rescan_artist']:
            rescan_after_import(db, api, ctx, job)
        for prefix in ('music-check-', 'music-environment-'):
            ctx['notify'](prefix + job['id'], 'Zielbeleg des Musikimports bestätigt.', 'recovered')
        ctx['notify']('music-' + job['id'], 'Musikimport bestätigt · ' + job['row']['title'])
    elif reindex:
        raise Review('Kein eindeutiger Zielbeleg für den Medienindex')
    elif job.get('status') == 'uncertain' or settings['immediate_review'] or (
        settings['receipt_timeout'] and now - job['sent_at'] > settings['receipt_timeout']
    ):
        db.save(job, 'uncertain', 'Zielbeleg unvollständig, weitere Importe gestoppt')
    else:
        db.save(job, 'sent', 'Auftragsende, Historie oder neue Trackdatei noch ausstehend')


def failure(db, job, exc, now):
    reason = (
        str(exc)[:300] if isinstance(exc, Review) else 'Dienst- oder Dateifehler (' + type(exc).__name__ + ')'
    )
    if job['status'] == 'verified':
        return
    if job['status'] in PENDING:
        return db.save(job, 'uncertain', 'Keine Wiederholung. ' + reason)
    if job.get('prep') and not job.get('sent_at') and not isinstance(exc, Defect):
        from music_recovery import cleanup_failed

        cleanup_failed(job)
        if job.get('prep_error'):
            reason += ' · Arbeitsordner prüfen'
    if isinstance(exc, Defect):
        return db.save(job, 'quarantine', 'Arbeitskopie isoliert. ' + reason)
    count = job.get('attempts', 0)
    if (
        (isinstance(exc, Retry) or not isinstance(exc, Review))
        and count < len(db.config['retries'])
        and job['status'] == 'new'
    ):
        not_before = exc.not_before if isinstance(exc, Retry) else 0
        job.update(next=max(now + db.config['retries'][count], not_before), attempts=count + 1)
        return db.save(job, 'retry', reason)
    db.save(job, 'review', reason)


def _run_slice(ctx, tasks):
    start = ctx.get('music_turn50', 0)
    # The last slot is reserved for the original maintenance tasks.
    for i in range(start,len(tasks)):
        if tasks[i]():
            ctx['music_turn50'] = i+1
            return True
    ctx['music_turn50'] = 0
    return False


def tick(ctx):
    now = int(time.time())
    with database(ctx) as db:
        cfg = db.config
        import safety50
        if not safety50.ensure(db, ctx, now) or not cfg['enabled']:
            return
        safety50.stalled(db, ctx, now)
        safety50.replay(db, ctx)
        if db.get('manualVerifyDue25'):
            from discovery23_manual import verify_due
            verify_due(db,ctx,now)
        api = Lidarr(cfg, ctx)
        if now - db.get('last', 0) >= cfg['interval']:
            try:
                poll(db, api, now)
                db.put('error', '')
                ctx['notify']('music-queue', 'Lidarr-Warteschlange wieder vollständig abrufbar', 'recovered')
            except Exception as exc:
                db.put('error', 'Warteschlange nicht aktualisiert (' + type(exc).__name__ + ')')
                ctx['notify']('music-queue', db.get('error'), 'critical')
                return
        import music_watch45
        music_watch45.observe(db, ctx, now)
        paused = safety50.breaker(db,ctx,now)
        if paused and not db.pending():
            return
        catchup = not ctx['media_allowed']()
        if catchup:
            allowed = ctx.get('music_queue_allowed')
            if not allowed or db.get('error') or not allowed(continuing=bool(db.pending())):
                return
            # Only this queue step may use the extra slot. Recheck the live
            # guards at every checkpoint, including Lidarr's transport retries.
            ctx = dict(ctx, media_allowed=lambda: allowed(continuing=True))
            api = Lidarr(cfg, ctx)
        from helpers23 import recheck_due

        if not catchup and not paused and recheck_due(db, now):
            return
        # Select a due job before applying the page limit. Deferred retries must
        # not hide runnable jobs later in the queue or yield to background work.
        for job in db.jobs(
            """status IN ('sent','sending','uncertain','preparing','trial','approved','retry','new')
            AND (status<>'retry' OR COALESCE(CAST(json_extract(data,'$.next') AS BIGINT),0)<=?)""",
            (now,),
            limit=1,
            order="CASE WHEN status IN ('sent','sending','uncertain') THEN 0 WHEN status IN ('trial','approved') THEN 1 ELSE 2 END,updated",
        ):
            if ctx.get('progress43'):
                ctx['progress43']()
            previous_status=job['status']
            try:
                if job['status'] in PENDING:
                    reconcile(db, api, ctx, job, now)
                elif job['status'] == 'preparing':
                    safety50.resume(db, job)
                else:
                    if job['status'] == 'retry':
                        job['status'] = 'new'
                    elif job['status'] == 'new':
                        from imports24 import preferred_download
                        job = preferred_download(db, job)
                    if job.get('arr25_mapping'):
                        from arr25_import import transfer
                        transfer(db, ctx, job)
                    else:
                        process(db, api, ctx, job)
            except Exception as exc:
                failure(db, job, exc, now)
                if job['status'] == 'quarantine' and job.get('defect') and not job.get(music_auto45.KEY):
                    from music_defects import quarantine

                    try:
                        quarantine(db, api, ctx, job, now)
                    except Exception as problem:
                        reason = (
                            str(problem)
                            if isinstance(problem, Review)
                            else 'Sperre oder Suche nicht bestätigt'
                        )
                        db.save(job, 'quarantine', reason)
                if job['status'] in ('quarantine', 'uncertain'):
                    ctx['notify']('music-check-' + job['id'], job['reason'], 'critical')
            if previous_status!=job['status']:
                from imports25_results import emit,STATES
                if job['status'] in STATES:
                    emit(db,ctx,kind='Musikimport',outcome=STATES[job['status']],job=job['id'],title=job['row'].get('title'),
                         notify=job['status']!='verified',at=now,error=job['status'] in ('quarantine','uncertain'))
            break
        else:
            import recovery50
            if catchup:
                # Deferred activation and existing recovery rules have their
                # own idle, consent, mount and receipt checks. No wider scans.
                recovery50.tick(db, api, ctx, now)
                return
            import music_batch
            from music_catalog import scheduled_gaps

            import music_discovery

            import music_pipeline46
            import library47
            import music_stage56

            # Never starve a library scan behind an endless intake, or the legacy
            # batch/cleanup jobs behind a large scan. No database writes on idle.
            if _run_slice(ctx, (
                lambda: music_discovery.transfer_tick(db, api, ctx),
                lambda: music_watch45.process_due(db, api, ctx, now),
                lambda: recovery50.tick(db, api, ctx, now),
                lambda: music_pipeline46.tick(db, api, ctx, now),
                lambda: library47.tick(db, ctx, now),
                lambda: music_stage56.tick(db, api, ctx, now),
            )):
                return
            music_batch.tick(db, api, ctx, now)
            if db.get('gapWatches'):
                scheduled_gaps(db, api, ctx, now)
            import imports23

            imports23.tick(db, api, ctx, now)
            import care24
            care24.tick(db, ctx, now)
            import discard24
            discard24.tick(db, ctx, now)


def overview(db, payload):
    from music_batch43 import policy
    cfg = db.config
    locks = blocks.active(db)
    page = payload.get('page', 1)
    if type(page) is not int or not 1 <= page <= 10000:
        raise Review('Ungültige Seite')
    jobs = []
    page_jobs = list(db.jobs(limit=50, offset=(page - 1) * 50))
    with music_activation53.index_reader72(db) as reader:
        issues = [music_activation53.index_details73(db, job, reader) for job in page_jobs]
    for job, (issue, replacement) in zip(page_jobs, issues):
        plan = job.get('plan') or job.get('snapshot', {})
        jobs.append(
            dict(
                id=job['id'],
                status=job['status'],
                missing_index71=bool(issue),
                index_issue72=issue,
                superseded73=replacement['command'] if replacement else job.get('superseded73'),
                time71=job.get('time71'),
                title=job['row'].get('title', ''),
                client=job['row']['downloadClient'],
                download=job['row']['downloadId'],
                reason=job['reason'],
                updated=job['updated'],
                locked=bool(job.get('work') or job.get('block_requested') or job.get('undo_for')
                            or blocks.matches(locks, job['row'])),
                revision=plan.get('revision'),
                actions=len(plan.get('actions', [])),
                missing=len(plan.get('missing', [])),
            )
        )
    return dict(
        config={k: cfg[k] for k in DEFAULT},
        wav53=music_activation53.status(cfg),
        has_key=bool(cfg.get('secret')),
        has_sab=bool(cfg.get('sab_secret')),
        version=db.get('version'),
        last=db.get('last'),
        total=db.get('total'),
        warning=db.get('error'),
        orphan40=db.get('orphan_status40', {}),
        batch43=dict(options=policy(db), report=db.get('report43', {})),
        tested=db.get('tested') == digest(cfg),
        first_trial45=music_auto45.status(db),
        auto=db.get('auto', False),
        pending=db.pending(),
        workflow=dict(
            staged=db.db.execute("SELECT COUNT(*) FROM meta WHERE k LIKE 'audio-entry:%' AND json_extract(v,'$.status')='inspected'").fetchone()[0],
            sources=sum(bool(e.get('enabled')) for e in db.get('inputs', {}).values()),
            batch=len(db.get('batch', [])),
            retry=db.get('review23:'+digest(cfg),{}).get('auto',False),
            guards=db.get('cleanup.config',{}).get('enabled',False),
        ),
        jobs=jobs,
        page=page,
        counts=dict(db.db.execute('SELECT status,COUNT(*) FROM jobs GROUP BY status')),
        history=[
            dict(id=k, stamp=t, state=s, reason=r)
            for k, t, s, r in db.db.execute('SELECT * FROM journal ORDER BY rowid DESC LIMIT 50')
        ],
    )


def ask(db, api, ctx, job, task, payload):
    if task not in ('music.match', 'music.second', 'music.metadata', 'music.cleanup', 'music.gaps'):
        raise Review('Unbekannte Aufgabe')
    plan = job.get('plan', {})
    additional = {'tracks': plan.get('missing', [])[:20]}
    if task in ('music.match', 'music.second', 'music.metadata') and job.get('input_snapshot'):
        from music_evidence22 import evidence

        sources = []
        additional = evidence(db, api, ctx, job, payload.get('source_index'), sources=sources)
        if task == 'music.match' and sources and (
            not plan.get('tracks') or any(not t.get('title') or not t.get('artist') for t in additional['tracks'])
        ):
            from imports24 import guard
            from music_routes52 import direct
            if plan.get('policy_block') or guard(db.config, job['row']['outputPath']):
                raise Review('Geschützter Eingang')
            blocks.check(db, job['row'], api=api)
            return direct(db, api, ctx, sources, additional['tracks'])
    from ai22 import service_ai
    return service_ai(
        ctx, task,
        dict(
            title=job['row']['title'],
            artist=plan.get('artist', ''),
            album=plan.get('album', ''),
            context=job['reason'],
            **additional,
            candidates=[
                dict(id=str(t['track']), title=t['title'], status=t['status'])
                for t in plan.get('tracks', [])[:25]
            ],
        ),
    )


def approve_import(db, job, action, payload):
    cfg = db.config
    if (
        job['status'] != 'ready'
        or job.get('config') != digest(cfg)
        or not cfg['enabled']
        or not cfg['sole_owner']
        or not cfg['gate_confirmed']
        or db.pending()
        or not (cfg.get('source') or cfg.get('sab_secret') and cfg['sab_url'])
        or not payload.get('revision')
        or payload.get('revision') != job['plan']['revision']
    ):
        raise Review('Aktuelle Vorschau, bestätigter Prüfweg und Zugang zu SABnzbd erforderlich')
    if blocks.matches(blocks.active(db), job['row']):
        raise Review(blocks.REASON)
    if action == 'trial':
        if db.get('tested') == digest(cfg) or next(db.jobs("status='trial'", limit=1), None):
            raise Review('Ein Test ist bereits vorgemerkt oder abgeschlossen')
        db.put(music_auto45.KEY, None)
        job['consent50'] = db.get('pause50')
        db.save(job, 'trial', 'Testimport mit anschließender Automatik vorgemerkt')
    else:
        if db.get('tested') != digest(cfg):
            raise Review('Testimport fehlt')
        db.save(job, 'approved', 'Einzelfreigabe vorgemerkt')


def _handle(action, payload, ctx):
    if not isinstance(payload, dict):
        raise Review('Ungültige Musik-Anfrage')
    if action.startswith('audio66_'):
        import audio66
        return audio66.handle(action[len('audio66_'):], payload, ctx)
    if action.startswith('recovery50_'):
        import recovery50
        return recovery50.handle(action[len('recovery50_'):], payload, ctx)
    if action=='notification25.direct':
        import direct25
        with database(ctx) as db:
            return direct25.execute(db,ctx,payload)
    if action=='notification25':
        import decision25
        with database(ctx) as db:
            return decision25.handle(db,ctx,payload)
    if action in ('monitor45_status', 'monitor45_save'):
        import music_watch45
        with database(ctx, write=action == 'monitor45_save') as db:
            if action == 'monitor45_save':
                return music_watch45.configure(db, payload)
            return music_watch45.status(db)
    if action.startswith('helpers.'):
        import helpers23
        return helpers23.handle(action[8:], payload, ctx)
    if action.startswith('cleanup_'):
        import cleanup22

        return cleanup22.handle(action[len('cleanup_') :], payload, ctx)
    if action.startswith('discovery_'):
        import music_discovery

        return music_discovery.handle(action[len('discovery_') :], payload, ctx)
    readonly = action in ('recognition52_status', 'status', 'overview', 'list', 'history', 'csv', 'pipeline46_status',
                          'library47_status', 'library47_catalog', 'library47_detail', 'library47_findings',
                          'attention49_list', 'attention49_history')
    with database(ctx, not readonly) as db:
        if action in ('recognition52_status', 'recognition52_save'):
            import music_recognition52
            if action == 'recognition52_save':
                return music_recognition52.configure(db, ctx, payload)
            return music_recognition52.settings(db)
        if action.startswith('pipeline46_'):
            import music_pipeline46
            return music_pipeline46.handle(db, ctx, action, payload)
        if action.startswith('library47_'):
            import library47
            return library47.handle(db, ctx, action[len('library47_'):], payload)
        if action.startswith('attention49_'):
            import attention49
            return attention49.handle(db, ctx, action[len('attention49_'):], payload)
        if action.startswith('safety50_'):
            import safety50
            return safety50.handle(db, ctx, action[len('safety50_'):], payload)
        cfg = db.config
        api = Lidarr(cfg, ctx)
        if action.startswith('imports.'):
            import imports23

            return imports23.handle(db, api, ctx, action[8:], payload)
        if action.startswith('batch_'):
            import music_batch

            if not cfg['enabled']:
                raise Review('Musikprofil aktivieren')
            return music_batch.handle(db, api, ctx, action[len('batch_') :], payload)
        if action.startswith('metadata_'):
            import music_metadata

            return music_metadata.handle(db, api, ctx, action[len('metadata_') :], payload)
        if action in ('profiles', 'profile', 'inspect'):
            import music_clients

            return music_clients.handle(db, ctx, action, payload)
        if action == 'options43':
            from music_batch43 import validate
            if db.pending() or db.get('imports25.run'):
                raise Review('Erst die laufende Übertragung abschließen')
            db.put('options43', validate(payload))
            return overview(db, {})
        if action in ('status', 'overview', 'list'):
            return overview(db, payload)
        if action == 'csv':
            out = io.StringIO()
            w = csv.writer(out, delimiter=';')
            w.writerow(['Zeit', 'ID', 'Zustand', 'Grund'])
            for k, t, s, r in db.db.execute('SELECT * FROM journal ORDER BY rowid DESC LIMIT 2000'):
                w.writerow([t, k, s, ("'" + r if r.lstrip().startswith(('=', '+', '-', '@')) else r)])
            return {'csv': out.getvalue()}
        if action == 'save':
            configure(db, payload, ctx)
            return overview(db, {})
        if action == 'webhook':
            if payload.get('source') == 'tidarr':
                from music_batch import tidarr

                return tidarr(db, payload)
            # Lidarr events are wakeups only. Never accept paths, commands or identity.
            event = str(payload.get('eventType', '')).lower()
            if event == 'test':
                return {'ok': True}
            if event in ('importfailure','importfailed'):
                from imports24 import webhook

                return webhook(db, payload, int(time.time()))
            if event not in ('importfailure', 'downloadfailure', 'downloadfailed', 'importfailed'):
                raise Review('Unbekanntes Lidarr-Ereignis')
            db.put('last', 0)
            return {'ok': True}
        if action == music_auto45.KEY:
            music_auto45.configure(db, payload)
            return overview(db, {})
        if action == 'auto':
            if type(payload.get('enabled')) is not bool or (
                payload['enabled'] and db.get('tested') != digest(cfg)
            ):
                raise Review('Zuerst einen Testimport bestätigen und vollständig abgleichen')
            db.put('auto', payload['enabled'])
            if payload['enabled']:
                for (key,) in db.db.execute("SELECT id FROM jobs WHERE status='ready'").fetchall():
                    db.save(db.job(key), 'new', 'Erneute Prüfung nach Fortsetzung')
            return overview(db, {})
        if action == 'poll':
            if not cfg['enabled']:
                raise Review('Profil zuerst aktivieren')
            poll(db, api, int(time.time()))
            db.put('error', '')
            return overview(db, {})
        if action in (
            'diagnostics',
            'unmapped',
            'rescan',
            'catalog',
            'playlist',
            'discover',
            'discography',
            'aiPlaylist',
        ):
            if not cfg['enabled']:
                raise Review('Profil zuerst aktivieren')
            from music_catalog import catalog

            require_window(ctx)
            return catalog(db, api, ctx, action, payload)
        key = payload.get('id')
        job = db.job(key) if isinstance(key, str) else None
        if not job:
            raise Review('Unbekannter Import')
        if action in ('resolution_preview', 'resolution'):
            from music_recovery import resolution

            return resolution(db, api, ctx, job, payload, action == 'resolution')
        if action == 'discard_preparation':
            from music_recovery import release_preparation

            if (
                job.get('status') not in ('stopped', 'gone', 'review', 'finished', 'quarantine')
                or job.get('block_id')
                or payload.get('work') != job.get('work')
                or payload.get('confirm') is not True
            ):
                raise Review('Nur geprüfte ungesendete Kopien freigeben')
            release_preparation(job)
            db.save(job, 'stopped', 'Ungesendete Arbeitskopien entfernt')
            return overview(db, {})
        if action == 'gap_watch':
            from music_catalog import watch

            return watch(db, job, payload)
        if action == 'history':
            job['gapWatch'] = db.get('gapWatches', {}).get(job['id'], {})
            job['gapHistory'] = db.get('gaps:' + job['id'], [])
            job['index_issue72'], replacement = music_activation53.index_details73(db, job)
            if replacement:
                job['superseded73'] = replacement['command']
            return job
        if action == 'gaps':
            from music_catalog import gaps

            if not cfg['enabled'] or job['config'] != digest(cfg):
                raise Review('Aktueller Katalog und aktive Verbindung erforderlich')
            require_window(ctx)
            return gaps(db, api, ctx, job, payload.get('ai') is True)
        if action == 'ai':
            return ask(db, api, ctx, job, payload.get('task'), payload)
        if action in ('trial', 'approve'):
            blocks.check(db, job['row'], api=api)
            approve_import(db,job,action,payload)
        elif action == 'stop' and job['status'] not in (*PENDING, *FINAL):
            db.save(job, 'stopped', 'Angehalten, Quelldaten bleiben erhalten')
        elif action == 'rollback':
            from music_recovery import rollback

            if job.get('undo_for'):
                raise Review('Rücknahme bereits durchgeführt')
            rollback(db, api, ctx, job, payload)
        elif action == 'purge':
            from music_recovery import release_storage

            release_storage(db, job, int(time.time()), api=api, ctx=ctx)
        elif action == 'restore':
            from music_defects import restore

            restore(db, api, ctx, job, payload.get('block_id'))
        elif action == 'replacement':
            from music_defects import replacement

            replacement(db, ctx, job, int(time.time()))
        elif (
            action == 'retry'
            and job['status'] not in (*PENDING, 'verified', 'gone', 'held', 'closed')
            and not job.get('work')
            and not job.get('undo_for')
            and not job.get('block_requested')
        ):
            blocks.check(db, job['row'], api=api)
            job.update(attempts=0)
            job.pop('plan', None)
            db.save(job, 'new', 'Erneute Prüfung vorgemerkt')
            db.put('last', 0)
        else:
            raise Review('Aktion für diesen Zustand nicht zulässig')
        return overview(db, {})


def handle(action, payload, ctx):
    try:
        return _handle(action, payload, ctx)
    except Review as exc:
        raise ValueError(str(exc)) from None
