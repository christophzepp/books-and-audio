"""Books & Audio adaptation of the server's gate167 completion filter.

Source 8080/8081 identify the original SAB and Tidarr cache keys. They are
independent of the two ports the Books & Audio process actually binds.
"""
import collections, hashlib, http.client, http.server, json, os, queue, re, socket
import sqlite3, stat, threading, time, urllib.parse
from pathlib import Path
from .decode167 import FORMATS, decode

BASE=Path('/ssd_downloads/complete')
PATHS={8080:'/api',8081:'/api/sabnzbd/api'}
OK={'ok','ok_id3v1','ok_lyrics'}
def check(cond):
    if not cond: raise ValueError('invalid')
def hashkey(x):
    return hashlib.sha256(json.dumps(x,ensure_ascii=True,separators=(',',':'),sort_keys=True).encode()).hexdigest()
def path_for(port,row):
    path=row['storage']
    check(isinstance(path,str) and not re.search(r'[\x00-\x1f\\]',path))
    p=Path(path)
    check(p.is_absolute() and '..' not in p.parts and str(p)==path.rstrip('/'))
    label=row['name']
    check(isinstance(label,str) and label and label not in ('.','..','complete','tidarr','downloads','ssd_downloads'))
    if port==8081:
        check(p.parent==Path('/downloads') and p.name.isdigit() and row['nzo_id'].lower()=='tidarr_nzo_'+p.name)
        p=BASE/'tidarr'/p.name
    else:
        check(port==8080 and BASE in p.parents and p.relative_to(BASE).parts[0]!='tidarr')
        # Lidarr enlarges a single-file path to a matching ancestor.
        for parent in p.parents:
            if parent.name==label:p=parent
        check(BASE in p.parents)
    check(p.resolve()==p and BASE.resolve(strict=True)==BASE)
    return p

def inventory(root):
    check(BASE in root.parents and root!=BASE/'tidarr' and root.resolve()==root)
    dev=BASE.stat().st_dev
    result=[]
    def walk(p):
        s=p.lstat()
        check(s.st_dev==dev and (stat.S_ISDIR(s.st_mode) or stat.S_ISREG(s.st_mode)))
        if stat.S_ISDIR(s.st_mode):
            for f in sorted(p.iterdir()):walk(f)
        elif p.suffix.lower() in FORMATS:
            result.append((str(p),s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns))
    walk(root)
    return result

class Gate:
    def __init__(self,state_dir,workers=1):
        check(type(workers) is int and 1 <= workers <= 4)
        state_dir=Path(state_dir)
        state_dir.mkdir(mode=0o700,parents=True,exist_ok=True)
        check(not state_dir.is_symlink())
        baseline=state_dir/'existing.json'
        database=state_dir/'checks.sqlite'
        check(not baseline.is_symlink() and not database.is_symlink())
        self.lock=threading.Lock()
        self.existing=set(json.loads(baseline.read_bytes())) if baseline.exists() else set()
        self.pending=set()
        self.todo=queue.Queue(2048)
        self.db=sqlite3.connect(database,check_same_thread=False)
        self.db.execute('PRAGMA trusted_schema=OFF')
        self.db.execute('CREATE TABLE IF NOT EXISTS checks(key TEXT PRIMARY KEY, source INTEGER, when_s INTEGER, verdict TEXT, n INTEGER, counts TEXT)')
        self.db.commit()
        self.workers=[threading.Thread(target=self.worker,daemon=True) for i in range(workers)]
        for t in self.workers:t.start()
    def close(self):
        for _ in self.workers:self.todo.put(None)
        for thread in self.workers:thread.join()
        self.db.close()
    def worker(self):
        while True:
            job=self.todo.get()
            if job is None:
                self.todo.task_done()
                return
            key,port,p,files=job
            try:
                counts=collections.Counter()
                for path,*_ in files:
                    counts[decode(path)]+=1
                stable=(files==inventory(p))
                if not stable:result='changed'
                elif not files or not set(counts)<=OK:result='defekt' if counts['defekt'] else 'unklar'
                else:result='ok'
                with self.lock:
                    self.db.execute('INSERT OR REPLACE INTO checks VALUES(?,?,?,?,?,?)',
                                    (key,port,int(time.time()),result,len(files),json.dumps(counts)))
                    self.db.commit()
                if result!='ok':print('Audiopruefung',port,key[:12],result,len(files),flush=True)
            except Exception as exc:
                print('Audiopruefung',port,key[:12],'unavailable',type(exc).__name__,flush=True)
            finally:
                with self.lock:self.pending.discard(key)
                self.todo.task_done()
    def status(self,port,row):
        try:
            p=path_for(port,row)
            if not os.path.lexists(p):
                # Old download history is retained by both clients after an import.
                # Never report a nonexistent source as ready for import.
                return 'absent'
            files=inventory(p)
            key=hashkey([167,port,row['nzo_id'],str(p),files])
            with self.lock:
                r=self.db.execute('SELECT verdict,when_s FROM checks WHERE key=?',(key,)).fetchone()
                if r and r[0]=='ok':return 'ok'
                if r and key in self.existing and r[0] in ('unklar','defekt'):return 'previous'
                if r and (r[0]=='defekt' or time.time()-r[1]<1800):return r[0]
                if key not in self.pending:
                    self.todo.put_nowait((key,port,p,files))
                    self.pending.add(key)
            return 'checking'
        except Exception:return 'unklar'
    def filter(self,port,h):
        check(isinstance(h,dict) and isinstance(h.get('slots'),list))
        keep=[]
        for row in h['slots']:
            check(isinstance(row,dict) and isinstance(row.get('status'),str))
            check(re.fullmatch(r'[A-Za-z][A-Za-z _-]*',row['status']))
            if row['status'].strip().casefold()=='completed' and str(row.get('category','')).strip().casefold() in ('music','*',''):
                status=self.status(port,row)
                if status in ('absent','previous'):continue
                if status!='ok':
                    row=dict(row,status='Verifying',storage='',fail_message='Audiopruefung: '+status)
            keep.append(row)
        h['slots']=keep
        return h

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def setup(self):
        super().setup()
        self.connection.settimeout(75)
    def respond(self,code,body,kind='application/json'):
        self.send_response(code)
        self.send_header('Content-Type',kind)
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store')
        self.end_headers()
        self.wfile.write(body)
    def handle_api(self):
        try:
            port=self.server.source
            backend,path=self.server.backend,PATHS[port]
            peer=self.client_address[0]
            if self.server.shadow:
                check(peer=='127.0.0.1')
            else:
                check(peer in {x[4][0] for x in socket.getaddrinfo(self.server.lidarr,None,socket.AF_INET)})
            url=urllib.parse.urlsplit(self.path)
            check(not url.scheme and not url.netloc and not url.fragment and url.path.rstrip('/')==path)
            params=urllib.parse.parse_qs(url.query,keep_blank_values=True,max_num_fields=100)
            check(all(len(x)==1 for x in params.values()))
            mode=params['mode'][0]
            check(mode in {'history','queue','version','get_config','get_cats','addfile','addurl','retry','fullstatus','get_files','server_stats','status','auth','switch','change_cat','change_script','get_scripts'})
            check(params.get('output')==['json'])
            if self.server.shadow:
                # SAB also has mutating GET actions, e.g. history&name=delete.
                # Re-encode validated fields so the upstream parser cannot
                # reinterpret separators, duplicate names or encoded actions.
                if (self.command!='GET' or mode not in ('history','queue','version')
                        or set(params)-{'mode','output','apikey','start','limit'}
                        or any(not re.fullmatch('[0-9]{1,6}',params[k][0])
                               for k in ('start','limit') if k in params)):
                    self.respond(403,b'{"status":false,"error":"Read-only comparison"}')
                    return
                url=url._replace(query=urllib.parse.urlencode(params,doseq=True))
            check(not self.headers.get('Transfer-Encoding') and len(self.headers.get_all('Content-Length')or[])<=1)
            n=int(self.headers.get('Content-Length',0))
            check(0<=n<=64*1024*1024)
            if self.command=='POST':check(mode=='addfile' and n>0)
            else:check(n==0)
            data=self.rfile.read(n) if n else b''
            check(len(data)==n)
            headers={k:v for k,v in self.headers.items() if k.lower() in ('authorization','accept','content-type','x-api-key')}
            headers['Accept-Encoding']='identity'
            client=http.client.HTTPSConnection if backend.scheme=='https' else http.client.HTTPConnection
            conn=client(backend.hostname,backend.port,timeout=60)
            try:
                conn.request(self.command,path+'?'+url.query,body=data or None,headers=headers)
                answer=conn.getresponse()
                code=answer.status
                check(not 300<=code<400)
                check(answer.getheader('Content-Encoding','identity')=='identity')
                body=answer.read(67108865)
                check(len(body)<=67108864 and answer.length in (0,None))
                kind=answer.getheader('Content-Type','application/json')
                scoped=(backend.hostname=='127.0.0.1' and answer.getheader('X-BA-Book-Scope')=='filtered')
                check(not re.search(r'[\r\n]',kind))
            finally:conn.close()
            if code//100!=2:
                self.respond(code if 400<=code<=599 else 502,b'{"status":false,"error":"Upstream unavailable"}')
                return
            if code//100==2 and mode in ('history','queue'):
                obj=json.loads(body)
                if port==8081 and not scoped and os.getenv('BA_BOOK30')=='1':
                    # The normal local indexer has filtered the page already.
                    # During a mixed-version restart apply the same check here,
                    # before any file inventory or audio decoding.
                    from booksab30 import without_books
                    without_books(obj[mode])
                if mode=='history' and 'history' in obj:
                    obj['history']=self.server.gate.filter(port,obj['history'])
                    body=json.dumps(obj,ensure_ascii=True,separators=(',',':')).encode('ascii')
                elif mode=='history' and 'name' not in params:
                    raise ValueError('missing history')
                if mode=='queue' and 'queue' in obj:
                    for entry in obj['queue']['slots']:
                        if str(entry.get('status','')).strip().casefold()=='completed':
                            entry.update(status='Verifying',storage='')
                    body=json.dumps(obj,ensure_ascii=True,separators=(',',':')).encode('ascii')
            self.respond(code,body,kind)
        except Exception as exc:
            print('Anfrage zurueckgestellt',self.server.server_port,type(exc).__name__,flush=True)
            self.respond(503,b'{"status":false,"error":"Audio check unavailable"}')
    do_POST=do_GET=handle_api
class Server(http.server.ThreadingHTTPServer):
    def handle_error(self,*args):pass


def listener(config,gate,bind,port,source,shadow):
    """Keep the Tidarr filter behind the in-process stack's own SAB relay."""
    check(type(shadow) is bool and (not shadow or bind=='127.0.0.1'))
    check(source in PATHS)
    backend=urllib.parse.urlsplit(config['sab_url'] if source==8080 else
        'http://127.0.0.1:'+str(config.get('indexer_port',8980)))
    check(backend.scheme in ('http','https') and backend.hostname and backend.port
          and not (backend.username or backend.password or backend.path or backend.query or backend.fragment))
    lidarr=urllib.parse.urlsplit(config['lidarr_url']).hostname
    check(lidarr)
    server=Server((bind,port),Handler)
    server.gate=gate
    server.shadow=shadow
    server.lidarr=lidarr
    server.source=source
    server.backend=backend
    return server


def serve(config,bind,sab_port,tidarr_port,state_dir,shadow):
    """Run both gated upstreams in one supervised child with one worker budget."""
    os.umask(0o077)
    gate=Gate(state_dir,workers=config['workers'])
    servers=[]
    listeners=[]
    try:
        for port,source in ((sab_port,8080),(tidarr_port,8081)):
            servers.append(listener(config,gate,bind,port,source,shadow))
        for server in servers:
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            listeners.append(thread)
        print('Audiopruefung aktiv',flush=True)
        while True:
            time.sleep(5)
            check(all(t.is_alive() for t in listeners+gate.workers))
    finally:
        for server in servers[:len(listeners)]:server.shutdown()
        for server in servers:server.server_close()
        gate.close()
