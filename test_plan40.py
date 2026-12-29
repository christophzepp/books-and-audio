"""Standard library, offline. Simulate systemctl, never connect to the host."""
import contextlib,os,io,unittest,tempfile,copy,datetime as dt
from pathlib import Path
from unittest.mock import patch,Mock
from host_plan40 import plan40 as p

def proposed():
    return dict(schema=1,jobs={k:True for k in p.SLOTS},active=True)
def ts(stamp):
    return int(dt.datetime.fromisoformat(stamp).replace(tzinfo=p.ZONE).timestamp())
def unit(key,system=p.SYSTEM):
    command=p.COMMANDS[key]
    return dict(Id=key+'.service',UnitFileState='static',ActiveState='inactive',NeedDaemonReload='no',User='',
        FragmentPath=str(system/(key+'.service')),Type='oneshot',TriggeredBy='',RefuseManualStart='no',
        MainPID='0',ExecStart='{ path='+command.split()[0]+' ; argv[]='+command+' ; ignore_errors=no ; }')
class Offline(unittest.TestCase):
    def setUp(self):
        stack=self.stack=contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        stack.enter_context(patch('subprocess.Popen',side_effect=AssertionError('unexpected command')))
        stack.enter_context(patch('subprocess.run',side_effect=AssertionError('unexpected command')))
        self.base=Path(stack.enter_context(tempfile.TemporaryDirectory())).absolute()
    def test_unit_is_independent_of_the_app_container(self):
        unit_file=Path(p.__file__).with_name(p.UNIT)
        lines=unit_file.read_text(encoding="utf-8").splitlines()
        self.assertEqual([x for x in lines if x.startswith("ExecStart=")],
                         ["ExecStart=/usr/bin/python3 -ISB "+str(p.SOURCE)])
        for expected in ("ProtectSystem=strict","NoNewPrivileges=yes",
                         "InaccessiblePaths=-/run/docker.sock","IPAddressDeny=any"):
            self.assertIn(expected,lines)
    def test_changed_exec_or_dropin_prevents_dispatch(self):
        key = p.MEDIA
        expected = p.COMMANDS[key]
        body = b"reviewed executable"
        policy = dict(pins={key:{expected:p.sha(body)}},drops={key:[]})
        row = unit(key)
        with patch.object(p,'read',return_value=body) as read, patch.object(p,'show',return_value=row):
            p.policy_check(policy,[key],False)
            read.return_value=b'changed'
            with self.assertRaisesRegex(ValueError,'pin'):
                p.policy_check(policy,[key],False)
            read.return_value=body
            row['DropInPaths']='/etc/systemd/system/new.conf'
            with self.assertRaisesRegex(ValueError,'dropin'):
                p.policy_check(policy,[key],False)
    def test_other_timer_location(self):
        with patch('os.path.lexists',return_value=False), patch.object(p,'system',return_value='media-nightly.timer disabled disabled'):
            with self.assertRaisesRegex(ValueError,'legacy_units'):
                p.no_timers()
    def test_calendar(self):
        self.assertEqual(p.SLOTS[p.RETRY],('04:15','04:30','04:45','05:00','05:15','05:30','05:45','06:00','06:15','06:30','06:45'))
        self.assertEqual(p.SLOTS[p.MEDIA],('19:45','22:00'))
        self.assertEqual(p.SLOTS[p.BACKUP],('01:30',))
        self.assertEqual(p.SLOTS[p.ARRAY],('04:00',))
        for first,last in [('2027-03-28T01:30','2027-03-28T04:00'),('2027-10-31T01:30','2027-10-31T04:00')]:
            self.assertEqual(p.previous_next(p.ARRAY,ts(first))[1],ts(last))
            self.assertEqual(p.previous_next(p.BACKUP,ts(last))[0],ts(first))
    def test_strict_gui(self):
        a=proposed()
        self.assertEqual(p.parse(p.encoded(a)),a)
        for obj in ({**a,'schema':True},{**a,'schema':1.0},{**a,'jobs':{}},
                    {**a,'jobs':{**a['jobs'],p.MEDIA:1}},{**a,'command':'anything'},
                    {**a,'active':'true'},{**a,'jobs':{**a['jobs'],'other':True}}):
            with self.assertRaises(ValueError): p.parse(p.encoded(obj))
        with self.assertRaises(ValueError): p.parse(b'{"active":true,'+p.encoded(a)[1:])
    def test_reject_links(self):
        with contextlib.ExitStack() as stack:
            stack.enter_context(contextlib.chdir(self.base) if hasattr(contextlib,'chdir') else change_dir(self.base))
            path=Path('stack/state/control')
            for x in ('stack','stack/state','stack/state/control'):
                Path(x).mkdir(mode=0o700)
            target=path/'plan40.json'
            target.write_bytes(p.encoded(proposed()))
            os.chmod(target,0o600)
            def check():
                real=os.fstat
                def simulate(fd):
                    data=real(fd)
                    return Mock(st_mode=data.st_mode,st_gid=data.st_uid,st_uid=data.st_uid,st_size=data.st_size,
                        st_nlink=data.st_nlink,st_ctime_ns=data.st_ctime_ns)
                with patch('os.fstat',simulate):
                    return p.current(path,os.getuid())
            self.assertEqual(check(),proposed())
            os.chmod(target,0o644)
            with self.assertRaises(ValueError): check()
            os.chmod(target,0o600)
            os.link(target,'copied')
            with self.assertRaises(ValueError): check()
            target.unlink()
            target.symlink_to('../../../copied')
            with self.assertRaises(OSError): check()
            Path('stack/state/control').rename('actual')
            Path('stack/state/control').symlink_to('../../actual')
            with self.assertRaises(OSError): check()
    def test_unit_pins(self):
        row=unit(p.MEDIA)
        p.check_service(p.MEDIA,row)
        for key,bad in (('TriggeredBy','legacy.timer'),('User','alice'),('Type','simple'),
                        ('RefuseManualStart','yes'),('ExecStart',row['ExecStart']*2)):
            with self.assertRaises(ValueError):
                p.check_service(p.MEDIA,{**row,key:bad})
    def test_agent_start_command(self):
        with patch('subprocess.Popen') as spawn:
            p.start(p.MEDIA)
            self.assertEqual(spawn.call_args[0][0],['/usr/bin/systemctl','--no-pager','--job-mode=fail','start','media-nightly.service'])
            with self.assertRaises(ValueError): p.start('other')
            self.assertEqual(spawn.call_count,1)
@contextlib.contextmanager
def change_dir(path):
    old=Path.cwd()
    os.chdir(path)
    try: yield
    finally: os.chdir(old)

class Clock(unittest.TestCase):
    def setUp(self):
        stack=self.stack=contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        stack.enter_context(patch('subprocess.Popen',side_effect=AssertionError('unexpected command')))
        stack.enter_context(patch('subprocess.run',side_effect=AssertionError('unexpected command')))
        self.plan=proposed()
        self.bad=None
        self.now=ts('2026-12-29T12:15')
        self.rows={k:unit(k) for k in p.SLOTS}
        self.calls=[]
        self.store=[]
        self.exit=0
        self.broken=False
        self.locked={}
        def legacy():
            if self.bad=='timers': raise ValueError('legacy')
        def check(policy,keys,check_timers=True):
            if check_timers: legacy()
            if self.bad in keys: raise ValueError('pin')
        def write(path,data):
            self.assertEqual(path,p.CLOCK)
            if self.broken: raise OSError('disk')
            self.store.append(p.decode(data))
        def launch(key):
            self.assertEqual(self.store[-1]['jobs'][key]['status'],'pending')
            self.calls.append(key)
            child=Mock()
            child.poll.side_effect=lambda:self.exit
            return child
        def gui():
            if self.plan is None: raise ValueError()
            return copy.deepcopy(self.plan)
        stack.enter_context(patch.multiple(p,write=write,start=launch,current=gui,
            show=lambda name:self.rows[name.removesuffix('.service')],no_timers=legacy,policy_check=check))
        stack.enter_context(patch('time.time',side_effect=lambda:self.now))
        self.agent=p.Controller(p.seed(self.now),{})
    def tick(self,dt):
        self.now=ts(dt)
        return self.agent.cycle(self.now)
    def test_full_night(self):
        result=self.tick('2026-12-29T12:16')
        self.assertTrue(result['active'])
        self.assertEqual(result['jobs'][p.MEDIA]['next'],ts('2026-12-29T19:45'))
        self.assertFalse(self.calls)
        for stamp in ('2026-12-29T19:45:15','2026-12-29T22:00:25','2026-12-30T01:30:59','2026-12-30T04:00:05',
                      *('2026-12-30T'+t for t in p.SLOTS[p.RETRY])):
            self.tick(stamp)
            result=self.tick(stamp)
        self.assertTrue(all(j['status']=='done' for j in result['jobs'].values()))
        self.assertEqual(self.calls,[p.MEDIA,p.MEDIA,p.BACKUP,p.ARRAY]+[p.RETRY]*11)
    def test_restart_pending(self):
        self.tick('2026-12-29T19:45:15')
        self.agent=p.Controller(self.store[-2],{})
        result=self.tick('2026-12-29T19:45:40')
        self.assertEqual(result['jobs'][p.MEDIA]['status'],'failed')
        self.assertEqual(self.calls,[p.MEDIA])
    def test_persistent_only(self):
        self.tick('2026-12-30T09:52:30')
        self.tick('2026-12-30T12:04:32')
        self.assertEqual(self.calls,[p.BACKUP])
    def test_pause_no_replay(self):
        self.plan['jobs'][p.MEDIA]=False
        result=self.tick('2026-12-29T19:45:01')
        self.assertTrue(result['active'])
        self.assertEqual(result['jobs'][p.MEDIA]['status'],'idle')
        self.plan=proposed()
        self.tick('2026-12-29T19:45:30')
        self.assertEqual(self.calls,[])
        self.tick('2026-12-29T22:00')
        self.assertEqual(self.calls,[p.MEDIA])
    def test_missing_gui_protects(self):
        self.plan=None
        result=self.tick('2026-12-29T19:45')
        self.assertFalse(result['jobs'][p.MEDIA]['enabled'])
        self.assertEqual(result['error'],'plan')
        self.tick('2026-12-30T01:30')
        self.plan=proposed()
        self.plan['jobs'][p.ARRAY]=False
        self.tick('2026-12-30T04:00')
        self.assertEqual(self.calls,[p.BACKUP,p.ARRAY])
    def test_broken_one(self):
        self.bad=p.MEDIA
        result=self.tick('2026-12-29T19:45')
        self.assertEqual(result['error'],'blocked:'+p.MEDIA)
        self.tick('2026-12-30T01:30')
        self.assertEqual(self.calls,[p.BACKUP])
    def test_nonzero_and_active(self):
        self.exit=1
        self.tick('2026-12-29T19:45')
        result=self.tick('2026-12-29T19:45:10')
        self.assertEqual(result['jobs'][p.MEDIA]['status'],'failed')
        self.rows[p.MEDIA]['ActiveState']='activating'
        self.tick('2026-12-29T22:00')
        self.assertEqual(self.calls,[p.MEDIA])
    def test_no_disk_no_dispatch(self):
        self.broken=True
        self.tick('2026-12-29T19:45')
        self.assertFalse(self.calls)
    def test_legacy_reappears(self):
        self.bad='timers'
        with self.assertRaises(ValueError): self.tick('2026-12-29T19:45')
        self.assertFalse(self.calls)
    def test_running(self):
        self.exit=None
        self.tick('2026-12-29T19:45')
        self.rows[p.MEDIA]['ActiveState']='activating'
        result=self.tick('2026-12-29T19:55')
        self.assertEqual(result['jobs'][p.MEDIA]['status'],'running')
        self.tick('2026-12-29T22:00')
        self.assertEqual(self.calls,[p.MEDIA])
