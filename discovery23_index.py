"""Resumable, bounded local media inventory. A scan only replaces a finished generation at EOF."""
import csv
import io
import json
import secrets
import sqlite3
import time

from third_party.discovery import powarr as engine
from music22 import require_window
from music_audio import Review, digest
import music_care as care
import discovery25_health as health

KINDS = ('Movie', 'Series', 'Episode', 'MusicArtist', 'MusicAlbum', 'Audio')
LEAVES = ('Movie','Episode','Audio')
TABLES = ('inventory23','index23','growth23','mark23','series25','watched25') + health.TABLES
SCHEDULE = 'librarySchedule23'


def schema(sql):
    health.schema(sql)
    sql.executescript("""
    CREATE TABLE IF NOT EXISTS inventory23(
        service TEXT, kind TEXT, generation TEXT, id TEXT, family TEXT, title TEXT, parent TEXT,
        bytes INTEGER, plays INTEGER, score REAL, version TEXT, PRIMARY KEY(service,kind,generation,id));
    CREATE INDEX IF NOT EXISTS family23 ON inventory23(service,kind,generation,family);
    CREATE TABLE IF NOT EXISTS watched25(
        service TEXT, kind TEXT, generation TEXT, family TEXT, last TEXT,
        PRIMARY KEY(service,kind,generation,family));
    CREATE TABLE IF NOT EXISTS series25(
        service TEXT, kind TEXT, generation TEXT, id TEXT, family TEXT, seen TEXT, item TEXT,
        PRIMARY KEY(service,kind,generation,id));
    CREATE INDEX IF NOT EXISTS seen25 ON series25(service,kind,generation,family,seen);
    CREATE TABLE IF NOT EXISTS index23(
        service TEXT, kind TEXT, scope TEXT, generation TEXT, stamp INTEGER,
        building TEXT, page INTEGER, expected INTEGER, params TEXT, PRIMARY KEY(service,kind));
    CREATE TABLE IF NOT EXISTS growth23(
        service TEXT, kind TEXT, day INTEGER, size INTEGER, PRIMARY KEY(service,kind,day));
    CREATE TABLE IF NOT EXISTS mark23(
        service TEXT, kind TEXT, id TEXT, version TEXT, action TEXT, until INTEGER,
        PRIMARY KEY(service,kind,id));
    """)


def clear(sql,service,kind=None):
    from discovery25_history import TABLES as HISTORY_TABLES
    for table in (TABLES if kind else TABLES + HISTORY_TABLES):
        if sql.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():
            if kind:
                sql.execute('DELETE FROM '+table+' WHERE service=? AND kind=?',(service,kind))
            else:
                sql.execute('DELETE FROM '+table+' WHERE service=?',(service,))


def scope_of(ctx,service,kind):
    if service not in ('plex','jellyfin') or kind not in KINDS:
        raise Review('Dienst und Medienart auswählen')
    return care._profile(ctx,service)


def check(sql, service, rev):
    sql.execute('BEGIN IMMEDIATE')
    row = sql.execute('SELECT payload FROM profiles WHERE service=?',(service,)).fetchone()
    if not row or digest(row[0]) != rev:
        raise Review('Pflegeprofil wurde geändert')


def prior_engagement(ctx,service,kind,ids):
    """Read only matching families from the last fully published inventory."""
    result = {}
    if not ids or not ctx.get('root'):
        return result
    with care.database(ctx) as sql:
        if not sql.execute("SELECT 1 FROM sqlite_master WHERE name='watched25'").fetchone():
            return result
        profile = sql.execute('SELECT payload FROM profiles WHERE service=?',(service,)).fetchone()
        if not profile:
            return result
        generation = sql.execute("SELECT generation FROM index23 WHERE service=? AND kind=? AND scope=?",
                                 (service,kind,digest(profile[0]))).fetchone()
        if not generation or not generation[0]:
            return result
        for ident in ids:
            row = sql.execute("SELECT last FROM watched25 WHERE service=? AND kind=? AND generation=? AND family=?",
                              (service,kind,generation[0],digest([service,kind,ident]))).fetchone()
            if row:
                result[ident] = row[0]
    return result


def rescore(sql,key,weights):
    """Powarr scorer.py, using the whole finished series/album rather than the most recent page."""
    sql.execute("DELETE FROM watched25 WHERE service=? AND kind=?",key[:2])
    sql.execute("""INSERT INTO watched25 SELECT service,kind,generation,family,MAX(seen) FROM series25
          WHERE service=? AND kind=? AND generation=? AND seen IS NOT NULL GROUP BY family""",key)
    query = sql.execute("""
      SELECT i.id,i.item,s.last FROM series25 i JOIN watched25 s
      USING(service,kind,generation,family)
      WHERE i.service=? AND i.kind=? AND i.generation=?""",key)
    now = engine._utcnow()
    while rows := query.fetchmany(100):
        changes = []
        for ident,raw,last in rows:
            item = dict(json.loads(raw), series_watched=True, series_last_watched_at=last)
            score = engine.score_breakdown(item,weights,now=now,with_factors=False)['score']
            changes.append((score,)+key+(ident,))
        sql.executemany("UPDATE inventory23 SET score=? WHERE service=? AND kind=? AND generation=? AND id=?",changes)
    sql.execute('DELETE FROM series25 WHERE service=? AND kind=? AND generation=?',key)


def scan(db,ctx,service,kind,reset=False):
    from discovery23_powarr import WEIGHTS, params, library
    cfg,rev = scope_of(ctx,service,kind)
    weights = db.get('powWeights23', WEIGHTS)
    with care.database(ctx) as sql:
        schema(sql)
        found = sql.execute('SELECT scope,generation,building,page,expected,params FROM index23 '
                            'WHERE service=? AND kind=?',(service,kind)).fetchone()
        if found and found[0]==rev and not reset and found[2]:
            _,old,current,page,expected,proof=found
            if proof != digest(weights):
                raise Review('Bewertung geändert. Bestandsaufnahme neu starten')
        else:
            old=found[1] if found and found[0]==rev else ''
            current,page,expected=secrets.token_hex(16),1,None
        require_window(ctx)
        proofs,engagement = {},{}
        batch = library(ctx,service,cfg,dict(kind=kind,page=page),params(weights,WEIGHTS),capture=proofs,engagement=engagement)
        if page>1 and expected != batch['total']:
            raise Review('Umfang verändert. Bestandsaufnahme neu starten')
        expected=batch['total']
        key=(service,kind,current)
        if any(not x['id'] for x in batch['rows']):
            raise Review('Der Medienserver liefert keine eindeutigen IDs')
        check(sql,service,rev)
        if page==1:
            sql.execute('DELETE FROM series25 WHERE service=? AND kind=?',(service,kind))
            if found and found[0]!=rev:
                clear(sql,service,kind)
            sql.execute('DELETE FROM inventory23 WHERE service=? AND kind=? AND generation<>?',(service,kind,old))
            health.discard(sql,(service,kind,old))
            sql.execute('INSERT INTO index23 VALUES (?,?,?,?,0,?,?,?,?) ON CONFLICT(service,kind) DO UPDATE SET '
                        'building=excluded.building,page=1,expected=excluded.expected,params=excluded.params',
                        (service,kind,rev,old,current,1,expected,digest(weights)))
        try:
            sql.executemany('INSERT INTO inventory23 VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                            (key+(r['id'],r['group'],r['title'],r['parent'],r['bytes'],r['plays'],r['score'],
                                  digest([r['group'],r['title'],r['parent'],r['bytes'],r['plays']]))
                             for r in batch['rows']))
            sql.executemany('INSERT INTO series25 VALUES (?,?,?,?,?,?,?)',
                      (key+(ident,family,item['last_watched_at'] or ('' if item['watch_count'] else None),json.dumps(item))
                       for ident,(family,item) in engagement.items()))
            health.record(sql,key,batch['rows'],proofs)
        except sqlite3.IntegrityError:
            raise Review('Doppelte Medienkennung. Bestandsaufnahme neu starten') from None
        if batch['more']:
            sql.execute('UPDATE index23 SET page=? WHERE service=? AND kind=?',(page+1,service,kind))
        else:
            if kind in ('Episode','Audio'):
                rescore(sql,key,params(weights,WEIGHTS))
            now=int(time.time())
            sql.execute('UPDATE index23 SET generation=?,stamp=?,building=NULL,page=NULL '
                        'WHERE service=? AND kind=?',(current,now,service,kind))
            sql.execute('DELETE FROM inventory23 WHERE service=? AND kind=? AND generation<>?',key)
            health.discard(sql,key)
            size = sql.execute('SELECT COALESCE(SUM(bytes),0) FROM inventory23 WHERE service=? AND kind=? '
                               'AND generation=?',key).fetchone()[0]
            sql.execute('INSERT OR REPLACE INTO growth23 VALUES (?,?,?,?)',(service,kind,now//86400,size))
            sql.execute('DELETE FROM growth23 WHERE day<?',(now//86400-365,))
            sql.execute('DELETE FROM mark23 WHERE service=? AND kind=? AND NOT EXISTS (SELECT 1 FROM '
                        'inventory23 i WHERE i.service=mark23.service AND i.kind=mark23.kind AND i.id=mark23.id '
                        'AND i.version=mark23.version AND i.generation=?)',key)
        sql.commit()
        return batch['more']


def summary(ctx,p,action):
    service,kind=p['service'],p['kind']
    _,rev=scope_of(ctx,service,kind)
    page=p.get('page',1)
    view=p.get('view','all')
    days=p.get('days',90)
    capacity=p.get('capacity',0)
    if (type(page) is not int or not 1<=page<=100000 or type(days) is not int or not 1<=days<=365
            or type(capacity) is not int or not 0<=capacity<=100000000
            or view not in ('all','duplicate','keep','review','later','new','ignore')):
        raise Review('Seite, Zeitraum oder Speicherbudget prüfen')
    refresh=None
    if action=='links':
        if kind not in LEAVES or not p.get('generation'):
            raise Review('Zuerst den Bestand aufnehmen')
        refresh=health.candidates(ctx,kind)
    now=int(time.time())
    with care.database(ctx) as sql:
        schema(sql)
        check(sql,service,rev)
        index=sql.execute('SELECT generation,stamp,page FROM index23 WHERE service=? AND kind=? AND scope=?',
                          (service,kind,rev)).fetchone()
        if not index:
            return dict(page=1,rows=[],next=None,count=0)
        generation,stamp,position=index
        if refresh and generation!=p['generation']:
            raise Review('Bestand wurde aktualisiert')
        key=(service,kind,generation)
        if action=='mark':
            choice=p['decision']
            if choice not in ('review','later','keep','new','ignore') or not generation or p['generation']!=generation:
                raise Review('Bestand wurde aktualisiert')
            ids=p['rows']
            if not isinstance(ids,list) or not 1<=len(ids)<=100:
                raise Review('Bis zu 100 Einträge auswählen')
            for entry in ids:
                result=sql.execute('SELECT i.version,m.action,m.until FROM inventory23 i LEFT JOIN mark23 m '
                    'ON i.service=m.service AND i.kind=m.kind AND i.id=m.id AND i.version=m.version '
                    'WHERE i.service=? AND i.kind=? AND i.generation=? AND i.id=?',key+(entry['id'],)).fetchone()
                if not result or digest(result)!=entry['token']:
                    raise Review('Auswahl oder Vormerkung wurde geändert')
                if choice=='new':
                    sql.execute('DELETE FROM mark23 WHERE service=? AND kind=? AND id=?',(service,kind,entry['id']))
                else:
                    until=now+days*86400 if choice=='later' else None
                    sql.execute('INSERT OR REPLACE INTO mark23 VALUES (?,?,?,?,?,?)',
                                (service,kind,entry['id'],result[0],choice,until))
        count,size,unplayed=sql.execute('SELECT COUNT(*),COALESCE(SUM(bytes),0),COALESCE(SUM(plays=0),0) '
             'FROM inventory23 WHERE service=? AND kind=? AND generation=?',key).fetchone()
        groups,savings=sql.execute('SELECT COUNT(*),COALESCE(SUM(potential),0) FROM (SELECT SUM(bytes)-MAX(bytes) '
             'AS potential FROM inventory23 WHERE service=? AND kind=? AND generation=? GROUP BY family HAVING COUNT(*)>1)',key).fetchone()
        history=sql.execute('SELECT day,size FROM growth23 WHERE service=? AND kind=? AND day>=? ORDER BY day',
                            (service,kind,now//86400-days)).fetchall()
        forecast=None
        if kind in LEAVES and len(history)>1:
            change=(size-history[0][1])/(history[-1][0]-history[0][0])
            forecast=dict(rate=int(change),days=history[-1][0]-history[0][0],
                          **engine.project(size,change,capacity*1073741824 or None))
        selected = {'all':'1','duplicate':'n>1','new':"status='new'",'later':"status='later'",
                    'ignore':"status='ignore'",'review':"status='review'",'keep':"status='keep'"}[view]
        rows = []
        statement = """
          WITH candidates AS (
            SELECT i.id,i.title,i.parent,i.bytes,i.plays,i.score,
              COUNT(*) OVER (PARTITION BY i.family) AS n,i.family,
              ROW_NUMBER() OVER (PARTITION BY i.family ORDER BY bytes DESC,i.id) AS place,
              CASE WHEN m.until<=? THEN 'new' ELSE COALESCE(m.action,'new') END AS status,
              i.version,m.action,m.until
            FROM inventory23 i LEFT JOIN mark23 m ON
              i.service=m.service AND i.kind=m.kind AND i.id=m.id AND i.version=m.version
            WHERE i.service=? AND i.kind=? AND i.generation=?)
          SELECT * FROM candidates WHERE """ + selected
        statement += ' ORDER BY ' + ('family,place' if view=='duplicate' else 'score DESC,id')+' LIMIT 101 OFFSET ?'
        for data in sql.execute(statement,(now,)+key+((page-1)*100,)):
            ident,title,parent,length,plays,score,n,family,place,status,*mark=data
            rows.append(dict(id=ident,token=digest(mark),title=title,parent=parent,bytes=length,plays=plays,
                             score=score,duplicates=n,largest=bool(n>1 and place==1 and length),
                             group=family[:10],status=status,until=mark[-1] if status=='later' else None))
        metrics=health.measure(sql,key,count,refresh)
        sql.commit()
    data=dict(page=page,next=position,generation=generation,stamp=stamp,count=count,groups=groups,health=metrics,
              bytes=size,savings=savings,unplayed=unplayed,forecast=forecast,rows=rows[:100],more=len(rows)>100)
    if action=='csv':
        stream=io.StringIO()
        out=csv.writer(stream,delimiter=';')
        out.writerow(('Titel','Reihe','Größe','Wiedergaben','Wert','Gruppe','Status'))
        for r in data['rows']:
            out.writerow([("'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v)
                          for v in [r['title'],r['parent'],r['bytes'],r['plays'],r['score'],r['group'],r['status']]])
        data['csv']=stream.getvalue()
    return data


def handle(db,ctx,action,p):
    if action=='scan':
        scan(db,ctx,p['service'],p['kind'],reset=p.get('reset') is True)
    elif action not in ('list','mark','csv','schedule','links'):
        raise Review('Unbekannte Katalogfunktion')
    result=summary(ctx,p,action)
    result['schedule']=schedule(db,ctx,p,action=='schedule')
    return result



def schedule(db,ctx,p,save):
    service,kind=p['service'],p['kind']
    _,rev=scope_of(ctx,service,kind)
    plans=db.get(SCHEDULE,{})
    key=service+':'+kind
    old=plans.get(key,{})
    if save:
        if digest(old)!=p.get('revision') or type(p.get('enabled')) is not bool:
            raise Review('Zeitplan neu laden')
        if p['enabled']:
            if not db.config['enabled'] or type(p.get('hours')) is not int or not 1<=p['hours']<=8760:
                raise Review('Musik-Worker aktivieren und Intervall in Stunden prüfen')
            plans[key]=dict(scope=rev,hours=p['hours'],at=0,next=0,status='Vorgemerkt')
        else:
            plans.pop(key,None)
        db.put(SCHEDULE,plans)
        old=plans.get(key,{})
    active=old.get('scope')==rev
    return dict(enabled=active,hours=old.get('hours',24),revision=digest(old),
                status=old.get('status') if active else 'Aus')


def tick(db,ctx):
    if db.pending() or not ctx['media_allowed']() or not db.config['enabled']:
        return False
    plans=db.get(SCHEDULE,{})
    now=int(time.time())
    scopes=care.profile_scopes(ctx)
    for key,item in sorted(plans.items(),key=lambda x:x[1]['next']):
        if item['next']>now:
            continue
        service,kind=key.split(':')
        if item['scope']!=scopes.get(service):
            plans.pop(key)
            db.put(SCHEDULE,plans)
            continue
        try:
            more=scan(db,ctx,service,kind)
            item.update(at=now,next=now+(30 if more else item['hours']*3600),
                        status='In Bearbeitung' if more else 'Bestand aktualisiert')
        except (ValueError,TypeError,KeyError,OSError,RuntimeError,sqlite3.Error,AttributeError) as exc:
            item.update(at=now,next=now+item['hours']*3600,
                        status=str(exc) if isinstance(exc,Review) else 'Katalogprüfung fehlgeschlagen')
        db.put(SCHEDULE,plans)
        return True
    return False
