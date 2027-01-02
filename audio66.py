"""One failed queue item per request. Runtime holds import.lock for every write."""
import hashlib
import os
import re
import secrets
import time

import music22 as music
import music_queue60 as queue
import music_recognition52 as recognition
import safety50
from music_audio import digest
from music_identity52 import _label
from music_orphans40 import need

CORRECTIONS = 'audio66.corrections'
PREVIEW = 'audio66.preview.'


def file_key(entry):
    return digest([entry['sha256'], entry['pcm']]) if entry.get('pcm') and entry.get('sha256') else ''


def source_key(sha):
    # A byte-identical copy does not need another full PCM decode for a local search hint.
    return digest(['audio66', sha]) if isinstance(sha, str) and re.fullmatch('[a-f0-9]{64}', sha) else ''


def _public(fix):
    return {k: v for k, v in fix.items() if k not in ('source69', 'size69')} if fix else None


def correction_hints(ctx, saved, items):
    """Reuse a confirmed correction only for the same bytes. Never send these hints to a model.

    Ordinary probes already have SHA and decoded PCM. For metadata-only requests a
    matching saved byte size can justify checking the already selected file, only
    under the same media gate and pinned source descriptor as fingerprinting.
    """
    from music_acoustic52 import _opened
    from pathlib import Path
    if not saved:
        return {}
    by_size = {}
    for fix in saved.values():
        if fix.get('source69') and type(fix.get('size69')) is int and fix['size69'] > 0:
            by_size.setdefault(fix['size69'], []).append(fix)
    result = {}
    for item in items:
        sha, pcm = item.get('sha256'), item.get('pcm')
        sig = item.get('signature') or ()
        fixes = []
        if sha and pcm:
            fixes = [saved[file_key(item)]] if file_key(item) in saved else []
        elif sha:
            fixes = [v for v in saved.values() if v.get('source69') and v['source69'] == source_key(sha)]
        elif (len(sig) == 6 and sig[2] in by_size and item.get('root') and item.get('rel')
              and ctx.get('media_allowed')):
            rel = Path(item['rel'])
            if rel.is_absolute() or '..' in rel.parts or not rel.parts:
                continue
            music.require_window(ctx)
            try:
                with _opened(Path(item['root']), rel, sig) as fd, os.fdopen(fd, 'rb', closefd=False) as src:
                    sha = hashlib.file_digest(src, 'sha256').hexdigest()
            except (OSError, ValueError):
                continue
            music.require_window(ctx)
            fixes = [v for v in by_size[sig[2]] if v['source69'] == source_key(sha)]
        if len(fixes) == 1:
            fix = fixes[0]
            if fix.get('artist') and fix.get('title'):
                result[item['id']] = dict(artist=fix['artist'], title=fix['title'])
    return result


def local_matches(db, entries):
    """Match only original tag text or an exact file. No model-supplied aliases."""
    table = db.get(recognition.KEY, {}).get('aliases', {})
    fixes = db.get(CORRECTIONS, {})
    for entry in entries:
        tags = entry['tags']
        artist = tags.get('artist') or tags.get('albumartist')
        alias = recognition._choices([artist], table) if artist else []
        fix = _public(fixes.get(file_key(entry)))
        yield dict(aliases=alias, fix=fix) if alias or fix else {}


def _scope(db, job):
    return digest([job, db.config, db.get('pause50'), db.get(recognition.KEY, {}).get('revision'),
                   db.get(CORRECTIONS, {}), queue.pipeline.active(db)])


def corrections(db, payload):
    rows = db.get(CORRECTIONS, {})
    if payload:
        ident = payload.get('id')
        need(payload.get('confirmed') is True and isinstance(ident, str) and ident in rows
             and payload.get('revision') == digest(rows), 'Korrekturen aktualisieren und bestätigen')
        rows.pop(ident)
        db.put(CORRECTIONS, rows)
    return dict(revision=digest(rows), corrections=[dict(id=k, **_public(v)) for k, v in rows.items()])


def _correct(db, ctx, payload, saved):
    index = payload.get('index')
    need(type(index) is int and 0 <= index < len(saved['sources']), 'Aufnahme erneut auswählen')
    source = saved['sources'][index]
    artist, title = (_label(payload.get(key)) for key in ('artist', 'title'))
    need(source['file'] and artist and title and recognition.normalize(artist) and recognition.normalize(title),
         'Vollständigen Künstler und Titel für eine lesbare Aufnahme angeben')
    if payload.get('alias') is True:
        opts = recognition.settings(db)
        aliases = [[a, b] for a, b in opts['aliases'].items()]
        aliases.append([source['artist'], artist])
        recognition.configure(db, ctx, dict(confirmed=True, aliases=aliases, revision=opts['revision'],
                                            external=opts['external']))
    else:
        rows = db.get(CORRECTIONS, {})
        need(source['file'] in rows or len(rows) < 500, 'Zuerst ältere Korrekturen entfernen')
        rows[source['file']] = dict(artist=artist, title=title, original=source['artist'],
                                    original_title=source['title'], at=int(time.time()),
                                    source69=source.get('source69'), size69=source.get('size69'))
        db.put(CORRECTIONS, rows)
    return {'saved': True}


def _run(db, ctx, payload, job, scope, saved):
    """Bind all source signatures, choices and history before the first child can be sent."""
    ctx = dict(ctx, audio66_review=digest(job))
    if payload.get('day') is True:
        ctx['media_allowed'] = lambda: queue.manual_allowed(ctx)
    need(safety50.ensure(db, ctx, int(time.time())), 'Musik-Startprüfung wiederholen')
    music.require_window(ctx)
    api = music.Lidarr(db.config, ctx)
    evidence = {}

    def inspect(entries, items, origin):
        sources = []
        for item in items:
            e, z = item['entry'], item['target'] or {}
            tags = e['tags']
            sources.append(dict(file=file_key(e), source69=source_key(e.get('sha256')), size69=e.get('size'),
                                artist=tags.get('artist') or tags.get('albumartist') or '',
                                title=tags.get('title') or '', duration=e['ms'], match=item.get('local', {}),
                                target={k: z.get(k) for k in ('artist', 'edition', 'title', 'disc', 'pos', 'tid')}
                                if z else None))
        proof = digest([entries, origin, sources, [[d['status'], d['target']] for d in items]])
        evidence.update(proof=proof, sources=sources)
        if saved:
            need(proof == saved['proof'], 'Quelle oder Zuordnung geändert. Erneut analysieren.')
            db.put(PREVIEW + job['id'], None)
            for i, d in enumerate(items):
                if d['status'] == 'candidate' and i not in saved['ready']:
                    d.update(status='held', reason='Keine geprüfte Freigabe')

    tracks = queue.execute(db, api, ctx, job, apply=bool(saved), inspect_plan=inspect)
    result = []
    for track, source in zip(tracks, evidence['sources'], strict=True):
        public = {k: v for k, v in source.items() if k not in ('source69', 'size69')}
        result.append(dict(track, **public, label=queue.LABELS.get(track['state'], track['state'])))
    if saved:
        return dict(tracks=result, applied=True)
    ready = [i for i, row in enumerate(result) if row['state'] == 'ready']
    ticket = secrets.token_hex(16)
    db.put(PREVIEW + job['id'], dict(evidence, scope=scope, ticket=ticket, ready=ready,
                                     day=payload.get('day') is True, until=time.time() + 1800))
    return dict(tracks=result, ticket=ticket, ready=len(ready))


def handle(action, payload, ctx):
    with music.database(ctx, write=action != 'status') as db:
        if action in ('status', 'forget'):
            return corrections(db, {} if action == 'status' else payload)
        need(action in ('preview', 'correct', 'apply'), 'Unbekannte Einzelaktion')
        key = payload.get('id')
        need(isinstance(key, str) and re.fullmatch('[a-f0-9]{64}', key), 'Auftragskennung prüfen')
        job = db.job(key)
        need(job and queue.eligible(db, job, review=True), 'Auftrag geändert, gesperrt oder bereits verarbeitet')
        scope = _scope(db, job)
        saved = db.get(PREVIEW + key)
        if action == 'preview':
            db.put(PREVIEW + key, None)
            return _run(db, ctx, payload, job, scope, None)
        need(saved and payload.get('confirmed') is True and saved['ticket'] == payload.get('ticket')
             and saved['scope'] == scope and saved['until'] > time.time(), 'Vorschau abgelaufen. Erneut analysieren.')
        if action == 'correct':
            result = _correct(db, ctx, payload, saved)
            db.put(PREVIEW + key, None)
            return result
        need(saved['ready'] and saved['day'] == (payload.get('day') is True), 'Freigabe und Zeitfenster prüfen')
        return _run(db, ctx, payload, job, scope, saved)
