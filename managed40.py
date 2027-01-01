"""One host clock, controlled from the maintenance worker. No arbitrary commands."""
import datetime as dt
from zoneinfo import ZoneInfo
import json
import os
from pathlib import Path
import re
import stat
import tempfile

JOBS = ('media-nightly','stacks-backup','snapraid-guard','storage-maintenance-retry')
MEDIA = JOBS[0]
KEYS = dict(zip(JOBS,('media','backup','snapraid','storage')))
REQUEST = Path('/state/control/plan40.json')
RECEIPT = Path('/exec-bridge/plan40.json')
TIME = re.compile(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]')
STATES = ('idle','pending','started','failed','skipped','running','done')


def selected():
    return os.environ.get('BA40_PLAN','')=='host'


def require(ok):
    if not ok:
        raise ValueError('Kein gültiger Zeitplanbeleg.')


def wanted(cfg):
    require(cfg['mode']=='active' and type(cfg['paused']) is bool and cfg['zone']=='Europe/Berlin')
    return dict(schema=1,active=True,jobs={k:k!=MEDIA or not cfg['paused'] for k in JOBS})


def write(cfg):
    target=REQUEST
    data=(json.dumps(wanted(cfg),sort_keys=True)+'\n').encode()
    d=target.parent
    info=d.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid==os.geteuid() and stat.S_IMODE(info.st_mode)==0o700)
    try:
        info=target.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and info.st_uid==os.geteuid()
                and stat.S_IMODE(info.st_mode)==0o600 and info.st_size<=2048)
        if target.read_bytes()==data:
            return
    except FileNotFoundError:
        pass
    with tempfile.NamedTemporaryFile(dir=d,delete=False) as t:
        try:
            t.write(data)
            t.flush()
            os.fchmod(t.fileno(),0o600)
            os.fsync(t.fileno())
            os.replace(t.name,target)
            fd=os.open(d,os.O_DIRECTORY|os.O_NOFOLLOW)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            Path(t.name).unlink(missing_ok=True)


def verified59(doc, jobs, now):
    """Treat the optional proof as display data, never as authority to run work."""
    try:
        proof=doc['receipt59']
        row=jobs['snapraid-guard']
        zone=ZoneInfo('Europe/Berlin')
        day=dt.datetime.fromtimestamp(now,zone)
        if day.hour<4:
            day-=dt.timedelta(days=1)
        start=day.replace(hour=4,minute=0,second=0,microsecond=0)
        epoch=int(start.timestamp())
        slot=start.strftime('%Y-%m-%dT%H:%M')
        checked=proof['checked']
        require(type(checked) is int and epoch<=checked<=doc['updated'] and 0<=now-checked<=180
                and row['status']=='done' and row['enabled'] and not doc['error'] and doc['active']
                and row['last_slot']==slot==proof['slot'] and row['times']==['04:00'])
        def check(part):
            try:
                raw=proof[part]
                keys=['started','finished']
                if part=='snapraid':
                    keys+=['equal','changed','restarted']
                require(all(type(raw[k]) is int and 0<=raw[k]<2**53 for k in keys))
                begin,end,state=raw['started'],raw['finished'],raw['status']
                require(epoch<=begin<=checked)
                if part=='snapraid':
                    require(begin<epoch+900 and begin<=end<=checked and
                            (state=='synchronized' or state=='unchanged' and raw['changed']==0))
                else:
                    require((snap['finished']<=begin<snap['finished']+900 if snap else begin<epoch+10800)
                            and (state=='running' and end==0 or state in ('failed','exited') and begin<=end<=checked))
                return dict(status=state,**{k:raw[k] for k in keys})
            except (TypeError,KeyError,ValueError):
                return None
        snap=check('snapraid')
        music=check('lidarr')
        if snap or music:
            return dict(slot=slot,checked=checked,snapraid=snap,lidarr=music)
    except (TypeError,KeyError,ValueError,OSError,OverflowError):
        pass
    return None


def read(now,cfg,uid=0):
    missing=dict(ready=False,connected=False,updated=0,active=False,jobs={},error='offline')
    try:
        with os.fdopen(os.open(RECEIPT,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as f:
            s=os.fstat(f.fileno())
            require(stat.S_ISREG(s.st_mode) and s.st_uid==uid and s.st_nlink==1 and 0<s.st_size<=8192
                    and not s.st_mode & 0o022)
            doc=json.loads(f.read(8193))
        require(doc['schema']==1 and type(doc['updated']) is int and 0<=now-doc['updated']<=75
                and type(doc['active']) is bool and isinstance(doc['error'],str)
                and isinstance(doc['jobs'],dict) and set(doc['jobs'])==set(JOBS))
        jobs={}
        enabled=wanted(cfg)['jobs']
        for k,r in doc['jobs'].items():
            require(r['status'] in STATES and type(r['enabled']) is bool and type(r['next']) is int
                    and type(r['persistent']) is bool and r['persistent']==(k=='stacks-backup')
                    and (not r['last_slot'] or re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d',r['last_slot']))
                    and isinstance(r['times'],list) and 1<=len(r['times'])<=30
                    and all(TIME.fullmatch(x) for x in r['times']))
            jobs[k]={n:r[n] for n in ('status','enabled','next','persistent','last_slot','times')}
        ready=(doc['active'] and not doc['error'] and all(jobs[k]['enabled']==enabled[k] for k in JOBS))
        result=dict(ready=ready,connected=True,active=doc['active'],updated=doc['updated'],jobs=jobs,
                    error='host' if doc['error'] else ('' if ready else 'pending'))
        proof=verified59(doc,jobs,now)
        if proof:
            result['receipt59']=proof
        return result
    except (ValueError,TypeError,KeyError,OSError,AttributeError,OverflowError):
        return missing


def inventory(evidence,receipt):
    # The calendar originates at the privileged clock, never from the GUI draft.
    timers=dict(evidence.get('timers') or {})
    for k,target in KEYS.items():
        timers.pop(target,None)
        if receipt['connected']:
            r=receipt['jobs'][k]
            timers[target]=dict(times=r['times'],active=receipt['active'] and r['enabled'],persistent=r['persistent'])
    return dict(evidence,timers=timers)


def tick(ctx,cfg,now):
    from reports22 import deliver
    ops=ctx['ops']
    write(cfg)
    status=read(ops.clock(),cfg)
    if not status['ready']:
        # A short handover between the UI and the host is expected.
        since=ops.get('plan40.offline',0)
        if not since or since>ops.clock():
            ops.put('plan40.offline',ops.clock())
        elif ops.clock()-since>=120:
            ops.notify('plan40.connection','Wartung · Zeitplan auf dem Server prüfen','critical')
    elif ops.get('plan40.offline',0):
        ops.put('plan40.offline',0)
        ops.notify('plan40.connection','Wartung · Zeitplan bestätigt','recovered')
    for k,row in status['jobs'].items():
        if row['status'] in ('failed','skipped'):
            ops.notify('plan40.'+k,'Wartungsauftrag prüfen · '+k,'critical')
        elif row['status']=='done':
            ops.notify('plan40.'+k,'Wartungsauftrag abgeschlossen · '+k,'recovered')
    deliver(ctx,cfg,now)
