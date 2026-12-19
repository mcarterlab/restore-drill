"""Known-value tests for the fingerprint, in both formats.

``canonical/1`` is what snapshots write now. It encodes each SQLite value by type —
integers as decimal ASCII, reals as IEEE-754 bits, text as UTF-8, bytes as bytes — so
no CPython release can change the digest. ``repr/v1`` was the first format and is kept
only so manifests written before the change still verify; its digest is pinned here
too, so the two are visibly different and neither drifts.

A future interpreter that changed float formatting would move the repr digest and
leave the canonical one untouched, which is exactly why the canonical one exists.
"""
import os
import sqlite3
import tempfile
import unittest

from restore_drill.snapshot import HASH_FORMAT, legacy_repr_hash, logical_hash

# measured on CPython 3.8.10 and 3.14.7, byte for byte
CANONICAL_SHA256 = "68fbcc726666cadad5ac93a9553cc333754e5f12a46082bffe1f142ce6e17ab4"
REPR_V1_SHA256 = "9fec845c4e5713bc88a4c9b0c93f44ad2d4eff7acb349f04f354b3f767b64669"

ROWS = [
    (1, 0.1, "plain", b"\x00\x01\xfe", None),
    (2, -0.0, "unicode: \u2713 \u00e9 \u6f22\u5b57", b"", 42),
    (3, 1e-7, "", None, -9),
    (4, 1.7976931348623157e308, "tab\tand\nnewline", b"\xff", 0),
]


def build(path, rows=ROWS):
    conn = sqlite3.connect(path)
    try:
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, f REAL, s TEXT,"
                     " b BLOB, n INTEGER)")
        conn.executemany("INSERT INTO t (id, f, s, b, n) VALUES (?,?,?,?,?)", rows)
        conn.commit()
    finally:
        conn.close()
    return path


class FingerprintTest(unittest.TestCase):
    def test_the_canonical_format_is_pinned(self):
        self.assertEqual(HASH_FORMAT, "canonical/1")
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(logical_hash(build(os.path.join(tmp, "kat.db"))),
                             CANONICAL_SHA256)

    def test_the_v1_repr_format_is_still_pinned_for_old_manifests(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(legacy_repr_hash(build(os.path.join(tmp, "kat.db"))),
                             REPR_V1_SHA256)

    def test_the_two_formats_disagree(self):
        # if they ever matched, the format change would be invisible - and so would a
        # future repr change, which is the whole reason the canonical one exists
        self.assertNotEqual(CANONICAL_SHA256, REPR_V1_SHA256)

    def test_the_canonical_digest_does_not_depend_on_float_spelling(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = build(os.path.join(tmp, "a.db"), [(1, 0.1, "", None, 0)])
            b = build(os.path.join(tmp, "b.db"), [(1, 100 * 0.001, "", None, 0)])
            self.assertEqual(logical_hash(a), logical_hash(b))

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
                conn.executemany("INSERT INTO t (id, f, s, b, n) VALUES (?,?,?,?,?)",
                                 list(reversed(ROWS)))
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

    def test_an_unsupported_value_type_fails_loudly(self):
        from restore_drill.snapshot import _encode_value
        self.assertEqual(_encode_value(None), b"\x00")
        with self.assertRaises(TypeError):
            _encode_value(True)
        with self.assertRaises(TypeError):
            _encode_value(object())


if __name__ == "__main__":
    unittest.main()
