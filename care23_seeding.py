"""Local seed policies. Pausing an eligible completed transfer is always an explicit action."""
from collections import Counter
import time
from urllib.parse import urlsplit

from ai22 import _clean
from music_audio import Review, digest
import re
import secrets
import music_clients
from third_party.care.cleanuparr.seeding import evaluate, match, number


def _extra(raw):
    tags = raw.get('tags')
    values = dict(tags=[t.strip() for t in tags.split(',')] if isinstance(tags, str) else None,
                  private=raw.get('private'), seeders=raw.get('num_complete'), finished=raw.get('progress')==1)
    last = raw.get('last_activity')
    values.update(added=raw.get('added_on'),linked=raw.get('num_seeds'),received=raw.get('completed'))
    if any(number(raw.get(k)) and raw[k] > 0 for k in ('upspeed','dlspeed')):
        values['inactive'] = 0
    elif number(last) and 0 < last <= time.time():
        values['inactive'] = (time.time()-last)/86400
    try:
        values['tracker'] = urlsplit(raw.get('tracker') or '').hostname
    except (TypeError, ValueError):
        pass
    return values


def _samples(cfg, ctx, act):
    class Session(music_clients.Session):
        def fetch(self, route, **options):
            data = super().fetch(route, **options)
            if route == '/api/v2/torrents/info':
                if len(data)>=500:
                    raise Review('Mindestens 500 Torrents. Vollständigkeit nicht belegt.')
                for t in data:
                    extra[t['hash']] = _extra(t)
            if route == '/transmission/rpc' and options.get('json', {}).get('method') == 'torrent-get':
                for t in data['arguments']['torrents']:
                    extra[t['hashString']] = dict(finished=t['percentDone']==1 and not t['error'])
            if route == '/json' and options.get('json', {}).get('method') == 'web.update_ui':
                for key, t in data['result']['torrents'].items():
                    extra[key] = dict(finished=t['progress']==100)
            return data
    extra = {}
    session = Session(cfg, ctx)
    try:
        result = []
        for record in music_clients.read(session,cfg):
            if len(result) >= 1000:
                raise Review('Clientliste zu groß für die Prüfung')
            result.append(dict(record, **extra.get(record['id'], {})))
        return act(result, session)
    except Review:
        raise
    except Exception:
        raise Review('Übertragungsstatus des Clients nicht verfügbar') from None
    finally:
        session.http.close()


def policy(cfg, p):
    def wording(value):
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= 80 or not value.isprintable():
            raise Review('Name oder Filter prüfen')
        return value.strip()
    categories=p.get('categories') or [cfg['category']]
    if not isinstance(categories,list) or len(categories)>15:
        raise Review('Kategorien prüfen')
    categories=list(dict.fromkeys(wording(s) for s in categories))
    rule = dict(name=wording(p.get('rule')), categories=categories, privacyType=p.get('privacyType'))
    if rule['privacyType'] not in ('Both','Private','Public'):
        raise Review('Sichtbarkeit prüfen')
    for k in ('trackerPatterns','tagsAny','tagsAll'):
        values = p.get(k, [])
        if not isinstance(values,list) or len(values)>30:
            raise Review('Höchstens 30 Filter je Liste')
        rule[k] = [wording(s) for s in values]
    if any(not re.fullmatch(r'[A-Za-z0-9._-]+',s) for s in rule['trackerPatterns']):
        raise Review('Tracker nur als Hostname oder Suffix eintragen')
    for k in ('priority','minSeedTime','maxSeedTime','maxRatio','minSeeders','maxInactiveDays'):
        val = p.get(k)
        low = 0 if k in ('priority','minSeedTime','minSeeders') else -1
        if not number(val) or not low <= val <= 100000 or k != 'maxRatio' and type(val) is not int:
            raise Review('Grenzwert prüfen')
        rule[k] = val
    if rule['maxSeedTime'] < 0 and rule['maxRatio'] < 0:
        raise Review('Mindestens eine aktive Grenze wählen')
    if 0 <= rule['maxSeedTime'] < rule['minSeedTime']:
        raise Review('Maximale Seeddauer vor Mindestzeit')
    return rule


def _pause(session, kind, key):
    if kind == 'qbittorrent':
        major = session.fetch('/api/v2/app/version',raw=True).strip().lstrip(b'v').split(b'.')[0]
        if major not in (b'4', b'5'):
            raise Review('Unbekannte qBittorrent-Version')
        action = 'pause' if major == b'4' else 'stop'
        if session.fetch('/api/v2/torrents/'+action,raw=True,data={'hashes':key}).strip() in (b'',b'Ok.'):
            return
    elif kind == 'transmission':
        request = dict(method='torrent-stop', arguments=dict(ids=[key]))
        if session.fetch('/transmission/rpc',json=request,auth=(session.user,session.key)).get('result')=='success':
            return
    elif kind == 'deluge':
        request = dict(method='core.pause_torrent',params=[[key]],id=3)
        reply = session.fetch('/json',json=request)
        if reply.get('id')==3 and reply.get('error') is None and 'result' in reply:
            return
    raise Review('Stopp nicht bestätigt. Client prüfen.')


def handle(db, ctx, action, p):
    import care23
    name = p.get('name')
    cfg = db.get('clients', {}).get(name) if isinstance(name, str) else None
    if not cfg or cfg['kind'] not in music_clients.PEER_CLIENTS or not cfg['category']:
        raise Review('Torrent-Profil mit eigener Musikkategorie erforderlich')
    book = db.get('care.seed', {})
    profile = digest([cfg,name])
    rules = book.get(profile, [])
    revision = digest([profile,rules])
    if action in ('seed_save','seed_drop'):
        if revision != p.get('revision'):
            raise Review('Regeln haben sich geändert. Neu laden.')
        next_rules = [r for r in rules if r['name'] != p.get('rule')]
        if action == 'seed_save':
            new = policy(cfg,p)
            if any(r['priority']==new['priority'] or r['name']==new['name'] for r in next_rules):
                raise Review('Eindeutigen Namen und freie Priorität wählen')
            next_rules.append(new)
        elif next_rules == rules:
            raise Review('Diese Regel ist nicht vorhanden')
        if len(next_rules)>40:
            raise Review('Höchstens 40 Regeln pro Client')
        rules = sorted(next_rules,key=lambda r:r['priority'])
        book[profile] = rules
        db.put('care.seed',book)
        db.put('care.seed-offer',{})
    if action not in ('seeding','seed_pause'):
        return dict(rules=rules,revision=digest([profile,rules]),category=cfg['category'])
    if not ctx['media_allowed']() or not rules:
        raise Review('Medienfenster und vorhandene Regeln prüfen')
    def assess(samples, session):
        counts = Counter(item['id'].casefold() for item in samples)
        categories={c for r in rules for c in r['categories']}
        rows, choices = [], {}
        active = {'qbittorrent':('uploading','stalledUP','forcedUP'), 'transmission':('6',), 'deluge':('Seeding',)}
        for item in samples:
            if item['category'] not in categories:
                continue
            row = dict(name=_clean(item['name']), **care23._safe(item,'state ratio seconds seeders'))
            key = item['id']
            try:
                if not key or counts[key.casefold()] != 1:
                    raise ValueError()
                rule = match(item, rules)
                if rule is not None:
                    row.update(rule=rule['name'], reason=evaluate(item, rule))
                    if (row['reason'] in ('Zielverhältnis und Mindestzeit erreicht','Maximale Seeddauer erreicht')
                            and item.get('finished') is True and re.fullmatch(r'[0-9a-fA-F]{40}',key)
                            and item.get('state') in active.get(cfg['kind'],())):
                        stamp = digest([revision,rule,key,item['name'],item['path'],item['category']])
                        choices[stamp] = key
                        row['stamp'] = stamp
                else:
                    row.update(reason='Keine Regel trifft zu')
            except ValueError:
                row.update(reason='Zuordnung oder Angaben unvollständig')
            rows.append(row)
        if action == 'seeding':
            ticket = dict(token=secrets.token_hex(18),at=time.time(),
                          choices=[r['stamp'] for r in rows[:200] if 'stamp' in r])
            db.put('care.seed-offer',ticket)
            return dict(rows=rows[:200],total=len(rows),token=ticket['token'],category=cfg['category'],
                        unresolved=sum(not i['category'] or not i['path'] for i in samples)
                        if cfg['kind']=='amule' else 0)
        offer = db.get('care.seed-offer',{})
        stamp = p.get('stamp')
        if (p.get('confirm') is not True or not offer or offer['token']!=p.get('token')
                or stamp not in offer['choices'] or stamp not in choices
                or not 0 <= time.time()-offer['at'] <= 60 or not ctx['media_allowed']() or db.pending()):
            raise Review('Stopp-Vorschlag abgelaufen oder Status geändert. Neu prüfen.')
        db.put('care.seed-offer',{})
        _pause(session,cfg['kind'],choices[stamp])
        if ctx.get('notify'):
            ctx['notify']('seed-stop-'+stamp[:16], 'Seeding nach bestätigter Regel pausiert · '+name)
        return dict(accepted=True)
    return _samples(cfg,ctx,assess)
