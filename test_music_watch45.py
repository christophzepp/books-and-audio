"""No network or real music. Exercise the watcher with a temporary NVMe and Lidarr."""
import os
from pathlib import Path
import shutil
import time
import unittest
from unittest.mock import patch

import music22
import music_watch45 as watch
import test_music22 as fixture

IDS = ('11111111-2222-4333-8444-555555555555', '11111111-2222-4333-8444-666666666666',
       '11111111-2222-4333-8444-777777777777')


class Intake(unittest.TestCase):
    call = fixture.MusicTest.call

    def setUp(self):
        fixture.MusicTest.setUp(self)
        self.now = int(time.time())
        self.profile = dict(name='Intake', kind='folder', folder='/ssd_downloads/incoming',
                            enabled=True, auto=True, interval=300, minimum_age=120)
        self.save(self.profile)
        self.api = self

    def save(self, *profiles):
        return self.call('monitor45_save', profiles=list(profiles), confirmed=True,
                         revision=self.call('monitor45_status')['revision'])

    def scan(self, offset=0, process=False):
        with music22.database(self.ctx) as db:
            watch.observe(db, self.ctx, self.now + offset)
            if process:
                watch.process_due(db, self.api, self.ctx, self.now + offset)
            return watch.status(db)['profiles'][0]

    def queue(self):
        return []

    def check_idle(self):
        pass

    def test_scoped_consent(self):
        config = self.call('monitor45_status')
        self.assertNotIn('private', str(config))
        for field, value in [('kind', 'x'), ('folder', '/ssd_downloads'), ('folder','/ssd_downloads/tidarr'),
                             ('folder','/ssd_downloads/../music'), ('interval', True), ('minimum_age', 0),
                             ('interval', 200), ('auto', 1)]:
            with self.assertRaises(ValueError):
                self.save(dict(self.profile, **{field:value}))
        with self.assertRaises(ValueError):
            self.save(self.profile, dict(self.profile, name='also'))
        self.save()
        with self.assertRaises(ValueError):
            self.call('monitor45_save', profiles=[self.profile], revision=config['revision'], confirmed=True)

    def test_two_stable_observations_and_closed_window(self):
        self.allowed = False
        with patch.object(watch, '_copy', side_effect=AssertionError) as copied:
            music22.tick(self.ctx)
            self.assertEqual(self.scan(1)['count'], 1)
            self.path.write_bytes(b'changed')
            os.utime(self.path, (1000, 1000))
            self.scan(305, True)
            self.scan(610, True)
            self.assertFalse(copied.called)
            with music22.database(self.ctx) as db:
                state = watch._state(db, self.profile)
                self.assertEqual(next(iter(state['items'].values()))['state'], 'due')
            self.allowed = True
            self.path.write_bytes(b'changed again')
            os.utime(self.path, (1000, 1000))
            self.assertEqual(self.scan(611, True)['held'], 1)
            self.assertFalse(copied.called)

    def test_loose_file_hardlink_and_symlink(self):
        folder = self.path.parent.parent
        self.path.rename(folder / 'one.flac')
        self.assertEqual(self.scan()['waiting'], 1)
        os.link(folder / 'one.flac', folder / 'other.flac')
        (folder / 'elsewhere').symlink_to(self.path.parent)
        state = self.scan(300)
        self.assertEqual(state['held'], 3)
        self.assertEqual(state['waiting'], 0)

    def test_observe_only_and_stale_profile(self):
        self.save(dict(self.profile, auto=False))
        self.scan()
        with patch.object(watch, '_copy') as copied:
            self.scan(300, True)
            self.assertFalse(copied.called)
        self.call('save', interval=601)
        self.assertIn('bestätigen', self.scan(600, True)['error'])
        self.call('save', interval=600)
        self.assertIn('bestätigen', self.scan(900, True)['error'])

    def test_active_queue_never_touched(self):
        self.scan()
        with patch.object(self, 'queue', return_value=[self.service.row]), patch.object(watch, '_copy') as copied:
            self.assertEqual(self.scan(300, True)['waiting'], 1)
            self.assertFalse(copied.called)

    def test_nested_tidarr_cannot_pass_as_a_dedicated_folder(self):
        self.path.parent.rename(self.path.parent.with_name('tidarr'))
        self.assertEqual(self.scan()['held'], 1)
        self.assertEqual(self.scan(300, True)['held'], 1)
        self.assertFalse(self.service.bodies)

    def test_busy_retries_do_not_starve_another_profile(self):
        second = self.download / 'additional'
        second.mkdir()
        shutil.copy2(self.path, second / 'track.flac')
        self.save(self.profile, dict(self.profile, name='additional', folder='/ssd_downloads/additional'))
        self.scan()
        with patch.object(watch, '_submit', side_effect=watch.Retry('busy')) as submit:
            self.scan(300, True)
            self.scan(600, True)
            self.assertEqual([x.args[3]['name'] for x in submit.call_args_list], ['Intake', 'additional'])

    def test_unstable_and_partial_files(self):
        part = self.path.parent / 'unfinished.part'
        part.write_bytes(b'partial')
        self.scan()
        self.assertEqual(self.scan(300, True)['waiting'], 1)
        part.unlink()
        self.assertEqual(self.scan(600, True)['waiting'], 1)
        self.assertFalse(self.service.bodies)


@unittest.skipUnless(fixture.CODECS, 'ffmpeg and mutagen required')
class Receipt(unittest.TestCase):
    call, save, scan = Intake.call, Intake.save, Intake.scan

    def setUp(self):
        import mutagen
        Intake.setUp(self)
        self.path.unlink()
        fixture.generate(self.path)
        audio = mutagen.File(self.path, easy=True)
        for k, v in zip(('musicbrainz_albumid','musicbrainz_trackid','musicbrainz_releasetrackid'), IDS):
            audio[k] = v
        for k, v in dict(album='Album', artist='Artist', tracknumber='1', discnumber='1').items():
            audio[k] = v
        audio.save()
        os.utime(self.path, (1000,1000))
        self.orig = self.path.read_bytes()
        self.service.album.update(monitored=True, albumType='Album')
        self.service.album['releases'][0].update(status='Official', foreignReleaseId=IDS[0], trackCount=1)
        self.service.track.update(foreignRecordingId=IDS[1], foreignTrackId=IDS[2])
        self.library = self.stage.parent / 'library'
        (self.library / 'A').mkdir(parents=True)
        self.dest = self.library / 'A/First.flac'
        for obj, key, value in [(music22, 'LIBRARY', self.library),
                                (fixture.app.Lidarr, 'queue', lambda _: []),
                                (fixture.app.Lidarr, 'get', self.get)]:
            pm = patch.object(obj, key, value)
            pm.start()
            self.addCleanup(pm.stop)
        with music22.database(self.ctx) as db:
            self.api = music22.Lidarr(db.config, self.ctx)
        self.scan()

    def get(self, route, **params):
        if route == 'manualimport':
            return [dict(path=params['folder'] + '/0001.flac', size=len(self.orig),
                         artist={'id':2}, album={'id':3}, albumReleaseId=self.service.revision,
                         tracks=[self.service.track], quality=fixture.QUALITY, rejections=[])]
        if route == 'artist/2':
            return dict(id=2, artistName='Artist', qualityProfileId=12, monitored=True, path='/data/music/A')
        response = self.service.request('http://lidarr/api/v1/' + route, params, {})
        if route == 'track':
            return response[:1]
        if route == 'trackfile':
            for t in response:
                t.update(size=len(self.orig))
        return response

    def deliver(self):
        status = self.scan(300, True)
        self.assertEqual(len(self.service.bodies), 1, status)
        self.assertEqual(status['verified'], 0)
        self.service.ready = True
        shutil.copyfile(self.path, self.dest)

    def test_full_real_copy_history_pcm_and_no_replay(self):
        self.deliver()
        music22.tick(self.ctx)
        status = self.scan(600, True)
        self.assertEqual(status['verified'], 1, status)
        self.assertFalse(self.call('status')['auto'])
        self.assertEqual(self.path.read_bytes(), self.orig)
        self.save(self.profile)
        self.scan(900, True)
        self.scan(1200, True)
        self.assertEqual(len(self.service.bodies), 1)

    def test_bad_library_copy_blocks_next_import(self):
        self.deliver()
        self.dest.write_bytes(b'bad')
        music22.tick(self.ctx)
        with music22.database(self.ctx) as db:
            self.assertEqual(db.pending(), 1)
        self.assertEqual(self.scan(600, True)['verified'], 0)
        self.assertEqual(len(self.service.bodies), 1)

    def test_wrong_edition_cleans_staging_and_keeps_source(self):
        self.service.revision += 1
        self.assertEqual(self.scan(300, True)['held'], 1)
        self.assertFalse(self.service.bodies)
        self.assertFalse(list(self.stage.iterdir()))
        self.assertEqual(self.path.read_bytes(), self.orig)

    def test_timeout_after_submission_cannot_replay(self):
        self.service.drop = True
        self.scan(300, True)
        self.scan(600, True)
        self.assertEqual(len(self.service.bodies), 1)
        with music22.database(self.ctx) as db:
            self.assertEqual(db.pending(), 1)



    def test_guest_and_edition_repaired_after_tail_on_import_copy(self):
        import tempfile
        from test_music_repair45_tags import TAGS, tagged, sample
        from mutagen.id3 import ID3
        with tempfile.TemporaryDirectory() as home:
            _, damaged = sample(home)
        self.path.unlink()
        self.path = self.path.with_suffix('.mp3')
        original = tagged(damaged, TAGS)
        self.path.write_bytes(original)
        os.utime(self.path, (1000, 1000))
        self.service.album.update(title='Morning')
        self.service.album['releases'][0].update(title=TAGS['album'], foreignReleaseId=TAGS['musicbrainz_albumid'])
        self.service.track.update(foreignRecordingId=TAGS['musicbrainz_trackid'],
                                  foreignTrackId=TAGS['musicbrainz_releasetrackid'], duration=132000)
        def preview(route, **params):
            data = self.get(route, **params)
            if route == 'manualimport':
                data[0].update(path=params['folder'] + '/0001.mp3',
                               size=next(self.stage.glob('*/0001.mp3')).stat().st_size)
            return data
        with patch.object(self.api, 'get', side_effect=preview):
            self.scan(300, True)
            state = self.scan(600, True)
        self.assertEqual(len(self.service.bodies), 1, state)
        self.assertEqual(self.path.read_bytes(), original)
        tags = ID3(next(self.stage.glob('*/0001.mp3')), load_v1=False)
        self.assertEqual(str(tags['TPE1']), 'Artist')
        self.assertEqual(str(tags['TXXX:Original TPE1']), TAGS['artist'])
        self.assertEqual(str(tags['TXXX:Original TALB']), TAGS['album'])
