"""The drill half: what it catches, and what it refuses to pass silently."""
import io
import json
import os
import tarfile
import tempfile
import unittest

from restore_drill import snapshot as snap
from restore_drill import verify
from tests import fixture

class VerifyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.db = fixture.make_db(os.path.join(self.dir, "app.db"), users=4, notes=9)
        self.files = fixture.make_files(os.path.join(self.dir, "files"), count=3)
        self.live_files = fixture.make_files(os.path.join(self.dir, "live-files"), count=3)
        self.key = os.path.join(self.dir, "key")
        self.dest = os.path.join(self.dir, "dest")
        rep = snap.snapshot(self.db, self.dest, files_dir=self.files, key=self.key,
                            allow_same_device=True)
        self.assertTrue(rep["ok"], rep["error"])
        self.snap_dir = os.path.dirname(rep["manifest"])

    def tearDown(self):
        self.tmp.cleanup()

    def _verify(self, **kw):
        kw.setdefault("key", self.key)
        kw.setdefault("live_db", self.db)
        kw.setdefault("live_files", self.live_files)
        return verify.verify(self.dest, **kw)

    def resign(self, manifest_path):
        """Rewrite the manifest's tag after an intentional edit, as a writer would."""
        from restore_drill import crypto
        mac_path = os.path.join(os.path.dirname(manifest_path), snap.MANIFEST_MAC)
        with open(mac_path, "w", encoding="ascii") as f:
            f.write(crypto.mac_file(manifest_path, key=self.key))

    def _check(self, rep, name):
        for check_name, ok, detail in rep["checks"]:
            if check_name == name:
                return ok, detail
        self.fail("no check named %r in %r" % (name, [c[0] for c in rep["checks"]]))

    def test_a_good_snapshot_passes_every_check(self):
        rep = self._verify()
        self.assertTrue(rep["ok"], [c for c in rep["checks"] if not c[1]])
        self.assertEqual(rep["passed"], rep["total"])
        self.assertEqual(rep["total"], 8)
        self.assertTrue(rep["live_compared"])
        self.assertIn("checks=8/8", verify.summary_line(rep))
        self.assertIn("live=identical", verify.summary_line(rep))

    def test_the_drill_reports_what_the_capture_measured(self):
        rep = self._verify()
        self.assertEqual(rep["capture"], "proven")
        self.assertEqual(rep["hash_format"], "canonical/1")
        self.assertIn("capture=proven", verify.summary_line(rep))

    def test_a_manifest_written_in_the_v1_format_still_verifies(self):
        from restore_drill.snapshot import legacy_repr_hash
        path = os.path.join(self.snap_dir, snap.MANIFEST)
        with open(path, encoding="utf-8") as f:
            man = json.load(f)
        man["content_sha256"] = legacy_repr_hash(self.db)
        man["hash_format"] = "repr/v1"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(man, f)
        self.resign(path)
        rep = self._verify()
        self.assertTrue(rep["ok"], [c for c in rep["checks"] if not c[1]])
        self.assertEqual(rep["hash_format"], "repr/v1")

    def test_a_manifest_without_a_hash_format_is_read_as_v1_not_rehashed(self):
        path = os.path.join(self.snap_dir, snap.MANIFEST)
        with open(path, encoding="utf-8") as f:
            man = json.load(f)
        man.pop("hash_format", None)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(man, f)
        self.resign(path)
        rep = self._verify()
        # the canonical digest it recorded no longer matches a v1 hasher, and the
        # drill says so instead of quietly rehashing with the new format
        self.assertFalse(rep["ok"])
        self.assertEqual(rep["hash_format"], "repr/v1")

    def test_one_flipped_byte_in_the_archive_fails_the_digest_check(self):
        enc = os.path.join(self.snap_dir, snap.ARCHIVE)
        with open(enc, "r+b") as f:
            data = f.read()
            f.seek(len(data) // 2)
            f.write(bytes([data[len(data) // 2] ^ 0xFF]))
        rep = self._verify()
        self.assertFalse(rep["ok"])
        ok, _ = self._check(rep, "archive digest matches manifest")
        self.assertFalse(ok)

    def test_a_row_added_to_live_is_reported_as_movement_not_as_damage(self):
        fixture.add_row(self.db, body="added after the snapshot", owner_id=1)
        rep = self._verify()
        self.assertTrue(rep["ok"], [c for c in rep["checks"] if not c[1]])
        self.assertTrue(rep["live_moved"])
        ok, detail = self._check(rep, "live database compared to the snapshot")
        self.assertTrue(ok)
        self.assertIn("notes 9->10", detail)
        self.assertIn("live=moved(tolerated)", verify.summary_line(rep))

    def test_the_same_movement_fails_when_the_comparison_is_meant_to_be_frozen(self):
        fixture.add_row(self.db, body="added after the snapshot", owner_id=1)
        rep = self._verify(live_mode="exact")
        self.assertFalse(rep["ok"])
        ok, _ = self._check(rep, "live database compared to the snapshot")
        self.assertFalse(ok)

    def test_movement_never_weakens_the_archive_check(self):
        # check 5 keeps its reference inside the manifest, so a live database
        # moving on cannot make it pass or fail
        fixture.add_row(self.db, body="added after the snapshot", owner_id=1)
        for mode in ("drift", "exact"):
            rep = self._verify(live_mode=mode)
            self.assertTrue(self._check(rep, "content matches the snapshot's own fingerprint")[0])

    def test_a_rewritten_manifest_fails_authentication(self):
        path = os.path.join(self.snap_dir, snap.MANIFEST)
        with open(path, encoding="utf-8") as f:
            man = json.load(f)
        man["tables"]["users"] = 999                  # a plausible-looking lie
        with open(path, "w", encoding="utf-8") as f:
            json.dump(man, f)
        rep = self._verify()
        self.assertFalse(rep["ok"])
        ok, _detail = self._check(rep, "manifest is authenticated")
        self.assertFalse(ok)

    def test_a_deleted_manifest_tag_fails_authentication(self):
        os.remove(os.path.join(self.snap_dir, snap.MANIFEST_MAC))
        rep = self._verify()
        self.assertFalse(rep["ok"])
        ok, detail = self._check(rep, "manifest is authenticated")
        self.assertFalse(ok)
        self.assertIn("unsigned", detail)

    def test_an_unsigned_snapshot_can_be_drilled_only_when_the_operator_says_so(self):
        os.remove(os.path.join(self.snap_dir, snap.MANIFEST_MAC))
        rep = self._verify(allow_unsigned=True)
        ok, detail = self._check(rep, "manifest is authenticated")
        self.assertTrue(ok)
        self.assertIn("allowed", detail)
        self.assertTrue(rep["ok"], [c for c in rep["checks"] if not c[1]])

    def test_a_manifest_whose_content_digest_was_edited_fails_the_archive_check(self):
        path = os.path.join(self.snap_dir, snap.MANIFEST)
        with open(path, encoding="utf-8") as f:
            man = json.load(f)
        man["content_sha256"] = "0" * 64
        with open(path, "w", encoding="utf-8") as f:
            json.dump(man, f)
        rep = self._verify()
        self.assertFalse(rep["ok"])
        self.assertFalse(self._check(rep, "content matches the snapshot's own fingerprint")[0])
        # the archive itself is untouched
        self.assertTrue(self._check(rep, "archive digest matches manifest")[0])

    def test_a_changed_live_attachment_fails_the_file_check(self):
        victim = os.path.join(self.live_files, "attachment-2.txt")
        with open(victim, "w", encoding="utf-8") as f:
            f.write("edited in place\n")
        rep = self._verify()
        self.assertFalse(rep["ok"])
        ok, detail = self._check(rep, "files match their digests")
        self.assertFalse(ok)
        self.assertIn("live:attachment-2.txt", detail)

    def test_without_a_live_database_the_drill_says_what_it_could_not_compare(self):
        rep = verify.verify(self.dest, key=self.key, live_db=None)
        self.assertFalse(rep["ok"])
        self.assertFalse(rep["live_compared"])
        ok, detail = self._check(rep, "live database compared to the snapshot")
        self.assertFalse(ok)
        self.assertIn("no live database", detail)
        self.assertIn("live=uncompared", verify.summary_line(rep))

    def test_no_snapshot_is_an_error_not_a_pass(self):
        rep = verify.verify(os.path.join(self.dir, "empty"), key=self.key)
        self.assertFalse(rep["ok"])
        self.assertEqual(rep["checks"], [])
        self.assertIn("no snapshot", rep["error"])
        self.assertIn("DRILL-FAIL", verify.summary_line(rep))

    def test_latest_snapshot_ignores_foreign_directories(self):
        os.makedirs(os.path.join(self.dest, "not-a-snapshot"))
        self.assertEqual(verify.latest_snapshot(self.dest), self.snap_dir)

    def test_manifest_records_the_fingerprint_of_the_snapshot_it_wrote(self):
        json_man = os.path.join(self.snap_dir, snap.MANIFEST)
        with open(json_man, encoding="utf-8") as f:
            man = json.load(f)
        self.assertEqual(len(man["content_sha256"]), 64)
        self.assertEqual(man["content_sha256"], verify.logical_hash(self.db))

    def test_logical_hash_ignores_row_insertion_order(self):
        import sqlite3
        a = fixture.make_db(os.path.join(self.dir, "a.db"), users=3, notes=5)
        b = os.path.join(self.dir, "b.db")
        fixture.make_db(b, users=3, notes=5)
        # rebuild b with every table's rows inserted in reverse order
        src = sqlite3.connect(a)
        rows_by_table = {t: src.execute("SELECT * FROM %s ORDER BY 1 DESC" % t).fetchall()
                         for t in ("users", "notes")}
        src.close()
        conn = sqlite3.connect(b)
        conn.execute("DELETE FROM notes")
        conn.execute("DELETE FROM users")
        for table, rows in rows_by_table.items():
            for row in rows:
                marks = ", ".join("?" for _ in row)
                conn.execute("INSERT INTO %s VALUES (%s)" % (table, marks), row)
        conn.commit()
        conn.close()
        self.assertEqual(verify.logical_hash(a), verify.logical_hash(b))

    def test_an_undecodable_restore_fails_a_check_instead_of_raising(self):
        from unittest import mock
        boom = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
        with mock.patch.object(verify, "table_count" + "s", side_effect=boom):
            rep = self._verify()
        self.assertFalse(rep["ok"])
        _name, ok, detail = [c for c in rep["checks"] if c[0] == "integrity_check is ok"][0]
        self.assertFalse(ok)
        self.assertIn("error", detail)

    def test_check_details_never_break_the_line(self):
        enc = os.path.join(self.snap_dir, snap.ARCHIVE)
        with open(enc, "r+b") as f:
            data = f.read()
            f.seek(len(data) // 2)
            f.write(bytes([data[len(data) // 2] ^ 0xFF]))
        rep = self._verify()
        for name, _ok, detail in rep["checks"]:
            self.assertNotIn("\n", detail, name)

    def test_safe_extract_refuses_a_traversal_member(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            info = tarfile.TarInfo("../../escaped.txt")
            payload = b"nope"
            info.size = len(payload)
            tar.addfile(info, io.BytesIO(payload))
        buf.seek(0)
        with tarfile.open(fileobj=buf, mode="r:gz") as tar:
            with self.assertRaises(ValueError):
                verify._safe_extract(tar, os.path.join(self.dir, "out"))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "escaped.txt")))

if __name__ == "__main__":
    unittest.main()
