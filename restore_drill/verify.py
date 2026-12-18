"""The drill: restore a snapshot into a throwaway directory and compare it.

Six checks, cheapest first, each answering a different question. The last two are
the ones that matter, because they are the only ones that read the DATA rather
than the container:

1. the archive on disk still matches the digest the manifest recorded
2. it decrypts and unpacks
3. the database engine says the restored copy is sound
4. every table has the row count the manifest recorded
5. the restored content fingerprint equals the LIVE database's - independent of
   the copy, so a snapshot that reproduces its own manifest but has lost rows is
   caught here
6. every file in the manifest is present in the restore with its recorded digest,
   and (when a live directory is given) is byte-identical to the live file

A drill that skips 5 and 6 proves the container. Only 5 and 6 prove the backup.
"""
import hashlib
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile

from . import crypto
from .snapshot import MANIFEST, ARCHIVE, sha256_file, table_counts


def logical_hash(db_path):
    """Order-independent fingerprint of every row in every table."""
    h = hashlib.sha256()
    conn = sqlite3.connect(db_path)
    try:
        names = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        for name in names:
            q = '"%s"' % name.replace('"', '""')
            cols = [r[1] for r in conn.execute("PRAGMA table_info(%s)" % q)]
            h.update(("T:%s|%s\n" % (name, ",".join(cols))).encode())
            rows = conn.execute("SELECT * FROM %s" % q).fetchall()
            for row in sorted(repr(r) for r in rows):
                h.update((row + "\n").encode())
    finally:
        conn.close()
    return h.hexdigest()


def _brief(value, limit=70):
    """One short line, whatever the engine handed back."""
    return " ".join(str(value).split())[:limit]


def latest_snapshot(root):
    """The newest snapshot directory under `root`, or None."""
    if not os.path.isdir(root):
        return None
    snaps = sorted(
        os.path.join(root, d) for d in os.listdir(root)
        if os.path.isdir(os.path.join(root, d)) and d[:8].isdigit())
    return snaps[-1] if snaps else None


def _safe_extract(tar, dest):
    """Refuse members that would land outside `dest`, then extract."""
    base = os.path.abspath(dest)
    for m in tar.getmembers():
        target = os.path.abspath(os.path.join(base, m.name))
        if not (target == base or target.startswith(base + os.sep)):
            raise ValueError("refusing archive member outside the restore dir: %s" % m.name)
        if m.issym() or m.islnk():
            raise ValueError("refusing link in archive: %s" % m.name)
    try:
        tar.extractall(dest, filter="data")      # 3.12+
    except TypeError:
        tar.extractall(dest)


def verify(root, live_db=None, live_files=None, snapshot=None, key=None,
           scratch=None):
    """Run the drill against one snapshot under `root`. Returns a report dict."""
    rep = {"ok": False, "snapshot": None, "checks": [], "passed": 0,
           "total": 0, "error": None, "live_compared": False}

    snap_dir = snapshot or latest_snapshot(root)
    if not snap_dir or not os.path.isdir(snap_dir):
        rep["error"] = "no snapshot found under %s" % root
        return rep
    rep["snapshot"] = snap_dir
    manifest_path = os.path.join(snap_dir, MANIFEST)
    if not os.path.isfile(manifest_path):
        rep["error"] = "snapshot has no manifest: %s" % manifest_path
        return rep
    with open(manifest_path, encoding="utf-8") as f:
        man = json.load(f)

    work = tempfile.mkdtemp(prefix="drill-", dir=scratch)
    try:
        # 1 - the archive still matches what was recorded when it was written
        enc = os.path.join(snap_dir, man.get("archive", ARCHIVE))
        if not os.path.isfile(enc):
            rep["checks"].append(("archive present", False, "missing: %s" % enc))
        else:
            got = sha256_file(enc)
            rep["checks"].append(("archive digest matches manifest",
                                  got == man.get("sha256"), got[:16] + ".."))

        # 2 - it opens
        db_path = os.path.join(work, "app.db")
        unpacked, unpack_detail = False, ""
        if os.path.isfile(enc):
            tar_path = os.path.join(work, "snapshot.tar.gz")
            try:
                crypto.decrypt_file(enc, tar_path, key=key)
                with tarfile.open(tar_path, "r:gz") as tar:
                    _safe_extract(tar, work)
                unpacked = os.path.isfile(db_path)
            except Exception as e:                  # noqa: BLE001
                unpack_detail = _brief(e, 90)
        rep["checks"].append(("decrypts and unpacks", unpacked, unpack_detail))

        restored = os.path.isfile(db_path)

        # 3 - the engine's own opinion of the restored copy
        integrity, counts = None, {}
        if restored:
            try:
                conn = sqlite3.connect(db_path)
                try:
                    integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
                    counts = table_counts(conn)
                finally:
                    conn.close()
            except sqlite3.DatabaseError as e:
                integrity = "error: %s" % _brief(e, 60)
        rep["checks"].append(("integrity_check is ok", integrity == "ok",
                              _brief(integrity)))

        # 4 - the manifest's row counts, counted again on the restore
        if restored:
            rep["checks"].append(("table counts match manifest",
                                  bool(counts) and counts == man.get("tables"),
                                  "%d tables" % len(counts)))
        else:
            rep["checks"].append(("table counts match manifest", False, "no restore"))

        # 5 - the real test: can this stand in for the live database?
        if not restored:
            rep["checks"].append(("content equals the live database", False, "no restore"))
        elif not live_db or not os.path.isfile(live_db):
            rep["checks"].append(("content equals the live database", False,
                                  "no live database given - run with --live"))
        else:
            try:
                live_hash = logical_hash(live_db)
                restored_hash = logical_hash(db_path)
            except sqlite3.DatabaseError as e:
                rep["checks"].append(("content equals the live database", False,
                                      "unreadable: %s" % _brief(e, 60)))
            else:
                rep["live_compared"] = True
                rep["checks"].append(("content equals the live database",
                                      live_hash == restored_hash,
                                      restored_hash[:16] + ".."))

        # 6 - the files that travelled with the database
        entries = man.get("files") or []
        if not restored:
            rep["checks"].append(("files match their digests", False, "no restore"))
        else:
            bad, compared = [], 0
            for entry in entries:
                got_path = os.path.join(work, "files", entry["path"].replace("/", os.sep))
                if not os.path.isfile(got_path):
                    bad.append("missing:" + entry["path"])
                    continue
                compared += 1
                if sha256_file(got_path) != entry["sha256"]:
                    bad.append("digest:" + entry["path"])
                    continue
                if live_files:
                    live_path = os.path.join(live_files, entry["path"].replace("/", os.sep))
                    if not os.path.isfile(live_path) or \
                            sha256_file(live_path) != entry["sha256"]:
                        bad.append("live:" + entry["path"])
            detail = "%d files" % compared
            if bad:
                detail = "%d bad: %s" % (len(bad), ", ".join(bad[:3]))
            rep["checks"].append(("files match their digests", not bad, detail))
    finally:
        shutil.rmtree(work, ignore_errors=True)

    rep["total"] = len(rep["checks"])
    rep["passed"] = sum(1 for c in rep["checks"] if c[1])
    rep["ok"] = rep["total"] > 0 and rep["passed"] == rep["total"]
    return rep


def summary_line(rep):
    """One verdict line. Names the rung, so a reader knows what was not run."""
    if rep["error"]:
        return "DRILL-FAIL %s" % rep["error"]
    snap_name = os.path.basename(rep["snapshot"] or "?")
    tail = "" if rep["live_compared"] else " live_compared=no"
    return "DRILL-%s snapshot=%s checks=%d/%d%s" % (
        "PASS" if rep["ok"] else "FAIL", snap_name, rep["passed"], rep["total"], tail)
