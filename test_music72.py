"""Only local fixture databases, tiny generated files and mocked upstreams."""

import os
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet

import attention49
import managed40
import media48
import media69
import music22
import music_activation53 as activation
import music_archive52 as archive
import music_import52 as importer
import music_orphans40
import music_queue60 as queue
import music_recognition52
import music_recovery
import music_stage56
from music_audio import Review, stamp
from operations22 import Operations
import problems68
import test_music71 as v71
import test_music_stage56 as stage
from test_music_queue60 import source, track


class Fixtures(unittest.TestCase):
    def setUp(self):
        self.x = x = stage.WorkCopies()
        self.addCleanup(x.doCleanups)
        x.setUp()
        self.db, self.ctx, self.job, self.api = x.db, x.ctx, x.job, x.api
        self.api.cfg = self.db.config

    def change(self, **kw):
        media48.record(self.ctx, 'music', 'Lidarr-Archiv', '27-1-1', **kw)

    def call(self, action):
        with patch.object(music22, 'database', return_value=nullcontext(self.db)), \
             patch.object(music22, 'Lidarr', return_value=self.api):
            return music22.handle(action, dict(id=self.job['id']), self.ctx)


class IndexAndCleanup(Fixtures):
    def test_03_missing_pointer_protects_manual_and_automatic(self):
        self.job.pop('media52')
        self.db.save(self.job, 'verified', 'legacy')
        self.x.tick()
        self.assertTrue(self.call('status')['jobs'][0]['missing_index71'])
        with self.assertRaisesRegex(ValueError, 'Medienindex'):
            self.call('purge')
        self.api.album.assert_not_called()
        self.assertTrue(self.x.stage.exists())
        self.assertFalse(self.db.job(self.job['id']).get('purged'))

    def test_03_manual_must_verify_live_library(self):
        self.x.library.write_bytes(b'changed')
        with self.assertRaises(ValueError):
            self.call('purge')
        self.assertTrue(self.x.stage.exists())
        self.assertEqual(self.x.library.read_bytes(), b'changed')

    def test_03_manual_claim_rechecks_index_after_lidarr(self):
        def revoke(_):
            self.change(present=False)
            return self.x.albums[1]
        self.api.album.side_effect = revoke
        with self.assertRaises(ValueError):
            self.call('purge')
        self.assertTrue(self.x.stage.exists())
        self.assertEqual(self.x.source.read_bytes(), b'original')

    def test_03_revocation_during_claim_leaves_private_copy(self):
        rename = os.rename
        def revoke(*args, **kw):
            rename(*args, **kw)
            self.change(present=False)
        with patch.object(os, 'rename', side_effect=revoke), self.assertRaises(ValueError):
            self.call('purge')
        saved = self.db.job(self.job['id'])
        self.assertFalse(saved.get('purged'))
        self.assertEqual((self.x.stage.parent / saved['release56']['claim'] / self.x.stage.name).read_bytes(), b'copy')

    def test_03_manual_respects_media_window_distinct_from_automatic_switch(self):
        self.ctx['maintenance'] = lambda: False
        with self.assertRaises(ValueError):
            self.call('purge')
        self.assertTrue(self.x.stage.exists())
        self.ctx['maintenance'] = lambda: True
        with patch.dict(os.environ, {music_stage56.SWITCH: '0'}):
            self.assertFalse(self.x.tick())
            self.call('purge')
        self.assertFalse(self.x.stage.exists())
        self.assertEqual(self.x.library.read_bytes(), b'tagged')
        self.assertEqual(self.x.source.read_bytes(), b'original')
        self.assertTrue(self.db.job(self.job['id'])['purged'])

    def test_19_missing_item_conflict_and_recovery_cannot_reuse_old_success(self):
        self.job.update(index_recovered71=True)
        self.db.save(self.job, 'verified', 'recovered')
        original = media48.get(self.ctx, 'music', 'Lidarr-Archiv', '27-1-1')
        self.change(mapping=dict(original['mapping'], recording='other'))
        before = list(media69._music_targets(self.db.db, {}, self.db))
        self.assertEqual(len(before), 1)
        self.assertEqual(before[0]['evidence']['cause'], 'index_conflict')
        self.assertTrue(self.call('status')['jobs'][0]['missing_index71'])
        self.assertEqual(self.call('history')['index_issue72'], 'index_conflict')
        with self.assertRaisesRegex(ValueError, 'Medienindex'):
            self.call('purge')
        with self.assertRaisesRegex(Review, 'Widerspr'):
            music_recovery.resolution(self.db, self.api, self.ctx, self.job, {}, True)
        self.assertTrue(self.x.stage.exists())
        self.change(mapping=original['mapping'])
        self.assertFalse(self.call('status')['jobs'][0]['missing_index71'])
        self.assertEqual([r['state'] for r in media69._music_targets(self.db.db, {}, self.db)], ['resolved'])
        self.change(present=False)
        self.assertEqual(self.call('history')['index_issue72'], 'index_missing')
        self.x.tick()
        self.assertEqual(self.db.get(music_stage56.STATE)['held'], 1)
        self.assertTrue(self.x.stage.exists())
        with self.assertRaisesRegex(ValueError, 'Medienindex'):
            self.call('purge')
        self.api.call.assert_not_called()

    def test_19_explicit_missing_record_recovery_no_reimport(self):
        helper = v71.Index()
        self.addCleanup(helper.doCleanups)
        helper.setUp()
        x = helper.x
        x.db.save(helper.job, 'uncertain', 'pending')
        music22.reconcile(x.db, x.api, x.ctx, helper.job, x.now)
        token = helper.job['media52']
        media48.record(x.ctx, 'music', 'Lidarr-Archiv', '28-1-1', present=False)
        self.assertEqual(activation.index_state72(x.db, helper.job), 'index_missing')
        x.api.get.return_value = dict(id=28, status='completed')
        x.api.pages.return_value = []
        p = music_recovery.resolution(x.db, x.api, x.ctx, helper.job, {}, False)
        self.assertTrue(p['reindex71'])
        music_recovery.resolution(x.db, x.api, x.ctx, helper.job, dict(confirm=True, revision=p['revision']), True)
        self.assertEqual(helper.job['media52'], token)
        self.assertEqual(activation.index_state72(x.db, helper.job), '')
        x.api.call.assert_not_called()

    def test_19_queue_receipt_not_an_archive_or_wav_grant(self):
        j = self.job
        j.pop('archive52')
        proof = j['evidence'][0]
        key = activation.copy_id72('queue60', proof['original'], proof['recording40'])
        j.update(id=key, manifest40=key, queue60='parent')
        j['row'].update(downloadId=key, downloadClient='Einzelübernahme')
        self.db.save(j, 'verified', 'queue')
        self.assertEqual(activation.index_state72(self.db, j), 'index_conflict')
        self.assertIsNone(activation.archive_receipt(self.ctx, self.db.config, j, '.mp3'))
        with self.assertRaisesRegex(ValueError, 'Medienindex'):
            self.call('purge')
        j.pop('media52')
        self.assertEqual(activation.index_state72(self.db, j), 'index_missing')
        self.assertTrue(self.x.stage.exists())

    def test_19_invalid_index_file_is_never_recreated_by_dashboard(self):
        idx = self.ctx['root'] / 'media48' / 'media.sqlite'
        idx.rename(idx.with_suffix('.offline'))
        self.assertEqual(self.call('history')['index_issue72'], 'index_missing')
        self.assertFalse(idx.exists())
        idx.symlink_to(idx.with_suffix('.offline'))
        self.assertEqual(self.call('history')['index_issue72'], 'index_unavailable')
        self.assertTrue(idx.is_symlink())


class Recognition(unittest.TestCase):
    def verdicts(self, tags, aliases=None, candidates=None, sounds=('rec',), **changes):
        e = dict(source(), tags=tags, path='Group - Blue.flac')
        item = dict(id='one', root='.', rel=e['path'], filename=e['path'], signature=[1], duration=180000, **tags)
        answer = dict(status='ok', artist='Band', title='Blue', confidence=98, model='stub')
        h = music_recognition52._recognize(
            [item], aliases or {}, True, None, lambda *a, **k:dict(recordings=list(sounds)),
            lambda rows:{'one':dict(answer, **changes)})['one']
        tracks = candidates or [track()]
        return (archive.resolve_one(e,h,tracks,set(),set(),[])['state'],
                queue._choice(e,h,tracks,[],2000)[0])

    def test_20_missing_tags_are_neutral_given_model_and_fingerprint(self):
        for tags in ({}, {'title':'Blue'}, {'artist':'Band'}, {'title':'Blue','artist':'Band'}):
            with self.subTest(tags=tags):
                self.assertEqual(self.verdicts(tags), ('candidate', 'candidate'))
        self.assertEqual(self.verdicts({}, {'Group':'Band'}), ('candidate', 'candidate'))
        self.assertEqual(self.verdicts({'artist':'Group'}, {'Group':'Band'}), ('candidate', 'candidate'))
        self.assertNotIn('candidate', self.verdicts({'title':'Other'}))
        self.assertNotIn('candidate', self.verdicts({'artist':'Other'}, {'Group':'Band'}))
        self.assertNotIn('candidate', self.verdicts({'title':'Blue'}, sounds=()))
        self.assertNotIn('candidate', self.verdicts({'artist':'Band'}, sounds=('rec','other')))

    def test_21_studio_slot_free_even_if_live_recording_is_present(self):
        occupied = track(tid=22, rec='other', file=91, ft='other-track', rel='other-album',
                         album='Concert (Live)', edition='Concert (Live)')
        tags = dict(musicbrainz_trackid='rec',musicbrainz_albumid='rel',musicbrainz_releasetrackid='ft')
        for options in ([track(),occupied],[occupied,track()]):
            self.assertEqual(self.verdicts(tags, candidates=options), ('candidate','candidate'))
        self.assertEqual(self.verdicts(tags, candidates=[track(file=91)]), ('present','present'))

    def test_21_explicit_identifiers_exclude_incompatible_releases(self):
        for tag in ('musicbrainz_albumid','musicbrainz_trackid','musicbrainz_releasetrackid',
                    'musicbrainz_releasegroupid'):
            for occupied in (0, 9):
                with self.subTest(tag=tag, file=occupied):
                    a, b = self.verdicts({tag:'other'}, candidates=[track(file=occupied)])
                    self.assertEqual(a,'review')
                    self.assertIn(b, ('conflict','no_slot'))


class Recovery(Fixtures):
    def setUp(self):
        super().setUp()
        src = self.x.source
        os.utime(src,(0,0))
        self.entry = dict(status='audio',tags=dict.fromkeys(music_orphans40.TAGS,''),
                          path=src.name,stamp=stamp(src.stat()),ms=180000,size=src.stat().st_size,sha256=stage.sha(src))
        self.match = dict(state='candidate', target=track(tid=1,rec='rec-1',aid=1,arid=2,rid=3))
        self.enterContext(patch.object(importer,'mounted',side_effect=lambda path:
                                music22.DOWNLOADS if path==Path('/music-archive') else path))
        real = os.statvfs
        self.enterContext(patch.object(os,'statvfs',side_effect=lambda path:
                                SimpleNamespace(f_flag=os.ST_RDONLY) if path==src.parent else real(path)))
        self.enterContext(patch.object(os,'fstatvfs',return_value=SimpleNamespace(f_flag=os.ST_RDONLY)))

    def submit(self, **kw):
        return importer.import_one(self.ctx, self.db, self.api, self.entry, self.match, **kw)

    def vacant(self):
        self.x.library.rename(self.x.home/'moved.mp3')
        self.change(present=False)
        self.x.albums[1][2][0].update(trackFileId=0,hasFile=False)
        self.x.albums[1][3].clear()

    def test_22_live_receipt_skip_and_separate_resume_confirmation(self):
        self.assertEqual(self.submit()['state'],'previously_verified')
        self.api.album.assert_not_called()
        self.vacant()
        preview = self.submit()
        self.assertEqual(preview['state'],'resume_required')
        self.assertEqual(preview,self.submit(confirm=True))
        self.api.album.assert_called()
        with self.assertRaises(Review):
            self.submit(confirm=True, resume_proof='0'*64)
        self.x.library.write_bytes(b'changed')
        self.assertEqual(self.submit()['state'],'held')
        with self.assertRaises(Review):
            self.submit(confirm=True, resume_proof=preview['resume_proof'])
        self.api.call.assert_not_called()

    def test_22_active_or_mismatched_destination_stays_held(self):
        self.change(present=False)
        self.assertEqual(self.submit()['state'],'held')
        self.vacant()
        self.x.albums[1][2][0]['foreignRecordingId'] = 'another'
        self.assertEqual(self.submit()['state'],'held')
        self.api.call.assert_not_called()

    def prepare(self):
        self.enterContext(patch.object(importer,'_slot',return_value=({},1,False)))
        self.enterContext(patch('music_pool44._metadata',return_value=dict(tags=self.entry['tags'],ambiguous=False)))
        stream=dict(rate=44100,bits=16,channels=2,samples=44100*180,pcm='d'*64)
        self.enterContext(patch('music_copy52.prepare',return_value=(stream,stream)))
        self.enterContext(patch.object(importer,'_quality',return_value={}))
        self.enterContext(patch.object(importer,'upgrade'))
        self.enterContext(patch('music_orphan_apply40.verify_copy',return_value=stream))

    def test_22_lost_reply_preserves_first_job_and_blocks_second_command(self):
        self.vacant()
        token = self.submit()['resume_proof']
        first = self.db.job(self.job['id'])
        self.prepare()
        self.api.call.side_effect=Review('lost response')
        with self.assertRaisesRegex(Review,'lost response'):
            self.submit(confirm=True,resume_proof=token)
        self.assertEqual(first,self.db.job(self.job['id']))
        second = self.db.job(self.db.get('music72.resume.'+self.job['id']))
        self.assertEqual(second['previous72'],self.job['id'])
        self.assertEqual(second['status'],'uncertain')
        with self.assertRaises(Review):
            self.submit(confirm=True,resume_proof=token)
        self.api.call.assert_called_once()
        self.assertTrue(self.x.source.exists())
        self.assertTrue(self.x.stage.exists())

    def test_22_confirmed_resume_is_verified_separately_and_idempotent(self):
        self.vacant()
        token = self.submit()['resume_proof']
        self.prepare()
        old = self.db.job(self.job['id'])
        path = old['receipt']['1']['path']

        def verify(job):
            album, release, tracks, files = self.x.albums[1]
            self.x.library.write_bytes(b'new')
            album.update(title='Songs',anyReleaseOk=False)
            tracks[0].update(title='Blue',hasFile=True,trackFileId=2)
            files.append(dict(id=2,path=path,size=3))
            job['receipt'] = {'1':dict(id=2,path=path)}
            return True

        self.api.call.return_value = dict(id=29)
        self.api.verify.side_effect = verify
        self.assertEqual(self.submit(confirm=True,resume_proof=token)['state'],'verified')
        self.assertEqual(old,self.db.job(self.job['id']))
        new = self.db.job(self.db.get('music72.resume.'+self.job['id']))
        self.assertEqual(activation.index_state72(self.db,new),'')
        self.assertEqual(self.submit(),dict(state='previously_verified',command=29))
        with self.assertRaises(Review):
            self.submit(confirm=True,resume_proof=token)
        self.api.call.assert_called_once()
        self.assertEqual(self.x.stage.read_bytes(),b'copy')
        self.assertEqual(self.x.source.read_bytes(),b'original')
        self.assertEqual(self.x.library.read_bytes(),b'new')


class Inbox(Fixtures):
    def test_23_one_entry_per_job_keeps_diagnostic_and_severity(self):
        self.enterContext(patch.dict(os.environ,ADMIN_STATE_DIR=str(self.x.home)))
        self.enterContext(patch.object(managed40,'selected',return_value=False))
        ops = self.ctx['ops'] = Operations(self.ctx['root'],Fernet.generate_key())
        cfg = dict(problems68.DEFAULT, library='observe')
        ops.put(problems68.CONFIG,cfg)
        self.job.pop('media52')
        for state, group in [('uncertain','critical'),('held','critical'),('verified','decision')]:
            with self.subTest(state=state):
                self.db.save(self.job,state,'legacy')
                problems68.observe(ops,'library',media69.scan(ops,self.ctx,cfg),cfg)
                summary = attention49.listing(self.db,self.ctx,dict(offset=0))
                self.assertEqual(summary['total'],1)
                item, = summary['items']
                self.assertEqual((item['group'],item['state'],item['job']), (group,state,self.job['id']))
                self.assertEqual(len(item['diagnostics72']),1)
                self.assertTrue(item['diagnostics72'][0]['case70'])
        self.assertEqual(attention49.listing(self.db,self.ctx,dict(q='Medienindex'))['total'],1)
        self.db.db.execute('DELETE FROM jobs')
        self.assertEqual(attention49.listing(self.db,self.ctx,{})['items'][0]['page'],'problems68')
