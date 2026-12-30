"""Opt-in queue resolver and read-only duplicate reports. At most one assessment per worker cycle."""

from imports23 import OPTIONS
import imports23_matches as matches
from music_audio import digest, Review
import music_batch
import music_metadata


def record(db, now, kind, item, state, reason, answer=None, *, ctx=None):
    decision = (answer or {}).get('decision')
    entry = dict(
        at=now,
        kind=kind,
        state='Übersprungen' if decision=='skip' else state,
        decision=decision,
        tools=(answer or {}).get('tools', []),
        title=item.get('title', '')[:180],
        artist=item.get('artist', ''),
        reason=str(reason)[:300],
        choice=(answer or {}).get('recommended'),
        confidence=(answer or {}).get('confidence'),
    )
    db.put('imports23_history', [entry, *db.get('imports23_history', [])[:199]])
    from imports24_journal import record_decision

    record_decision(db,entry,(answer or {}).get('submitted'))
    if ctx is not None:
        from imports25_results import emit
        choice = next((r.get('title') for r in item.get('choices',[]) if r.get('id')==entry['choice']),None)
        emit(db,ctx,kind=kind,outcome=entry['state'],title=entry['title'],at=now,selection=choice,
             tools=entry['tools'],classification=decision,job=(answer or {}).get('submitted'),dry=not (answer or {}).get('submitted'))


def blocked(db, now, options):
    from helpers23 import _schedule, _settings

    offset = db.get('imports23_cursor', 0)
    held_settings = _settings(db)
    from imports25 import settings as care_settings
    allow_expired=care_settings(db)['exhausted']
    jobs = list(db.jobs("status='review'", limit=40, offset=offset, order='id'))
    for job in jobs:
        if (
            job.get('config') != digest(db.config)
            or not job.get('input_snapshot')
            or job.get('plan', {}).get('triage') != 'mapping'
            or not job['plan'].get('history')
            or job.get('work')
            or job.get('plan', {}).get('policy_block')
            or job.get('pause23',{}).get('paused')
            or (_schedule(job, held_settings, now)['state']=='expired' and not allow_expired)
            or not job['row'].get('artistId')
        ):
            continue
        for index, name in enumerate(job.get('input_files', [])):
            key = 'imports23_checked:' + digest([job['id'], index])
            signature = digest([job['input_snapshot'], job['plan']['revision'], name])
            previous = db.get(key, {})
            if previous.get('signature') == signature and (
                previous.get('confirmed') or previous.get('skip') or now - previous['at'] < options['cooldown'] * 60
            ):
                continue
            return job, index, key, signature
    db.put('imports23_cursor', offset + len(jobs) if len(jobs) == 40 else 0)


def automatic(db, api, ctx, job, index, item):
    """AI can only nominate an exact, vacant track. Every source and target check is still required."""
    selected = item.get('ai', {})
    options = db.get('imports23_options', OPTIONS)
    if (
        not options['automatic']
        or item.get('catalog_title')
        or item.get('filename')
        or not db.get('auto')
        or db.get('tested') != digest(db.config)
        or selected.get('mode') != 'auto'
        or not selected.get('recommended')
        or selected['confidence'] < 0.95
    ):
        return False
    targets = [
        c
        for c in item['choices']
        if not c['existing']
        and not c['conflict']
        and c['score'] == 100
        and c['id'] == selected['recommended']
    ]
    if len(targets) != 1:
        return False
    target = targets[0]
    source = matches.recovery_file(db, api, ctx, job['id'], index)
    channel = 'Importfehler'
    revision = digest(db.config)
    key = digest([channel, source, revision, 'recovery', db.config])
    if key in db.get('staged', {}) or any(t['id'] == key for t in db.get('batch', [])):
        return False
    task = dict(
        id=key,
        channel=channel,
        revision=revision,
        source='recovery',
        file=source,
        state='working',
        config=revision,
    )
    copy = music_batch.work(db, api, ctx, task)
    proof = copy['proof']['tags']
    params = dict(
        id=copy['id'], artist=job['row']['artistId'], album=target['album_id'], track=int(target['id'])
    )
    if not all(
        proof.get(k) for k in ('musicbrainz_albumid', 'musicbrainz_releasetrackid', 'musicbrainz_trackid')
    ):
        if not db.config.get('imports24',{}).get('tag_match'):
            raise Review('Arbeitskopie zur Prüfung abgelegt. MusicBrainz-IDs unvollständig.')
        from imports24_matching import strict_target

        expected,ids = strict_target(db,api,ctx,copy)
        if any(params.get(k)!=v for k,v in expected.items()):
            raise Review('KI-Auswahl und Tag-Auswertung weichen voneinander ab.')
        proof = dict(proof,**ids)
    music_batch.check_window(ctx)
    if db.config.get('imports24',{}).get('agent_fix'):
        from imports25_resolution import correct
        copy=correct(db,api,ctx,copy,params)
        params['id']=copy['id']
    plan = music_metadata.propose(db, api, copy, params)
    if any(
        proof[k] != plan['actions'][0]['tags'][k]
        for k in ('musicbrainz_albumid', 'musicbrainz_releasetrackid', 'musicbrainz_trackid')
    ):
        raise Review('Abweichende Ausgabe oder Aufnahme. Arbeitskopie prüfen.')
    # Never infer a successful import from the POST. Reconcile checks command, file and history later.
    copy['preview'] = params['revision'] = plan['revision']
    music_metadata.store(db, copy)
    result = music_metadata.submit(db, api, ctx, copy, params)
    if result and result.get('id'):
        selected['submitted'] = result['id']
    return True


def review_file(db, api, ctx, now, job, index, key, signature):
    from music22 import refresh

    marker = dict(signature=signature, at=now)
    db.put(key, marker)
    source = job['row']
    item = {'title': source['title'] or ''}
    try:
        refresh(api, db.config, source)
        artist = api.get('artist/' + str(source['artistId']))
        if artist.get('id') != source['artistId'] or set(artist.get('tags') or []) & set(
            db.config['protected_tags']
        ):
            raise Review('Künstler geschützt oder geändert')
        item = matches.resolve(db, api, ctx, dict(job=job['id'], artist=source['artistId'], index=index), automatic_review=True)
        if item.get('ai') and item.get('recognition'):
            record(db, now, 'Import', item, 'Prüfung', item['ai']['reason'], item['ai'], ctx=ctx)
            return
        if not item['choices']:
            raise Review('Keine ähnlichen Titel gefunden')
        music_batch.check_window(ctx)
        answer = item['ai'] = matches.question(
            ctx, 'music.match', item, db.get('imports23_options', OPTIONS)
        )
        from helpers23 import _schedule, _settings
        expired=_schedule(job,_settings(db),now)['state']=='expired'
        sent = False if expired else automatic(db, api, ctx, job, index, item)
        if sent or answer.get('decision')=='skip':
            db.put(key, dict(marker, confirmed=sent, skip=answer.get('decision')=='skip'))
        if expired:
            db.put(key,dict(marker,confirmed=True,expired=True))
        record(db, now, 'Import', item, 'Übermittelt' if sent else 'Prüfung', answer['reason'], answer,ctx=ctx)
    except Exception as exc:
        record(
            db,
            now,
            'Import',
            item,
            'Offen',
            str(exc) if isinstance(exc, Review) else 'Vorgang nicht bestätigt. Importverlauf prüfen.',
            ctx=ctx,
        )


def review_gap(db, api, ctx, now, options):
    run = db.get('imports23_run', {})
    if not run or run['scope'] != matches.scope(db) or not run.get('finished') or not run['reported']:
        return False
    key = 'imports23_gap_review'
    cursor = db.get(key, {})
    session = digest([run['scope'], run['start']])
    index = cursor['index'] if cursor.get('session') == session else 0
    if index >= run['reported']:
        return False
    item = matches.report(db, dict(page=1 + index // 25))['items'][index % 25]
    db.put(key, dict(session=session, index=index + 1))
    reviewed = 'imports23_gap_checked:' + str(item['track_id'])
    old = db.get(reviewed, {})
    if old.get('key') == item['key'] and 0 <= now - old.get('at', 0) < options['cooldown'] * 60:
        return False
    db.put(reviewed, dict(at=now, key=item['key']))
    try:
        from imports25_ai import full_gap
        item=full_gap(db,api,ctx,item)
        answer = matches.question(ctx, 'music.gaps', item, options)
        matches.annotate(db, item, answer, now)
        record(db, now, 'Albumlücke', item, 'Nur Bericht', answer['reason'], answer,ctx=ctx)
    except Exception:
        record(db, now, 'Albumlücke', item, 'Offen', 'Keine Bewertung erhalten',ctx=ctx)
    return True


def schedule(db, api, ctx, now):
    options = db.get('imports23_options', OPTIONS)
    if (
        not options['resolve_ai']
        and not options['gaps_ai']
        or not ctx['media_allowed']()
        or db.pending()
        or not db.config['enabled']
        or db.get('error')
    ):
        return
    budget = db.get('imports23_budget', {})
    if now - budget.get('at', 0) < options['review_interval']:
        return
    day = now // 86400
    count = budget.get('count', 0) if budget.get('day') == day else 0
    if count >= options['daily']:
        return
    token = dict(day=day, count=count + 1, at=now)
    # Reserve the slot before calling a model. Do not retry failed calls immediately.
    db.put('imports23_budget', token)
    if count % 2 and options['gaps_ai'] and review_gap(db, api, ctx, now, options):
        return
    task = blocked(db, now, options) if options['resolve_ai'] else None
    if task:
        review_file(db, api, ctx, now, *task)
    elif options['gaps_ai'] and not count % 2 and review_gap(db, api, ctx, now, options):
        return
    else:
        db.put('imports23_budget', dict(token, count=count))
