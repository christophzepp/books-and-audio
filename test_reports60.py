"""Offline regression tests for summaries and the shared music alert."""
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cryptography.fernet import Fernet

import ai22
import music22
import music_pipeline46 as pipeline
import music_watch45 as watch
from music_audio import digest
from operations22 import Operations
import report_details60 as details
import reports22
import safety50
import series22


class Reports(unittest.TestCase):
    def setUp(self):
        self.now = dt.datetime(2027, 1, 1, 8, 0, tzinfo=dt.timezone.utc)
        self.at = int(self.now.timestamp())
        root = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'ops'
        self.ops = Operations(root, Fernet.generate_key(), lambda: self.at - 1)
        self.ctx = dict(ops=self.ops, root=root, production50=True, notify=self.ops.notify)
        self.db = self.enterContext(music22.database(self.ctx))
        self.db.put('config', {'enabled': True})
        self.db.config['enabled'] = True

    def save(self, key, state='new', reason='Abschluss gemeldet, Dateiprüfung im Medienfenster vorgemerkt',
             title='Musik', age=36, **fields):
        with patch('music22.time.time', return_value=self.at - age*3600):
            self.db.save(dict(id=key, row=dict(title=title, outputPath='/private/CANARY'), **fields), state, reason)

    def notices(self):
        with self.ops.transaction(False) as con:
            return [tuple(x) for x in con.execute('SELECT level,message FROM notices ORDER BY seq')]

    def test_expired_two_new_downloads_keep_titles_and_cause_without_polling_reset(self):
        self.save('a', title='Sommer am See')
        self.save('b', title='Frühling', age=24)
        self.save('c', title='Zu jung', age=23)
        self.db.db.execute('UPDATE jobs SET updated=?', (self.at,))
        safety50.stalled(self.db, self.ctx, self.at)
        safety50.stalled(self.db, self.ctx, self.at + 301)
        self.assertEqual(self.db.get('stalled50.count'), 2)
        (level, alarm), = self.notices()
        self.assertEqual(level, 'critical')
        for message in (alarm, reports22.summary(self.ops, self.now, 1), reports22.summary(self.ops, self.now, 7)):
            for expected in ('2 überfällig', '24 Std.', '36 Std.', 'Sommer am See', 'Frühling',
                             'Dateiprüfung im Medienfenster', 'Sperren prüfen'):
                self.assertIn(expected, message)
            self.assertNotIn('Zu jung', message)
            self.assertNotIn('CANARY', message)
        for key in 'ab':
            self.save(key, 'verified', 'Ziel bestätigt', age=0)
        safety50.stalled(self.db, self.ctx, self.at + 602)
        self.assertEqual([x[0] for x in self.notices()], ['critical', 'recovered'])

    def test_retry_delay_and_stale_retry_field_on_unconfirmed_job(self):
        due = self.at + 7200
        self.save('a', 'retry', 'Später', next=due)
        self.save('b', 'uncertain', 'Antwort unklar', next=due + 86400)
        safety50.stalled(self.db, self.ctx, self.at)
        self.assertEqual(self.db.get('stalled50.count'), 1)
        self.assertIn('keinen zweiten Import', self.notices()[0][1])
        self.assertIn('planmäßig zurückgestellt', reports22.summary(self.ops, self.now, 1))
        safety50.stalled(self.db, self.ctx, due + 300)
        self.assertEqual(self.db.get('stalled50.count'), 1)
        safety50.stalled(self.db, self.ctx, due + 86400)
        self.assertEqual(self.db.get('stalled50.count'), 2)
        self.assertEqual(len(self.notices()), 1)

    def test_watch_and_pipeline_manual_hold_future_checks_and_saved_job(self):
        p = dict(name='CANARY', enabled=True, auto=True)
        self.db.put(watch.KEY, dict(profiles=[p], generation='x'))
        self.db.put(watch._state_key(p), dict(generation='x', items={
            'quiet': dict(state='quiet', rel='/CANARY'),
            'future': dict(state='due', next=self.at+130000),
            'held': dict(state='held', job='h'),
            'linked': dict(state='pending', job='real'),
            'ready': dict(state='due', rel='CANARY'),
        }))
        self.save('real', 'sent', 'Ausstehend', title='Echter Import', age=1)
        self.save('q', 'review', title='Wartet')
        scope = pipeline._scope(self.db)
        self.db.put(pipeline.KEY, dict(scope=scope, options=dict(pipeline.DEFAULT, enabled=True)))
        self.db.put(pipeline.KEY+'.rules', {'binding': {'choice': 'hold'}})
        self.db.put(pipeline.CASES+'h', dict(scope=scope, state='hold', binding='binding', kind='watch'))
        self.db.put(pipeline.CASES+'q', dict(scope=scope, state='check', next=self.at+130000, kind='queue'))
        safety50.stalled(self.db, self.ctx, self.at)
        safety50.stalled(self.db, self.ctx, self.at + 86400)
        self.assertEqual(self.db.get('stalled50.count'), 2)
        (level, message), = self.notices()
        self.assertEqual(level, 'critical')
        self.assertIn('Ordnerwächter', message)
        self.assertIn('Echter Import', message)
        self.assertNotIn('CANARY', message)
        self.assertNotIn('Wartet', message)
        self.db.put(pipeline.KEY+'.rules', {})
        safety50.stalled(self.db, self.ctx, self.at + 87100)
        self.assertEqual(self.db.get('stalled50.count'), 3)

    def sab_pair(self):
        cfg = self.db.config
        cfg.update(source=cfg['client'], source_profile=dict(kind='sabnzbd', category=cfg['category']))
        self.db.put('config', cfg)
        self.db.put('clients', {cfg['client']: cfg['source_profile']})
        p = dict(name='CANARY', enabled=True, auto=True, kind='sab', folder=cfg['inbox'])
        self.db.put(watch.KEY, dict(profiles=[p], generation='x', scope=watch._environment(self.db)))
        rel, source = 'music/CANARY', 'SABnzbd_nzo_CANARY'
        item = dict(state='due', rel=rel, source=source, job=digest([watch.KEY, rel, 'snapshot']),
                    reason='Lidarr verarbeitet das Album oder den Eingang noch')
        row = dict(title='Mondlicht', downloadClient=cfg['client'], downloadId=source,
                   outputPath=cfg['inbox']+'/'+rel, albumId=2, artistId=3, status='completed',
                   protocol='UsenetDownloadProtocol', trackedDownloadState='importFailed', sizeleft=0)
        job = dict(id=music22.identity(cfg, row), config=digest(cfg), row=row)
        return p, item, job

    def observe_sab(self, p, item, key=None):
        key = key or digest([item['rel'], item['source']])
        self.db.put(watch._state_key(p), dict(generation='x', items={key: item}))
        first = digest([p['name'], key, item['state']])
        self.db.put('stalled50.first', {first: self.at-86400})

    def test_sab_due_is_one_alarm_until_the_lidarr_job_is_finished(self):
        p, item, job = self.sab_pair()
        self.observe_sab(p, item)
        first = self.db.get('stalled50.first')
        with patch('music22.time.time', return_value=self.at-86400):
            self.db.save(job, 'new', 'Abschluss gemeldet')
        safety50.stalled(self.db, self.ctx, self.at)
        self.assertEqual(self.db.get('stalled50.count'), 1)
        self.assertEqual(self.db.get('stalled50.first'), first)
        for msg in (self.notices()[0][1], reports22.summary(self.ops, self.now, 1)):
            self.assertIn('1 überfällig', msg)
            self.assertIn('Mondlicht', msg)
            self.assertNotIn('Ordnerwächter', msg)
            self.assertNotIn('CANARY', msg)
        self.db.save(job, 'verified', 'Ziel bestätigt')
        safety50.stalled(self.db, self.ctx, self.at+301)
        self.assertEqual(self.db.get('stalled50.count'), 1)
        self.assertIn('Ordnerwächter', details.Music(self.db, self.at+301, alarm=True).alarm())
        self.assertEqual([x[0] for x in self.notices()], ['critical'])

    def test_sab_watch_keeps_distinct_or_unproven_alerts(self):
        p, item, job = self.sab_pair()
        with patch('music22.time.time', return_value=self.at-86400):
            self.db.save(job, 'review', 'Zuordnung offen')
        for change in (dict(state='held'), dict(state='pending'), dict(reason='Zugriff fehlt'),
                       dict(source=''), dict(source=item['source'].lower()), dict(rel=item['rel']+'/cd')):
            with self.subTest(change=change):
                self.observe_sab(p, item | change)
                self.assertEqual(details.Music(self.db, self.at, alarm=True).late.counts.total(), 2)
        self.observe_sab(p, item, 'different-key')
        self.assertEqual(details.Music(self.db, self.at, alarm=True).late.counts.total(), 2)
        self.observe_sab(p, item)
        self.assertEqual(details.Music(self.db, self.at, alarm=True).late.counts.total(), 1)
        for change in (dict(config='old'), dict(row=job['row'] | dict(downloadClient='other'))):
            with patch('music22.time.time', return_value=self.at-86400):
                self.db.save(job | change, 'review', 'Zuordnung offen')
            self.assertEqual(details.Music(self.db, self.at, alarm=True).late.counts.total(), 2)

    def test_sab_watch_keeps_alarm_for_planned_or_ambiguous_jobs(self):
        p, item, job = self.sab_pair()
        self.observe_sab(p, item)
        with patch('music22.time.time', return_value=self.at-86400):
            self.db.save(job | dict(next=self.at+3600), 'retry', 'Später')
        safety50.stalled(self.db, self.ctx, self.at)
        self.assertEqual(self.db.get('stalled50.count'), 1)
        self.assertIn('Ordnerwächter', self.notices()[0][1])
        row = job['row'] | dict(albumId=4)
        with patch('music22.time.time', return_value=self.at-86400):
            self.db.save(job, 'new', 'Abschluss gemeldet')
            self.db.save(job | dict(row=row, id=music22.identity(self.db.config, row)), 'new', 'Abschluss gemeldet')
        safety50.stalled(self.db, self.ctx, self.at+301)
        self.assertEqual(self.db.get('stalled50.count'), 3)

    def test_reports_distinguish_conflicts_previews_ai_errors_and_cached_answers(self):
        with series22.database(self.ctx) as con:
            rows = [('Abweichender benutzerdefinierter Serienpfad', 'conflict')]*1830 + [
                ('Folgenposition ungeklärt', 'conflict')]*103 + [
                ('http://CANARY.local/', 'conflict'), ('Vorschau', 'preview'), ('Erledigt', 'aligned')]
            con.executemany('INSERT INTO episodes VALUES (?,?)', [
                (str(i), json.dumps(dict(state=state, reason=reason, title='CANARY')))
                for i, (reason, state) in enumerate(rows)])
        with ai22.database(self.ctx) as con:
            con.executemany('INSERT INTO ledger(at,status,model,cost) VALUES(?,?,?,?)', [
                (self.at-1, state, 'CANARY', 0) for state in
                ('ok','running','cache','timeout','timeout','http_429')])
            con.execute("INSERT INTO ledger(at,status) VALUES(?,'budget')", (self.at,))
            con.execute("INSERT INTO proposals(id,state,sealed) VALUES('a','pending','CANARY')")
        self.save('older', 'verified', 'Erledigt', age=96)
        self.save('newer', 'verified', 'Erledigt', age=3)
        self.save('job', title='Nordwind')
        for period in (1, 7):
            report = reports22.summary(self.ops, self.now, period)
            for item in ('1934 Konflikte', '1830 × Serienpfad weicht ab', '103 × Folgenposition ungeklärt',
                         '1 Vorschau', 'Ausnahmen und Restdateien', '3 KI-Fehler', '2 × Zeitlimit',
                         'HTTP 429', 'KI-Anbieter', 'Nordwind', 'KI 1', f'{1 if period==1 else 2} Importe'):
                self.assertIn(item, report)
            self.assertNotIn('Kostenlimit', report)
            self.assertNotIn('CANARY', report)
            self.assertEqual('Vorwoche' in report, period == 7)
        weekly = reports22.summary(self.ops, self.now, 7, ['playlists'])
        self.assertIn('3 KI-Fehler', weekly)
        self.assertIn('Erstellte Playlists', weekly)
        self.assertNotIn('Importe', weekly)
        self.assertNotIn('Nordwind', weekly)

    def test_unsafe_tags_and_unknown_reasons_are_never_sent(self):
        for i, title in enumerate(('/private/CANARY', 'https://CANARY', 'Titel\nCANARY', 'Titel CANARY.flac',
                'secret: CANARY', r'D:\CANARY', 'foo@CANARY', '192.168.10.1 CANARY', 'Bearer CANARY',
                'abc sk-CANARY', 'CANARY'+'a'*200+'/Pfad', 'Titel\u202eCANARY')):
            self.save(str(i), 'review', 'Unbekannt · CANARY', title)
        self.save('safe', 'review', 'Vorschau CANARY', title='Grüße')
        safety50.stalled(self.db, self.ctx, self.at)
        for message in (self.notices()[0][1], reports22.summary(self.ops, self.now, 7)):
            self.assertNotIn('CANARY', message)
            self.assertIn('Grüße', message)

    def test_mixed_alarms_bounded_and_reports_keep_separate_receipts(self):
        for i, state in enumerate(('new', 'approved', 'trial', 'held', 'quarantine', 'preparing', 'sent')):
            for j in (0, 1):
                self.save(f'{i}-{j}', state, title='🌕 '*80+str(j))
        safety50.stalled(self.db, self.ctx, self.at)
        reports = dict(daily='07:30', weekly='08:00', day=self.now.weekday(),
                       channels=[dict(id='ch', levels=['daily','weekly','critical'])])
        sent = []
        for _ in range(2):
            reports22.deliver(self.ctx, dict(reports=reports), self.now, lambda ch,msg: sent.append(msg) or True)
        self.assertEqual([r[0] for r in self.notices()], ['critical','daily','weekly'])
        self.assertEqual(len(sent), 3)
        for (_, message), body in zip(self.notices(), sent):
            self.assertLessEqual(len(message), 1400)
            self.assertLessEqual(len(message.encode()), 3400)
            self.assertEqual('Books & Audio · '+message, body)
            self.assertIn('14 überfällig', message)
        self.assertIn('Wochenbericht', sent[-1])
        self.assertIn('Vorwoche', sent[-1])
        self.assertEqual(details.compact(['a', '🌕'*900, 'b']), 'a\nb')

    def test_missing_or_unreadable_module_does_not_replace_data_with_zero(self):
        (self.ops.root / 'series22.sqlite').symlink_to(self.ops.root / 'music.sqlite')
        self.save('a', 'review', 'Unbekannt')
        with patch('os.scandir', side_effect=AssertionError('media access')):
            message = reports22.summary(self.ops, self.now, 1)
        self.assertIn('Hörspiele ?', message)
        self.assertIn('? KI-Fehler', message)
        self.assertIn('Musik 1', message)
        self.assertIn('? bedeutet ohne Messwert.', message)
        self.assertFalse((self.ops.root / 'ai22.sqlite').exists())
