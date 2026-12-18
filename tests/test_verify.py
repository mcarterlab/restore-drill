"""The drill half: what it catches, and what it refuses to pass silently."""
import io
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

    def _check(self, rep, name):
        for check_name, ok, detail in rep["checks"]:
            if check_name == name:
                return ok, detail
        self.fail("no check named %r in %r" % (name, [c[0] for c in rep["checks"]]))

    def test_a_good_snapshot_passes_every_check(self):
        rep = self._verify()
        self.assertTrue(rep["ok"], [c for c in rep["checks"] if not c[1]])
        self.assertEqual(rep["passed"], rep["total"])
        self.assertEqual(rep["total"], 6)
        self.assertTrue(rep["live_compared"])
        self.assertIn("checks=6/6", verify.summary_line(rep))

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

    def test_a_row_added_to_live_after_the_snapshot_fails_the_content_check(self):
        fixture.add_row(self.db, body="added after the snapshot", owner_id=1)
        rep = self._verify()
        self.assertFalse(rep["ok"])
        ok, _ = self._check(rep, "content equals the live database")
        self.assertFalse(ok)
        # the container itself is fine - this is exactly the difference between
        # checking the backup and checking the restore
        self.assertTrue(self._check(rep, "archive digest matches manifest")[0])
        self.assertTrue(self._check(rep, "table counts match manifest")[0])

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
        ok, detail = self._check(rep, "content equals the live database")
        self.assertFalse(ok)
        self.assertIn("no live database", detail)
        self.assertIn("live_compared=no", verify.summary_line(rep))

    def test_no_snapshot_is_an_error_not_a_pass(self):
        rep = verify.verify(os.path.join(self.dir, "empty"), key=self.key)
        self.assertFalse(rep["ok"])
        self.assertEqual(rep["checks"], [])
        self.assertIn("no snapshot", rep["error"])
        self.assertIn("DRILL-FAIL", verify.summary_line(rep))

    def test_latest_snapshot_ignores_foreign_directories(self):
        os.makedirs(os.path.join(self.dest, "not-a-snapshot"))
        self.assertEqual(verify.latest_snapshot(self.dest), self.snap_dir)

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
