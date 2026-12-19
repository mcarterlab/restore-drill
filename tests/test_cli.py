"""The command line contract: one line per target, exit codes a scheduler can read."""
import contextlib
import io
import json
import os
import tempfile
import unittest

from restore_drill import cli
from tests import fixture


def run_cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = cli.main(list(argv))
    return rc, out.getvalue(), err.getvalue()


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.db = fixture.make_db(os.path.join(self.dir, "app.db"), users=4, notes=9)
        self.files = fixture.make_files(os.path.join(self.dir, "files"))
        self.key = os.path.join(self.dir, "key")
        self.d1 = os.path.join(self.dir, "dest-a")
        self.d2 = os.path.join(self.dir, "dest-b")

    def tearDown(self):
        self.tmp.cleanup()

    def _snapshot(self, *extra):
        return run_cli("snapshot", "--db", self.db, "--files", self.files,
                       "--dest", self.d1, "--dest", self.d2, "--key", self.key,
                       "--allow-same-device", *extra)

    def test_snapshot_then_verify_returns_zero(self):
        rc, out, _ = self._snapshot()
        self.assertEqual(rc, 0)
        self.assertEqual(out.count("SNAPSHOT-OK"), 2)
        rc, out, _ = run_cli("verify", "--root", self.d1, "--root", self.d2,
                             "--live", self.db, "--live-files", self.files,
                             "--key", self.key)
        self.assertEqual(rc, 0)
        self.assertIn("checks=7/7", out)

    def test_capture_check_can_be_switched_off_from_the_command_line(self):
        rc, out, _ = self._snapshot("--no-capture-check")
        self.assertEqual(rc, 0)
        self.assertIn("capture=unmeasured", out)

    def test_verify_returns_one_when_a_snapshot_is_damaged(self):
        self._snapshot()
        snap_dir = os.path.join(self.d1, sorted(os.listdir(self.d1))[0])
        enc = os.path.join(snap_dir, "snapshot.tar.gz.enc")
        with open(enc, "r+b") as f:
            data = f.read()
            f.seek(0)
            f.write(bytes([data[0] ^ 0xFF]))
        rc, out, _ = run_cli("verify", "--root", self.d1, "--live", self.db,
                             "--key", self.key)
        self.assertEqual(rc, 1)
        self.assertIn("DRILL-FAIL", out)
        self.assertIn("[FAIL] archive digest matches manifest", out)

    def test_snapshot_returns_three_when_a_destination_is_unusable(self):
        blocker = os.path.join(self.dir, "blocker")
        with open(blocker, "w") as f:
            f.write("not a directory")
        rc, out, _ = run_cli("snapshot", "--db", self.db, "--dest",
                             os.path.join(blocker, "dest"), "--key", self.key,
                             "--allow-same-device")
        self.assertEqual(rc, 3)
        self.assertIn("SNAPSHOT-FAIL", out)

    def test_same_device_refusal_exits_non_zero(self):
        rc, out, _ = run_cli("snapshot", "--db", self.db, "--dest", self.d1,
                             "--key", self.key)
        self.assertEqual(rc, 3)
        self.assertIn("same filesystem", out)

    def test_missing_db_flag_is_a_usage_error(self):
        rc, _, err = run_cli("snapshot", "--dest", self.d1)
        self.assertEqual(rc, 2)
        self.assertIn("--db is required", err)

    def test_no_command_prints_help_and_exits_two(self):
        rc, out, _ = run_cli()
        self.assertEqual(rc, 2)
        self.assertIn("usage: restore-drill", out)

    def test_json_flag_emits_a_report(self):
        rc, out, _ = self._snapshot("--json")
        self.assertEqual(rc, 0)
        payload = json.loads(out[out.index("["):])
        self.assertEqual(len(reports := payload), 2)
        self.assertTrue(all(r["ok"] for r in reports))
        self.assertEqual(reports[0]["tables"], {"users": 4, "notes": 9})

    def test_config_file_supplies_the_defaults(self):
        cfg = os.path.join(self.dir, "restore-drill.json")
        with open(cfg, "w", encoding="utf-8") as f:
            json.dump({"db": self.db, "files": self.files, "key": self.key,
                       "destinations": [self.d1, self.d2], "keep": 3}, f)
        rc, out, _ = run_cli("--config", cfg, "snapshot", "--allow-same-device")
        self.assertEqual(rc, 0)
        self.assertEqual(out.count("SNAPSHOT-OK"), 2)
        rc, out, _ = run_cli("--config", cfg, "verify")
        self.assertEqual(rc, 0)
        self.assertIn("checks=7/7", out)

    def test_config_with_an_unknown_key_is_rejected(self):
        cfg = os.path.join(self.dir, "bad.json")
        with open(cfg, "w", encoding="utf-8") as f:
            json.dump({"db": self.db, "snapshots": [self.d1]}, f)
        rc, _, err = run_cli("--config", cfg, "snapshot")
        self.assertEqual(rc, 2)
        self.assertIn("unknown config key", err)

    def test_run_does_both_and_returns_zero(self):
        rc, out, _ = run_cli("run", "--db", self.db, "--files", self.files,
                             "--dest", self.d1, "--dest", self.d2,
                             "--key", self.key, "--allow-same-device")
        self.assertEqual(rc, 0)
        self.assertEqual(out.count("SNAPSHOT-OK"), 2)
        self.assertEqual(out.count("DRILL-PASS"), 2)

    def test_verify_tolerates_movement_by_default_and_fails_on_it_when_asked(self):
        rc, _, _ = run_cli("run", "--db", self.db, "--dest", self.d1,
                           "--key", self.key, "--allow-same-device")
        self.assertEqual(rc, 0)
        fixture.add_row(self.db, body="this row is not in the backup", owner_id=1)
        rc, out, _ = run_cli("verify", "--root", self.d1, "--live", self.db,
                             "--key", self.key)
        self.assertEqual(rc, 0)
        self.assertIn("live=moved(tolerated)", out)
        rc, out, _ = run_cli("verify", "--root", self.d1, "--live", self.db,
                             "--key", self.key, "--live-mode", "exact")
        self.assertEqual(rc, 1)
        self.assertIn("live database compared to the snapshot", out)


if __name__ == "__main__":
    unittest.main()
