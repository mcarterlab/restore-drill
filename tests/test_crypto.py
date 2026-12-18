"""Encryption round trip, and the failures that must not pass silently."""
import os
import tempfile
import unittest

from restore_drill import crypto


class CryptoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.key = os.path.join(self.dir, "key")

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, name, data):
        p = os.path.join(self.dir, name)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def _read(self, path, mode="rb"):
        with open(path, mode) as f:
            return f.read()

    def test_round_trip_preserves_bytes(self):
        payload = bytes(range(256)) * 400 + b"tail with no padding"
        src = self._write("plain.bin", payload)
        enc = os.path.join(self.dir, "plain.enc")
        dec = os.path.join(self.dir, "plain.out")
        crypto.encrypt_file(src, enc, key=self.key)
        crypto.decrypt_file(enc, dec, key=self.key)
        self.assertEqual(self._read(dec), payload)

    def test_ciphertext_is_not_the_plaintext(self):
        src = self._write("plain.txt", b"the same 16 bytes" * 100)
        enc = os.path.join(self.dir, "plain.enc")
        crypto.encrypt_file(src, enc, key=self.key)
        self.assertNotEqual(self._read(src), self._read(enc))

    def test_key_is_created_once_and_reused(self):
        crypto.ensure_key(self.key)
        first = self._read(self.key, "r")
        crypto.encrypt_file(self._write("a.bin", b"x" * 64),
                            os.path.join(self.dir, "a.enc"), key=self.key)
        self.assertEqual(self._read(self.key, "r"), first)
        self.assertEqual(len(first.strip()), 64)      # 32 bytes hex

    def test_key_file_is_owner_only(self):
        crypto.ensure_key(self.key)
        if os.name != "nt":
            self.assertEqual(os.stat(self.key).st_mode & 0o077, 0)

    def test_wrong_key_raises(self):
        src = self._write("plain.bin", b"secret" * 100)
        enc = os.path.join(self.dir, "plain.enc")
        crypto.encrypt_file(src, enc, key=self.key)
        other = os.path.join(self.dir, "other.key")
        with self.assertRaises(RuntimeError):
            crypto.decrypt_file(enc, os.path.join(self.dir, "x.out"), key=other)

    def test_truncated_ciphertext_raises(self):
        src = self._write("plain.bin", b"secret" * 500)
        enc = os.path.join(self.dir, "plain.enc")
        crypto.encrypt_file(src, enc, key=self.key)
        data = self._read(enc)
        with open(enc, "wb") as f:
            f.write(data[: len(data) // 2])
        with self.assertRaises(RuntimeError):
            crypto.decrypt_file(enc, os.path.join(self.dir, "x.out"), key=self.key)


if __name__ == "__main__":
    unittest.main()
