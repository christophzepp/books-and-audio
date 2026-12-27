"""Human-labeled matching quality. Optional encrypted transcripts live separately in replay25."""
from collections import defaultdict
import csv
from datetime import datetime, timezone
import io
import json
import time
from types import SimpleNamespace

from third_party.discovery import powarr as engine
from music_audio import Review, digest
import music_care as care
from music_care import safe

STORE='musicJudgments23'
PROMPT='music.match-v1'
LIMIT=500


def recent(db,ctx):
    scopes=care.profile_scopes(ctx)
    now=int(time.time())
    saved=db.get(STORE,[])
    valid=[r for r in saved if scopes.get(r['service'])==r['scope'] and 0<=now-r['at']<90*86400]
    if len(valid)!=len(saved):
        db.put(STORE,valid)
    return valid


def reconcile(db,rows):
    """Port of Powarr llm_match_log.maintain. Only accept attributable outcomes."""
    import discovery24_queue as queue
    import discovery25_rules as policies
    cache={}
    changed=False
    for event in rows:
        key=event.get('queue')
        if not key or event.get('manual') or event.get('resolution') and not event.get('queue_label'):
            continue
        svc=event['service']
        if svc not in cache:
            cache[svc]=(db.get(queue.STORE+svc,{}),policies.get(db,svc,event['scope']))
        cases,cfg=cache[svc]
        item=cases.get(key)
        if not item or item.get('scope')!=event['scope'] or event.get('pair')!=item.get('pair'):
            continue
        result=None
        if item.get('human') and item['status'] in ('rejected','orphaned'):
            result=item['status']
        elif item.get('verified') and item['status'] in ('accepted','auto_resolved') and cfg['mark_success']:
            result=item['status']
        if result!=event.get('resolution'):
            event.update(resolution=result,queue_label=True,resolved_at=int(time.time()) if result else None)
            changed=True
    if changed:
        db.put(STORE,rows)


def review(db,ctx,service,scope,row,task='music.match',*,enforced=False):
    version=PROMPT if task=='music.match' else 'second-v1'
    started=time.monotonic()
    import discovery25_rules as policies
    import replay25
    profile,question=policies.prompt(db,service,scope,row)
    if profile!=policies.DEFAULT:
        version+='-'+digest(profile)[:10]
    try:
        with replay25.observe(profile["replay"]) as transcript:
            answer=ctx['ai_scoped'](task,question,service) if 'ai_scoped' in ctx else ctx['ai'](task,question)
        if not isinstance(answer,dict):
            raise TypeError
    except Exception:
        answer=dict(ok=False,reason='KI-Bewertung nicht verfügbar')
    duration=max(0,int((time.monotonic()-started)*1000))
    candidate=answer.get('candidate_id')
    confidence=answer.get('confidence')
    parsed=bool(answer.get('ok') is True and candidate in ('first','mismatch',None)
                and type(confidence) in (int,float) and 0<=confidence<=1)
    verdict=(candidate=='first') if parsed and candidate is not None else None
    row['explanation']=safe(answer.get('reason') if parsed else 'Keine auswertbare KI-Antwort')
    if parsed:
        if verdict is True:
            row['confidence']=confidence
        elif verdict is False:
            row['cause']='llm_disagrees'
    try:
        # Capture wrappers may return an anonymous/offline reason. Never present one as a verdict.
        records=recent(db,ctx)
        if care.profile_scopes(ctx).get(service)!=scope:
            return
        policies.record(db,ctx,service,scope,row,profile,task,answer,duration,verdict,parsed,question)
        model=safe(answer.get('model')) or 'Unbekannt'
        provider=safe(answer.get('provider')) or 'Unbekannt'
        route=safe(answer.get('route')) or 'Unbekannt'
        ident=digest([scope,service,digest(question),model,provider,route,parsed,verdict,
                      confidence if parsed else None,version,row.get('case_id'),enforced])
        row['assessment']=ident
        label=ctx['seal'](json.dumps([row['title'],row['candidate']],ensure_ascii=False))
        event=dict(id=ident,scope=scope,service=service,at=int(time.time()),label=label,
                   parse_ok=parsed,agrees=verdict,enforced=bool(enforced and verdict is not None),latency_ms=duration,
                   queue=row.get('case_id'),pair=digest([row['title'],row['candidate']]),
                   model=model,provider=provider,route=route,version=version,
                   confidence=round(confidence,3) if parsed else None,score=row['score'],resolution=None)
        if not any(x['id']==ident for x in records):
            db.put(STORE,([event]+records)[:LIMIT])
        if transcript and not answer.get('cached') and profile==policies.get(db,service,scope):
            replay25.store(db,ctx,event,transcript)
    except Exception:
        row.pop('assessment',None)
        row['log_error']=True
    return parsed


def group(items):
    result=engine._group_stats([SimpleNamespace(**entry) for entry in items])
    result['undecided']=sum(r['parse_ok'] and r['agrees'] is None for r in items)
    return result


def group_by(items,key):
    groups=defaultdict(list)
    for x in items:
        groups[key(x)].append(x)
    return [dict(key=k,**group(v)) for k,v in sorted(groups.items())]


def handle(db,ctx,action,p):
    days=p.get('days',30)
    page=p.get('page',1)
    if type(days) is not int or not 1<=days<=90 or type(page) is not int or not 1<=page<=20:
        raise Review('Zeitraum oder Seite prüfen')
    rows=recent(db,ctx)
    reconcile(db,rows)
    if action=='label':
        case=next((x for x in rows if x['id']==p['id']),None)
        outcome=p['outcome']
        if (not case or p['revision']!=digest(case) or
                outcome not in ('accepted','rejected','orphaned','pending')):
            raise Review('Bewertung hat sich geändert. Erneut laden')
        case['resolution']=None if outcome=='pending' else outcome
        case.update(manual=True,queue_label=False,resolved_at=int(time.time()) if case['resolution'] else None)
        db.put(STORE,rows)
    elif action=='clear':
        if p.get('confirm') is not True or digest(rows)!=p.get('revision'):
            raise Review('Protokoll neu laden und Löschen bestätigen')
        rows=[]
        db.put(STORE,[])
    elif action not in ('list','csv'):
        raise Review('Unbekannte Bewertungsaktion')
    subset=[r for r in rows if time.time()-r['at']<=days*86400]
    if action=='csv':
        stream=io.StringIO()
        out=csv.writer(stream,delimiter=';')
        columns=('service','provider','model','route','version','parse_ok','agrees','confidence','score','resolution','latency_ms')
        out.writerow(('UTC',*columns))
        for case in subset:
            values=[case[k] for k in columns]
            out.writerow([datetime.fromtimestamp(case['at'],timezone.utc).isoformat(),
                         *[("'"+v if type(v) is str and v.lstrip().startswith(('=','+','-','@')) else v) for v in values]])
        return dict(csv=stream.getvalue())
    result=dict(overall=group(subset),services=group_by(subset,lambda r:r['service']),
                models=group_by(subset,lambda r:r['provider']+' · '+r['model']),
                versions=group_by(subset,lambda r:r['version']),page=page,more=page*25<len(subset),
                revision=digest(rows),rows=[])
    for item in subset[(page-1)*25:page*25]:
        try:
            title,candidate=json.loads(ctx['unseal'](item['label']))
        except Exception:
            continue
        result['rows'].append(dict(title=title,candidate=candidate,revision=digest(item),
                              **{k:v for k,v in item.items() if k not in ('label','scope','pair','queue')}))
    return result
