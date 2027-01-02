"""Shared music identification. Hints name candidates, never grant import authority."""
import re
import secrets
import unicodedata
from pathlib import Path

from music_audio import Review
from music_orphans40 import need

KEY = 'recognition52'
SUMMARY = KEY + '.archive'


def normalize(value):
    text = unicodedata.normalize('NFKD', str(value or '').casefold().replace('&', ' and '))
    return ''.join(c for c in text if c.isalnum())


def parse_filename(filename):
    """Do not infer an artist from a track number or a parent directory."""
    if not filename or '/' in filename or '\\' in filename:
        return '', ''
    stem = re.sub(r'\.(mp3|m4a|wav|wma|flac|ogg|opus|aac|alac|aiff)$', '', filename, flags=re.I)
    stem = re.sub(r'^\s*(?:(?:cd|disc)?\d{1,2}[-_.])?\d{1,3}(?:[ ._-]+)', '', stem, flags=re.I)
    stem = re.sub(r'\s+\(\d{1,2}\)$', '', stem.strip()).replace('_', ' ')
    parts = re.split(r'\s+[-–—]\s+', stem, maxsplit=1)
    artist, title = parts if len(parts) == 2 else ('', stem)
    if re.fullmatch(r'(?:track|titel|unknown|audio|untitled)?\s*\d*', title, re.I):
        title = ''
    return artist.strip(), title.strip()


def settings(db):
    value = db.get(KEY, {})
    return dict(revision=value.get('revision', ''), aliases=value.get('aliases', {}),
                external=bool(value.get('external')), key_set=bool(value.get('sealed')), user_set=bool(value.get('user_sealed')),
                report=db.get(SUMMARY, {}))


def configure(db, ctx, data):
    from music_identity52 import _label
    old = db.get(KEY, {})
    need(data.get('confirmed') is True and data.get('revision') == old.get('revision', ''),
         'Einstellungen neu laden und bestätigen')
    aliases = data.get('aliases')
    need(isinstance(aliases, list) and len(aliases) <= 500, 'Höchstens 500 Künstleraliase')
    index, names = {}, set()
    for pair in aliases:
        need(type(pair) is list and len(pair) == 2, 'Alias und Künstlername angeben')
        a, b = map(_label, pair)
        need(normalize(a) and normalize(b) and normalize(a) not in names and normalize(a) != normalize(b),
             'Alias ungültig oder mehrfach vergeben')
        index[a] = b
        names.add(normalize(a))
    need(not names.intersection(map(normalize, index.values())), 'Alias muss auf einen Hauptnamen zeigen')
    key = data.get('key', '')
    need(isinstance(key, str) and (not key or re.fullmatch(r'[A-Za-z0-9_-]{6,128}', key)),
         'AcoustID-Anwendungsschlüssel prüfen')
    sealed = ctx['seal'](key) if key else old.get('sealed', '')
    user = data.get('user_key', '')
    need(isinstance(user, str) and (not user or re.fullmatch(r'[A-Za-z0-9._-]{4,128}', user)),
         'AcoustID-Nutzerschlüssel prüfen')
    personal = ctx['seal'](user) if user else old.get('user_sealed', '')
    if data.get('forget') is True:
        sealed = personal = ''
    enabled = data.get('external')
    need(type(enabled) is bool and (not enabled or sealed), 'AcoustID benötigt einen Anwendungsschlüssel')
    db.put(KEY, dict(revision=secrets.token_hex(12), aliases=index, sealed=sealed, user_sealed=personal, external=enabled))
    return settings(db)


def _choices(names, table):
    known = {normalize(x) for x in names if x}
    return sorted({b for a, b in table.items() if normalize(a) in known} |
                  {a for a, b in table.items() if normalize(b) in known})[:8]


def recognize(ctx, items, *, openai_only=False, refresh=False):
    """Items without a file descriptor still receive the same metadata analysis.

    A caller must explicitly supply the basename/artist label. Never derive them
    from rel, which may be for offline analysis only. No path is passed to the AI.
    """
    import music22
    import audio66
    import music_identity52
    import music_acoustic52
    import music_pipeline46
    from music_batch43 import policy

    items = list(items)
    if not items:
        return {}
    with music22.database(ctx, False) as db:
        cfg = db.get(KEY, {})
        saved = db.get(audio66.CORRECTIONS, {})
        opts = music_pipeline46.active(db) or {}
        fp = bool(opts.get('fingerprints') and policy(db)['fingerprints'])
    key = None
    if fp and cfg.get('external') and cfg.get('sealed'):
        key = {'app': ctx['unseal'](cfg['sealed'])}
        if cfg.get('user_sealed'):
            key['user'] = ctx['unseal'](cfg['user_sealed'])
    if not opts.get('ai'):
        raise Review('KI-Auswertung im Musikprofil deaktiviert')
    hints = audio66.correction_hints(ctx, saved, items)
    results = _recognize(items, cfg.get('aliases', {}), fp, key,
                         lambda *a, **k: music_acoustic52.observe(ctx, *a, **k),
                         lambda data: music_identity52.identify(ctx, data, openai_only=openai_only, refresh=refresh))
    for key, hint in hints.items():
        results[key]['correction69'] = hint
    return results


def _recognize(items, aliases, fp, key, observe, identify):
    from music_identity52 import _label
    data, proof = [], {}
    for item in items:
        ident = item['id']
        need(isinstance(ident, str) and ident and ident not in proof, 'Doppelte Dateikennung')
        row = {k: item.get(k) or '' for k in ('artist', 'title', 'album', 'folder', 'filename', 'duration')}
        row['filename'] = _label(row['filename'], 240, filename=True)
        row['folder'] = _label(row['folder'])
        raw_artist, raw_title = parse_filename(row['filename'])
        explicit = _choices([row['artist'], raw_artist, row['folder']], aliases)
        row['aliases'] = list(dict.fromkeys([*explicit, *(item.get('aliases') or [])]))
        row['artist'] = row['artist'] or raw_artist or row['folder']
        row['title'] = row['title'] or raw_title
        row.update(id=ident, candidates=list(item.get('candidates') or []))
        acoustic = dict(status='off', matches=[], recordings=[], external='off')
        if fp and all(item.get(k) for k in ('root', 'rel', 'signature', 'duration')):
            try:
                acoustic = observe(Path(item['root']), Path(item['rel']), item['signature'], item['duration'],
                                   metadata=dict(artist=item.get('artist') or '', title=item.get('title') or '',
                                                 musicbrainz_trackid=item.get('recording') or ''),
                                   acoustid_key=key)
            except (OSError, Review):
                acoustic['status'] = 'held'
        if row['filename']:
            row['matches'] = list(acoustic.get('matches') or [])[:4]
        # A filename or folder alias must never override a contradictory artist tag.
        proof[ident] = dict(acoustic=acoustic, confirmed_aliases=explicit,
                            artist_aliases72=_choices([item.get('artist')], aliases),
                            file_artist=raw_artist, file_title=raw_title)
        data.append(row)
    result = identify(data)
    need(set(result) == set(proof), 'Antwort unvollständig')
    return {i: dict(result[i], **proof[i]) for i in proof}
