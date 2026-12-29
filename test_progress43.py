import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import music22
import music_batch
import music_batch43
import music_advice43
import runtime22


class LongRunningMusic(unittest.TestCase):
    def test_checkpoints_over_hours_do_not_disable_the_health_timeout(self):
        ops = Mock()
        report = runtime22.progress_reporter(ops, 'music22')
        ctx = dict(progress43=report, media_allowed=lambda: True)
        with patch.object(runtime22.time, 'monotonic') as clock:
            for now in range(0, 3 * 3600 + 1, 10):
                clock.return_value = now
                music22.require_window(ctx)
                music_batch.check_window(ctx)
            self.assertEqual(ops.put.call_count, 361)
            self.assertEqual(ops.put.call_args.args[0], 'heartbeat.music22')
            clock.return_value += 930
            self.assertEqual(ops.put.call_count, 361)
            ctx['media_allowed'] = lambda: False
            with self.assertRaises(music22.Review):
                music22.require_window(ctx)

    def test_only_reviewed_evidence_belongs_to_a_run(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)/'advice.jsonl'
            base = dict(schema=music_advice43.SCHEMA, scan='scope', review_only=True, artist='A',
                        album='B', albumId=1, folder='Folder', status='held')
            with out.open('w') as stream:
                for row in [base, dict(base,status='suggestion',confidence=.9,release=5,reason='PRIVATE')]:
                    print(json.dumps(row), file=stream)
            proof = music_batch43.ba.manifest_hash(out)
            summary = music_batch43.review_summary(out, proof, 'scope')
            self.assertEqual((summary['held'], summary['assessed'], summary['suggestions']), (0,1,1))
            self.assertNotIn('PRIVATE', str(summary))
            for a,b in [('other','scope'),(proof,'wrong')]:
                with self.assertRaises(music22.Review):
                    music_batch43.review_summary(out,a,b)
