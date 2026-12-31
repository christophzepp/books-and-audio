"""Local scratch volumes and fake Lidarr. Never read a live mount or contact a service."""

import hashlib
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import library47_services
import media48
import music22
import music_activation53
from music_audio import Review, digest, stamp
from music_lidarr import command
from music_recovery import begin_work, remember
import music_stage56 as purge


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class WorkCopies(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for attr in ('STAGE', 'LIBRARY', 'DOWNLOADS'):
            folder = self.home / attr
            folder.mkdir()
            self.enterContext(patch.object(music22, attr, folder))
        self.enterContext(patch.dict(os.environ, {purge.SWITCH: '1'}))
        self.ctx = dict(root=self.home / 'state', media_allowed=lambda: True, maintenance=lambda: True,
                        notify=Mock())
        self.now = int(time.time())
        self.api = Mock()
        self.api.queue.return_value = []
        self.albums = {}
        self.api.album.side_effect = lambda row: self.albums[row['albumId']]
        self.db = self.enterContext(music22.database(self.ctx))
        self.db.config.update(enabled=True, gate_confirmed=True, sole_owner=True,
                              secret='dummy', url='http://lidarr.invalid')
        self.db.put('config', self.db.config)
        self.db.put('auto', True)
        self.db.put('tested', digest(self.db.config))
        self.job, self.stage, self.library, self.source = self.make_job(1, '.mp3')

    def make_job(self, n, ext):
        cfg = self.db.config
        source = music22.DOWNLOADS / (str(n) + ext)
        source.write_bytes(b'original')
        token = f'{n:032x}'
        directory = music22.STAGE / token
        directory.mkdir(mode=0o750)
        name = f'{n}{ext}'
        work = directory / name
        work.write_bytes(b'copy')
        target = music22.LIBRARY / ('disc' + name)
        target.write_bytes(b'tagged')
        alias = cfg['library'] + '/' + target.name
        recording = 'rec-' + str(n)
        key = digest(['archive52', sha(source), recording])
        pcm = 'd' * 64
        at = self.now - cfg['retention_days'] * 86400
        ref = dict(artistId=2, albumId=n, downloadClient='Archiv', downloadId=key)
        action = dict(file=name, track=n, old_id=None, quality={}, releaseGroup='', indexerFlags=0)
        plan = dict(release=3, actions=[action])
        track = dict(id=n, trackFileId=n, hasFile=True, foreignRecordingId=recording)
        album = dict(id=n, artistId=2)
        release = dict(id=3)
        file = dict(id=n, path=alias, size=target.stat().st_size)
        self.albums[n] = album, release, [track], [file]
        mid = media48.record(
            self.ctx, 'music', 'Lidarr-Archiv', f'27-{n}-{n}', path=str(target),
            stamp=stamp(target.stat()), checksum=sha(target), fingerprint=pcm,
            checks=dict(source=name, sha256=sha(source), method='archive52', pcm_equal=True),
            confirmed=dict(command=27, at=at, mode='copy', path=alias),
            mapping=library47_services.binding(album, release, track, file),
        )
        proof = dict(track=n, path=name, original=sha(source), copy=sha(work), target40=sha(target),
                     pcm=pcm, stream40=[pcm, 44100, 32, 2, 44100], source40=name, recording40=recording)
        job = dict(id=key, config=digest(cfg), manifest40=key, archive52=True, command=27, media52=mid,
                   verified40=at, sent_at=at-10, expires=self.now, receipt={str(n): dict(id=n, path=alias)},
                   work=token, row=ref, plan=plan, archive_stamp=stamp(source.stat()), backups=[], trial=False,
                   body=command(ref, plan, [cfg['stage'] + '/' + token + '/' + name]), evidence=[proof])
        begin_work(job, directory)
        remember(job, work, sha(work))
        self.db.save(job, 'verified', 'OK')
        return job, work, target, source

    def tick(self, dt=0):
        with patch.object(time, 'time', return_value=self.now + dt):
            return purge.tick(self.db, self.api, self.ctx, self.now + dt)

    def test_exact_expiry_different_stage_and_target_hashes_no_source_or_library_write(self):
        for n, ext in ((2, '.wav'), (3, '.wma')):
            self.make_job(n, ext)
        volumes = [music22.LIBRARY, music22.DOWNLOADS]
        before = {p: stamp(p.stat()) for folder in volumes for p in folder.iterdir()}
        self.assertFalse(self.tick(-1))
        self.api.album.assert_not_called()
        self.assertTrue(self.tick())
        self.assertEqual(self.db.get(purge.STATE)['released'], 3)
        self.assertTrue(self.db.job(self.job['id'])['purged'])
        self.assertFalse(list(music22.STAGE.iterdir()))
        self.assertEqual(before, {p: stamp(p.stat()) for folder in volumes for p in folder.iterdir()})
        self.assertFalse(self.tick(800))
        self.assertEqual(self.api.album.call_count, 3)

    def test_disabled_outside_scheduled_window_no_api_or_disk(self):
        with patch.object(purge, 'opened', side_effect=AssertionError):
            for value in ('0', '', 'true'):
                with patch.dict(os.environ, {purge.SWITCH: value}):
                    self.assertFalse(self.tick())
            self.ctx['maintenance'] = lambda: False
            self.assertFalse(self.tick())
            self.ctx.pop('maintenance')
            self.assertFalse(self.tick())
        self.assertFalse(self.api.mock_calls)
        self.assertIsNone(self.db.get(purge.STATE))

    def test_no_early_purge_even_if_stored_expiry_shortened_or_clock_advanced(self):
        with patch.object(time, 'time', return_value=self.now - 1):
            purge.tick(self.db, self.api, self.ctx, self.now + 200)
        self.job['expires'] = self.now - 10
        self.db.save(self.job, 'verified', 'OK')
        self.tick(500)
        self.api.album.assert_not_called()
        self.assertTrue(self.stage.exists())

    def test_production_requires_active_schedule_and_valid_startup_mounts(self):
        mounts = {str(path): [str(path), mode] for path, mode in
                  ((music22.STAGE, 'rw'), (music22.DOWNLOADS, 'ro'), (music22.LIBRARY, 'ro'))}
        self.enterContext(patch.object(purge.safety50, 'mounts', return_value=mounts))
        self.ctx.update(production50=True, ops=Mock())
        self.ctx['ops'].get.return_value = dict(mode='compare', paused=False)
        self.tick()
        self.ctx['ops'].get.return_value = dict(mode='active', paused=True)
        self.tick(300)
        self.api.check_idle.assert_not_called()
        self.ctx['ops'].get.return_value = dict(mode='active', paused=False)
        self.tick(600)
        self.api.album.assert_not_called()
        self.assertTrue(self.stage.exists())
        self.ctx.update(checked50=dict(ok=True, mounts=digest(purge.safety50.signatures(self.db))))
        self.tick(900)
        self.assertTrue(self.db.job(self.job['id'])['purged'])

    def test_pending_album_busy_lidarr_or_unrelated_owner(self):
        self.db.save(dict(id='other'), 'sent', 'OK')
        self.assertFalse(self.tick())
        self.db.save(dict(id='other', work=self.job['work']), 'verified', 'OK')
        self.tick(300)
        self.db.save(dict(id='other'), 'verified', 'OK')
        self.api.check_idle.side_effect = Review('busy')
        self.tick(600)
        self.api.check_idle.side_effect = None
        self.api.queue.return_value = [dict(outputPath='/elsewhere', albumId=1)]
        self.tick(900)
        self.api.queue.return_value = [dict(outputPath=self.db.config['stage'], albumId=2)]
        self.tick(1200)
        self.api.album.assert_not_called()
        self.assertTrue(self.stage.exists())

    def test_changed_profile_rollback_backup_or_missing_proof_fail_closed(self):
        for i, change in enumerate((dict(config='different'), dict(rollback='undo'),
                                    dict(backups=['preserve']), dict(media52=100), dict(status='closed'),
                                    dict(work='../elsewhere'), dict(prep=None), dict(archive52=False))):
            self.db.save(dict(self.job, **change), change.get('status', 'verified'), 'OK')
            self.tick(i * 300)
        self.api.album.assert_not_called()
        self.assertTrue(self.stage.exists())
        self.assertFalse(music_activation53._receipt(self.ctx, self.db.config, self.job))

    def test_edited_target_wrong_lidarr_or_revoked_index(self):
        file = self.albums[1][-1][0]
        path = file['path']
        file['path'] = '/data/music/elsewhere.mp3'
        self.tick()
        file['path'] = path
        self.albums[1][2][0]['foreignRecordingId'] = 'changed'
        self.tick(300)
        self.albums[1][2][0]['foreignRecordingId'] = 'rec-1'
        self.library.write_bytes(b'damaged')
        self.tick(600)
        media48.record(self.ctx, 'music', 'Lidarr-Archiv', '27-1-1', present=False)
        self.tick(900)
        self.assertTrue(self.stage.exists())
        self.assertNotIn('release56', self.db.job(self.job['id']))

    def test_hash_reverified_even_for_matching_stamp(self):
        for n, (path, expected) in enumerate(((self.library, self.job['evidence'][0]['target40']),
                                              (self.stage, self.job['evidence'][0]['copy']))):
            path.write_bytes(b'foreign')
            with path.open('rb') as src:
                self.assertRaises(Review, purge._hash, self.ctx, src.fileno(), stamp(path.stat()), expected)

    def test_extra_files_linked_or_symlink_stage_untouched(self):
        other = self.stage.parent / 'other'
        other.write_bytes(b'user')
        self.tick()
        self.assertEqual(other.read_bytes(), b'user')
        other.unlink()
        self.source.unlink()
        os.link(self.stage, self.source)
        self.tick(300)
        self.assertTrue(self.stage.exists())
        self.stage.unlink()
        self.stage.symlink_to(self.source)
        self.tick(600)
        self.assertTrue(self.stage.is_symlink())
        self.assertTrue(self.source.exists())

    def test_renewed_guard_before_claim(self):
        self.api.album.side_effect = None
        self.api.album.return_value = self.albums[1]
        def close_window():
            self.ctx['maintenance'] = lambda: False
        self.api.check_idle.side_effect = [None, None]
        self.api.queue.side_effect = [[], []]
        self.api.album.side_effect = lambda row: close_window() or self.albums[1]
        self.tick()
        self.assertTrue(self.stage.exists())
        self.assertNotIn('release56', self.db.job(self.job['id']))

    def test_path_swap_during_claim_never_unlinks_foreign_file_or_retries(self):
        rename = os.rename
        def swap(*args, **kwargs):
            rename(self.stage, self.home / 'original')
            self.stage.write_bytes(b'user')
            return rename(*args, **kwargs)
        with patch.object(os, 'rename', side_effect=swap):
            self.tick()
        job = self.db.job(self.job['id'])
        held = self.stage.parent / job['release56']['claim'] / self.stage.name
        self.assertEqual(held.read_bytes(), b'user')
        self.assertEqual((self.home / 'original').read_bytes(), b'copy')
        self.assertFalse(job.get('purged'))
        self.ctx['notify'].assert_called_once()
        self.assertFalse(self.tick(300))

    def test_batch_bound_and_cursor_past_held_job(self):
        group = [self.job] + [self.make_job(i, '.mp3')[0] for i in range(2, 6)]
        first = min(group, key=lambda x:x['id'])
        self.db.put('held:' + str(first['row']['albumId']), True)
        self.tick()
        self.assertEqual(self.db.get(purge.STATE)['held'], 1)
        self.assertEqual(self.db.get(purge.STATE)['released'], 2)
        self.assertFalse(self.tick(119))
        self.tick(120)
        self.assertEqual(len(list(music22.STAGE.iterdir())), 1)
        self.assertFalse(self.db.job(first['id']).get('purged'))
