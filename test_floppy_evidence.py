import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest

from floppy_evidence import MAX_AGE, attach_floppy_evidence, digest, scope
from tracking_delivery import lookup_key


class FloppyEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'floppy.json'
        self.scope = dict(upstream='http://pine', username='listener', floppy_user='target', relay_url='http://relay')
        self.key = digest(['feed', 'source-enclosure'])
        self.wire_key = lookup_key('feed', 'actual-wire-enclosure')
        self.now = 1_800_000
        self.stamp = datetime.fromtimestamp(self.now-30, timezone.utc).isoformat()
        self.entry = dict(seconds=100, completed=True, end_at=self.now-30, updated_at=self.now-5)
        self.snapshot = dict(version=1, observed_at=self.now, synced_at=self.now-2, cursor=9876,
                             scope=scope(**self.scope), episodes={self.wire_key:self.entry})
        self.evidence = dict(state='ok', target=dict(state='unverified'),
            source=dict(completed=True,total=100,position=88,observed_at=self.now-15,
                        updated_at=self.now-30,present_in_last_scan=True),
            event=dict(stage='offered',cursor=9876,ready_at=self.now-15,action_timestamp=self.stamp),
            delivery_match=dict(lookup_hash=self.key,unique=True,wire_hash=self.wire_key,wire_unique=True,
                                wire_position=100,wire_timestamp=self.stamp))

    def report(self, save=True, **kwargs):
        if save:
            self.path.write_text(json.dumps(self.snapshot))
        report=attach_floppy_evidence(self.evidence,self.path,now=self.now,**(self.scope|kwargs))
        self.assertNotIn('delivery_match', report)
        return report['target']['state']

    def test_matching_exact_wire_identity_and_floppy_end_timestamp_confirms_current_state(self):
        self.assertEqual(self.report(), 'verified')
        self.assertEqual(self.key, lookup_key('feed', 'source-enclosure'))
        self.assertEqual(self.report(floppy_user='other'), 'unverified')
        self.assertEqual(self.report(username='other'), 'unverified')
        self.assertEqual(self.report(relay_url='http://other-relay'), 'unverified')

    def guid_fixture(self):
        self.guid = lookup_key('feed', 'stable-guid')
        self.floppy_url = lookup_key('feed', 'floppy-cached-enclosure')
        self.evidence['delivery_match'].update(wire_guid_hash=self.guid, wire_guid_unique=True)
        self.snapshot.update(truncated=False, excluded=[], guid_index={self.guid:self.floppy_url},
                             episodes={self.floppy_url:self.entry})

    def test_exact_feed_guid_proves_delivery_when_floppy_retains_a_different_url(self):
        self.guid_fixture()
        self.assertEqual(self.report(), 'verified')
        self.assertEqual(self.report(username='another'), 'unverified')
        for field, value in [('seconds', 99), ('completed', False), ('end_at', self.now-29),
                             ('updated_at', self.now-99)]:
            with self.subTest(field=field):
                old=self.entry[field]
                self.entry[field]=value
                self.assertEqual(self.report(), 'unverified')
                self.entry[field]=old
        self.evidence['delivery_match']['wire_guid_hash']=lookup_key('other-feed', 'stable-guid')
        self.assertEqual(self.report(), 'unverified')

    def test_ambiguous_stale_or_incomplete_guid_proof_never_confirms(self):
        self.guid_fixture()
        match = self.evidence['delivery_match']
        for obj, key, value in [
                (match,'wire_guid_unique',False), (match,'wire_unique',False),
                (match,'unique',False), (match,'wire_hash',None), (match,'wire_position',98),
                (self.snapshot,'excluded',[self.wire_key]), (self.snapshot,'excluded',[self.floppy_url]),
                (self.snapshot,'cursor',9875), (self.snapshot,'truncated',True),
                (self.snapshot,'guid_index',{}), (self.snapshot,'guid_index',None),
                (self.snapshot,'guid_index',{self.guid:'missing'})]:
            with self.subTest(key=key):
                old=obj[key]
                obj[key]=value
                self.assertEqual(self.report(), 'unverified')
                obj[key]=old
        self.snapshot['episodes'][self.wire_key]=copy.deepcopy(self.entry)
        self.assertEqual(self.report(), 'unverified')
        self.snapshot.pop('guid_index')
        self.assertEqual(self.report(), 'verified')

    def test_no_older_generation_progress_identity_or_cursor_can_confirm(self):
        replacements = [
            ('source','present_in_last_scan',False), ('source','total',110), ('source','updated_at',self.now-3),
            ('source','observed_at',self.now-MAX_AGE-1), ('event','stage','blocked'),('event','cursor',9877),
            ('delivery_match','unique',False),('delivery_match','wire_unique',False),
            ('delivery_match','wire_position',98),('delivery_match','wire_hash','another release'),
            ('delivery_match','wire_timestamp','invalid')]
        for area, key, value in replacements:
            with self.subTest(area=area,key=key):
                old=self.evidence[area][key]
                self.evidence[area][key]=value
                self.assertEqual(self.report(),'unverified')
                self.evidence[area][key]=old
        self.entry['end_at']-=100
        self.assertEqual(self.report(),'unverified')

    def test_missing_expired_or_malformed_snapshot_leaves_only_transport_evidence(self):
        self.assertEqual(self.report(save=False), 'unverified')
        self.path.write_text('{')
        self.assertEqual(self.report(save=False), 'unverified')
        self.snapshot['observed_at']=self.now-MAX_AGE-1
        self.assertEqual(self.report(),'unverified')
        for snapshot in [None, {}, ['bad']]:
            self.snapshot=snapshot
            self.assertEqual(self.report(),'unverified')

    def test_changed_duration_requires_original_verified_completion_and_exact_seconds(self):
        match=self.evidence['delivery_match']
        self.evidence['source']['total']=135
        match.update(delivered_completion=100,wire_total=100)
        self.assertEqual(self.report(),'unverified')
        self.evidence['event']['stage']='acknowledged'
        self.assertEqual(self.report(),'verified')
        for key, value in [('delivered_completion',99),('wire_total',99),('wire_position',99),
                           ('wire_timestamp','different')]:
            with self.subTest(key=key):
                old=match[key]
                match[key]=value
                self.assertEqual(self.report(),'unverified')
                match[key]=old
        self.entry['seconds']=135
        self.assertEqual(self.report(),'unverified')

    def test_unfinished_wire_position_respects_stock_floppy_completion_boundary(self):
        self.evidence['source'].update(completed=False,position=98)
        self.evidence['delivery_match']['wire_position']=94
        self.entry.update(completed=False,seconds=94,end_at=None)
        self.assertEqual(self.report(),'verified')
        self.entry['seconds']=98
        self.assertEqual(self.report(),'unverified')

    def test_missing_new_wire_manifest_requires_matching_source_enclosure_and_episode_time(self):
        self.evidence['delivery_match']=dict(lookup_hash=self.key,unique=True)
        self.evidence['event'].update(stage='acknowledged',cursor=None)
        self.assertEqual(self.report(),'unverified')
        self.snapshot['episodes'][self.key]=copy.deepcopy(self.entry)
        self.assertEqual(self.report(),'verified')
        # Historical target progress predating this generation is not evidence even at equal seconds.
        self.snapshot['episodes'][self.key]['updated_at']=self.now-32
        self.assertEqual(self.report(),'unverified')
