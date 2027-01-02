import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch,Mock
import json
import shutil
import subprocess

from music_audio import Review,stamp
import media63 as m
import media63_probe as v
from operations22 import Operations
from cryptography.fernet import Fernet


class Media(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        self.path=self.root/'episode.mkv'
        self.db=Operations(root=self.root/'db',key=Fernet.generate_key())
        self.ctx=dict(media_allowed=lambda:True)
        self.enterContext(patch.dict(os.environ,BA_VIDEO_ROOTS63=str(self.root),
                                     BA_VIDEO_WRITES63=json.dumps({str(self.root):str(self.root)}),
                                     BA_VIDEO_SUSPECTS63=json.dumps([str(self.path)])))
        self.file(self.path,b'bad')

    def file(self,path,body):
        path.write_bytes(body)
        os.utime(path,(time.time()-720,)*2)

    def test_gate_and_scope(self):
        with self.assertRaises(Review):
            m.scan(self.db,{}, {})
        with self.assertRaises(Review):
            v.locate('/outside/a.mkv',{'roots':['/outside']})
        with self.assertRaises(Review):
            v.locate(str(self.root)+'/../a.mkv',{})
        link=self.root/'x.mkv'
        link.symlink_to(self.path)
        with self.assertRaises(OSError),v.read(link):
            pass

    def test_observe_then_probe_then_review(self):
        self.file(self.path,b'')
        row=m.scan(self.db,self.ctx,{})[0]
        self.assertEqual(row['action'],'probe')
        self.assertEqual(m.execute(self.db,self.ctx,{},row)['state'],'waiting')
        row=m.scan(self.db,self.ctx,{})[0]
        self.assertEqual(row['action'],'replace')
        self.assertEqual(m.execute(self.db,self.ctx,{},row)['state'],'review')
        self.assertEqual(self.path.read_bytes(),b'')

    def test_decoder(self):
        data=json.dumps(dict(streams=[dict(codec_type='video'),dict(codec_type='audio')],
                             format=dict(duration='30'))).encode()
        with v.read(self.path) as fd:
            for log,secs,code in [(b'',30,'ok'),(b'',15,'short'),(b'File ended prematurely',15,'cut'),
                                  (b'error while decoding',25,'decode'),(b'broken index',30,'index')]:
                progress=f'out_time_us={secs}000000\nprogress=end\n'.encode()
                with patch.object(v,'run',side_effect=[(0,data,b''),(0,progress,log)]):
                    self.assertEqual(v.check(self.ctx,fd,'.mkv')['status'],code)
            with patch.object(v,'run',return_value=(1,b'',b'decoder not found')),self.assertRaises(Review):
                v.check(self.ctx,fd,'.mkv')

    def test_repeat_and_close(self):
        for i in range(2):
            with v.read(self.path) as fd,patch.object(v,'run',return_value=(1,b'',b'invalid data found')):
                proof=v.check(self.ctx,fd,'.mkv')
            m.remember(self.db,m.identity(str(self.path)),proof)
            self.assertEqual(m.scan(self.db,self.ctx,{})[0]['evidence']['repeat'],bool(i))
        m.remember(self.db,m.identity(str(self.path)),dict(proof,status='ok'))
        self.assertEqual(m.scan(self.db,self.ctx,{})[0]['state'],'resolved')

    def test_rollback_copy_and_sidecar(self):
        sub=self.path.with_suffix('.de.srt')
        sub.write_bytes(b'original')
        with v.read(self.path) as fd:
            before=dict(stamp=stamp(os.fstat(fd)),sha=v.checksum(self.ctx,fd),size=3)
        def stage(*args):
            args[5].write(b'new')
            args[5].flush()
            return dict(sha='test')
        with patch.object(v,'stage',side_effect=stage):
            result=v.swap(self.ctx,{},self.path,before)
        self.assertEqual(self.path.read_bytes(),b'new')
        backup=self.root/result['backup']
        self.assertEqual((backup/(self.path.name+'.bak')).read_bytes(),b'bad')
        self.assertEqual((backup/sub.name).read_bytes(),sub.read_bytes())

    def test_log_match_requires_path_hash(self):
        target=self.root/'TV - S03E08.mkv'
        key=m.identity(str(target))
        self.db.put('media62',{'files':[dict(key=key,name=target.name,at=1)]})
        api=Mock()
        api.call.return_value={'Items':[]}
        with patch.dict(os.environ,BA_VIDEO_SUSPECTS63='[]'),patch.object(
                m,'services',return_value={'jellyfin':api}),patch.object(m,'jelly') as lookup:
            lookup.return_value={'Items':[dict(Path='/different/'+target.name)]}
            self.assertEqual(m.scan(self.db,self.ctx,{})[0]['action'],'review')
            lookup.return_value={'Items':[dict(Path=str(target))]}
            self.assertEqual(m.scan(self.db,self.ctx,{})[0]['action'],'probe')

    def test_no_replay_after_unconfirmed_search(self):
        task=Mock(side_effect=RuntimeError('test'))
        with self.assertRaises(RuntimeError):
            m.once(self.db,'test',task)
        self.assertFalse(m.once(self.db,'test',task))
        self.assertEqual(task.call_count,1)

    def test_changed_sidecar_prevents_swap(self):
        sub=self.path.with_suffix('.srt')
        sub.write_bytes(b'old')
        before=dict(stamp=stamp(self.path.stat()),size=3)
        def changed(*args):
            sub.write_bytes(b'changed')
            return {'sha':'test'}
        with patch.object(v,'stage',side_effect=changed),self.assertRaises(Review):
            v.swap(self.ctx,{},self.path,before)
        self.assertEqual(self.path.read_bytes(),b'bad')
        self.assertEqual(sub.read_bytes(),b'changed')

    def test_refuse_multiple_downloads(self):
        api=Mock(kind='episode')
        with patch.object(m,'_queue',return_value=[dict(id=i,episodeId=1,downloadId='pack') for i in (1,2)]):
            with self.assertRaises(Review):
                m.queue(api,1)
        api.call.return_value=[dict(downloadId='x',episodeIds=[1,2],quality={'id':1})]
        with self.assertRaises(Review):
            m.candidate(api,dict(downloadId='x'),1,{})

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg und FFprobe fehlen')
    def test_real_decode(self):
        subprocess.run(['ffmpeg','-loglevel','error','-y','-f','lavfi','-i','color=blue:s=96x64:d=2',
                        '-f','lavfi','-i','anullsrc=d=2','-c:v','mpeg4','-c:a','aac',self.path],check=True)
        with v.read(self.path) as fd:
            proof=v.check(self.ctx,fd,'.mkv',fresh=True)
        self.assertEqual(proof['status'],'ok')
        self.assertEqual(len(proof['streams']),2)
