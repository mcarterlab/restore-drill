"""End-to-end demo on a throwaway database: pass, then fail on purpose.

This is the file to run first, because it answers the only question a stranger
has: "does this thing actually check anything?"

    python -m restore_drill.demo

It builds a synthetic SQLite database and a few attachment files in a temporary
directory, snapshots them to two destinations, and drills both. Then it breaks
three different things, one at a time, and shows which check catches each. Every
scenario is asserted: if a deliberate fault ever passes, the demo exits non-zero.

Nothing here touches a real database, a real key, or the network.
"""
import os
import shutil
import sys
import tempfile

from . import snapshot as snap
from . import verify as verify_mod
from .synth import add_row, make_db, make_files


def _banner(text):
    print("\n" + text)
    print("-" * len(text))


def _show(rep):
    print("  " + verify_mod.summary_line(rep))
    for name, ok, detail in rep["checks"]:
        print("    [%s] %s%s" % ("PASS" if ok else "FAIL", name,
                                 (" (%s)" % detail) if detail else ""))
    return rep


def _workspace(root, size=(6, 30)):
    """A synthetic database plus attachments, and a key, all inside `root`."""
    os.makedirs(root, exist_ok=True)
    db = make_db(os.path.join(root, "app.db"), rows=size)
    files = make_files(os.path.join(root, "attachments"), count=12)
    return db, files, os.path.join(root, "key")


def _fresh_snapshot(root):
    """Snapshot a clean workspace to two destinations; return (db, files, key, dests)."""
    db, files, key = _workspace(root)
    dests = [os.path.join(root, "copy-a"), os.path.join(root, "copy-b")]
    for d in dests:
        rep = snap.snapshot(db, d, files_dir=files, key=key, allow_same_device=True)
        if not rep["ok"]:
            raise SystemExit("demo snapshot failed: %s" % rep["error"])
    return db, files, key, dests


def run():
    failures = 0
    work = tempfile.mkdtemp(prefix="restore-drill-demo-")
    try:
        print("restore-drill demo - everything below happens in %s" % work)
        print("two destinations, one synthetic database, one deliberate fault at a time.")

        # ---------------- 1. the happy path ----------------
        _banner("1. A good snapshot: every check passes")
        db, files, key, dests = _fresh_snapshot(os.path.join(work, "good"))
        for d in dests:
            rep = _show(verify_mod.verify(d, live_db=db, live_files=files, key=key))
            failures += 0 if rep["ok"] else 1

        # ---------------- 2. a rotted byte ----------------
        _banner("2. One byte flipped inside the stored archive: the digest catches it")
        db, files, key, dests = _fresh_snapshot(os.path.join(work, "bitrot"))
        enc = os.path.join(verify_mod.latest_snapshot(dests[0]), snap.ARCHIVE)
        with open(enc, "r+b") as f:
            data = f.read()
            f.seek(len(data) // 2)
            f.write(bytes([data[len(data) // 2] ^ 0xFF]))
        rep = _show(verify_mod.verify(dests[0], live_db=db, live_files=files, key=key))
        failures += 0 if not rep["ok"] else 1

        # ---------------- 3. a valid snapshot the database has moved past ----------------
        _banner("3. A row written after the snapshot: drift is named, not guessed at")
        db, files, key, dests = _fresh_snapshot(os.path.join(work, "stale"))
        add_row(db, body="written after the snapshot was taken", owner_id=1)
        rep = _show(verify_mod.verify(dests[0], live_db=db, live_files=files, key=key))
        failures += 0 if (rep["ok"] and rep["live_moved"]) else 1
        print("    the archive reproduces exactly what it captured, so the default mode")
        print("    passes and reports the movement. Ask the same question strictly:")
        rep = _show(verify_mod.verify(dests[0], live_db=db, live_files=files, key=key,
                                      live_mode="exact"))
        failures += 0 if not rep["ok"] else 1

        # ---------------- 4. an attachment edited in place ----------------
        _banner("4. An attachment edited in place: the per-file digest catches it")
        db, files, key, dests = _fresh_snapshot(os.path.join(work, "files"))
        with open(os.path.join(files, "attachment-3.txt"), "w", encoding="utf-8") as f:
            f.write("edited after the snapshot\n")
        rep = _show(verify_mod.verify(dests[0], live_db=db, live_files=files, key=key))
        failures += 0 if not rep["ok"] else 1

        # ---------------- 5. a copy on the same disk ----------------
        _banner("5. A destination on the source's own disk: refused, not blessed")
        rep = snap.snapshot(db, os.path.join(work, "good", "copy-c"), files_dir=files, key=key)
        print("  " + snap.summary_line(rep))
        failures += 0 if not rep["ok"] else 1
    finally:
        shutil.rmtree(work, ignore_errors=True)

    print("\n%d/5 scenarios behaved as designed." % (5 - failures))
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(run())
