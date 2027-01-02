"""Books & Audio host component. One trusted clock, four fixed systemd units.

No listening socket or user-supplied commands. GUI changes only enable jobs.
Persistent state claims a time slot *before* submitting it. An interrupted,
unconfirmed claim is never resubmitted and requires review.
"""
import contextlib
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time
from zoneinfo import ZoneInfo

ZONE=ZoneInfo('Europe/Berlin')
MEDIA='media-nightly'
BACKUP='stacks-backup'
ARRAY='snapraid-guard'
RETRY='storage-maintenance-retry'
SLOTS={MEDIA:('19:45','22:00'), BACKUP:('01:30',),ARRAY:('04:00',),
       RETRY:tuple(f'{n//60:02}:{n%60:02}' for n in range(255,406,15))}
COMMANDS={MEDIA:'/usr/local/sbin/media-nightly', BACKUP:'/usr/local/sbin/stacks-backup.py',
          ARRAY:'/usr/local/sbin/storage-maintenance.py cycle',
          RETRY:'/usr/local/sbin/storage-maintenance.py retry'}
ACTIVE={'activating','active','deactivating','reloading'}
STACK=Path('/opt/stacks/book-progress-sync/state/control')
VISIBLE=Path('/run/books-audio-host/plan40.json')
STATE=Path('/var/lib/books-audio-plan40')
CLOCK=STATE/'clock.json'
POLICY=STATE/'policy.json'
SOURCE=Path('/usr/local/lib/books-audio/plan40.py')
UNIT='books-audio-plan40.service'
SYSTEM=Path('/etc/systemd/system')
COMPARE=SYSTEM/(MEDIA+'.service.d')/'zz-books-audio40.conf'
TIMERS=[SYSTEM/(k+'.timer') for k in SLOTS]
EVENING=SYSTEM/(MEDIA+'.timer.d')/'90-neutarr-evening.conf'
UID=1000
SAFE_ENV={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LC_ALL':'C','TZ':'Europe/Berlin','SYSTEMD_COLORS':'0'}
def require(condition,reason):
    if not condition: raise ValueError(reason)
def sha(body):
    return hashlib.sha256(body).hexdigest()
def decode(body):
    def fields(items):
        result=dict(items)
        require(len(items)==len(result),'duplicate')
        return result
    return json.loads(body.decode('utf-8'),object_pairs_hook=fields)
def encoded(item):
    return json.dumps(item,sort_keys=True,allow_nan=False).encode()
def secure(path):
    for p in (path,*path.parents):
        s=p.lstat()
        require(stat.S_ISDIR(s.st_mode) and not s.st_uid and not s.st_mode&0o022,'unsafe_directory')
def read_fd(fd,uid=0,mode=None,size=1048576):
    s=os.fstat(fd)
    require(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and s.st_uid==uid and s.st_gid==uid
            and not s.st_mode & 0o022 and (mode is None or stat.S_IMODE(s.st_mode)==mode)
            and 0<s.st_size<=size,'unsafe_file')
    with os.fdopen(fd,'rb',closefd=False) as f:
        data=f.read(s.st_size+1)
    require(len(data)==s.st_size and os.fstat(fd).st_ctime_ns==s.st_ctime_ns,'changed_file')
    return data
def read(path,mode=None):
    secure(path.parent)
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    try: return read_fd(fd,mode=mode)
    finally: os.close(fd)
def sync_dir(path):
    fd=os.open(path,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY)
    try: os.fsync(fd)
    finally: os.close(fd)
def write(path,data,mode=0o600,gid=0):
    secure(path.parent)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        temp=Path(f.name)
        try:
            f.write(data)
            f.flush()
            if gid: os.fchown(f.fileno(),0,gid)
            os.fchmod(f.fileno(),mode)
            os.fsync(f.fileno())
            os.replace(temp,path)
            sync_dir(path.parent)
        finally: temp.unlink(missing_ok=True)
def parse(data):
    cfg=decode(data)
    require(type(cfg)==dict and set(cfg)=={'schema','active','jobs'} and type(cfg['schema'])==int
            and cfg['schema']==1 and type(cfg['active'])==bool and type(cfg['jobs'])==dict
            and set(cfg['jobs'])==set(SLOTS) and all(type(v)==bool for v in cfg['jobs'].values()),'plan')
    return cfg
def current(path=STACK,uid=UID):
    # Hold directories open from / to the last component, refusing all links.
    with contextlib.ExitStack() as stack:
        def opened(name,parent,file=False):
            fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|(0 if file else os.O_DIRECTORY),dir_fd=parent)
            stack.callback(os.close,fd)
            return fd
        last=None
        stamp_at=0
        for n,part in enumerate(path.parts):
            last=opened(part,last)
            s=os.fstat(last)
            if n<len(path.parts)-3:
                require(s.st_uid==0 and not s.st_mode&0o022,'ancestor')
            else:
                require(s.st_uid==s.st_gid==uid and stat.S_IMODE(s.st_mode)==0o700,'control_path')
        return parse(read_fd(opened('plan40.json',last,True),uid,0o600,2048))
def system(*args):
    return subprocess.run(['/usr/bin/systemctl','--no-pager',*args],capture_output=True,stdin=subprocess.DEVNULL,
                          text=True,check=True,timeout=12,env=SAFE_ENV).stdout
def show(name):
    fields='Id,FragmentPath,DropInPaths,ActiveState,LoadState,UnitFileState,NeedDaemonReload,MainPID,Type,User,ExecStart,TriggeredBy,RefuseManualStart,Result,ExecMainStatus,Job'
    row=dict(line.split('=',1) for line in system('show',name,'--property='+fields).splitlines())
    require(row.get('Id')==name and row.get('LoadState')=='loaded' and row.get('NeedDaemonReload')=='no','unit')
    return row
def check_service(name,row):
    expected=COMMANDS[name]
    command=row.get('ExecStart','')
    require(row['FragmentPath']==str(SYSTEM/(name+'.service')) and row['Type']=='oneshot'
      and row['UnitFileState']=='static' and not row.get('TriggeredBy') and row.get('User','') in ('','root')
      and row.get('RefuseManualStart')=='no' and command.count('argv[]=')==1
      and command.startswith('{ path='+expected.split()[0]+' ; argv[]='+expected+' ;'),'service')
def previous_next(key,now):
    day=dt.datetime.fromtimestamp(now,ZONE).date()
    moments=[int(dt.datetime.combine(day+dt.timedelta(days=i),dt.time.fromisoformat(t),ZONE).timestamp())
             for i in (-1,0,1) for t in SLOTS[key]]
    return max(t for t in moments if t<=now),min(t for t in moments if t>now)
def stamp(ts):
    return dt.datetime.fromtimestamp(ts,ZONE).strftime('%Y-%m-%dT%H:%M') if ts else ''
def seed(now):
    return {'since':now,'jobs':{k:dict(at=0,status='idle') for k in SLOTS}}
def validate(clock):
    require(type(clock.get('since'))==int and clock['since']>0 and set(clock['jobs'])==set(SLOTS),'clock')
    for key,item in clock['jobs'].items():
        at=item.get('at')
        require(type(at)==int and (at==0 or (at>clock['since'] and previous_next(key,at)[0]==at)) and
                item['status'] in {'idle','failed','started','pending','running','done','skipped'},'claim')
        require(at>0 or item['status']=='idle','idle')
    return clock
def protected_plan():
    # GUI access cannot disable a backup, parity check or protection retry.
    # A Docker restart or a broken/untrusted request only pauses media.
    try:
        plan=current()
        require(plan['active'] and all(plan['jobs'][k] for k in SLOTS if k!=MEDIA),'protection')
        return plan,''
    except Exception:
        return dict(active=True,jobs={k:k!=MEDIA for k in SLOTS}),'plan'
def eligible(plan,key):
    return plan['active'] and plan['jobs'][key]
def no_timers():
    require(not any(os.path.lexists(p) for p in [*TIMERS,EVENING,COMPARE]),'legacy_files')
    # Also refuse a different timer supplied by systemd generators or /usr.
    seen={line.split()[0] for line in system('list-unit-files','--type=timer','--no-legend','--plain').splitlines() if line.strip()}
    require(not seen.intersection(k+'.timer' for k in SLOTS),'legacy_units')
def policy_check(policy,keys=SLOTS,check_timers=True):
    if check_timers: no_timers()
    for key in keys:
        for path,digest in policy['pins'][key].items():
            require(sha(read(Path(path)))==digest,'pin')
        row=show(key+'.service')
        check_service(key,row)
        require(row.get('DropInPaths','').split()==policy['drops'][key],'dropin')
def start(key):
    require(key in SLOTS,'target')
    return subprocess.Popen(['/usr/bin/systemctl','--no-pager','--job-mode=fail','start',key+'.service'],
       stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=SAFE_ENV)

# Display evidence only. None of these inputs authorizes a job or changes CLOCK.
STORAGE59=Path('/var/lib/storage-maintenance')
GUARD59=Path('/var/lib/snapraid-guard')
LIDARR59='lidarr-dubletten.service'
def record59(path):
    # Stay on the local state volume. Do not follow links even in the run tree.
    require(path.is_absolute() and '..' not in path.parts,'state_path')
    device=STATE.stat().st_dev
    with contextlib.ExitStack() as stack:
        parent=None
        for i,part in enumerate(path.parts):
            folder=i<len(path.parts)-1
            fd=os.open(part,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|(os.O_DIRECTORY if folder else 0),dir_fd=parent)
            stack.callback(os.close,fd)
            s=os.fstat(fd)
            require(not s.st_uid and not s.st_mode&0o022 and
                    (i<len(STATE.parent.parts) or s.st_dev==device),'state_volume')
            parent=fd
        return decode(read_fd(fd))

def diff59(summary):
    fields={'added','removed','updated','moved','copied','restored','equal'}
    require(type(summary) is dict and set(summary)==fields|{'exit'} and
            all(type(summary[k]) is int and 0<=summary[k]<2**53 for k in fields),'diff')
    changes=sum(summary[k] for k in fields-{'equal'})
    # A resumed checkpoint can have exit=diff with no new file changes.
    require(changes<2**53 and (summary['exit']=='diff' or not changes and summary['exit']=='equal'),'diff')
    return changes

def snapraid59(slot,now):
    tx=record59(STORAGE59/'latest.json')
    g=tx['guard_result']
    start,end=tx['started_at'],tx['completed_at']
    require(all(type(v) in (int,float) for v in (start,g['at'],end)) and
            slot<=start<slot+900 and start<=g['at']<end<=now,'daily_cycle')
    require(tx['action']=='cycle' and tx['phase']=='complete' and tx['outcome']==g['status']
            and g['action']=='sync' and g['status'] in ('synchronized','unchanged') and g['blockers']==[]
            and tx.get('invocation_id')==g.get('invocation_id')
            and tx.get('error') is None and tx.get('restore_error') is None
            and tx.get('restore_failures',{})=={},'cycle')
    def names(values):
        require(type(values) is list and all(type(v) is str and v for v in values)
                and len(set(values))==len(values),'services')
        return set(values)
    resumed=names(tx['restarted'])
    completed=names(tx.get('naturally_completed',[]))
    require(names(tx['stopped'])==resumed and not completed&resumed and
            names(tx['targets'])==resumed|completed,'restoration')
    run=Path(g['run'])
    require(str(run)==g['run'] and run.parent==GUARD59/'runs' and
            re.fullmatch('[0-9]{8}T[0-9]{6}',run.name) and record59(run/'result.json')==g,'guard')
    final=g['summary']
    changed=diff59(final)
    if g['status']=='synchronized':
        native=record59(run/'native-outcome.json')
        counters=native['counters']
        rc=native.get('returncode',native.get('exit'))
        require(native['status']=='clean' and type(rc) is int and rc==0 and
                all(type(counters[k]) is int and counters[k]==0 for k in ('error_file','error_io','error_data')),'native')
        post=record59(run/'post-sync-diff.json')
        require(type(post['at']) in (int,float) and g['at']<=post['at']<=end and post['scan']==[],'post')
        final=post['summary']
    require(diff59(final)==0 and final['exit']=='equal','final')
    for marker in (STORAGE59/'active.json',STORAGE59/'retry.json',STORAGE59/'scrub-inflight.json',
                   GUARD59/'inflight-v2.json'):
        try: marker.lstat()
        except FileNotFoundError: continue
        raise ValueError('pending')
    return dict(status=g['status'],started=int(start),finished=int(end),equal=final['equal'],
                changed=changed,restarted=len(resumed))

def lidarr70(row,start,end):
    # The privileged starter runs two workers in order. Either one can return
    # zero for deferred work. Never publish journal entries or source paths.
    inv=row.get('InvocationID','')
    pid=row.get('ExecMainPID','')
    if inv=='0'*32:
        inv=''
    need_pid=not inv
    if inv:
        require(re.fullmatch(r'[0-9a-f]{32}',inv),'invocation')
    else:
        # Inactive oneshot units sometimes lose InvocationID. Require the
        # starter's PID and a single journal invocation within the exact run.
        require(re.fullmatch(r'[1-9][0-9]{0,9}',pid) and int(pid)>1,'pid')
    args=['/usr/bin/journalctl','--boot=0','--no-pager','--quiet','--output=json','--lines=40',
          '--output-fields=MESSAGE,_SYSTEMD_UNIT,_SYSTEMD_INVOCATION_ID,_TRANSPORT,_PID',
          '--since=@'+str(int(start)),'--until=@'+str(int(end)+1),'_SYSTEMD_UNIT='+LIDARR59,'_TRANSPORT=stdout']
    if inv:
        args.append('_SYSTEMD_INVOCATION_ID='+inv)
    raw=subprocess.run(args,capture_output=True,stdin=subprocess.DEVNULL,check=True,timeout=4,env=SAFE_ENV).stdout
    require(len(raw)<=131072 and 0<len(raw.splitlines())<40,'journal')
    results=[]
    for line in raw.splitlines():
        record=decode(line)
        stamp=int(record['__REALTIME_TIMESTAMP'])/1000000
        if not start<=stamp<=end:
            continue
        tag=record['_SYSTEMD_INVOCATION_ID']
        require(record['_SYSTEMD_UNIT']==LIDARR59 and record['_TRANSPORT']=='stdout'
                and re.fullmatch('[a-f0-9]{32}',tag) and tag!='0'*32
                and (not inv or tag==inv) and (not need_pid or record['_PID']==pid),'journal_scope')
        inv=tag
        body=decode(record['MESSAGE'].encode('utf-8'))
        if body.get('action')=='snapshot_removed' and 'status' not in body:
            continue
        if body.get('status')=='deferred':
            result=dict(status='deferred')
            reason=body.get('reason') or body.get('cause')
            if reason in ('busy','clients_unavailable','storage','backup','playback','timeout','snapraid','downloads'):
                result['cause']=reason
            return result
        require(body.get('status')=='ok','worker')
        results.append(body)
    require(len(results)==2,'reports')
    dedup,snapshots=results
    require(dedup['mode']=='apply' and snapshots['worker']=='snapshots179' and snapshots['mode']=='--apply','mode')
    for data,keys in ((dedup,('matched','verified','removed','excluded','eligible_paths')),
                      (snapshots,('confirmed','removed','protected','stale'))):
        require(all(type(data[k]) is int and 0<=data[k]<2**53 for k in keys),'counts')
    require(dedup['removed']==dedup['verified']<=dedup['matched']<=dedup['eligible_paths']
            and dedup['matched']-dedup['verified']<=dedup['excluded']
            and snapshots['confirmed']==snapshots['removed'] and snapshots['stale']<=snapshots['protected'],'count')
    return dict(status='verified',verified=dedup['verified'],removed=dedup['removed'],
                confirmed=snapshots['confirmed'])


def lidarr59(slot,now,cycle):
    fields='Id,Type,LoadState,ActiveState,Result,ExecMainStatus,ExecMainStartTimestamp,ExecMainExitTimestamp,InvocationID,ExecMainPID'
    lines=system('--timestamp=unix','show',LIDARR59,'--property='+fields).splitlines()
    row=dict(line.split('=',1) for line in lines)
    if len(lines)==len(row) and row['Id']==LIDARR59 and row['LoadState'] in ('not-found','masked'):
        return dict(status='disabled')
    require(len(lines)==len(row) and row['Id']==LIDARR59 and row['Type']=='oneshot' and
            row['LoadState']=='loaded','lidarr')
    def unix(value):
        require(re.fullmatch(r'@?[0-9]{1,12}(?:\.[0-9]{1,6})?',value),'time')
        return float(value.lstrip('@'))
    start=unix(row['ExecMainStartTimestamp'])
    require(slot<=start<=now and (cycle['finished']<=start<cycle['finished']+900
                                 if cycle else start<slot+10800),'after_cycle')
    if row['ActiveState']=='activating' and not row.get('ExecMainExitTimestamp'):
        return dict(status='running',started=int(start),finished=0)
    end=unix(row['ExecMainExitTimestamp'])
    require(start<=end<=now,'exit')
    if row['ActiveState']=='failed':
        require(row['Result'] in ('exit-code','signal','core-dump','timeout','oom-kill','watchdog',
                                  'protocol','resources') and re.fullmatch('[0-9]+',row['ExecMainStatus']),'failure')
        status='failed'
    else:
        require(row['ActiveState']=='inactive' and row['Result']=='success' and row['ExecMainStatus']=='0','exit')
        status='exited'
        if cycle:
            try:
                return dict(started=int(start),finished=int(end),**lidarr70(row,start,end))
            except (ValueError,TypeError,KeyError,AttributeError,OSError,subprocess.SubprocessError,OverflowError):
                pass  # The starter may have deferred work with exit 0.
    return dict(status=status,started=int(start),finished=int(end))

class Receipts59:
    """One bounded background sample at a time. Never wait in the scheduler."""
    def __init__(self):
        self.worker=self.latest=self.last=None
    def sample(self,slot,now):
        try: snap=snapraid59(slot,now)
        except Exception: snap=None
        try: music=lidarr59(slot,now,snap)
        except Exception: music=None
        expected=not (music and music.get('status')=='disabled')
        if not expected: music=None
        proof=dict(slot=stamp(slot),checked=now,snapraid=snap,lidarr=music) if snap or music else None
        if proof and not expected:
            proof['lidarr_expected']=False
        self.latest=proof
    def attach(self,status):
        try:
            now=status['updated']
            slot=previous_next(ARRAY,now)[0]
            jobs=status['jobs']
            if status['error'] or jobs[ARRAY]['last_slot']!=stamp(slot) or jobs[ARRAY]['status']!='done': return
            latest=self.latest
            if latest and latest['slot']==stamp(slot) and 0<=now-latest['checked']:
                age=now-latest['checked']
                if age<=180:
                    status['receipt59']=latest
                # During busy periods no new sample may be taken. Publish an
                # independent, slot-bound historical receipt before expiry.
                if age>105 and latest.get('snapraid'):
                    status['completion71']=latest
            if any(row['status'] in ('pending','started','running') or
                   0<row['next']<=now+30 for row in jobs.values()): return
            tick=time.monotonic()
            if (self.last is not None and tick-self.last<60) or (self.worker and self.worker.is_alive()): return
            self.last=tick
            self.worker=threading.Thread(target=self.sample,args=(slot,now),daemon=True)
            self.worker.start()
        except Exception:
            pass

class Controller:
    def __init__(self,clock,policy):
        self.data=validate(clock)
        self.policy=policy
        self.children={}
        self.checked=0
        self.blocked=set()
    def persist(self):
        write(CLOCK,encoded(validate(self.data)))
    def event(self,key,status):
        row=self.data['jobs'][key]
        if row['status']!=status:
            row['status']=status
            self.persist()
            print(key,stamp(row['at']),status,flush=True)
    def inspect(self):
        for key,row in self.data['jobs'].items():
            if row['status'] not in ('started','running','pending'): continue
            process=self.children.get(key)
            if process is not None:
                result=process.poll()
                if result is not None:
                    self.children.pop(key)
                    self.event(key,'done' if result==0 else 'failed')
                    continue
            try:
                live=show(key+'.service')['ActiveState'] in ACTIVE
            except Exception:
                self.blocked.add(key)
                continue
            if live:
                self.event(key,'running')
            elif process is None:
                # The controller restarted after reserving the slot. There is
                # no authoritative exit code, never infer success or retry.
                self.event(key,'failed')
    def claim(self,key,at,plan,now):
        row=self.data['jobs'][key]
        if at<=max(self.data['since'],row['at']): return
        if key in self.children or row['status'] in ('started','running','pending'): return
        late=now-at>=60 and key!=BACKUP
        if late or not eligible(plan,key):
            row['at']=at
            row['status']='pending'
            self.event(key,'skipped' if eligible(plan,key) else 'idle')
            return
        policy_check(self.policy,[key])
        if not eligible(protected_plan()[0],key): return
        unit=show(key+'.service')
        check_service(key,unit)
        # Re-read wall time directly before reserving. Never convert a late
        # storage or media slot into a backfill after an outage.
        moment=int(time.time())
        if moment<at or (key!=BACKUP and moment-at>=60): return
        row.update(at=at,status='pending')
        try:
            self.persist()
        except BaseException:
            row['status']='failed'
            raise
        if not eligible(protected_plan()[0],key):
            self.event(key,'idle')
            return
        if unit['ActiveState'] not in ('inactive','failed') or unit.get('Job') not in ('','0',None) or unit.get('MainPID','0')!='0':
            self.event(key,'skipped')
            return
        try:
            self.children[key]=start(key)
        except Exception:
            self.event(key,'failed')
            raise
        self.event(key,'started')
    def report(self,now,plan,error='',blocked=()):
        jobs={}
        for key,row in self.data['jobs'].items():
            allow=key not in blocked and eligible(plan,key)
            jobs[key]=dict(enabled=allow,last_slot=stamp(row['at']),status=row['status'],
                           times=list(SLOTS[key]),persistent=key==BACKUP,next=previous_next(key,now)[1] if allow else 0)
        return dict(schema=1,active=plan['active'],updated=now,error=error,jobs=jobs)
    def cycle(self,now):
        self.inspect()
        plan,error=protected_plan()
        refresh=not self.checked or now-self.checked>=120 or now<self.checked
        if refresh: no_timers()
        for key in SLOTS:
            at,_=previous_next(key,now)
            try:
                if refresh:
                    policy_check(self.policy,[key],False)
                    self.blocked.discard(key)
                if key not in self.blocked:
                    self.claim(key,at,plan,now)
            except Exception:
                self.blocked.add(key)
        if refresh: self.checked=now
        if self.blocked:
            error='blocked:'+','.join(sorted(self.blocked))
            if len(self.blocked)==len(SLOTS): plan['active']=False
        return self.report(now,plan,error,self.blocked)
    def loop(self):
        last=None
        stamp_at=0
        receipts=Receipts59()
        while True:
            now=int(time.time())
            try:
                status=self.cycle(now)
            except Exception as exc:
                error='host_'+type(exc).__name__
                if type(exc)==ValueError and str(exc) in {'pin','legacy_files','legacy_units','service','dropin','control_path','plan','unit','unsafe_file'}:
                    error=str(exc)
                status=self.report(now,{'active':False},error)
            changed=encoded({k:v for k,v in status.items() if k!='updated'})
            # Keep the existing write and log cadence independent of sample times.
            receipts.attach(status)
            if changed!=last or now-stamp_at>=25 or now<stamp_at:
                write(VISIBLE,encoded(status),0o640,UID)
                if changed!=last:
                    print('Books & Audio',status['error'] or ('active' if status['active'] else 'paused'),flush=True)
                last=changed
                stamp_at=now
            time.sleep(5)
def main():
    require(os.getuid()==os.geteuid()==0 and sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode
            and Path(__file__)==SOURCE and len(sys.argv)==1,'identity')
    os.umask(0o077)
    secure(STATE)
    secure(VISIBLE.parent)
    with contextlib.ExitStack() as files:
        fd=os.open(STATE,os.O_NOFOLLOW|os.O_DIRECTORY|os.O_RDONLY)
        files.callback(os.close,fd)
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        Controller(decode(read(CLOCK,0o600)),decode(read(POLICY,0o600))).loop()
if __name__=='__main__':
    main()
