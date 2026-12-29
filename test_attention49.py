import json
import os
import unittest
from unittest.mock import patch
from cryptography.fernet import Fernet

import music22
import operations22
from music_audio import digest
import test_music22 as fixture


class Queue(unittest.TestCase):
    call = fixture.MusicTest.call
    preview = fixture.MusicTest.preview

    def setUp(self):
        fixture.MusicTest.setUp(self)
        self.ops = operations22.Operations(self.ctx['root'], Fernet.generate_key())
        self.ctx['ops'] = self.ops
        self.enterContext(patch.dict(os.environ, ADMIN_STATE_DIR=str(self.ctx['root'])))

    @unittest.skipUnless(fixture.CODECS, 'ffmpeg and mutagen required')
    def test_pause_between_send_and_receipt(self):
        self.path.unlink()
        fixture.generate(self.path)
        item = self.preview()
        self.call('trial', id=item['id'], revision=item['revision'])
        music22.tick(self.ctx)
        self.assertEqual(len(self.service.bodies), 1)
        self.call('auto', enabled=False)
        self.service.ready = True
        self.ctx['notify'] = self.ops.notify
        for key in ('music-environment-', 'music-check-'):
            self.ops.notify(key + item['id'], 'Problem', 'critical')
        music22.tick(self.ctx)
        state = self.call('status')
        self.assertTrue(state['tested'])
        self.assertFalse(state['auto'])
        self.assertFalse(self.call('attention49_list')['counts']['critical'])
        self.assertEqual(len(self.service.bodies), 1)

    def test_pause_before_manual_trial(self):
        item = self.preview()
        self.call('trial', id=item['id'], revision=item['revision'])
        self.call('auto', enabled=False)
        music22.tick(self.ctx)
        self.assertEqual(self.call('status')['jobs'][0]['status'], 'ready')
        self.assertFalse(self.service.bodies)

    def test_trial_and_missing_tracks_only(self):
        item = self.preview()
        first = self.call('attention49_list')['items']
        self.assertFalse(any(i.get('approval') for i in first))
        with music22.database(self.ctx) as db:
            db.put('tested', digest(db.config))
        choices = [i['approval'] for i in self.call('attention49_list')['items'] if i.get('approval')]
        self.assertEqual(len(choices), 1)
        with self.assertRaises(ValueError):
            self.call('attention49_approve', choices=choices)
        with self.assertRaises(ValueError):
            self.call('attention49_approve', choices=choices * 2, confirmed=True)
        with self.assertRaises(ValueError):
            self.call(
                'attention49_approve', choices=choices + [dict(choices[0], id='unknown')], confirmed=True
            )
        with music22.database(self.ctx) as db:
            job = db.job(item['id'])
            self.assertEqual(job['status'], 'ready')
            job['plan']['actions'][0]['old_id'] = 55
            db.save(job, 'ready', 'Upgrade')
        with self.assertRaises(ValueError):
            self.call('attention49_approve', choices=choices, confirmed=True)
        self.assertFalse(self.service.bodies)

    def test_approval_is_exact_and_queued_for_window(self):
        item = self.preview()
        with music22.database(self.ctx) as db:
            db.put('tested', digest(db.config))
        choice = next(i['approval'] for i in self.call('attention49_list')['items'] if i.get('approval'))
        self.allowed = False
        reply = self.call('attention49_approve', choices=[choice], confirmed=True)
        self.assertEqual(reply['queued'], 1)
        self.assertEqual(self.call('attention49_list', group='window')['total'], 1)
        self.assertFalse(self.service.bodies)
        with self.assertRaises(ValueError):
            self.call('attention49_approve', choices=[choice], confirmed=True)
        self.assertEqual(self.call('attention49_history', job=item['id'])['events'][0]['state'], 'approved')

    def test_notification_and_sync(self):
        self.ops.notify('example', 'Ausfall https://example.org?token=PRIVATE', 'critical')
        control = self.ops.root / 'control'
        control.mkdir()
        (control / 'status.json').write_text(
            json.dumps(
                dict(
                    books=[dict(status='review', title='Buch', type='ebook', token='PRIVATE')],
                    podcasts=dict(
                        episodes=[dict(id='x', title='Funk', status='review')],
                        blocked=[dict(id='x', title='Funk')],
                    ),
                )
            )
        )
        report = self.call('attention49_list')
        self.assertEqual(report['counts']['critical'], 1, report)
        self.assertEqual(report['counts']['decision'], 2)
        self.assertNotIn('PRIVATE', str(report))
        self.assertEqual(self.call('attention49_list', q='funk')['total'], 1)
        self.ops.notify('example', 'ok', 'recovered')
        self.assertEqual(self.call('attention49_list', group='critical')['total'], 0)
        self.assertFalse(self.service.calls)

    def test_review_permission_is_not_an_outstanding_review(self):
        control = self.ops.root / 'control'
        control.mkdir()
        (control / 'status.json').write_text(
            json.dumps(
                dict(
                    admin=dict(reason='Buchverbindung prüfen'),
                    books=[
                        dict(status='ok', title='Gesund', type='audiobook', can_review=True),
                        dict(id='ebook:1', status='blocked', title='Band', type='ebook'),
                    ],
                    blocked=[dict(file_id=1, title='Band')],
                    podcasts=dict(fatal='Podcastverbindung prüfen'),
                )
            )
        )
        report = self.call('attention49_list')
        self.assertEqual(report['counts']['critical'], 2)
        self.assertEqual(report['total'], 3)
        self.assertNotIn('Gesund', str(report))

    def test_followup_success_replaces_failed_status_but_retains_history(self):
        with self.ops.transaction() as con:
            for n, status in enumerate(('failed', 'done')):
                con.execute(
                    'INSERT INTO runs VALUES (?,?,?,?,?,?,?)',
                    (str(n), 'night', 'scan', status, n, 'result', ''),
                )
                con.execute('INSERT INTO deliveries VALUES (?,?,?,?)', (n, 'push', status, n))
        report = self.call('attention49_list')
        self.assertEqual(report['counts']['critical'], 0)
        self.assertEqual(report['counts']['fixed'], 1)
        self.assertEqual(len(self.call('attention49_history')['events']), 4)

    def test_paged_journal_and_totals(self):
        with music22.database(self.ctx) as db:
            for i in range(91):
                db.save(dict(id=str(i), row=dict(title='Kurz ' + str(i))), 'verified', 'Verifiziert')
        first = self.call('attention49_list', group='fixed')
        second = self.call('attention49_list', offset=40, group='fixed')
        self.assertEqual(first['total'], 91)
        self.assertEqual(len(set(i['job'] for i in first['items'] + second['items'])), 80)
        for data in [dict(q='x' * 151), dict(offset=False), dict(offset=-1), dict(group='drop')]:
            with self.assertRaises(ValueError):
                self.call('attention49_list', **data)

    def test_no_password_in_activity(self):
        with self.ops.transaction() as con:
            self.ops.log(con, 'ai22', 'demo', 'profile', 'done')
        self.assertIn('profile', self.call('attention49_history')['events'][0]['reason'])
        self.assertNotIn('private', str(self.call('attention49_list')))
