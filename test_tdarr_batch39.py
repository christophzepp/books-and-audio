"""Offline batch contract. Only the reservation and status files use real I/O."""
from contextlib import contextmanager, ExitStack
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import uuid

import tdarr_batch39 as batch


class Halt(RuntimeError):
    def __init__(self, reason, technical=True):
        super().__init__(reason)
        self.reason, self.technical = reason, technical


class PublishError(RuntimeError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class Clock:
    def __init__(self):
        self.now = datetime.fromisoformat('2026-12-28T22:00:00+00:00').timestamp()
        self.elapsed = 0

    def time(self):
        return self.now

    def monotonic(self):
        return self.elapsed

    def sleep(self, seconds):
        self.elapsed += seconds
        self.now += seconds


class Owner:
    def __init__(self, clock):
        self.cfg = dict(measured_input_bytes_per_second=100, pool='/pool',
                        roots={app: '/pool/' + app for app in batch.MANAGERS}, branches=['/disk'])
        self.row = dict(started=clock.now, published=0)
        self.request_id = str(uuid.uuid4())
        self.deadline = clock.now + 1800
        self.save, self.storage_guard, self.guard = Mock(), Mock(), Mock()
        self.last_playback = self.last_mounts = self.last_resources = 1


class Publisher:
    """Simulate pinned preparations, a guarded commit and a restart on every exit."""
    PublishError = PublishError

    def __init__(self):
        self.apps = {app: dict(id=hashlib.sha256(app.encode()).hexdigest(), running=True,
                               started='2026-12-28T18:00:00Z') for app in batch.MANAGERS}
        self.events, self.windows, self.open = [], [], set()
        self.on_prepare, self.before_pause, self.on_stop = Mock(), Mock(), Mock()
        self.on_commit, self.on_start = Mock(), Mock()

    def inspect(self, app):
        return self.apps[app].copy()

    @contextmanager
    def prepare(self, snapshot, output, *, expected_output_sha256, request_id, guard, journal, **options):
        item = snapshot['source']
        guard()
        self.on_prepare(item)
        if expected_output_sha256 != hashlib.sha256(output).hexdigest():
            raise PublishError('validated_output_changed')
        self.events.append(('prepared', item))
        journal(dict(request_id=request_id, status='prepared'))
        self.open.add(item)

        def commit(stopped):
            guard()
            if stopped() is not True:
                raise AssertionError('missing manager stop proof')
            self.on_commit(item)
            journal(dict(request_id=request_id, status='commit_intent'))
            if stopped() is not True:
                raise AssertionError('missing final stop proof')
            self.events.append(('commit', item))
            return dict(committed=True, request_id=request_id, output_sha256=expected_output_sha256)

        try:
            yield commit
        finally:
            self.open.remove(item)
            self.events.append(('released', item))

    @contextmanager
    def paused_arr(self, app, *, request_id, journal_path, restart_guard, engine, expected_id, before_stop):
        self.before_pause(app)
        current = engine.inspect(app)
        if current['id'] != expected_id:
            raise PublishError('arr_instance_changed')
        if not current['running']:
            raise PublishError('arr_not_running')
        before_stop(current)
        self.windows.append((app, request_id, journal_path))
        self.events.append(('stop', app))
        self.apps[app]['running'] = False
        try:
            self.on_stop(app)
            yield
        finally:
            restart_guard()
            if engine.inspect(app)['id'] != expected_id:
                raise PublishError('arr_restart_failed')
            self.apps[app].update(running=True, started='2026-12-28T22:00:01Z')
            self.events.append(('start', app))
            self.on_start(app)


class BatchTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.state = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.clock = stack.enter_context(patch.object(batch, 'time', Clock()))
        self.begin = stack.enter_context(patch.object(batch.notices, 'begin', return_value=True))
        self.finish = stack.enter_context(patch.object(batch.notices, 'finish', return_value=True))

        @contextmanager
        def private_directory(write=False):
            self.assertTrue(write)
            fd = os.open(self.state, os.O_RDONLY | os.O_DIRECTORY)
            try:
                yield fd
            finally:
                os.close(fd)

        stack.enter_context(patch.object(batch.notices, '_directory', private_directory))
        self.pub = Publisher()
        self.owner = Owner(self.clock)
        self.idle, self.ready, self.persist = Mock(), Mock(return_value=True), Mock()
        self.work = self.new_batch(self.owner)
        self.success, self.failed = [], []

    def new_batch(self, owner):
        return batch.Batch(owner, self.state, self.pub, Halt, self.idle, self.ready,
                           self.persist, engine=self.pub)

    def episode(self, name='one', app='sonarr', size=100):
        source = '/pool/' + app + '/' + name + '.mkv'
        output = ('converted ' + name).encode()
        snapshot = dict(app=app, source=source, identity={'st_size': size}, sha256='a'*64)
        return (dict(app=app, item_id=str(uuid.uuid4()), source=source, size=size, source_snapshot=snapshot),
                output, hashlib.sha256(output).hexdigest())

    def add(self, *args, **kwargs):
        row, output, digest = self.episode(*args, **kwargs)
        self.work.add(row, output, digest)
        return row

    def done(self, row, result):
        self.assertTrue(result['committed'])
        self.assertEqual(result['request_id'], row['item_id'])
        self.assertEqual(result['output_sha256'], row['output_sha256'])
        row.update(status='published')
        self.success.append(row['source'])
        self.owner.row['published'] += 1

    def rejected(self, row, reason):
        row.update(status='rejected')
        self.failed.append((row['source'], reason))

    def flush(self):
        self.work.flush(self.done, self.rejected)

    def events(self, kind):
        return [v for k, v in self.pub.events if k == kind]

    def restored(self, app='sonarr'):
        self.assertEqual(self.events('stop'), [app])
        self.assertEqual(self.events('start'), [app])
        self.assertTrue(self.pub.apps[app]['running'])
        self.assertFalse(self.pub.open)
        self.assertIsNone(self.work.pause_limit)
        self.owner.storage_guard.assert_called_once_with()

    def test_three_episodes_prepared_before_one_stop_then_released(self):
        rows = [self.add(str(n)) for n in range(3)]
        paths = [row['source'] for row in rows]
        self.assertFalse(self.pub.events)
        self.flush()
        self.assertEqual(self.success, paths)
        self.assertEqual(self.pub.events[:4], [('prepared', p) for p in paths] + [('stop', 'sonarr')])
        self.assertEqual(self.events('commit'), paths)
        self.assertEqual(self.events('released'), paths[::-1])
        self.restored()
        app, token, journal = self.pub.windows[0]
        self.assertEqual(journal, self.state / 'arr-recovery' / (token + '.json'))
        evidence = json.loads(self.work.path(app).read_text())
        self.assertEqual(evidence['request'], self.owner.request_id)
        self.assertEqual(evidence['window'], token)
        self.assertEqual(evidence['container'], self.pub.apps[app]['id'])
        self.begin.assert_called_once_with(app, evidence['container'], '2026-12-28T18:00:00Z',
                                           token, self.owner.deadline)
        self.finish.assert_called_once_with(app, token, True, resumed_started=self.pub.apps[app]['started'])
        self.assertEqual({call.args[0] for call in self.persist.call_args_list},
                         {self.state / 'publications' / (r['item_id'] + '.json') for r in rows})

    def test_interleaved_managers_have_separate_nonoverlapping_windows(self):
        apps = ['sonarr', 'radarr', 'sonarr', 'whisparr', 'whisparr-v3', 'radarr']
        rows = [self.add(str(i), app) for i, app in enumerate(apps)]
        self.flush()
        self.assertCountEqual(self.success, [r['source'] for r in rows])
        self.assertEqual([(k, v) for k, v in self.pub.events if k in ('stop', 'start')],
                         [(k, app) for app in dict.fromkeys(apps) for k in ('stop', 'start')])
        self.assertEqual(len({token for _, token, _ in self.pub.windows}), 4)
        self.assertEqual(self.finish.call_count, 4)
        self.assertFalse(self.pub.open)

    def test_empty_batch_never_checks_or_stops_a_manager(self):
        self.flush()
        self.assertEqual(list(self.state.iterdir()), [])
        self.ready.assert_not_called()
        self.idle.assert_not_called()
        self.begin.assert_not_called()

    def test_same_night_reentry_is_blocked_across_requests_and_local_midnight(self):
        self.add()
        racing = self.new_batch(Owner(self.clock))
        racing.add(*self.episode('racing'))
        self.flush()
        self.flush()
        racing.flush(self.done, self.rejected)
        self.assertEqual(self.failed[0][1], 'arr_window_used')
        self.clock.sleep(7200)
        later = self.new_batch(Owner(self.clock))
        with self.assertRaisesRegex(Halt, 'arr_window_used'):
            later.add(*self.episode('later'))
        self.restored()
        self.assertEqual(len(self.success), 1)
        self.clock.sleep(12*3600)
        self.assertFalse(self.new_batch(Owner(self.clock)).used('sonarr'))

    def test_duplicate_source_and_unapproved_manager_cannot_enter_the_batch(self):
        self.add()
        with self.assertRaisesRegex(Halt, 'duplicate_source'):
            self.add()
        with self.assertRaisesRegex(Halt, 'unapproved_arr_app'):
            self.add(app='other')
        self.assertEqual(self.owner.save.call_count, 1)
        self.begin.assert_not_called()

    def test_missing_or_mismatched_proof_never_stops_a_manager(self):
        row = self.add()
        proof = row.pop('source_snapshot')
        for bad in (None, {}, proof | {'app': 'radarr'}, proof | {'source': '/pool/sonarr/other.mkv'}):
            with self.subTest(bad=bad):
                if bad is not None:
                    row['source_snapshot'] = bad
                with self.assertRaisesRegex(Halt, 'source_snapshot_mismatch'):
                    self.flush()
                self.assertFalse(self.work.used('sonarr'))
                self.begin.assert_not_called()
                self.pub.on_prepare.assert_not_called()

    def test_changed_output_releases_other_preparations_before_any_stop(self):
        self.add('good')
        row, output, digest = self.episode('changed')
        self.work.add(row, output+b'!', digest)
        with self.assertRaisesRegex(PublishError, 'validated_output_changed'):
            self.flush()
        self.assertFalse(self.pub.open)
        self.assertFalse(self.work.used('sonarr'))
        self.begin.assert_not_called()

    def test_record_and_proof_cannot_switch_managers_after_grouping(self):
        row = self.add()
        row['app'] = row['source_snapshot']['app'] = 'radarr'
        with self.assertRaisesRegex(Halt, 'source_snapshot_mismatch'):
            self.flush()
        self.assertFalse(self.pub.windows)
        self.pub.on_prepare.assert_not_called()
        self.begin.assert_not_called()

    def test_changed_sources_are_rejected_individually_before_and_during_commit(self):
        a, b, c = [self.add(str(i)) for i in range(3)]
        self.pub.on_prepare.side_effect = [PublishError('source_changed'), None, None]
        self.pub.on_commit.side_effect = [PublishError('source_content_changed_before_commit'), None]
        self.flush()
        self.assertEqual(self.success, [c['source']])
        self.assertEqual(self.failed, [(a['source'], 'source_changed'),
                                       (b['source'], 'source_content_changed_before_commit')])
        self.restored()

    def test_all_sources_busy_consumes_no_window(self):
        self.add()
        self.pub.on_prepare.side_effect = PublishError('source_currently_open')
        self.flush()
        self.assertEqual(self.failed[0][1], 'source_currently_open')
        self.assertFalse(self.work.used('sonarr'))
        self.begin.assert_not_called()

    def test_operator_stopped_manager_is_left_off_and_other_manager_can_finish(self):
        first = self.add()
        second = self.add('two', 'radarr')
        self.pub.apps['sonarr']['running'] = False
        self.flush()
        self.assertEqual(self.failed, [(first['source'], 'arr_not_ready')])
        self.assertEqual(self.success, [second['source']])
        self.assertFalse(self.pub.apps['sonarr']['running'])
        self.assertFalse(self.work.used('sonarr'))
        self.restored('radarr')

    def test_before_stop_new_container_id_blocks_even_the_first_shutdown(self):
        self.add()
        self.pub.before_pause.side_effect = lambda app: self.pub.apps[app].update(id='d'*64)
        with self.assertRaisesRegex(PublishError, 'arr_instance_changed'):
            self.flush()
        self.assertFalse(self.pub.windows)
        self.assertFalse(self.work.used('sonarr'))
        self.assertFalse(self.pub.open)
        self.begin.assert_not_called()

    def test_journal_failure_during_preparation_prevents_any_stop(self):
        self.add()
        self.add('two')
        self.persist.side_effect = [None, OSError('journal')]
        with self.assertRaisesRegex(OSError, 'journal'):
            self.flush()
        self.assertFalse(self.pub.windows)
        self.assertFalse(self.work.used('sonarr'))
        self.assertFalse(self.pub.open)
        self.begin.assert_not_called()

    def test_after_berlin_noon_old_request_can_no_longer_reserve_a_window(self):
        self.add()
        self.clock.sleep(13 * 3600)
        self.owner.deadline = self.clock.now + 1800
        with self.assertRaisesRegex(Halt, 'phase_deadline'):
            self.flush()
        self.assertFalse(self.work.used('sonarr'))
        self.assertFalse(self.pub.open)
        self.begin.assert_not_called()

    def test_playback_during_staging_is_checked_again_before_reserving(self):
        self.add()
        self.idle.side_effect = [None, Halt('playback', technical=False)]
        with self.assertRaisesRegex(Halt, 'playback'):
            self.flush()
        self.assertFalse(self.work.used('sonarr'))
        self.assertFalse(self.pub.open)
        self.begin.assert_not_called()

    def test_abort_while_stopped_resumes_without_second_stop(self):
        self.add()
        self.pub.on_stop.side_effect = lambda _: setattr(self.owner.guard, 'side_effect', Halt('cancelled'))
        with self.assertRaisesRegex(Halt, 'cancelled'):
            self.flush()
        self.assertFalse(self.success)
        self.restored()
        self.assertTrue(self.work.used('sonarr'))
        self.assertEqual(self.finish.call_args.args[2], True)

    def test_cancel_after_reservation_keeps_reason_without_claiming_a_restart(self):
        self.add()
        def cancel():
            if self.work.used('sonarr'):
                raise Halt('cancel_requested', technical=False)
        self.owner.guard.side_effect = cancel
        with self.assertRaisesRegex(Halt, 'cancel_requested'):
            self.flush()
        self.assertFalse(self.events('stop'))
        self.assertFalse(self.events('start'))
        self.assertFalse(self.pub.open)
        self.begin.assert_not_called()
        self.finish.assert_not_called()

    def test_reservation_delay_can_exhaust_restart_reserve_without_starting_pause(self):
        self.add()
        self.pub.before_pause.side_effect = lambda _: self.clock.sleep(1740)
        self.flush()
        self.assertEqual(self.failed[0][1], 'publication_budget')
        self.assertFalse(self.pub.windows)
        self.begin.assert_not_called()
        self.finish.assert_not_called()

    def test_new_playback_between_commits_never_replaces_second_file(self):
        first = self.add()
        self.add('two')
        def started(row, result):
            self.done(row, result)
            self.owner.guard.side_effect = Halt('playback', technical=False)
        with self.assertRaisesRegex(Halt, 'playback'):
            self.work.flush(started, self.rejected)
        self.assertEqual(self.events('commit'), [first['source']])
        self.restored()

    def test_changed_instance_before_stop_never_gets_a_reservation(self):
        self.add()
        self.pub.before_pause.side_effect = lambda app: self.pub.apps[app].update(started='replacement')
        with self.assertRaisesRegex(Halt, 'arr_instance_changed'):
            self.flush()
        self.begin.assert_not_called()
        self.assertFalse(self.work.used('sonarr'))
        self.assertFalse(self.pub.open)

    def test_manager_restarted_during_commit_blocks_rename(self):
        self.add()
        self.pub.on_commit.side_effect = lambda _: self.pub.apps['sonarr'].update(started='replacement')
        with self.assertRaisesRegex(Halt, 'arr_stop_unconfirmed'):
            self.flush()
        self.assertFalse(self.events('commit'))
        self.restored()

    def test_unconfirmed_start_clears_stop_marker_and_exhausts_readiness_budget(self):
        self.add()
        self.ready.side_effect = lambda app: not self.events('start')
        with self.assertRaisesRegex(Halt, 'arr_api_not_ready'):
            self.flush()
        self.restored()
        self.assertEqual(self.clock.elapsed, 45)
        self.finish.assert_called_once_with('sonarr', self.pub.windows[0][1], False, resumed_started=None)

    def test_stale_start_time_does_not_count_as_a_restart(self):
        self.add()
        stale = self.pub.apps['sonarr']['started']
        self.pub.on_start.side_effect = lambda app: self.pub.apps[app].update(started=stale)
        with self.assertRaisesRegex(Halt, 'arr_api_not_ready'):
            self.flush()
        self.assertFalse(self.finish.call_args.args[2])
        self.restored()

    def test_container_replaced_while_answering_readiness_is_not_confirmed(self):
        self.add()
        def ready(app):
            if self.events('start'):
                self.pub.apps[app]['id'] = 'd'*64
            return True
        self.ready.side_effect = ready
        with self.assertRaisesRegex(Halt, 'arr_api_not_ready'):
            self.flush()
        self.finish.assert_called_once_with('sonarr', self.pub.windows[0][1], False, resumed_started=None)
        self.restored()

    def test_successful_response_after_readiness_deadline_is_too_late(self):
        self.add()
        def ready(app):
            if self.events('start'):
                if self.clock.elapsed < 43:
                    return False
                self.clock.sleep(3)
            return True
        self.ready.side_effect = ready
        with self.assertRaisesRegex(Halt, 'arr_api_not_ready'):
            self.flush()
        self.assertEqual(self.clock.elapsed, 46)
        self.finish.assert_called_once_with('sonarr', self.pub.windows[0][1], False, resumed_started=None)
        self.restored()

    def test_handler_exception_restarts_and_closes_all_contexts(self):
        self.add()
        self.add('two')
        with self.assertRaisesRegex(RuntimeError, 'handler'):
            self.work.flush(Mock(side_effect=RuntimeError('handler')), self.rejected)
        self.assertEqual(len(self.events('commit')), 1)
        self.restored()
        self.finish.assert_called_once()

    def test_journal_failure_during_commit_restores_manager(self):
        self.add()
        self.persist.side_effect = [None, OSError('journal')]
        with self.assertRaisesRegex(OSError, 'journal'):
            self.flush()
        self.assertFalse(self.events('commit'))
        self.restored()
        self.finish.assert_called_once()

    def test_not_enough_time_before_or_after_staging_never_stops_manager(self):
        self.owner.deadline = self.clock.now + 122
        with self.assertRaisesRegex(Halt, 'publication_budget'):
            self.add()
        self.owner.deadline += 10
        self.add()
        self.pub.on_prepare.side_effect = lambda _: self.clock.sleep(11)
        self.flush()
        self.assertEqual(self.failed[0][1], 'publication_budget')
        self.assertFalse(self.pub.open)
        self.begin.assert_not_called()

    def test_pause_time_limit_prevents_publication_but_restores_service(self):
        self.add()
        self.pub.on_commit.side_effect = lambda _: self.clock.sleep(230)
        self.flush()
        self.assertEqual(self.failed[0][1], 'publication_budget')
        self.assertFalse(self.events('commit'))
        self.restored()
        self.finish.assert_called_once()

    def test_status_is_atomic_bounded_and_contains_no_media_or_request_details(self):
        row = self.add()
        self.flush()
        self.work.status('completed')
        report = json.loads((self.state / 'status.json').read_text())
        self.assertEqual(report, dict(state='completed', at=int(self.clock.now), prepared=1, published=1,
                                      stops={'sonarr': 1, 'radarr': 0, 'whisparr': 0, 'whisparr-v3': 0}))
        self.assertNotIn(row['source'], json.dumps(report))
        self.assertNotIn(self.owner.request_id, json.dumps(report))
        self.assertFalse(list(self.state.glob('.*')))
