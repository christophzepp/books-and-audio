"""Lidarr 3.1.6 protocol compatibility. No real network, media or credentials."""

import unittest
from unittest.mock import patch

import music22 as music
import music_clients as clients
import test_music22 as fixture

ALIAS = 'UsenetDownloadProtocol'


class LidarrProtocol(unittest.TestCase):
    setUp = fixture.MusicTest.setUp
    call = fixture.MusicTest.call

    def legacy(self, state='waiting', **extra):
        # Reproduce an existing job without calling the new normalization.
        row = dict(music.queue_record(self.service.row), protocol=ALIAS)
        with music.database(self.ctx) as db:
            key = music.identity(db.config, row)
            job = dict(id=key, config=music.digest(db.config), row=row, created=10, progress=20,
                       attempts=2, **extra)
            db.save(job, state, 'Bestehender Eintrag')
            return job

    def test_exact_protocol_and_original_records(self):
        usenet = music.DEFAULT
        torrent = dict(usenet, source_profile={'kind': 'qbittorrent'})
        for value in ('usenet', ALIAS, 'torrent', 'Usenet', ALIAS.lower(), ALIAS+' ', 'X'+ALIAS,
                      'TorrentDownloadProtocol', 'http', '', None, 1, [], {}):
            with self.subTest(protocol=value):
                row = dict(self.service.row, protocol=value)
                record = music.queue_record(row)
                self.assertEqual(row['protocol'], value)
                self.assertEqual(record['protocol'], 'usenet' if value == ALIAS else value)
                for data in (row, record):
                    self.assertEqual(bool(music.ready(usenet, data)), value in ('usenet', ALIAS))
                    self.assertEqual(bool(music.ready(torrent, data)), value == 'torrent')

    def test_alias_does_not_replace_download_evidence(self):
        source = dict(self.service.row, protocol=ALIAS)
        for key, value in (('downloadClient','Another'), ('status','downloading'), ('sizeleft',1),
                           ('trackedDownloadState','importPending'), ('artistId',None), ('albumId',0)):
            with self.subTest(field=key):
                self.assertFalse(music.ready(music.DEFAULT, dict(source, **{key:value})))

    def test_legacy_waiting_rechecked_without_profile_edit_or_disk_access(self):
        self.allowed = False
        prior = self.legacy()
        self.service.row['protocol'] = ALIAS
        with patch.object(music, 'inventory', side_effect=AssertionError):
            music.tick(self.ctx)
            self.call('poll')
        with music.database(self.ctx, False) as db:
            current = db.job(prior['id'])
            self.assertEqual(current['status'], 'new')
            self.assertEqual(current['row']['protocol'], 'usenet')
            for k in ('created', 'progress', 'config', 'attempts'):
                self.assertEqual(current[k], prior[k])
            self.assertFalse(db.get('tested') or db.get('auto'))
            self.assertEqual(db.db.execute("SELECT COUNT(*) FROM journal WHERE status='new'").fetchone()[0], 1)
        self.allowed = True
        music.tick(self.ctx)
        preview = self.call('status')['jobs'][0]
        self.assertEqual(preview['status'], 'ready')
        self.service.row['protocol'] = 'usenet'
        self.call('poll')
        self.assertEqual(self.call('status')['jobs'], [preview])
        self.assertFalse(self.service.bodies)

    def test_old_held_and_review_states_not_reset_by_alias_or_spelling_change(self):
        for state in ('review', 'held', 'stopped', 'quarantine', 'preparing', 'sent', 'verified'):
            with self.subTest(state=state):
                old = self.legacy(state, plan={'revision':'keep'})
                self.call('poll')
                with music.database(self.ctx, False) as db:
                    self.assertEqual(db.job(old['id']), old)
        old = self.legacy(prep_error=True)
        self.call('poll')
        with music.database(self.ctx, False) as db:
            self.assertEqual(db.job(old['id']), old)

    def test_legacy_waiting_still_obeys_local_release_block_and_duplicate_guard(self):
        self.service.row['protocol'] = ALIAS
        self.legacy()
        with patch.object(music.Lidarr, 'queue', return_value=[self.service.row]*2):
            self.assertEqual(self.call('poll')['jobs'][0]['status'], 'review')
        self.legacy()
        with music.database(self.ctx) as db:
            row = self.service.row
            db.put(music.blocks.endpoint(db.config['url']),
                   {'entry': {'grab': music.digest([row['downloadClient'],row['downloadId']])}})
        self.assertEqual(self.call('poll')['jobs'][0]['status'], 'stopped')
        self.assertFalse(self.service.bodies)

    def test_refresh_accepts_only_equivalent_alias_and_rechecks_sab_and_owner(self):
        row = self.legacy()['row']
        with music.database(self.ctx, False) as db:
            cfg = db.config
            api = music.Lidarr(cfg, self.ctx)
            for protocol in ('usenet', ALIAS):
                self.service.row['protocol'] = protocol
                music.refresh(api,cfg,row)
                music.refresh(api,cfg,dict(row,protocol='usenet'))
            self.assertEqual(row['protocol'], ALIAS)
            for field in ('sole_owner','gate_confirmed'):
                with self.assertRaises(music.Review):
                    music.refresh(api,dict(cfg,**{field:False}),row)
            self.service.active = True
            with self.assertRaisesRegex(music.Review, 'arbeitet'):
                music.refresh(api,cfg,row)
            self.service.active = False
            for change in (dict(protocol='torrent'), dict(protocol=ALIAS+'X'), dict(outputPath='/changed'),
                           dict(albumId=9), dict(statusMessages=[{'title':'new warning'}])):
                with patch.object(api,'queue',return_value=[dict(self.service.row,**change)]):
                    with self.assertRaises(music.Review):
                        music.refresh(api,cfg,row)
            with patch.object(api,'queue',return_value=[self.service.row]*2):
                with self.assertRaises(music.Review):
                    music.refresh(api,cfg,row)
        self.assertFalse(self.service.bodies)


class SabCompletion(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(client='SABnzbd', source='SABnzbd', category='music', inbox='/lidarr/complete')
        self.source = dict(kind='sabnzbd', category='music', prefix='/sab/complete')
        self.ident = '0a919123-8023-47b6-a4b3-e013e147855b'
        self.row = dict(downloadClient='SABnzbd', downloadId=self.ident, outputPath='/lidarr/complete/album')
        self.slot = dict(nzo_id=self.ident, status='Completed', category='music',
                         storage='/sab/complete/album', fail_message='')
        self.queue = dict(queue={'slots': []})
        self.history = dict(history={'slots': [self.slot]})
        session = patch.object(clients, 'Session')
        self.open = session.start()
        self.addCleanup(session.stop)
        self.session = self.open.return_value
        self.session.key = 'fixture'
        self.calls = []
        self.session.fetch.side_effect = self.lookup

    def lookup(self, route, *, params):
        self.calls.append(params['mode'])
        self.assertEqual(route, '/api')
        self.assertEqual(params, dict(mode=params['mode'], nzo_ids=self.ident, output='json', apikey='fixture'))
        return {'queue':self.queue, 'history':self.history}[params['mode']]

    def check(self):
        return clients.require_complete(self.cfg, {}, self.source, self.row)

    def test_find_old_receipt_by_id_with_other_active_download(self):
        self.queue = dict(queue=dict(noofslots='1', slots=[dict(nzo_id='other', status='Downloading')]))
        # A filtered history may still report the global history count.
        self.history['history']['noofslots'] = 9999
        with patch.object(clients, 'inspect', side_effect=AssertionError):
            self.check()
        self.assertEqual(self.calls, ['queue','history'])
        self.session.http.close.assert_called_once()

    def test_reject_unsafe_or_multiple_identifiers_before_query(self):
        for ident in (None, '', ['abc'], 'a,b', 'a;b', 'a&mode=history', '\n', 'x\n', 'ä', 'a'*161):
            with self.subTest(ident=ident), self.assertRaises(music.Review):
                self.row['downloadId'] = ident
                self.check()
        self.open.assert_not_called()

    def test_active_or_incomplete_queue_blocks_history_approval(self):
        for page in (
            dict(slots=[self.slot]), dict(slots=[dict(nzo_id=self.ident.upper())]),
            dict(slots=[], noofslots=1), dict(slots=[dict(nzo_id='other')], noofslots=0),
            dict(slots=[None]), dict(slots=[{}]), dict(slots=[dict(nzo_id=' '+self.ident)]),
            dict(slots={}), dict(slots=[], error='unavailable'), {}, None
        ):
            self.queue = dict(queue=page)
            with self.subTest(page=page), self.assertRaises(music.Review):
                self.check()
        self.assertNotIn('history',self.calls)
        self.assertEqual(self.session.http.close.call_count, len(self.calls))

    def test_exact_history_status_category_path_and_unique_case(self):
        cases = [
            [], [self.slot]*2, [dict(self.slot,nzo_id='another')], [dict(self.slot,nzo_id=self.ident.upper())],
            [self.slot,dict(self.slot,nzo_id=self.ident.upper())], [dict(self.slot,status='Failed')],
            [dict(self.slot,fail_message='failure')], [dict(self.slot,category='books')],
            [dict(self.slot,storage=None)], [dict(self.slot,storage='/sab/complete/other')],
            [dict(self.slot,storage='/sab/complete/../album')], [dict(self.slot,storage='/outside/album')],
            [dict(self.slot,storage='/sab/complete')], None,
        ]
        for slots in cases:
            self.history = dict(history=dict(slots=slots))
            with self.subTest(slots=slots), self.assertRaises(music.Review):
                self.check()
        self.assertEqual(self.session.http.close.call_count,len(cases))

    def test_failed_connection_closes_session_and_never_falls_back(self):
        self.session.fetch.side_effect = TimeoutError
        with patch.object(clients,'inspect',side_effect=AssertionError), self.assertRaises(TimeoutError):
            self.check()
        self.session.http.close.assert_called_once()

    def test_other_clients_still_apply_eligibility_and_existing_path_check(self):
        self.source['kind'] = 'nzbget'
        row = dict(id=self.ident.upper(), eligible=True, path='/sab/complete/album')
        with patch.object(clients,'inspect',return_value=[row]):
            self.check()
        for entries in ([], [row,row], [dict(row,eligible=False)], [dict(row,path='/sab/complete/different')]):
            with patch.object(clients,'inspect',return_value=entries), self.assertRaises(music.Review):
                self.check()
        self.open.assert_not_called()


if __name__ == '__main__':
    unittest.main()
