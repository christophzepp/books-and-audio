import contextlib
import base64
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet
import yaml

import migrate22 as m

WORKER='book-progress-sync'
WEB=WORKER+'-ui'
SERIES='series-organizer'


def sample():
    worker=dict(image='old',mem_limit='256m',user='1000:1000',environment=['BOOK_PROGRESS_ADMIN_CONTROL=1'],
                volumes=['./config:/config:ro','./state:/state:rw','./witness/receipts:/witness-receipts:ro']+
                [f'/mnt/storage/{p}:/{p}:ro' for p in ('audio-dramas','audiobooks','ebooks','podcasts')])
    web=dict(image='old',ports=['127.0.0.1:8790:8790'],environment={'ADMIN_KEY_FILE':'/config/secret.key',
             'ADMIN_ALLOWED_HOSTS':'localhost,127.0.0.1'},volumes=[
             './config/secret.key:/config/secret.key:ro','./state/control:/admin-state/control',
             './state/web-auth:/admin-state/web-auth',
             '/opt/stacks/books-audio-tracking/tracking/state:/tracking-readonly:ro',
             './floppy-proof:/tracking-proof:ro','./state/control/tracking-alias:/tracking-alias'])
    series=dict(image='old',environment=['LISTENARR_KEY_FILE=/series-config/listenarr.key',
                'LISTENARR_ORIGIN=http://listenarr:4545'],volumes=['./series-config:/series-config:ro',
                './state/series-control:/series-control:ro','./state/series-status:/series-state:rw',
                '/mnt/storage/audio-dramas:/audio-dramas:rw','/run/lock:/server-locks:ro'])
    return {'services':{WORKER:worker,WEB:web,SERIES:series,
             'witness':{'image':'witness','volumes':['./witness:/witness']},
             'restore-check':{'image':'restore','profiles':['restore']}}}


class Migration(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.source=self.root/'compose.yaml'
        self.out=self.root/'review'
        self.source.write_text(yaml.safe_dump(sample()))

    def test_current_migration_image_and_bounds(self):
        image,number=m.IMAGE.rsplit('.',1)
        self.assertEqual(m.IMAGE.split(':')[-1],Path(m.__file__).with_name('VERSION').read_text().strip())
        for version in ('21',str(int(number)+1),'0'+number):
            with self.assertRaisesRegex(m.Refuse,'Offizielles Image'):
                m.build(sample(),image=image+'.'+version)

    def test_beta29_patch_preserves_previous_pins(self):
        for version in ('0.1.0-beta.28', '0.1.0-beta.29', '0.1.1-beta.29', '0.1.1-beta.30', '0.1.1-beta.35', '0.1.1-beta.36', '0.1.1-beta.37', '0.1.1-beta.38', '0.1.2-beta.38', '0.1.0-beta.40', '0.1.0-beta.41', '0.1.0-beta.42', '0.1.0-beta.43', '0.1.0-beta.44', '0.1.0-beta.45', '0.1.0-beta.46', '0.1.0-beta.47', '0.1.0-beta.48', '0.1.0-beta.49', '0.1.0-beta.50', '0.1.0-beta.51', '0.1.0-beta.52', '0.1.0-beta.53', '0.1.0-beta.54', '0.1.0-beta.55', '0.1.0-beta.56', '0.1.0-beta.57', '0.1.0-beta.58', '0.1.0-beta.59', '0.1.0-beta.60', '0.1.0-beta.61', '0.1.0-beta.62', '0.1.0-beta.68', '0.1.0-beta.69', '0.1.0-beta.70', '0.1.0-beta.71', '0.1.0-beta.72', '0.1.0-beta.73', 'beta'):
            ref='ghcr.io/christophzepp/books-and-audio:'+version
            self.assertEqual(m.build(sample(),image=ref)[0]['services'][WORKER]['image'],ref)
        for version in ('0.1.1-beta.28', '0.1.2-beta.29', '0.1.0-beta.21'):
            with self.assertRaisesRegex(m.Refuse,'Offizielles Image'):
                m.build(sample(),image='ghcr.io/christophzepp/books-and-audio:'+version)

    def test_candidate_live_layout_preserves_state_and_separate_rights(self):
        original=self.source.read_bytes()
        m.prepare(self.source,self.out,host_bridge='/run/books-audio-host')
        info=m.verify(self.source,self.out)
        self.assertEqual(self.source.read_bytes(),original)
        self.assertTrue(info['plan']['series_active'])
        model=m.load(m.read(self.out/m.CANDIDATE))
        self.assertEqual(set(model['services']),{WORKER,'restore-check','witness'})
        for name in ('restore-check','witness'):
            self.assertEqual(model['services'][name],sample()['services'][name])
        app=model['services'][WORKER]
        self.assertEqual(app['command'],['python','runtime22.py'])
        self.assertEqual(app['ports'],sample()['services'][WEB]['ports'])
        self.assertTrue(app['read_only'])
        self.assertEqual(app['user'],'1000:1000')
        self.assertEqual(app['mem_limit'],'1024m')
        env=app['environment']
        self.assertEqual(env['BA22_CONFIG'],'/config')
        self.assertEqual(env['BA22_ROOT'],'/state/automation22')
        self.assertEqual(env['ADMIN_KEY_FILE'],'/config/secret.key')
        self.assertEqual(env['LISTENARR_ORIGIN'],'http://listenarr:4545')
        self.assertEqual(env['SERIES_DRAMA_MOUNT'],'/series-write')
        mounts=m.index(app)
        for target in ('/tracking-readonly','/tracking-proof','/server-locks','/host-bridge',
                       '/witness-receipts','/series-config','/config','/audio-dramas','/audiobooks','/ebooks','/podcasts'):
            self.assertTrue(mounts[target]['read_only'])
        for target in ('/state','/admin-state/control','/admin-state/web-auth','/tracking-alias','/series-write'):
            self.assertFalse(mounts[target]['read_only'])
        self.assertEqual(mounts['/audio-dramas']['source'],mounts['/series-write']['source'])
        self.assertEqual(mounts['/state']['source'],'./state')
        self.assertFalse(mounts['/state']['bind']['create_host_path'])
        self.assertEqual((self.out/m.CANDIDATE).stat().st_mode & 0o777,0o600)
        self.assertEqual((self.out/m.RECORD).stat().st_mode & 0o777,0o600)
        with self.assertRaises(FileExistsError):
            m.prepare(self.source,self.out)

    def test_named_profile_and_optional_series(self):
        model=sample()
        services=model['services']
        worker=services['worker']=services.pop(WORKER)
        worker.update(volumes=['config:/installation:ro','state:/state','control:/state/control'],
                      depends_on={'init':{'condition':'service_completed_successfully'}})
        web=services['web']=services.pop(WEB)
        web.update(environment={'ADMIN_KEY_FILE':'/keys/secret.key'},
                   volumes=['web_key:/keys:ro','web:/admin-state','control:/admin-state/control'])
        services[SERIES]['profiles']=['hoerspiele']
        services['init']={'image':'old','network_mode':'none'}
        model['volumes']={v:None for v in ('config','state','control','web','web_key')}
        first,info=m.build(model)
        app=first['services']['books-audio']
        self.assertFalse(info['series_active'])
        self.assertNotIn('/series-write',m.index(app))
        self.assertEqual(app['environment']['BA22_CONFIG'],'/installation/current')
        self.assertEqual(app['environment']['ADMIN_KEY_FILE'],'/keys/secret.key')
        self.assertEqual(first['volumes'],model['volumes'])
        self.assertEqual(first['services']['init']['image'],m.IMAGE)
        second,info=m.build(model,include_series=True)
        self.assertTrue(info['series_active'])
        self.assertIn('/series-write',m.index(second['services']['books-audio']))

    def test_reject_unsafe_mounts_and_conflicts(self):
        for v in ('/var/run/docker.sock:/docker.sock:ro','/mnt/storage:/podcasts/extra:rw',
                  './bad:/admin-state/control','/:/broad:ro','/mnt/x:/podcasts:rw'):
            model=sample()
            model['services'][WORKER]['volumes'].append(v)
            with self.assertRaises(m.Refuse):
                m.build(model)
        for name,mod in ((SERIES,{'privileged':True}),(WORKER,{'env_file':'.env'}),
                         (WEB,{'user':'0:0'}),(SERIES,{'environment':['BOOK_PROGRESS_ADMIN_CONTROL=0']})):
            model=sample()
            model['services'][name].update(mod)
            with self.assertRaises(m.Refuse):
                m.build(model)
        with self.assertRaises(m.Refuse):
            m.load(b'services: {a: {}, a: {}}')

    def test_no_credential_output_even_on_parse_error(self):
        for variable in ['PROVIDER_API_KEY=private-TEST','LIDARR_ORIGIN=https://user:private-TEST@test.invalid',
                         'MUSIC_TOKEN=private-TEST']:
            model=sample()
            model['services'][WORKER]['environment'].append(variable)
            self.source.write_text(yaml.safe_dump(model))
            out=io.StringIO()
            with contextlib.redirect_stderr(out),contextlib.redirect_stdout(out):
                self.assertEqual(m.main(['prepare','--compose',str(self.source),'--out',str(self.out)]),1)
            self.assertNotIn('private-TEST',out.getvalue())
            self.assertFalse(self.out.exists())

    def test_detect_changed_source_and_candidate(self):
        m.prepare(self.source,self.out)
        candidate=self.out/m.CANDIDATE
        old=candidate.read_text()
        candidate.write_text(old+'# changed')
        with self.assertRaises(m.Refuse):
            m.verify(self.source,self.out)
        candidate.write_text(old)
        self.source.write_text(self.source.read_text()+'# changed')
        with self.assertRaises(m.Refuse):
            m.verify(self.source,self.out)

    def test_read_only_credential_and_sqlite_checks(self):
        config=self.root/'config'
        config.mkdir()
        key=Fernet.generate_key()
        (config/'secret.key').write_bytes(key)
        (config/'config.json').write_text('{}')
        cipher=Fernet(key).encrypt(b'{"password":"secret-value"}')
        (config/'credentials.enc').write_bytes(cipher)
        state=self.root/'state'
        (state/'control').mkdir(parents=True)
        (state/'web-auth').mkdir()
        (state/'web-auth/credentials.json').write_text(json.dumps({'username':'hidden-account','version':1,'hash':'a'*128,
                    'salt':base64.b64encode(bytes(16)).decode()}))
        for filename,table in [('control/admin.sqlite','settings'),('state.sqlite','state')]:
            con=sqlite3.connect(state/filename)
            con.execute('CREATE TABLE '+table+'(id INTEGER PRIMARY KEY)')
            con.commit()
            con.close()
        record=m.prepare(self.source,self.out,state_check=True)
        self.assertTrue(record['state']['login'])
        self.assertEqual(record['state']['sync']['state'],0)
        self.assertEqual(m.verify(self.source,self.out),record)
        for path in self.out.iterdir():
            data=path.read_bytes()
            for secret in (key,cipher,b'secret-value',b'hidden-account'):
                self.assertNotIn(secret,data)
        con=sqlite3.connect(state/'state.sqlite')
        con.execute('INSERT INTO state VALUES(3)')
        con.commit()
        con.close()
        with self.assertRaises(m.Refuse):
            m.verify(self.source,self.out)
        (config/'secret.key').write_bytes(Fernet.generate_key())
        with self.assertRaises(m.Refuse):
            m.check_state(m.build(sample())[0],WORKER,self.root)

    def test_docker_config_only_and_project_directory(self):
        actual=sample()
        built,_=m.build(actual)
        self.source.write_text(yaml.safe_dump(actual))
        (self.root/'.env').write_text('NO_OUTPUT=secret-value')
        with patch.object(m,'_run',side_effect=[actual,built]) as run:
            info=m.prepare(self.source,self.out,compose_check=True)
            self.assertTrue(info['compose_check'])
            for call in run.call_args_list:
                cmd=call.args[0]
                self.assertEqual(cmd[:4],['docker','compose','--project-directory',str(self.root)])
                self.assertEqual(cmd[-3:],['config','--format','json'])
                self.assertNotIn('secret-value',str(cmd))
        self.assertNotIn('secret-value',(self.out/m.CANDIDATE).read_text())

    def test_explicit_network_merge_aliases_and_entrypoints(self):
        src=sample()
        services=src['services']
        networks=['media-sync','sync-admin','series_media_stack_bookpilot','series_media_stack_default']
        src['networks']={name:{'external':True,'name':name} for name in networks}
        for name,net,cmd in ((WORKER,networks[0],['/app/sync.py','--apply','--loop']),
                              (WEB,networks[1],['/app/admin_web.py'])):
            services[name].update(entrypoint=['python'],command=cmd,networks=[net],cpus=0.5,
                logging={'driver':'json-file'},tmpfs=['/tmp:size=16m,mode=1777'])
        services[SERIES].update(entrypoint=['python','series_organizer.py'],command=['--loop'],
            networks={net:{'aliases':['book-progress-sync-series']} for net in networks[2:]},
            tmpfs=['/tmp:rw,noexec,nosuid,size=32m'])
        services['bookorbit-read-aloud-witness']=services.pop('witness')
        services['bookorbit-read-aloud-witness'].update(entrypoint=['python'],command=['witness.py'])
        self.source.write_text(yaml.safe_dump(src))
        with self.assertRaisesRegex(m.Refuse,'merge-networks'):
            m.build(src)
        m.prepare(self.source,self.out,merge_networks=True)
        self.assertTrue(m.verify(self.source,self.out)['plan']['merge_networks'])
        dst=m.load(m.read(self.out/m.CANDIDATE))
        self.assertEqual(dst['networks'],src['networks'])
        app=dst['services'][WORKER]
        self.assertNotIn('entrypoint',app)
        self.assertEqual(app['cpus'],1.0)
        self.assertEqual(app['ports'],services[WEB]['ports'])
        self.assertEqual(app['tmpfs'],['/tmp:rw,noexec,nosuid,nodev,size=64m,mode=1777'])
        self.assertEqual(set(app['networks']),set(networks))
        for net in networks[2:]:
            self.assertIn('book-progress-sync-series',app['networks'][net]['aliases'])
        self.assertEqual(app['networks']['sync-admin']['aliases'],[WEB])
        for name in ('bookorbit-read-aloud-witness','restore-check'):
            self.assertEqual(dst['services'][name],services[name])
        services[WEB]['command']=['special.py']
        with self.assertRaisesRegex(m.Refuse,'Startbefehl'):
            m.build(src,merge_networks=True)

    def test_merge_block_if_special_network_or_tmpfs(self):
        for opts in ({'networks':{'admin':{'ipv4_address':'172.16.0.4'}}},
                     {'tmpfs':['/admin-state:rw']},{'network_mode':'host'}):
            src=sample()
            src['services'][WEB].update(opts)
            with self.assertRaises(m.Refuse):
                m.build(src,merge_networks=True)
