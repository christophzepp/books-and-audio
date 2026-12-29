"""Musik-Papierkorb. Eigene temporäre Dateien, lokales Lidarr-Doppel, keine echten Dienste."""

import os
import shutil
import time
import unittest
from copy import deepcopy
from itertools import cycle
from types import SimpleNamespace
from unittest.mock import patch

import music22
import recovery50 as r
import test_music22
import test_music_watch45


class Base:
    def setUp(self):
        self.f = self.fixture()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.write = (self.f.download / 'incoming').resolve()
        self.path = self.f.path
        self.ctx = self.f.ctx
        self.add(
            patch.dict(
                os.environ, BA_RECOVERY50_SCOPE='incoming', BA22_ROOT=str(self.ctx['root']), BA_BOOK30='0'
            )
        )
        self.add(patch.object(r, 'WRITE', self.write))
        self.flags = self.add(
            patch.object(
                os,
                'fstatvfs',
                side_effect=cycle([SimpleNamespace(f_flag=os.ST_RDONLY), SimpleNamespace(f_flag=0)]),
            )
        )
        self.bin = self.write / r.BIN

    def add(self, p):
        self.addCleanup(p.stop)
        return p.start()

    def call(self, action='status', **kw):
        return self.f.call('recovery50_' + action, **kw)

    def enable(self, **changes):
        status = self.call()
        settings = status['settings'] | {'enabled': True} | changes
        return self.call(
            'configure',
            settings=settings,
            revision=status['revision'],
            confirm='ENDGÜLTIG LÖSCHEN' if settings['auto_purge'] else 'PAPIERKORB',
        )

    def worker(self, at=None):
        with music22.database(self.ctx) as db:
            return r.tick(db, self.api, self.ctx, at or int(time.time()))

    def act(self, action, *, row=None, confirm=True):
        row = row or self.call()['rows'][0]
        return self.call(action, id=row['id'], signature=row['signature'], confirm=confirm)


@unittest.skipUnless(test_music22.CODECS, 'ffmpeg and mutagen required')
class Watcher(Base, unittest.TestCase):
    fixture = test_music_watch45.Receipt

    def first_idle(self):
        data = self.call()
        return self.call('configure', settings=dict(data['settings'], enabled=True, auto_purge=True),
                         confirm='ENDGÜLTIG LÖSCHEN', revision=data['revision'], wait_for_idle=True)

    def test_deferred_permission_requires_empty_scope_and_real_idle(self):
        self.api = self.f.api
        with self.assertRaises(ValueError):
            self.first_idle()
        fresh = (self.f.download / 'fresh').resolve()
        fresh.mkdir()
        self.add(patch.dict(os.environ, BA_RECOVERY50_SCOPE='fresh'))
        self.add(patch.object(r, 'WRITE', fresh))
        j = dict(id='b'*64)
        with music22.database(self.ctx) as db:
            db.save(j, 'sending', 'busy')
        with self.assertRaises(ValueError):
            self.first_idle()
        with music22.database(self.ctx) as db:
            db.save(j, 'new', 'queued')
        with self.assertRaises(ValueError):
            self.enable()
        self.assertTrue(self.first_idle()['summary']['wait_for_idle'])
        with music22.database(self.ctx) as db, patch.object(r, '_facts', side_effect=AssertionError):
            r.verified(db, dict(sent_at=int(time.time())+5), int(time.time()))
        self.assertFalse(self.worker())
        with music22.database(self.ctx) as db:
            db.save(j, 'gone', 'completed')
        with patch.dict(self.ctx, media_allowed=lambda:False):
            self.assertFalse(self.worker())
        self.assertTrue(self.call()['summary']['wait_for_idle'])
        self.assertTrue(self.worker())
        self.assertFalse(self.call()['summary']['wait_for_idle'])
        self.assertFalse(self.call()['rows'])
        self.assertTrue(self.path.is_file())

    def test_cancel_or_changed_mount_prevents_deferred_activation(self):
        self.api = self.f.api
        fresh = (self.f.download / 'fresh').resolve()
        fresh.mkdir()
        self.add(patch.dict(os.environ, BA_RECOVERY50_SCOPE='fresh'))
        self.add(patch.object(r, 'WRITE', fresh))
        self.first_idle()
        with patch.object(r, '_storage', return_value=[[1, 2], [1, 3]]):
            self.assertFalse(self.worker())
        self.assertTrue(self.call()['summary']['paused'])
        settings = self.enable(enabled=False, auto_purge=False)
        self.assertFalse(settings['summary']['wait_for_idle'])
        self.assertFalse(self.worker())
        self.assertFalse(self.call()['summary']['enabled'])

    def test_watcher_resave_needs_confirmation_then_only_return(self):
        self.api = self.f.api
        self.enable(auto_purge=True, retention_days=1)
        self.f.deliver()
        music22.tick(self.ctx)
        self.worker()
        self.f.save(self.f.profile)
        self.assertTrue(self.call()['summary']['paused'])
        row = self.enable()['rows'][0]
        with patch.object(r.time, 'time', return_value=row['until'] + 1):
            self.assertFalse(self.worker())
            with self.assertRaises(ValueError):
                self.act('purge', confirm='ENDGÜLTIG LÖSCHEN')
        self.assertEqual(self.act('restore')['rows'][0]['state'], 'restored')
        self.assertEqual(self.path.read_bytes(), self.f.orig)

    def test_different_profile_cannot_restore(self):
        self.api = self.f.api
        self.enable()
        self.f.deliver()
        music22.tick(self.ctx)
        self.worker()
        self.f.save(dict(self.f.profile, auto=False))
        self.enable()
        with self.assertRaises(ValueError):
            self.act('restore')
        self.assertFalse(self.path.exists())
        self.assertEqual(next(self.bin.iterdir()).read_bytes(), self.f.orig)

    def test_move_restore(self):
        self.api = self.f.api
        status = self.enable()
        self.assertTrue(status['mounted'])
        self.f.deliver()
        music22.tick(self.ctx)
        with music22.database(self.ctx) as db:
            job = next(db.jobs())
            self.assertTrue(r._facts(db, job), job)
        status = self.call()
        self.assertEqual(status['summary']['pending'], 1, status)
        self.assertTrue(self.worker())
        status = self.call()
        self.assertEqual(status['summary']['trashed'], 1, status)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.f.dest.read_bytes(), self.f.orig)
        status = self.act('restore')
        self.assertEqual(status['rows'][0]['state'], 'restored')
        self.assertEqual(self.f.path.read_bytes(), self.f.orig)
        self.assertEqual(list(self.bin.iterdir()), [])


@unittest.skipUnless(test_music22.CODECS, 'ffmpeg and mutagen required')
class Regular(Base, unittest.TestCase):
    fixture = test_music22.MusicTest

    def setUp(self):
        super().setUp()
        self.f.call('save', tags=False, cover=False)
        self.path.unlink()
        test_music22.generate(self.path)
        self.orig = self.path.read_bytes()
        lib = self.f.stage.parent / 'library'
        (lib / 'A').mkdir(parents=True)
        self.dest = lib / 'A/First.flac'
        self.add(patch.object(music22, 'LIBRARY', lib))
        self.api = r.Lidarr(self.config(), self.ctx)

    def config(self):
        with music22.database(self.ctx) as db:
            return db.config

    def deliver(self, **changes):
        self.enable(**changes)
        self.f.trial()
        self.assertEqual(len(self.f.service.bodies), 1)
        self.f.service.ready = True
        shutil.copyfile(self.path, self.dest)
        music22.tick(self.ctx)
        self.queue = self.add(patch.object(r.Lidarr, 'queue', return_value=[]))
        original = r.Lidarr.album

        def album(api, row):
            result = original(api, row)
            for x in result[3]:
                x.update(size=len(self.orig))
            return result

        self.add(patch.object(r.Lidarr, 'album', album))
        with music22.database(self.ctx) as db:
            self.job = next(db.jobs())
            self.assertTrue(r._facts(db, self.job), self.job)
        status = self.call()
        self.assertEqual(status['summary']['pending'], 1, status)
        self.row = status['rows'][0]

    def test_move_restore(self):
        self.deliver()
        self.assertTrue(self.worker())
        status = self.call()
        self.assertEqual(status['summary']['trashed'], 1, status)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.f.service.row['status'], 'completed')
        self.assertEqual(self.act('restore')['rows'][0]['state'], 'restored')
        self.assertEqual(self.path.read_bytes(), self.orig)

    def test_idle_only_and_ui_proof_replay(self):
        self.deliver()
        with (
            patch.object(r, '_hash', side_effect=AssertionError),
            patch.object(r, '_storage', side_effect=AssertionError),
        ):
            self.f.allowed = False
            self.assertFalse(self.worker())
            with music22.database(self.ctx) as db:
                self.assertEqual(r.summary(db)['pending'], 1)
        self.f.allowed = True
        status = self.act('dismiss')
        self.assertEqual(status['rows'][0]['state'], 'dismissed')
        self.assertFalse(self.worker())
        with self.assertRaises(ValueError):
            self.act('dismiss', row=self.row)
        self.assertEqual(self.path.read_bytes(), self.orig)

    def test_unsuitable_evidence_rejected(self):
        self.deliver()
        with music22.database(self.ctx) as db:
            for field, value in [('copy', 'a' * 64), ('pcm', ''), ('stamp50', [1, 2, 3, 4, 5, 2])]:
                job = deepcopy(self.job)
                job['evidence'][0][field] = value
                self.assertEqual(r._facts(db, job), [])
            for field, value in [
                ('status', 'sent'),
                ('command', None),
                ('backups', [{'name': 'old'}]),
                ('undo_for', 'test'),
                ('manifest40', 'orphan'),
                ('input_snapshot', ''),
            ]:
                job = deepcopy(self.job)
                job[field] = value
                with self.assertRaises(ValueError):
                    r._facts(db, job)
            job = deepcopy(self.job)
            job['row']['protocol'] = 'torrent'
            with self.assertRaises(ValueError):
                r._facts(db, job)
            job = deepcopy(self.job)
            job['body']['replaceExistingFiles'] = True
            with self.assertRaises(ValueError):
                r._facts(db, job)
            job = deepcopy(self.job)
            job['body']['files'][0]['path'] = '/another/0001.flac'
            with self.assertRaises(ValueError):
                r._facts(db, job)
            r.verified(db, self.job, int(time.time()))
            self.assertEqual(len(r._state(db)['rows']), 1)

    def test_current_client_and_queue_and_command_gate(self):
        self.deliver(stop_after=5)
        self.f.service.active = True
        self.assertTrue(self.worker())
        self.f.service.active = False
        for record in [
            dict(self.f.service.row),
            {'albumId': 8, 'outputPath': '/ssd_downloads/incoming/release/track'},
            {'albumId': 8, 'outputPath': None},
        ]:
            self.queue.return_value = [record]
            self.assertEqual(self.call()['summary']['held'], 1)
            self.act('retry')
            self.worker(self.call()['next'])
            self.assertTrue(self.path.exists())
        self.queue.return_value = []
        self.f.service.commands = [{'id': 11, 'status': 'started'}]
        self.act('retry')
        self.worker(self.call()['next'])
        status = self.call()
        self.assertTrue(status['summary']['paused'])
        self.assertEqual(status['summary']['errors'], 5)
        self.assertFalse(self.worker(self.call()['next']))
        self.assertTrue(any(note[0] == 'recovery50' and note[2] == 'critical' for note in self.f.notes))
        self.assertEqual(self.path.read_bytes(), self.orig)
        self.assertEqual(list(self.bin.iterdir()), [])

    def test_incomplete_receipt_or_changed_destination(self):
        self.deliver()
        self.dest.write_bytes(bytes(len(self.orig)))
        self.worker()
        self.assertEqual(self.call()['summary']['held'], 1)
        self.dest.write_bytes(self.orig)
        self.act('retry')
        with patch.object(self.api, 'verify', return_value=False):
            self.worker(self.call()['next'])
        self.assertEqual(self.call()['summary']['held'], 1)
        self.act('retry')
        self.f.service.track.update(foreignRecordingId='different-recording', trackFileId=90)
        self.f.service.revision = 7
        with patch.object(self.api, 'album', return_value=({}, {}, [], [])):
            self.worker(self.call()['next'])
        self.assertTrue(self.call()['summary']['paused'])
        self.assertEqual(list(self.bin.iterdir()), [])
        self.assertEqual(self.path.read_bytes(), self.orig)

    def test_archive_pending_and_library_gate(self):
        self.deliver()
        with music22.database(self.ctx) as db:
            db.save({'id': 'b' * 64}, 'uncertain', 'test')
        self.assertFalse(self.worker())
        with music22.database(self.ctx) as db:
            db.save({'id': 'b' * 64}, 'closed', 'test')
        with patch.object(r.safety50, 'library', side_effect=r.Review('Bibliothek leer')) as guard:
            self.worker()
            guard.assert_called_once()
        self.assertEqual(self.call()['rows'][0]['reason'], 'Bibliothek leer')
        self.assertEqual(self.path.read_bytes(), self.orig)

    def test_link_change_signature_and_hidden_file(self):
        self.deliver(stop_after=4)
        other = self.write / 'another.flac'
        os.link(self.path, other)
        self.worker()
        self.assertEqual(self.call()['rows'][0]['state'], 'held')
        self.path.unlink()
        self.path.symlink_to(other)
        self.act('retry')
        self.worker(self.call()['next'])
        self.assertTrue(self.path.is_symlink())
        self.path.unlink()
        shutil.copy2(other, self.path)
        self.act('retry')
        self.worker(self.call()['next'])
        self.assertEqual(self.call()['rows'][0]['state'], 'held')
        self.assertEqual(self.path.read_bytes(), self.orig)
        self.assertEqual(list(self.bin.iterdir()), [])

    def test_move_exclusive_after_intent(self):
        self.deliver()
        original = r._put
        marker = b'other file'

        def tamper(db, s):
            original(db, s)
            row = next(iter(s['rows'].values()))
            if row['state'] == 'moving':
                (self.bin / row['token']).write_bytes(marker)

        with patch.object(r, '_put', side_effect=tamper):
            self.worker()
        self.assertEqual(self.path.read_bytes(), self.orig)
        self.assertEqual(next(self.bin.iterdir()).read_bytes(), marker)
        self.assertTrue(self.call()['summary']['paused'])
        self.assertEqual(self.call()['rows'][0]['state'], 'moving')
        with self.assertRaises(ValueError):
            self.act('recheck')

    def test_crash_after_move_before_receipt(self):
        self.deliver()
        original = r.fs.exclusive

        def fail(*args):
            original(*args)
            raise OSError('secret in exception')

        with patch.object(r.fs, 'exclusive', side_effect=fail):
            self.worker()
        status = self.call()
        self.assertNotIn('secret in exception', str(status))
        self.assertEqual(status['summary']['critical'], 1)
        self.assertEqual(status['rows'][0]['state'], 'moving')
        with self.assertRaises(ValueError):
            self.enable()
        self.assertFalse(self.worker(status['next']))
        self.assertEqual(self.act('recheck')['rows'][0]['state'], 'stored')
        self.assertEqual(self.act('restore')['rows'][0]['state'], 'restored')
        self.assertEqual(self.path.read_bytes(), self.orig)

    def test_interruption_before_move_is_not_replayed(self):
        self.deliver()
        with patch.object(r.fs, 'exclusive', side_effect=OSError):
            self.worker()
        self.assertEqual(self.act('recheck')['rows'][0]['state'], 'dismissed')
        self.assertEqual(self.path.read_bytes(), self.orig)
        self.assertFalse(self.worker(self.call()['next']))

    def test_restore_never_overwrites_or_purges_after_recovery_request(self):
        self.deliver(auto_purge=True, retention_days=1)
        self.worker()
        self.path.write_bytes(b'new download')
        with self.assertRaises(ValueError):
            self.act('restore')
        self.assertEqual(self.path.read_bytes(), b'new download')
        self.path.unlink()
        status = self.act('retry')
        self.assertTrue(status['rows'][0]['preserve'])
        at = status['rows'][0]['until'] + 1
        with patch.object(r.time, 'time', return_value=at):
            self.assertFalse(self.worker(at))
        self.assertEqual(next(self.bin.iterdir()).read_bytes(), self.orig)
        self.assertEqual(self.act('restore')['rows'][0]['state'], 'restored')
        self.assertEqual(self.path.read_bytes(), self.orig)

    def test_retention_and_manual_purge_confirmation(self):
        self.deliver(retention_days=30)
        self.worker()
        row = self.call()['rows'][0]
        self.assertFalse(self.worker(row['until'] + 1))
        self.assertEqual(self.enable(retention_days=1)['rows'][0]['until'], row['until'])
        with self.assertRaises(ValueError):
            self.act('purge', confirm='ENDGÜLTIG LÖSCHEN')
        with patch.object(r.time, 'time', return_value=row['until'] + 1):
            with self.assertRaises(ValueError):
                self.act('purge', confirm=True)
            self.assertEqual(self.act('purge', confirm='ENDGÜLTIG LÖSCHEN')['rows'][0]['state'], 'purged')
        self.assertEqual(list(self.bin.iterdir()), [])
        self.assertEqual(self.dest.read_bytes(), self.orig)
        self.assertTrue(self.path.parent.is_dir())

    def test_auto_purge_stops_when_target_changed(self):
        self.deliver(auto_purge=True, retention_days=1, stop_after=1)
        self.worker()
        row = self.call()['rows'][0]
        self.dest.write_bytes(bytes(len(self.orig)))
        with patch.object(r.time, 'time', return_value=row['until']):
            self.assertTrue(self.worker())
        status = self.call()
        self.assertTrue(status['summary']['paused'])
        self.assertEqual(status['summary']['trashed'], 1)
        self.assertEqual(next(self.bin.iterdir()).read_bytes(), self.orig)
        self.assertEqual(self.act('retry')['rows'][0]['state'], 'stored')
        self.assertEqual(self.act('restore')['rows'][0]['state'], 'restored')

    def test_automatic_expiry_with_independent_destination_and_cleaned_stage(self):
        self.deliver(auto_purge=True, retention_days=1)
        self.worker()
        row = self.call()['rows'][0]
        with music22.database(self.ctx) as db:
            db.save(dict(self.job, purged=True), 'verified', 'stage expired')
        self.assertFalse(self.worker(row['until'] - 1))
        with patch.object(r.time, 'time', return_value=row['until']):
            self.assertTrue(self.worker())
        self.assertEqual(self.call()['rows'][0]['state'], 'purged')
        self.assertEqual(list(self.bin.iterdir()), [])
        self.assertEqual(self.dest.read_bytes(), self.orig)

    def test_unconfirmed_unlink_never_becomes_confirmed_receipt(self):
        self.deliver(auto_purge=True, retention_days=1)
        self.worker()
        row = self.call()['rows'][0]
        old = os.unlink

        def fail(*a, **kw):
            old(*a, **kw)
            raise OSError()

        with (
            patch.object(r.time, 'time', return_value=row['until']),
            patch.object(os, 'unlink', side_effect=fail),
        ):
            self.worker()
        self.assertEqual(self.call()['rows'][0]['state'], 'purging')
        self.assertEqual(self.act('recheck')['rows'][0]['state'], 'absent')
        with self.assertRaises(ValueError):
            self.enable()
        self.assertEqual(self.act('dismiss')['rows'][0]['state'], 'dismissed')
        self.assertEqual(self.dest.read_bytes(), self.orig)

    def test_incorrect_mount_and_profile_change(self):
        self.deliver()
        with patch.object(r, 'WRITE', self.f.stage.resolve()):
            self.assertFalse(self.call()['mounted'])
            self.worker()
        self.assertEqual(self.call()['summary']['held'], 1)
        self.act('retry')
        self.f.call('save', tags=True)
        self.assertTrue(self.call()['summary']['paused'])
        self.assertFalse(self.worker(self.call()['next']))
        self.assertEqual(self.path.read_bytes(), self.orig)

    def test_upgrade_action_reuses_native_backup_guards(self):
        self.deliver()
        with music22.database(self.ctx) as db:
            db.save(dict(self.job, backups=[{'copy': 'test'}]), 'verified', 'upgrade')
        row = self.call()['upgrades'][0]
        with patch('music_recovery.rollback') as rollback:
            with self.assertRaises(ValueError):
                self.act('rollback', row=dict(row, signature='0' * 64))
            self.act('rollback', row=row)
            rollback.assert_called_once()
            self.assertEqual(rollback.call_args.args[-1]['revision'], self.job['plan']['revision'])

    def test_disabled_allows_restore_and_keeps_regular_client_enabled(self):
        self.deliver()
        self.worker()
        self.enable(enabled=False)
        self.assertEqual(self.act('restore')['rows'][0]['state'], 'restored')
        self.assertEqual(self.path.read_bytes(), self.orig)
        self.assertTrue(self.config()['enabled'])

    def test_book_reservations_cannot_be_retired_as_music(self):
        import booksab30

        self.deliver()
        booksab30.seed_sab(booksab30.shared_state(), 'listenarr', ['SAB_1'])
        self.worker()
        self.assertEqual(self.call()['summary']['held'], 1)
        self.assertEqual(self.path.read_bytes(), self.orig)

    def test_bulk_bound_and_pagination(self):
        self.deliver(max_files=2, max_mb=1)
        with music22.database(self.ctx) as db:
            state = r._state(db)
            one = next(iter(state['rows'].values()))
            for i in range(31):
                key = r.digest(i)
                other = deepcopy(one)
                other['id'] = key
                other['fact']['stamp'][2] = 700000
                state['rows'][key] = other
            one['fact']['stamp'][2] = 700000
            r._put(db, state)
        self.assertEqual(len(self.call()['rows']), 25)
        self.assertEqual(len(self.call(offset=25)['rows']), 7)
        with patch.object(r, '_mutate') as op:
            self.worker()
            self.assertEqual(op.call_count, 1)
            self.enable(max_files=2, max_mb=5)
            self.worker()
            self.assertEqual(op.call_count, 3)
        self.assertEqual(self.path.read_bytes(), self.orig)


class Consent(Base, unittest.TestCase):
    fixture = test_music22.MusicTest

    def test_type_ranges_and_explicit_authorization(self):
        status = self.call()
        self.assertFalse(status['settings']['enabled'])
        self.assertFalse(status['settings']['auto_purge'])
        self.assertNotIn('private', str(status))
        for changes in [
            {'enabled': 1},
            {'max_files': 0},
            {'max_files': 26},
            {'max_mb': 4097},
            {'retention_days': 0},
            {'retention_days': 181},
            {'interval': 10},
            {'stop_after': 6},
            {'auto_purge': True, 'enabled': False},
            {'unexpected': True},
        ]:
            with self.assertRaises(ValueError):
                self.enable(**changes)
        for word, auto in [(True, False), ('PAPIERKORB', True), ('ENDGÜLTIG LÖSCHEN', False)]:
            with self.assertRaises(ValueError):
                self.call(
                    'configure',
                    settings=dict(status['settings'], enabled=True, auto_purge=auto),
                    revision=status['revision'],
                    confirm=word,
                )
        self.assertFalse(self.bin.exists())
        self.enable()
        with self.assertRaises(ValueError):
            self.call('configure', settings=status['settings'], revision=status['revision'])

    def test_scope_and_mount_permissions(self):
        for scope in (
            '',
            '/',
            'incoming/../other',
            '../incoming',
            '.private',
            'incoming//release',
            'incoming/.',
        ):
            with patch.dict(os.environ, BA_RECOVERY50_SCOPE=scope):
                self.assertFalse(self.call()['mounted'])
                with self.assertRaises(ValueError):
                    self.enable()
        with (
            patch.object(os, 'fstatvfs', return_value=SimpleNamespace(f_flag=0)),
            self.assertRaises(ValueError),
        ):
            self.enable()
        link = self.f.stage / 'link'
        link.symlink_to(self.write)
        with patch.object(r, 'WRITE', link), self.assertRaises(ValueError):
            self.enable()
        self.assertFalse(self.bin.exists())
        self.bin.mkdir()
        self.bin.chmod(0o755)
        with self.assertRaises(ValueError):
            self.enable()

    def test_no_touch_off_and_no_media_on_idle(self):
        with patch.object(r, '_root', side_effect=AssertionError), music22.database(self.ctx) as db:
            self.assertFalse(r.tick(db, None, self.ctx, 1))
            self.assertFalse(r.summary(db)['enabled'])
            self.assertIsNone(r.verified(db, {}, 1))
        self.enable()
        with patch.object(r, '_root', side_effect=AssertionError), music22.database(self.ctx) as db:
            self.assertFalse(r.tick(db, None, self.ctx, 1))
            self.assertTrue(r.summary(db)['enabled'])

    def test_ownership_collision(self):
        with (
            patch.object(
                r.imports25,
                'settings',
                return_value=r.imports25.SETTINGS | {'watch': ['/ssd_downloads/incoming']},
            ),
            self.assertRaises(ValueError),
        ):
            self.enable()
        self.f.call('save', sole_owner=False)
        with self.assertRaises(ValueError):
            self.enable()
        self.assertFalse(self.bin.exists())

    def test_mapper_undo_uses_native_scope_and_proof(self):
        import imports25_mapper as mapper

        key = 'mapper-backup-' + 'c' * 32
        with music22.database(self.ctx) as db:
            receipt = {'scope': mapper.signature(db), 'folder': '/data/music/A', 'proofs': {'First.flac': {}}}
            db.put('imports25.backup:' + key, receipt)
        row = self.call()['metadata'][0]
        with self.assertRaises(ValueError):
            self.call('metadata', id=row['id'], signature='wrong', confirm=True)
        with patch.object(mapper, 'restore') as undo:
            self.f.allowed = False
            with self.assertRaises(ValueError):
                self.call('metadata', id=row['id'], signature=row['proof'], confirm=True)
            undo.assert_not_called()
            self.f.allowed = True
            self.call('metadata', id=row['id'], signature=row['proof'], confirm=True)
            undo.assert_called_once()
            self.assertEqual(
                undo.call_args.args[-1], {'id': key, 'proof': r.digest(receipt), 'confirm': True}
            )
