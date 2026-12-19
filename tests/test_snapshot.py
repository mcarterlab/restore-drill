"""The snapshot half: consistent copy, manifest, pruning, and the refusals."""
import json
import os
import tempfile
import unittest

from restore_drill import snapshot as snap
from tests import fixture

class SnapshotTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.db = fixture.make_db(os.path.join(self.dir, "app.db"), users=4, notes=9)
        self.files = fixture.make_files(os.path.join(self.dir, "files"), count=3)
        self.key = os.path.join(self.dir, "key")
        self.dest = os.path.join(self.dir, "dest")

    def tearDown(self):
        self.tmp.cleanup()

    def _snap(self, **kw):
        kw.setdefault("allow_same_device", True)
        kw.setdefault("key", self.key)
        return snap.snapshot(self.db, self.dest, key=kw.pop("key"), **kw)

    def test_writes_archive_and_manifest(self):
        rep = self._snap(files_dir=self.files)
        self.assertTrue(rep["ok"], rep["error"])
        self.assertTrue(os.path.isfile(os.path.join(rep["manifest"])))
        snap_dir = os.path.dirname(rep["manifest"])
        self.assertTrue(os.path.isfile(os.path.join(snap_dir, snap.ARCHIVE)))

    def test_manifest_records_the_digest_of_the_archive_on_disk(self):
        rep = self._snap(files_dir=self.files)
        with open(rep["manifest"], encoding="utf-8") as f:
            man = json.load(f)
        enc = os.path.join(os.path.dirname(rep["manifest"]), man["archive"])
        self.assertEqual(man["sha256"], snap.sha256_file(enc))
        self.assertEqual(man["bytes"], os.path.getsize(enc))

    def test_the_manifest_is_authenticated_with_the_key(self):
        from restore_drill import crypto
        rep = self._snap()
        snap_dir = os.path.dirname(rep["manifest"])
        mac_path = os.path.join(snap_dir, snap.MANIFEST_MAC)
        self.assertTrue(os.path.isfile(mac_path))
        with open(mac_path, encoding="ascii") as f:
            recorded = f.read().strip()
        self.assertEqual(recorded, crypto.mac_file(rep["manifest"], key=self.key))
        self.assertEqual(len(recorded), 64)

    def test_manifest_records_row_counts_of_the_snapshot(self):
        rep = self._snap()
        with open(rep["manifest"], encoding="utf-8") as f:
            man = json.load(f)
        self.assertEqual(man["tables"], {"users": 4, "notes": 9})
        self.assertEqual(man["integrity"], "ok")

    def test_manifest_lists_files_with_hashes(self):
        rep = self._snap(files_dir=self.files)
        with open(rep["manifest"], encoding="utf-8") as f:
            man = json.load(f)
        paths = sorted(f["path"] for f in man["files"])
        self.assertEqual(paths, ["attachment-1.txt", "attachment-2.txt",
                                 "attachment-3.txt"])
        for entry in man["files"]:
            live = os.path.join(self.files, entry["path"])
            self.assertEqual(entry["sha256"], snap.sha256_file(live))

    def test_snapshot_is_readable_while_the_source_is_open(self):
        # The point of the online backup API: a writer does not tear the copy.
        import sqlite3
        writer = sqlite3.connect(self.db)
        try:
            writer.execute("BEGIN")
            writer.execute("INSERT INTO users (name, email) VALUES ('w', 'w@x.test')")
            rep = self._snap()
            writer.rollback()
        finally:
            writer.close()
        self.assertTrue(rep["ok"], rep["error"])
        self.assertEqual(rep["tables"], {"users": 4, "notes": 9})   # uncommitted row absent

    def test_same_device_is_refused_by_default(self):
        rep = snap.snapshot(self.db, self.dest, key=self.key)
        self.assertFalse(rep["ok"])
        self.assertIn("same filesystem", rep["error"])
        self.assertFalse(os.path.exists(os.path.join(self.dest, "manifest.json")))

    def test_allow_same_device_is_recorded_in_the_manifest(self):
        rep = self._snap()
        with open(rep["manifest"], encoding="utf-8") as f:
            self.assertTrue(json.load(f)["same_device_warning"])
        self.assertIn("warning=same-device", snap.summary_line(rep))

    def test_missing_source_is_reported_not_raised(self):
        rep = snap.snapshot(os.path.join(self.dir, "nope.db"), self.dest, key=self.key)
        self.assertFalse(rep["ok"])
        self.assertIn("not found", rep["error"])

    def test_unavailable_destination_is_reported_not_raised(self):
        blocker = os.path.join(self.dir, "blocker")
        with open(blocker, "w") as f:
            f.write("not a directory")
        rep = snap.snapshot(self.db, os.path.join(blocker, "dest"),
                            key=self.key, allow_same_device=True)
        self.assertFalse(rep["ok"])
        self.assertIn("destination not available", rep["error"])

    def test_prune_keeps_the_newest_n_and_reports_the_count(self):
        for _ in range(4):
            rep = self._snap(keep=2)
            self.assertTrue(rep["ok"], rep["error"])
        dirs = [d for d in os.listdir(self.dest)
                if os.path.isdir(os.path.join(self.dest, d))]
        self.assertEqual(len(dirs), 2)
        self.assertEqual(rep["kept"], 2)
        self.assertGreaterEqual(rep["pruned"], 1)

    # --- the capture claim: what the snapshot can prove about its own moment ---

    def test_a_quiet_database_is_pinned_to_its_copy(self):
        rep = self._snap()
        self.assertEqual(rep["capture"], "proven")
        with open(rep["manifest"], encoding="utf-8") as f:
            cap = json.load(f)["capture"]
        self.assertEqual(cap["verdict"], "proven")
        self.assertTrue(cap["live_unchanged"])
        self.assertTrue(cap["equals_before"] and cap["equals_after"])
        self.assertEqual(cap["live_before_sha256"], cap["live_after_sha256"])
        self.assertIn("capture=proven", snap.summary_line(rep))

    def test_a_copy_from_inside_a_writing_window_is_not_overclaimed(self):
        from unittest import mock
        with mock.patch.object(snap, "live_fingerprint",
                               side_effect=["a" * 64, "b" * 64]):
            rep = snap.snapshot(self.db, self.dest, key=self.key,
                                allow_same_device=True, verify_capture=True)
        self.assertTrue(rep["ok"], rep["error"])
        self.assertEqual(rep["capture"], "midflight")     # consistent, but unpinned
        with open(rep["manifest"], encoding="utf-8") as f:
            cap = json.load(f)["capture"]
        self.assertFalse(cap["live_unchanged"])
        self.assertFalse(cap["equals_before"] or cap["equals_after"])

    def test_capture_can_be_switched_off(self):
        rep = self._snap(verify_capture=False)
        self.assertEqual(rep["capture"], "unmeasured")
        with open(rep["manifest"], encoding="utf-8") as f:
            cap = json.load(f)["capture"]
        self.assertIsNone(cap["live_before_sha256"])
        self.assertIn("capture=unmeasured", snap.summary_line(rep))

    def test_capture_verdict_classification(self):
        self.assertEqual(snap.capture_verdict("h", "h", "h"), "proven")
        self.assertEqual(snap.capture_verdict("h", "h", "x"), "pinned")
        self.assertEqual(snap.capture_verdict("h", "x", "h"), "pinned")
        self.assertEqual(snap.capture_verdict("h", "x", "y"), "midflight")
        self.assertEqual(snap.capture_verdict("h", None, None), "unmeasured")

    def test_summary_line_is_one_line(self):
        line = snap.summary_line(self._snap(files_dir=self.files))
        self.assertEqual(line.count("\n"), 0)
        self.assertTrue(line.startswith("SNAPSHOT-OK"))
        self.assertIn("files=3", line)

if __name__ == "__main__":
    unittest.main()
