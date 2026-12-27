"""One Lidarr edition per review, one snapshot per comparison, versioned copy operations."""
from collections import Counter, namedtuple
from third_party.care.beets.mapping import _index_mapping
import secrets
import time

from care23_beets import _text, source
from music_audio import Review, digest, norm, relative
from music_lidarr import positive
import music_batch


def find(api, cfg, p):
    """Match only artists and albums already present on the server."""
    query = p.get('query')
    if not isinstance(query,str) or not 1<=len(query.strip())<=120:
        raise Review('Namen eines Interpreten eingeben')
    aid = p.get('artist')
    if not aid:
        artists = api.get('artist')
        rows = [dict(id=positive(a['id']),name=_text(a['artistName'])) for a in artists
                if norm(query) in norm(a.get('artistName'))
                and not (set(a.get('tags',[])) & set(cfg['protected_tags']))]
    else:
        artist = api.get('artist/'+str(positive(aid)))
        if artist.get('id')!=aid or set(artist.get('tags',[])) & set(cfg['protected_tags']):
            raise Review('Geschützter Künstler')
        rows = [dict(id=positive(a['id']),name=_text(a['title']),year=str(a.get('releaseDate') or '')[:4])
                for a in api.get('album',artistId=aid) if a.get('artistId')==aid]
    return dict(rows=sorted(rows,key=lambda a:norm(a['name']))[:250],total=len(rows))


def _rank(cfg,item,track,release):
    proof = item['proof']
    tags = proof['tags']
    score, reasons = 0, []
    duration = track.get('duration')
    if type(duration) is not int or duration<=0 or not proof['rate']:
        return None
    diff = abs(proof['samples'] * 1000 / proof['rate']-duration)
    if diff>cfg['tolerance_ms']:
        return None
    for field, remote, weight in [('musicbrainz_albumid',release.get('foreignReleaseId'),15),
                                  ('musicbrainz_trackid',track.get('foreignRecordingId'),20),
                                  ('musicbrainz_releasetrackid',track.get('foreignTrackId'),25)]:
        if tags.get(field):
            if tags[field]!=remote:
                return None
            score+=weight
    if norm(tags.get('title')) and norm(tags['title']) == norm(track['title']):
        score+=25
    else:
        reasons.append('Titel')
    for k,target in [('tracknumber',track.get('trackNumber')),('discnumber',track.get('mediumNumber'))]:
        if (tags.get(k) or '').split('/')[0].lstrip('0') == str(target).lstrip('0'):
            score+=5
        else:
            reasons.append('Titelnummer' if k=='tracknumber' else 'CD')
    return dict(track=positive(track['id']), score=score+5, title=_text(track['title']),
                disc=track.get('mediumNumber'), number=_text(track.get('trackNumber')),
                diff=round(diff), exists=bool(track.get('hasFile')), reasons=reasons)


def compare(db,api,p):
    aid,album = positive(p.get('artist')),positive(p.get('album'))
    ids = p.get('ids')
    if (not isinstance(ids,list) or not 1<=len(ids)<=20 or not all(isinstance(i,str) for i in ids)
            or len(set(ids))!=len(ids)):
        raise Review('Eine bis zwanzig verschiedene Arbeitskopien wählen')
    items = [source(db,key) for key in ids]
    if any(r['status']!='inspected' or r.get('parent') or r.get('derived') for r in items):
        raise Review('Ausschließlich geprüfte ursprüngliche Kopien auswählen')
    config = db.config
    artist = api.get('artist/'+str(aid))
    if artist.get('id')!=aid or set(artist.get('tags',[])) & set(config['protected_tags']):
        raise Review('Geschützter Künstler')
    relative(artist.get('path'),config['library'])
    info,release,tracks,files = api.album(dict(artistId=aid,albumId=album))
    if info.get('artistId')!=aid or info.get('id')!=album or not release.get('foreignReleaseId'):
        raise Review('Ausgabe stimmt nicht überein')
    entries,used = [], []
    counts = Counter(item['proof'].get('pcm') for item in items)
    for item in items:
        choices = [c for t in tracks if (c:=_rank(config,item,t,release)) is not None]
        choices.sort(key=lambda c:(-c['score'],c['diff'],c['track']))
        duplicate = counts[item['proof'].get('pcm')]>1
        unique = (choices and choices[0]['score']>=30 and not duplicate
                  and (len(choices)==1 or choices[0]['score']>choices[1]['score']))
        suggested = choices[0]['track'] if unique else None
        if suggested:
            used.append(suggested)
        entries.append(dict(id=item['id'], name=_text(item['name']), title=_text(item['proof']['tags'].get('title')),
                            duplicate=duplicate, choices=choices[:40], total=len(choices), suggested=suggested))
    for entry in entries:
        if used.count(entry['suggested'])>1:
            entry['suggested']=None
    assigned = {r['suggested'] for r in entries}
    missing = [_text(t['title']) for t in tracks if t['id'] not in assigned and not t.get('hasFile')]
    bound = digest([config,aid,artist['artistName'],album,info['title'],release['foreignReleaseId'],
                    entries,missing,[(i['id'],i.get('hash')) for i in items],
                    [(t['id'],t.get('foreignRecordingId'),t.get('foreignTrackId'),t.get('trackFileId')) for t in tracks]])
    result = dict(entries=entries,artist=_text(artist['artistName']),album=_text(info['title']),
                  release=release['foreignReleaseId'],missing=missing,tracks=len(tracks),reference=bound)
    keyed = namedtuple('Item','path')
    original = [keyed(r['id']) for r in items]
    by_id = {t['id']:t for t in tracks}
    pairing = {i:by_id[r['suggested']] for i,r in zip(original,entries) if r['suggested']}
    result['index_mapping'] = _index_mapping(pairing,original,tracks)
    return result,artist,info,tracks,release


class Snapshot:
    """Reuse the just-retrieved artist, release and queue across a multi-track proposal."""
    def __init__(self,api,artist,info,tracks,release):
        self.api = api
        self.artist = artist
        self.album_data = info,release,tracks,[]
        self.jobs = None

    def get(self, route, **params):
        if route=='artist/'+str(self.artist['id']):
            return self.artist
        return self.api.get(route,**params)

    def album(self, row):
        if (row['artistId'],row['albumId'])!=(self.artist['id'],self.album_data[0]['id']):
            raise Review('Ausgabe prüfen')
        return self.album_data

    def queue(self):
        if self.jobs is None:
            self.jobs = self.api.queue()
        return self.jobs


def handle(db,ctx,action,p):
    import music22
    api = music22.Lidarr(db.config,ctx)
    music22.require_window(ctx)
    if action=='find':
        return find(api,db.config,p)
    comparison,artist,album,tracks,release = compare(db,api,p)
    if action=='compare':
        return comparison
    mapping = p.get('mapping')
    if (comparison['reference']!=p.get('reference') or not isinstance(mapping,dict) or not mapping
            or not set(mapping)<=set(p['ids']) or any(type(t) is not int for t in mapping.values())
            or len(mapping)!=len(set(mapping.values())) or db.pending()):
        raise Review('Ausgabe, Zuordnungen oder Auftragsstatus geändert. Vorschau erneut prüfen.')
    if type(p.get('replace',False)) is not bool:
        raise Review('Tag-Option prüfen')
    snapshot = Snapshot(api,artist,album,tracks,release)
    changes,proposals = [],[]
    for entry in comparison['entries']:
        ident = entry['id']
        if ident not in mapping:
            continue
        if entry['duplicate'] or mapping[ident] not in {c['track'] for c in entry['choices']}:
            raise Review('Doppelte Aufnahme oder abweichende Zuordnung')
        row = source(db,ident)
        music22.require_window(ctx)
        payload = dict(ids=[ident],artist=artist['id'],album=album['id'],track=mapping[ident])
        updates = music_batch.desired(db,snapshot,row,payload)
        if not p.get('replace'):
            if any(row['proof']['tags'].get(k) for k in updates):
                raise Review('Vorhandene Angaben weichen ab. Vor dem Überschreiben einzeln vergleichen.')
        if not updates:
            continue
        plan = music_batch.proposal(db,snapshot,ctx,payload)
        proposals.append(dict(payload,revision=plan['revision']))
        changes.extend(plan['changes'])
    if not changes:
        raise Review('Keine Änderungen in der gewählten Auswahl')
    signature = digest([comparison['reference'],mapping,p.get('replace',False),proposals])
    if action=='plan':
        ticket = dict(at=time.time(),token=secrets.token_hex(18),signature=signature)
        db.put('beets.edits',ticket)
        return dict(token=ticket['token'],changes=[{k:c[k] for k in ('name','before','after')} for c in changes])
    ticket = db.get('beets.edits',{})
    if (not ticket or ticket['token']!=p.get('token') or ticket['signature']!=signature
            or not 0<=time.time()-ticket['at']<=90 or not ctx['media_allowed']()):
        raise Review('Änderungen erneut prüfen')
    db.db.execute('BEGIN IMMEDIATE')
    try:
        db.put('beets.edits',{})
        for proposal in proposals:
            music_batch.approve(db,snapshot,ctx,proposal)
        db.db.commit()
    except Exception:
        db.db.rollback()
        raise
    return {'added':len(proposals)}
