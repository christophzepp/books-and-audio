"""Offline checks for the operator-only archive preview and submission gates."""
import contextlib
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

import music22
from music_audio import Review, sha256_file
import music_import52 as importer


class ArchiveApply(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.args = SimpleNamespace(inventory=base / 'source', hints=base / 'hints',
                                    catalog=base / 'snapshot', guard=base / 'guard', out=base / 'output',
                                    track=[], limit=None, manual_window=False, confirm=False, accept_lower=False)
        self.args.catalog.touch()
        self.args.guard.write_text(json.dumps(dict(checked=time.time(), complete=True,
                                                 albums=[], folders=[], scope=['songs'])))
        self.ctx = dict(root=base, media_allowed=lambda: True, import_lock=lambda: contextlib.nullcontext(True))
        self.rows = [dict(path=f'songs/{i}.mp3', stamp=[1, i, 25, 4, 5, 1], status='audio') for i in (1, 2, 3)]
        self.hints = [dict(path=r['path'], stamp=r['stamp'], result=dict(status='ok', model='test'))
                      for r in self.rows]
        self.matches = [dict(state='candidate', target=dict(rec=rec, tid=tid, aid=5))
                        for rec, tid in [('one', 12), ('one', 13), ('two', 14)]]
        for name, response in [('music_archive52.resolve', self.matches), ('safety50.ensure', True),
                               ('music_import52.import_one', dict(state='ready', track=12))]:
            mock = patch(name, return_value=response)
            self.addCleanup(mock.stop)
            self.last = mock.start()
        self.write()

    def write(self):
        for path, rows in [(self.args.inventory, self.rows), (self.args.hints, self.hints)]:
            path.write_text(''.join(json.dumps(r)+'\n' for r in rows))
        self.args.proof = sha256_file(self.args.inventory)
        self.args.hint_proof = sha256_file(self.args.hints)

    def test_preview_default_and_duplicate(self):
        self.assertEqual(importer.apply(self.args, self.ctx), dict(ready=2, duplicate=1))
        self.assertTrue(all(call.kwargs == {'confirm': False, 'accept_lower': False}
                            for call in self.last.call_args_list))
        self.assertEqual(len(self.args.out.read_text().splitlines()), 2)

    def test_select_one_and_confirm(self):
        self.args.confirm = self.args.accept_lower = True
        self.args.track = [14]
        self.last.return_value = dict(state='verified', tid=14)
        self.assertEqual(importer.apply(self.args, self.ctx), dict(verified=1))
        self.last.assert_called_once()
        self.assertEqual(self.last.call_args.args[3]['path'], 'songs/3.mp3')
        self.assertTrue(self.last.call_args.kwargs['confirm'])

    def test_stale_or_mismatched_hint_rejects_all_before_first_submission(self):
        self.args.confirm = True
        self.hints[-1]['path'] = 'another.mp3'
        self.write()
        self.assertRaises(Review, importer.apply, self.args, self.ctx)
        self.args.hint_proof = 'f' * 64
        self.assertRaises(Review, importer.apply, self.args, self.ctx)
        self.last.assert_not_called()

    def test_unknown_permission_and_stale_guard(self):
        self.args.confirm = True
        self.ctx['import_lock'] = lambda: contextlib.nullcontext(False)
        self.assertRaises(Review, importer.apply, self.args, self.ctx)
        self.args.guard.write_text(json.dumps(dict(checked=0, complete=True)))
        self.assertRaises(Review, importer.apply, self.args, self.ctx)
        self.last.assert_not_called()

    def test_unavailable_ai_or_review_never_submits(self):
        self.args.confirm = True
        self.hints[0]['result']['status'] = 'error'
        self.matches[1]['state'] = 'present'
        self.matches[2]['state'] = 'review'
        self.write()
        self.assertEqual(importer.apply(self.args, self.ctx), dict(incomplete=1, present=1, review=1))
        self.last.assert_not_called()


class LiveAlbum(unittest.TestCase):
    def test_side_labels_have_to_match_the_active_release_ordinal(self):
        z = dict(pos='B1', num=4, tid=88)
        tracks = [dict(id=88, absoluteTrackNumber=4)]
        self.assertEqual(importer.position(z, tracks), '4')
        self.assertEqual(importer.position(dict(pos='002')), '2')
        self.assertRaises(Review, importer.position, z, tracks * 2)
        self.assertRaises(Review, importer.position, z, [dict(id=89, absoluteTrackNumber=4)])
        self.assertRaises(Review, importer.position, dict(z, pos='?'))
        self.assertRaises(Review, importer.position, dict(z, num=0))

    def test_queue_and_live_album_change_stop_a_copy(self):
        ctx = dict(media_allowed=lambda: True)
        api = Mock()
        db = Mock(config=dict(enabled=True, sole_owner=True, gate_confirmed=True, tags=True,
                              protected_tags=[], library='/data/music'))
        db.pending.return_value = 0
        db.get.side_effect = lambda key, default=None: default
        z = dict(aid=32, arid=10, artid='artist', gid='album', rid=1, rel='release', tid=4,
                 rec='recording', ft='mbtrack', title='Track', pos='3', disc=1, ms=180000,
                 album='Record', artist='Example')
        api.get.return_value = dict(id=10, foreignArtistId='artist', path='/data/music/Example',
                                    artistName='Example', qualityProfileId=2)
        track = dict(id=4, foreignRecordingId='recording', foreignTrackId='mbtrack',
                     title='Track', trackNumber='3', mediumNumber=1, duration=180000)
        api.album.return_value = (dict(foreignAlbumId='album', title='Record', anyReleaseOk=True),
                                  dict(id=1, foreignReleaseId='release', status='Official'), [track], [])
        api.queue.return_value = []
        with patch('music_pipeline46.allowed', return_value=True):
            self.assertEqual(importer._slot(ctx, db, api, {}, z), ({}, 2, True))
            api.queue.return_value = [dict(albumId=32)]
            self.assertRaises(Review, importer._slot, ctx, db, api, {}, z)
            api.queue.return_value = []
            track['foreignRecordingId'] = 'different'
            self.assertRaises(Review, importer._slot, ctx, db, api, {}, z)
            api.call.assert_not_called()
