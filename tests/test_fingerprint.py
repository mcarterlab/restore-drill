"""A known-answer test for the content fingerprint.

The fingerprint is built from ``repr()` of each row, so quietly it depends on Python's
repr being stable for the types people store in SQLite: floats (including -0.0 and the
maximum finite double), unicode, NULL, blobs, integers. This pins one digest computed
from a fixed database, on every interpreter the project supports.

Why it matters: a snapshot taken by Python 3.8 and drilled by Python 3.12 must compare
equal. If a future interpreter changed repr for any of these types, check 5 would fail
on a perfectly good archive - the exact false alarm this tool exists to avoid.
"""
import os
import sqlite3
import tempfile
import unittest

from restore_drill.snapshot import logical_hash

# measured on CPython 3.8.10 and 3.14.7, byte for byte
KAT_SHA256 = "9fec845c4e5713bc88a4c9b0c93f44ad2d4eff7acb349f04f354b3f767b64669"


def build(path):
    conn = sqlite3.connect(path)
    try:
        conn.executescript(
            "CREATE TABLE t (id INTEGER PRIMARY KEY, f REAL, s TEXT, b BLOB, n INTEGER);")
        conn.executemany(
            "INSERT INTO t (id, f, s, b, n) VALUES (?,?,?,?,?)",
            [
                (1, 0.1, "plain", b"\x00\x01\xfe", None),
                (2, -0.0, "unicode: \u2713 \u00e9 \u6f22\u5b57", b"", 42),
                (3, 1e-7, "", None, -9),
                (4, 1.7976931348623157e308, "tab\tand\nnewline", b"\xff", 0),
            ])
        conn.commit()
    finally:
        conn.close()
    return path


class FingerprintKnownAnswerTest(unittest.TestCase):
    def test_the_fixed_database_hashes_to_the_recorded_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = build(os.path.join(tmp, "kat.db"))
            self.assertEqual(logical_hash(db), KAT_SHA256)

    def test_rebuilding_the_same_rows_gives_the_same_digest(self):
        # page layout, insertion order and vacuum state must not matter
        with tempfile.TemporaryDirectory() as tmp:
            a = build(os.path.join(tmp, "a.db"))
            b = build(os.path.join(tmp, "b.db"))
            conn = sqlite3.connect(b)
            try:
                conn.execute("DELETE FROM t")
                conn.commit()
                conn.execute("VACUUM")
                conn.executemany(
                    "INSERT INTO t (id, f, s, b, n) VALUES (?,?,?,?,?)",
                    [(4, 1.7976931348623157e308, "tab\tand\nnewline", b"\xff", 0),
                     (3, 1e-7, "", None, -9),
                     (2, -0.0, "unicode: \u2713 \u00e9 \u6f22\u5b57", b"", 42),
                     (1, 0.1, "plain", b"\x00\x01\xfe", None)])
                conn.commit()
            finally:
                conn.close()
            self.assertEqual(logical_hash(a), logical_hash(b))

    def test_one_changed_value_changes_the_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = build(os.path.join(tmp, "kat.db"))
            before = logical_hash(db)
            conn = sqlite3.connect(db)
            try:
                conn.execute("UPDATE t SET n = 43 WHERE id = 2")
                conn.commit()
            finally:
                conn.close()
            self.assertNotEqual(logical_hash(db), before)


if __name__ == "__main__":
    unittest.main()
