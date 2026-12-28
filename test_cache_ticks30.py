"""Regression tests for Linux filesystems with coarse automatic timestamps."""
from collections import OrderedDict
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import cache_maintenance as cm


class CacheTickTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, self.fd)
        self.tick = self.mtime = 1_700_000_000_000_000_000
        self.real_stat, self.real_utime = os.fstat, os.utime
        self.enterContext(patch.object(cm, '_catalogs', OrderedDict()))
        self.enterContext(patch.object(cm.os, 'fstat', self.clock_stat))
        self.enterContext(patch.object(cm.os, 'utime', self.clock_touch))

    def clock_stat(self, fd):
        info = self.real_stat(fd)
        if fd != self.fd:
            return info
        return SimpleNamespace(st_dev=info.st_dev, st_ino=info.st_ino,
                               st_mode=info.st_mode, st_uid=info.st_uid,
                               st_atime_ns=self.tick, st_mtime_ns=self.mtime, st_ctime_ns=self.tick)

    def clock_touch(self, fd, *, ns):
        self.assertEqual(self.fd, fd)
        self.assertTrue(stat.S_ISDIR(self.real_stat(fd).st_mode))
        self.mtime = ns[1]

    def insert(self, number, *, cap=3):
        path = self.root / ('%064x.json' % number)
        with cm.mutation(self.fd, max_entries=cap, max_bytes=1024) as catalog:
            path.write_bytes(b'{}')
            self.real_utime(path, ns=(self.tick, self.tick))
            self.mtime = self.tick
            catalog.record(path.name)
            catalog.prune(path.name)

    def entries(self):
        return {int(p.stem, 16) for p in self.root.glob('*.json')}

    def test_same_timestamp_evicts_oldest_insertion_not_smallest_hash(self):
        with patch.object(cm.os, 'scandir', wraps=os.scandir) as scan:
            for number in range(99, 0, -1):
                self.insert(number)
            self.assertEqual(scan.call_count, 1)
        self.assertEqual(self.entries(), {1, 2, 3})

    def test_interleaved_catalogs_and_external_update_in_single_tick(self):
        processes = [OrderedDict() for _ in range(3)]
        for n in range(24):
            with patch.object(cm, '_catalogs', processes[n % 3]):
                self.insert(n)
                self.assertEqual(len(self.entries()), min(3, n + 1))
        # An external writer updates neither the in-memory catalog nor marker.
        external = self.root / ('a' * 64 + '.json')
        external.write_bytes(b'{}')
        self.mtime = self.tick
        with patch.object(cm, '_catalogs', processes[-1]):
            self.insert(75)
        self.assertEqual(len(self.entries()), 3)

    def test_unsupported_directory_marker_falls_back_to_reconciliation(self):
        with patch.object(cm.os, 'utime', side_effect=OSError()), \
                patch.object(cm.os, 'scandir', wraps=os.scandir) as scan:
            self.insert(30)
            self.insert(35)
            self.assertEqual(scan.call_count, 2)
