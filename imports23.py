"""Import policies, queue census and post-Takeout searches, scoped to the current music profile."""

from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone

from music_audio import Review, Retry, digest
from music_lidarr import positive
from third_party.imports import rules, queue_check
from third_party.importarr.importarr import triage

LABELS = {
    'records': 'Vinyl und LP',
    'instrumental': 'Instrumentalfassung',
    'karaoke': 'Karaoke und Cover',
    'remix': 'Remix',
    'singles': 'Single',
}
POLICY = {
    'ACTIVE_FILTERS': [],
    'SINGLES_MAX_TRACKS': 2,
    **{key: [] for key in rules.CONFIG_WORD_LISTS.values()},
    **{key: rules.LET_THROUGH_DEFAULTS[name] for name, key in rules.LET_THROUGH_KEYS.items()},
    'exceptions': {key: [] for key in LABELS},
}
OPTIONS = {
    'interval': 0,
    'similarity': 82,
    'confidence': 85,
    'cooldown': 720,
    'resolve_ai': False,
    'gaps_ai': False,
    'automatic': False,
    'daily': 10,
    'review_interval': 900,
    'takeout_search': False,
    'media': [],
    'countries': [],
    'ignored_media': [],
    'duplicate_action': 'skip',
    'match_percent': 90,
}
RANGES = {
    'interval': (900, 2592000),
    'similarity': (65, 100),
    'confidence': (60, 100),
    'daily': (1, 500),
    'review_interval': (60, 86400),
    'cooldown': (0, 43200),
    'match_percent': (50, 100),
}


def words(values, wild=False):
    if (
        not isinstance(values, list)
        or len(values) > 30
        or any(
            not isinstance(v, str)
            or not v.strip()
            or not v.isprintable()
            or len(v) > 60
            or v.count('*') > int(wild)
            or v.strip() == '*'
            for v in values
        )
    ):
        raise Review('Ungültige Wortliste. Maximal 30 Begriffe mit je 60 Zeichen.')
    return list(dict.fromkeys(' '.join(v.split()) for v in values))


def validated(policy):
    if not isinstance(policy, dict) or not policy.keys() <= POLICY.keys():
        raise Review('Ungültige Filterliste')
    out = POLICY | policy
    active = words(out['ACTIVE_FILTERS'])
    if any(v not in LABELS for v in active):
        raise Review('Unbekannter Filter')
    out['ACTIVE_FILTERS'] = active
    n = out['SINGLES_MAX_TRACKS']
    if type(n) is not int or not 0 <= n <= 10:
        raise Review('Für Singles 0 bis 10 Titel wählen')
    for key in rules.CONFIG_WORD_LISTS.values():
        out[key] = words(out[key])
    for key in rules.LET_THROUGH_KEYS.values():
        out[key] = words(out[key], True)
    exceptions = out['exceptions']
    if not isinstance(exceptions, dict) or not exceptions.keys() <= LABELS.keys():
        raise Review('Lidarr-Tag-Ausnahme ungültig')
    for ids in exceptions.values():
        if (
            not isinstance(ids, list)
            or len(ids) > 50
            or any(type(i) is not int or i < 1 or i > 2147483647 for i in ids)
        ):
            raise Review('Nur positive Lidarr-Tagnummern angeben')
    out['exceptions'] = {k: exceptions.get(k, []) for k in LABELS}
    return out


def profile_change(db, old, new):
    """Keep inactive preferences. Never transfer authorizations or local Lidarr tag IDs to a new service."""
    import imports24

    imports24.invalidate(db)
    identity = ('url', 'secret', 'client', 'source_profile', 'inbox', 'stage', 'category', 'library')
    if any(old.get(k) != new.get(k) for k in identity):
        if new.get('imports24'):
            new['imports24'] = dict(new['imports24'], tag_match=False, recalculate=False, takeout_flac=False,
                                    agent_fix=False, expanded=False, loose_score=0)
        if db.get('imports23_shares'):
            db.put('imports23_shares', {})
        opts = db.get('imports23_options', {})
        if opts:
            db.put(
                'imports23_options',
                dict(
                    opts, resolve_ai=False, gaps_ai=False, automatic=False, takeout_search=False, interval=0
                ),
            )
        if new.get('imports23'):
            new['imports23'] = dict(new['imports23'], exceptions={k: [] for k in LABELS})
    if db.get('imports23_run'):
        db.put('imports23_run', {})


def config(db):
    return deepcopy(
        {
            'policy': db.config.get('imports23', POLICY),
            'options': OPTIONS | db.get('imports23_options', {}),
            'labels': LABELS,
            'keys': rules.CONFIG_WORD_LISTS,
            'defaults': POLICY,
            'revision': digest([db.config, db.get('imports23_options')]),
        }
    )


def configure(db, p):
    if p.get('revision') != config(db)['revision']:
        raise Review('Einstellungen geändert, neu öffnen')
    policy = validated(p.get('policy'))
    options = p.get('options')
    if not isinstance(options, dict) or options.keys() != OPTIONS.keys():
        raise Review('Unvollständige Einstellungen')
    for k, (lo, hi) in RANGES.items():
        v = options[k]
        if type(v) is not int or not (lo <= v <= hi or k == 'interval' and v == 0):
            raise Review(f'Wert außerhalb des Bereichs {lo} bis {hi}')
    from third_party.imports import beets_step

    for k in ('media', 'countries', 'ignored_media'):
        options[k] = words(options[k])
        if any(not beets_step._SAFE_WORD.fullmatch(v) for v in options[k]):
            raise Review('Bei Beets kurze Medien- und Länderkürzel mit lateinischen Buchstaben wählen')
    if options['duplicate_action'] not in beets_step.DUPLICATE_ACTIONS:
        raise Review('Unbekannte Beets-Dublettenregel')
    if options['duplicate_action'] == 'remove' and p.get('remove_confirm') is not True:
        raise Review('Ersetzen von Arbeitskopien im privaten Beets-Verzeichnis gesondert bestätigen')
    if set(x.casefold() for x in options['media']) & set(x.casefold() for x in options['ignored_media']):
        raise Review('Ein Medium ist gleichzeitig bevorzugt und ausgeschlossen')
    if any(type(options[k]) is not bool for k in ('takeout_search', 'resolve_ai', 'gaps_ai', 'automatic')):
        raise Review('Ungültige Automatik')
    if options['automatic'] and not options['resolve_ai']:
        raise Review('Für die Automatik den KI-Vergleich aktivieren')
    old = db.get('imports23_options', OPTIONS)
    if (
        any(options[k] and not old[k] for k in ('resolve_ai', 'gaps_ai', 'automatic', 'takeout_search'))
        and p.get('confirm') is not True
    ):
        raise Review('Geplante Prüfungen und Downloads ausdrücklich bestätigen')
    if policy != db.config.get('imports23', POLICY):
        if db.pending():
            raise Review('Übermittelte Aufträge zuerst prüfen')
        import imports24

        imports24.invalidate(db)
        db.config['imports23'] = policy
        db.put('config', db.config)
        db.put('auto', False)
        db.put('tested', None)
        db.put('last', 0)
        db.put('imports23_run', {})
    if db.get('imports23_options', OPTIONS) != options:
        db.put('imports23_options', options)
        db.put('imports23_run', {})
    return config(db)


def filter_reason(cfg, artist, album, titles, count=None):
    policy = cfg.get('imports23')
    if not policy:
        return
    tags = set(artist.get('tags') or [])
    active = [cat for cat in policy['ACTIVE_FILTERS'] if not tags.intersection(policy['exceptions'][cat])]
    if not active:
        return
    effective = dict(policy, ACTIVE_FILTERS=active)
    category = rules.filter_hit(album.get('title', '')[:500], effective)
    if (
        not category
        and 'singles' in active
        and (
            (count is not None and 0 < count <= policy['SINGLES_MAX_TRACKS'])
            or str(album.get('albumType')).lower() == 'single'
        )
    ):
        category = 'singles'
    for title in titles:
        if category:
            break
        category = rules.filter_hit(str(title)[:500], effective, track=True)
    if category:
        return 'Lidarr Cleaner · ' + LABELS[category]


def partial_allowed(db, row, choice, track=None, release=None):
    """The one non-fatal Importarr exception, limited to verified Takeout tracks."""
    task = row.get('batch') or {}
    source = db.get('inputs', {}).get(task.get('channel'), {})
    objections = choice.get('rejections') or []
    if (
        task.get('source') != 'download'
        or source.get('kind') != 'takeout'
        or not source.get('enabled')
        or not objections
        or not all(
            isinstance(r, dict) and str(r.get('reason')).strip().casefold() == 'has missing tracks'
            for r in objections
        )
    ):
        return False
    from music_batch import profile_revision

    if task.get('revision') != profile_revision(source):
        return False
    tags = row['proof']['tags']
    if not tags.get('musicbrainz_albumid') or not tags.get('musicbrainz_releasetrackid'):
        return False
    if track is None:
        # Preliminary discovery only. propose() checks actual release and track IDs below.
        return True
    return bool(
        tags['musicbrainz_albumid'] == release.get('foreignReleaseId')
        and tags['musicbrainz_releasetrackid'] == track.get('foreignTrackId')
        and not track.get('trackFileId')
        and not track.get('hasFile')
    )


def inspect_plan(cfg, artist, album, preview, row, result):
    """Classify without trusting a positive verdict as permission to import."""
    from imports24_matching import reasons
    from pathlib import PurePosixPath

    incoming={str(PurePosixPath(row.get('outputPath') or '')/name):name for name in result['incoming']}
    relevant = [x for x in preview if not x.get('additionalFile')
                and (not row.get('outputPath') or x.get('path') in incoming)]
    if not relevant:
        raise Retry('Noch keine Dateien in Lidarr. Erneute Prüfung nach der Wartezeit.')
    verdict = triage.classify_candidates(relevant)
    result['triage'] = verdict.cls
    notes = {incoming[x['path']]:reasons(x) for x in relevant
             if x.get('path') in incoming and x.get('rejections')}
    if notes:
        result['rejections24'] = notes
    if verdict.cls == 'env':
        result['issues'].insert(0, 'Importarr · Speicher, Einbindung oder Zugriffsrechte prüfen')
    if any('still being unpacked' in str(reason).lower() for reason in verdict.reasons):
        raise Retry('Das Paket wird noch entpackt')
    titles = [row.get('title'), *result['incoming'], *(a['tags']['title'] for a in result['actions'])]
    problem = filter_reason(cfg, artist, album, titles, len(result['incoming']))
    if problem:
        result['policy_block'] = True
        result['issues'].insert(0, problem)
    from imports24 import evaluate

    evaluate(cfg, artist, album, relevant, row, result)


def census(db, rows, now):
    from music22 import identity

    previous = db.get('imports23_census', {})
    before = (
        {r['key']: r for r in previous.get('rows', [])}
        if previous.get('scope') == digest(db.config)
        else {}
    )
    ids = [
        identity(db.config, r)
        for r in rows
        if r.get('downloadClient') == db.config['client'] and r.get('downloadId')
    ]
    statuses = {}
    for start in range(0, len(ids), 300):
        part = ids[start : start + 300]
        statuses.update(
            db.db.execute(
                'SELECT id,status FROM jobs WHERE id IN (' + ','.join('?' * len(part)) + ')', part
            )
        )
    report = []
    for r in rows:
        key = digest([db.config['url'], r.get('id'), r.get('downloadId'), r.get('downloadClient')])
        job = (
            identity(db.config, r)
            if r.get('downloadClient') == db.config['client'] and r.get('downloadId')
            else None
        )
        stage = r.get('trackedDownloadState')
        if r.get('status') == 'failed' or stage == 'downloadFailed':
            status = 'Download fehlgeschlagen'
        elif stage in ('importing', 'imported', 'importPending'):
            status = 'Lidarr zuständig'
        elif statuses.get(job) in (
            'sent',
            'verified',
            'trial',
            'approved',
            'sending',
            'preparing',
            'finished',
            'held',
            'stopped',
            'quarantine',
        ):
            status = 'Bearbeitet'
        elif not r.get('artistId') or not r.get('albumId'):
            status = 'Zuordnung fehlt'
        elif r.get('status') != 'completed':
            status = 'Download läuft'
        elif not r.get('outputPath'):
            status = 'Ohne Ordner'
        elif stage == 'importFailed':
            status = 'Import blockiert'
        else:
            status = 'Weitere Prüfung'
        prior = before.get(key, {})
        since = prior.get('since', now) if prior.get('status') == status else now
        days = queue_check.days_in_queue(r, datetime.fromtimestamp(now, timezone.utc))
        added = round(now - days * 86400) if days is not None else None
        size = r.get('size')
        left = r.get('sizeleft')
        percent = None
        if type(size) in (float, int) and type(left) in (float, int) and size > 0 and 0 <= left <= size:
            percent = round((1 - left / size) * 100, 1)
        report.append(
            dict(
                key=key,
                status=status,
                since=since,
                added=added,
                title=str(r.get('title') or 'Ohne Titel')[:180],
                client=str(r.get('downloadClient') or 'Unbekannt')[:100],
                percent=percent,
                eta=str(r.get('timeleft') or '')[:32],
                job=job or '',
            )
        )
    from imports24 import compare_downloads

    compare_downloads(db, rows, report)
    if report != previous.get('rows') or previous.get('scope') != digest(db.config):
        db.put('imports23_census', dict(scope=digest(db.config), rows=report))


def takeout_verified(db, job, now):
    task = job.get('takeout23')
    if (
        not task
        or not db.get('imports23_options', OPTIONS)['takeout_search']
        or job['config'] != digest(db.config)
    ):
        return
    # Debounce at album scope. A second verified song extends the waiting period.
    key = 'imports23_search:' + digest(
        [job['config'], task['channel'], task['revision'], job['row']['albumId']]
    )
    if db.get(key, {}).get('state') in ('sent', 'sending', 'unknown', 'completed', 'failed'):
        return
    db.put(key, dict(state='waiting', after=now + db.config['search_delay'], job=job['id']))


def search_tick(db, api, ctx, now):
    from music_batch import check_window, profile_revision

    cfg = db.config
    if (
        not db.get('imports23_options', OPTIONS)['takeout_search']
        or db.pending()
        or not cfg['searches']
        or not db.get('auto')
        or not cfg['sole_owner']
        or not cfg['gate_confirmed']
        or db.get('tested') != digest(cfg)
    ):
        return False
    for (key,) in db.db.execute(
        "SELECT k FROM meta WHERE k LIKE 'imports23_search:%' AND json_extract(v,'$.state')='waiting' AND json_extract(v,'$.after')<=? LIMIT 20",
        (now,),
    ).fetchall():
        state = db.get(key)
        job = db.job(state['job'])
        task = (job or {}).get('takeout23') or {}
        profile = db.get('inputs', {}).get(task.get('channel'), {})
        if (
            not job
            or job['status'] != 'verified'
            or job['config'] != digest(cfg)
            or not profile.get('enabled')
            or profile.get('kind') != 'takeout'
            or task['revision'] != profile_revision(profile)
        ):
            db.put(key, dict(state, state='cancelled'))
            continue
        if any(t.get('state') in ('waiting', 'working') for t in db.get('batch', [])):
            return False
        check_window(ctx)
        state['after'] = now + cfg['search_delay']
        db.put(key, state)
        album, release, tracks, files = api.album(job['row'])
        known = {f['id'] for f in files if f.get('path')}
        imported = job['plan']['actions'][0]['track']
        if (
            album.get('monitored') is not True
            or release['id'] != job['plan']['release']
            or not any(
                t['id'] == imported and t.get('hasFile') and t.get('trackFileId') in known for t in tracks
            )
            or not any(t.get('hasFile') is False and not t.get('trackFileId') for t in tracks)
        ):
            db.put(key, dict(state, state='skipped'))
            continue
        import music_blocks32
        if album['id'] in music_blocks32.reserved(db) or any(r.get('albumId') == album['id'] for r in api.queue()):
            continue
        # Share the daily per-album budget with the existing defect replacement mechanism.
        budget = 'budget:' + digest([cfg['url'], cfg['category'], album['id']])
        attempts = [t for t in db.get(budget, []) if now - 86400 < t <= now]
        if len(attempts) >= cfg['searches'] or attempts and now - max(attempts) < cfg['search_delay']:
            continue
        api.check_idle()
        check_window(ctx)
        db.put(budget, [*attempts, now])
        db.put(key, dict(state, state='sending'))
        try:
            cmd = api.call('command', data={'name': 'AlbumSearch', 'albumIds': [album['id']]})
            db.put(key, dict(state, state='sent', command=positive(cmd['id'])))
        except Exception:
            db.put(key, dict(state, state='unknown'))
            raise
        return True
    return False


def search_status(db, api, p):
    command = positive(p.get('command'))
    record = db.db.execute(
        "SELECT k FROM meta WHERE k LIKE 'imports23_search:%' AND json_extract(v,'$.state')='sent' AND json_extract(v,'$.command')=? ORDER BY rowid DESC LIMIT 1",
        (command,),
    ).fetchone()
    if not record:
        raise Review('Kein offener Suchauftrag')
    key = record[0]
    state = db.get(key)
    job = db.job(state['job'])
    if not job or job.get('config') != digest(db.config):
        raise Review('Verbindung seit der Suche geändert')
    result = api.get('command/' + str(command))
    if result.get('id') != command or result.get('name', 'AlbumSearch') != 'AlbumSearch':
        raise Review('Lidarr-Auftrag nicht eindeutig')
    if result.get('status') in ('completed', 'failed', 'aborted', 'cancelled'):
        state['state'] = (
            'completed'
            if result['status'] == 'completed' and result.get('result') != 'unsuccessful'
            else 'failed'
        )
        db.put(key, state)
    return state


def tick(db, api, ctx, now):
    if db.pending() or not ctx['media_allowed']():
        return
    import imports23_matches
    import imports23_review
    import imports23_mapper
    import imports23_shares
    import imports24
    import imports25
    import imports25_mapper

    try:
        imports25.tick(db,api,ctx,now)
        imports25_mapper.tick(db,api,ctx,now)
    except Exception:
        ctx['notify']('imports25-warning','Importpflege angehalten. Clientzugänge und Laufbericht prüfen.', 'info')

    try:
        imports24.tick(db, api, ctx, now)
    except Exception:
        ctx['notify']('imports24-warning', 'Musik · Lauf konnte nicht fortgesetzt werden. Laufbericht und Profil prüfen.', 'info')

    try:
        imports23_shares.tick(db, ctx, now)
        if not search_tick(db, api, ctx, now) and not imports23_mapper.schedule(db, api, ctx):
            imports23_matches.schedule(db, api, ctx, now)
            imports23_review.schedule(db, api, ctx, now)
    except Exception:
        ctx['notify'](
            'imports23-warning',
            'Musik · Zusätzliche Suche oder Katalogprüfung nicht bestätigt. Verlauf prüfen.',
            'info',
        )


def handle(db, api, ctx, action, p):
    if action.startswith('care.'):
        import imports25
        return imports25.handle(db, api, ctx, action[5:], p)
    if action=='decisions':
        from imports24_journal import page

        return page(db,p)
    if action.startswith('runs.'):
        import imports24

        return imports24.handle(db, api, ctx, action[5:], p)
    if action in ('shares', 'share_settings'):
        import imports23_shares

        return imports23_shares.settings(db, p if action == 'share_settings' else None)
    if action == 'settings':
        return config(db)
    if action == 'configure':
        return configure(db, p)
    if action == 'beets_config':
        import imports23_mapper

        return imports23_mapper.beet_settings(config(db)['options'])
    if not db.config['enabled']:
        raise Review('Musikprofil aktivieren')
    if action == 'search_status':
        return search_status(db, api, p)
    if action == 'inventory':
        from imports23_inventory import inspect

        return inspect(db, api, ctx, p)
    if action in ('clients', 'add_client'):
        from music_clients import lidarr_defaults

        return lidarr_defaults(db, api, ctx, p, add=action == 'add_client')
    if action == 'queue':
        snapshot = db.get('imports23_census', {})
        rows = snapshot.get('rows', []) if snapshot.get('scope') == digest(db.config) else []
        refs = {r['job']: r for r in rows if r.get('job')}
        ids = list(refs)
        for start in range(0, len(ids), 300):
            part = ids[start : start + 300]
            sql = (
                "SELECT id,json_extract(data,'$.plan.triage'),substr(json_extract(data,'$.reason'),1,180) FROM jobs WHERE id IN ("
                + ','.join('?' * len(part))
                + ')'
            )
            for key, kind, reason in db.db.execute(sql, part):
                refs[key].update(triage=kind, reason=reason)
        return dict(
            rows=rows,
            counts=dict(Counter(r['status'] for r in rows)),
            blocked=sum(r['status'] in ('Import blockiert', 'Download fehlgeschlagen', 'Zuordnung fehlt', 'Ohne Ordner')
                        for r in rows),
            at=db.get('last'),
            warning=db.get('error'),
            history=db.get('imports23_history', []),
            searches=[
                db.get(k)
                for (k,) in db.db.execute(
                    "SELECT k FROM meta WHERE k LIKE 'imports23_search:%' ORDER BY rowid DESC LIMIT 50"
                )
            ],
        )
    if action == 'tags':
        return {
            'tags': [
                {'id': positive(x['id']), 'label': str(x.get('label', ''))[:100]}
                for x in api.get('tag')[:300]
            ]
        }
    if action.startswith('mapper.'):
        import imports23_mapper

        return imports23_mapper.handle(db, api, ctx, action[7:], p)
    import imports23_matches

    return imports23_matches.handle(db, api, ctx, action, p)
