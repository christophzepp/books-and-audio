"""Local audio proofs, history filtering and isolated SAB/Tidarr relay tests."""
import contextlib
import http.client
import http.server
import json
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from lidarr29_engine import decode167 as decoder
from lidarr29_engine import gate167 as gate


def row(path, **changes):
    return {'status': 'Completed', 'storage': str(path), 'name': 'Album',
            'nzo_id': 'SABnzbd_nzo_test', 'category': 'music', **changes}


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.base = self.root / 'complete'
        self.base.mkdir()
        mount = patch.object(gate, 'BASE', self.base)
        mount.start()
        self.addCleanup(mount.stop)
        self.folder = self.base / 'music' / 'Album'
        self.folder.mkdir(parents=True)
        self.path = self.folder / 'sample.mp3'
        self.state = self.root / 'state'

    def worker(self, count=1):
        g = gate.Gate(self.state, workers=count)
        self.addCleanup(g.close)
        return g

    def test_scoped_paths_per_download_source(self):
        self.assertEqual(gate.path_for(8080, row(self.path)), self.folder)
        tidarr = row('/downloads/14', nzo_id='Tidarr_nzo_14')
        self.assertEqual(gate.path_for(8081, tidarr), self.base / 'tidarr' / '14')
        for source, candidate in (
            (8081, row('/downloads/15', nzo_id='Tidarr_nzo_14')),
            (8081, row('/downloads/14/subdir', nzo_id='Tidarr_nzo_14')),
            (8080, row(self.base / 'tidarr' / '14')),
            (8080, row(self.base)), (8080, row(self.root / 'other')),
            (8080, row(str(self.folder) + '/../other')),
            (8080, row(self.folder, name='complete')),
        ):
            with self.assertRaises(ValueError):
                gate.path_for(source, candidate)
        link = self.folder / 'link.mp3'
        link.symlink_to(self.root / 'private')
        with self.assertRaises(ValueError):
            gate.inventory(self.folder)
        with self.assertRaises(ValueError):
            gate.path_for(8080, row(link, name='track'))

    def test_only_completed_music_passes_through_checker(self):
        g = self.worker()
        self.path.write_bytes(b'local sample')
        other = row(self.path, category='series')
        active = row(self.path, status='Downloading')
        absent = row(self.base / 'gone')
        with patch.object(gate, 'decode', return_value='ok_id3v1') as read:
            output = g.filter(8080, {'slots': [row(self.path), other, active, absent]})
            g.todo.join()
            first, second, third = output['slots']
            self.assertEqual((first['status'], first['storage']), ('Verifying', ''))
            self.assertEqual([second, third], [other, active])
            self.assertEqual(g.filter(8080, {'slots': [row(self.path)]})['slots'], [row(self.path)])
            read.assert_called_once_with(str(self.path))
            self.path.write_bytes(b'changed')
            self.assertEqual(g.status(8080, row(self.path)), 'checking')
            g.todo.join()
            self.assertEqual(read.call_count, 2)
        self.assertEqual(g.db.execute('SELECT DISTINCT source FROM checks').fetchall(), [(8080,)])

    def test_old_cache_key_and_existing_exclusion_survive_restart(self):
        self.path.write_bytes(b'local sample')
        item = row(self.path)
        key = gate.hashkey([167,8080,item['nzo_id'],str(self.folder),gate.inventory(self.folder)])
        with contextlib.closing(gate.Gate(self.state)) as g:
            with patch.object(gate,'decode',return_value='defekt'):
                self.assertEqual(g.status(8080,item), 'checking')
                g.todo.join()
            self.assertEqual(g.status(8080,item), 'defekt')
            self.assertEqual(g.db.execute('SELECT key FROM checks').fetchone()[0], key)
        (self.state / 'existing.json').write_text(json.dumps([key]))
        g = self.worker(2)
        self.assertEqual(len(g.workers),2)
        self.assertEqual(g.status(8080,item), 'previous')
        self.assertEqual(g.filter(8080,{'slots':[item]})['slots'],[])

    def test_changed_during_decode_is_never_certified(self):
        self.path.write_bytes(b'before')
        def change(name):
            Path(name).write_bytes(b'after')
            return 'ok'
        g = self.worker()
        with patch.object(gate, 'decode', side_effect=change):
            self.assertEqual(g.status(8080,row(self.path)), 'checking')
            g.todo.join()
        self.assertEqual(g.db.execute('SELECT verdict FROM checks').fetchone(),('changed',))

    def test_malformed_and_unsafe_input_cannot_be_authorized(self):
        self.path.write_bytes(b'random data')
        self.assertEqual(decoder.decode(str(self.path)),'unklar')
        with patch.object(decoder.shutil, 'which', return_value=None):
            self.assertEqual(decoder.decode(str(self.path)),'unklar')
        self.state.mkdir()
        (self.state / 'checks.sqlite').symlink_to(self.root / 'private')
        with self.assertRaises(ValueError):
            gate.Gate(self.state)
        self.assertFalse((self.root / 'private').exists())

    @unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg needed for local test files')
    def test_real_decode_valid_trailers_lyrics_ape_and_truncated_frames(self):
        for ext in ('.flac','.mp3','.wav'):
            p = self.path.with_suffix(ext)
            subprocess.run(['ffmpeg','-hide_banner','-v','error','-f','lavfi','-i',
                            'sine=frequency=440:duration=1',str(p)],check=True,timeout=20)
            raw = p.read_bytes()
            self.assertEqual(decoder.decode(str(p)), 'ok')
            if ext in ('.flac','.mp3'):
                tagged = raw+b'TAG'+bytes(125)
                p.write_bytes(tagged)
                self.assertEqual(decoder.decode(str(p)), 'ok_id3v1')
                self.assertEqual(p.read_bytes(), tagged)
            if ext=='.mp3':
                lyrics=b'LYRICSBEGINLYR00003abc'
                p.write_bytes(raw + lyrics + b'%06d'%len(lyrics) + b'LYRICS200')
                self.assertEqual(decoder.decode(str(p)), 'ok_lyrics')
                item=struct.pack('<II',4,0)+b'Title\x00Test'
                footer=struct.pack('<8s4I8s',b'APETAGEX',2000,len(item)+32,1,0,bytes(8))
                p.write_bytes(raw + item + footer)
                self.assertEqual(decoder.decode(str(p)), 'ok')
                with p.open('rb') as f:
                    self.assertEqual(decoder.window(f,p.stat().st_size,ext).ape,{'title':'Test'})
            p.write_bytes(raw[:-6])
            self.assertNotIn(decoder.decode(str(p)),gate.OK)
            if ext=='.mp3':
                self.assertEqual(decoder.decode(str(p)),'defekt')


class Backend(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        data = self.rfile.read(int(self.headers.get('Content-Length',0)))
        self.server.calls.append((self.command,self.path,data,self.headers.get('X-Api-Key')))
        self.send_response(self.server.code)
        self.send_header('Content-Type','application/json')
        self.end_headers()
        self.wfile.write(json.dumps(self.server.payload).encode())

    do_POST = do_GET


class LocalRelay(unittest.TestCase):
    def start(self, server):
        task = threading.Thread(target=server.serve_forever,args=(.01,),daemon=True)
        task.start()
        self.addCleanup(server.server_close)
        self.addCleanup(task.join,2)
        self.addCleanup(server.shutdown)
        return server

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.audio = gate.Gate(root/'state')
        self.addCleanup(self.audio.close)
        mount = patch.object(gate,'BASE',root)
        mount.start()
        self.addCleanup(mount.stop)
        self.path = root / 'Album'
        self.path.mkdir()
        (self.path/'track.mp3').write_bytes(b'not audio')
        self.upstream = self.start(http.server.ThreadingHTTPServer(('127.0.0.1',0),Backend))
        self.upstream.calls=[]
        self.upstream.code=200
        self.upstream.payload={'version':'test'}
        self.config = dict(lidarr_url='http://127.0.0.1:8686',
                           sab_url='http://127.0.0.1:'+str(self.upstream.server_port),
                           indexer_port=self.upstream.server_port)

    def listen(self, source, shadow=True):
        return self.start(gate.listener(self.config,self.audio,'127.0.0.1',0,source,shadow))

    def call(self, server, endpoint, method='GET', data=None):
        with contextlib.closing(http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=4)) as c:
            c.request(method,endpoint,body=data,headers={'X-Api-Key':'test-key'})
            reply=c.getresponse()
            return reply.status,json.loads(reply.read())

    def test_shadow_only_on_loopback_and_never_accepts_actions(self):
        with self.assertRaises(ValueError):
            gate.listener(self.config,self.audio,'0.0.0.0',0,8080,True)
        for source in (8080,8081):
            server=self.listen(source)
            path=gate.PATHS[source]
            for mode in ('addfile','addurl','retry','switch','history&name=delete','queue&name=purge',
                         'history&mode=version','history&start=-1','history&value=delete','history&%6eame=delete'):
                self.assertNotEqual(self.call(server,path+'?output=json&mode='+mode)[0],200)
            self.assertEqual(self.call(server,path+'?output=json&mode=addfile','POST',b'multipart')[0],403)
        self.assertEqual(self.upstream.calls,[])

    def test_shadow_sab_and_tidarr_match_original_paths_and_hide_unverified_files(self):
        for source in (8080,8081):
            server=self.listen(source)
            endpoint=gate.PATHS[source]+'?mode=version&output=json'
            self.assertEqual(self.call(server,endpoint),(200,{'version':'test'}))
            self.assertEqual(self.upstream.calls[-1],('GET',endpoint,b'','test-key'))
        self.upstream.payload={'history':{'slots':[row(self.path)]}}
        result=self.call(self.listen(8080),'/api?mode=history&output=json&start=0&limit=5')
        self.assertEqual(result[0],200)
        item=result[1]['history']['slots'][0]
        self.assertEqual((item['status'],item['storage']),('Verifying',''))
        self.audio.todo.join()
        self.upstream.payload={'queue':{'slots':[row(self.path)]}}
        item=self.call(self.listen(8080),'/api?mode=queue&output=json')[1]['queue']['slots'][0]
        self.assertEqual((item['status'],item['storage']),('Verifying',''))

    def test_live_origin_and_submission_are_tested_against_local_double(self):
        server=self.listen(8081,False)
        path='/api/sabnzbd/api?mode=addfile&output=json'
        self.assertEqual(self.call(server,path,'POST',b'demo')[0],200)
        self.assertEqual(self.upstream.calls,[('POST',path,b'demo','test-key')])
        self.config['lidarr_url']='http://127.0.0.2:8686'
        self.assertNotEqual(self.call(self.listen(8081,False),path,'POST',b'demo')[0],200)
        self.assertEqual(len(self.upstream.calls),1)

    def test_errors_do_not_echo_keys_or_upstream_details(self):
        server=self.listen(8080)
        self.upstream.payload={'error':'test-key'}
        for code in (302,401,503):
            self.upstream.code=code
            status, data=self.call(server,'/api?mode=version&output=json&apikey=test-key')
            self.assertNotEqual(status,200)
            self.assertNotIn('test-key',str(data))
