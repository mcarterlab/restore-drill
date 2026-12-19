"""The drill: restore a snapshot and prove two separate things about it.

A snapshot can fail in two different ways, and they need two different checks:

* the archive no longer reproduces what was captured when it was taken, or
* the archive is fine but the database has moved on since, so restoring it would
  lose whatever happened in between.

Checks 1-5 answer the first. Check 6 answers the second, and it is the one that
cannot be a plain equality test on a live system: a row written while the drill
runs makes the restored copy legitimately differ from live. So check 6 reports
the direction of the movement, and whether that is a failure depends on
`live_mode`:

    "drift"  (default)  live differs -> PASS, with the row-count movement named.
                        Right for a scheduled drill against a database in use.
    "exact"             live differs -> FAIL. Right when the comparison target is
                        supposed to be frozen (a restore into a fresh environment,
                        an acceptance test, a quiet database).

What makes "drift" honest rather than permissive is check 5: the snapshot records
a content fingerprint of itself when it is written, and the drill proves the
archive reproduces that fingerprint exactly. The archive's fidelity is never
weakened by this; only the *staleness* question becomes a report instead of a
failure.

1. the archive on disk still matches the digest the manifest recorded
2. it decrypts and unpacks
3. the database engine says the restored copy is sound
4. every table has the row count the manifest recorded
5. the restored content equals the fingerprint recorded when the snapshot was made
6. the live database is unchanged since then (or by how much it moved)
7. every file in the manifest is present with its recorded digest, and byte-identical
   to the live file when a live directory is given
"""
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile

from . import crypto
from .snapshot import (ARCHIVE, MANIFEST, MANIFEST_MAC, hash_for, logical_hash,
                       sha256_file, table_counts)

LIVE_MODES = ("drift", "exact")
DEFAULT_LIVE_MODE = "drift"

def _hash_file(path, fmt=None):
    """Fingerprint `path` with the format the manifest was written in."""
    conn = sqlite3.connect(path)
    try:
        return hash_for(conn, fmt)
    finally:
        conn.close()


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

def _movement(restored_counts, live_path):
    """A short description of how the live table sizes differ from the snapshot."""
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % os.path.abspath(live_path).replace("\\", "/"),
                               uri=True)
        try:
            live_counts = table_counts(conn)
        finally:
            conn.close()
    except (sqlite3.Error, UnicodeDecodeError, ValueError) as e:
        return "unreadable live database: %s" % _brief(e, 40)
    parts = []
    for name in sorted(set(restored_counts) | set(live_counts)):
        was = restored_counts.get(name, 0)
        now = live_counts.get(name, 0)
        if was != now:
            parts.append("%s %d->%d" % (name, was, now))
    if not parts:
        return "rows changed but counts held"
    return "live moved: " + ", ".join(parts[:3])

def verify(root, live_db=None, live_files=None, snapshot=None, key=None,
           scratch=None, live_mode=DEFAULT_LIVE_MODE, allow_unsigned=False):
    """Run the drill against one snapshot under `root`. Returns a report dict."""
    rep = {"ok": False, "snapshot": None, "checks": [], "passed": 0, "total": 0,
           "error": None, "live_compared": False, "live_moved": None,
           "live_mode": live_mode, "capture": "unmeasured",
           "hash_format": None}

    if live_mode not in LIVE_MODES:
        rep["error"] = "unknown live_mode %r (use one of %s)" % (
            live_mode, ", ".join(LIVE_MODES))
        return rep

    snap_dir = snapshot or latest_snapshot(root)
    if not snap_dir or not os.path.isdir(snap_dir):
        rep["error"] = "no snapshot found under %s" % root
        return rep
    rep["snapshot"] = snap_dir
    manifest_path = os.path.join(snap_dir, MANIFEST)
    if not os.path.isfile(manifest_path):
        rep["error"] = "snapshot has no manifest: %s" % manifest_path
        return rep
    with open(manifest_path, "rb") as f:
        manifest_bytes = f.read()
    man = json.loads(manifest_bytes.decode("utf-8"))
    # what the snapshot was able to prove about its own capture, recorded when it
    # was written; the drill reports it rather than re-deriving it
    rep["capture"] = (man.get("capture") or {}).get("verdict", "unmeasured")
    rep["hash_format"] = man.get("hash_format") or "repr/v1"

    work = tempfile.mkdtemp(prefix="drill-", dir=scratch)
    try:
        # 1 - the manifest is authenticated: its digests cannot be rewritten by whoever
        # can write the medium, because the tag needs a key that lives off it
        mac_path = os.path.join(snap_dir, MANIFEST_MAC)
        if not os.path.isfile(mac_path):
            rep["checks"].append(("manifest is authenticated",
                                  bool(allow_unsigned),
                                  "unsigned snapshot" + (" - allowed by flag"
                                                         if allow_unsigned else "")))
        else:
            try:
                with open(mac_path, encoding="ascii") as f:
                    recorded_mac = f.read().strip()
                got_mac = crypto.mac_bytes(manifest_bytes, key=key)
            except Exception as e:                      # noqa: BLE001
                rep["checks"].append(("manifest is authenticated", False, _brief(e, 60)))
            else:
                rep["checks"].append(("manifest is authenticated",
                                      got_mac == recorded_mac, got_mac[:16] + ".."))

        # 2 - the archive still matches what was recorded when it was written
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
            except (sqlite3.Error, UnicodeDecodeError, ValueError) as e:
                # the restore is untrusted data: a corrupt page can fail to decode,
                # not just fail an sqlite call. Any read failure is a failed check.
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

        # 5 - THE archive check: does the restore reproduce what was written?
        # Always valid, on a live system or a dead one, because the reference is
        # the fingerprint the snapshot took of itself.
        restored_hash = None
        if not restored:
            rep["checks"].append(("content matches the snapshot's own fingerprint",
                                  False, "no restore"))
        elif not man.get("content_sha256"):
            rep["checks"].append(("content matches the snapshot's own fingerprint",
                                  False, "manifest predates content digests - re-snapshot"))
        else:
            try:
                restored_hash = _hash_file(db_path, man.get("hash_format"))
            except (sqlite3.Error, UnicodeDecodeError, ValueError) as e:
                rep["checks"].append(("content matches the snapshot's own fingerprint",
                                      False, "unreadable: %s" % _brief(e, 60)))
            else:
                rep["checks"].append((
                    "content matches the snapshot's own fingerprint",
                    restored_hash == man["content_sha256"], restored_hash[:16] + ".."))

        # 6 - the staleness question, which a live database can answer honestly
        if not restored or restored_hash is None:
            rep["checks"].append(("live database compared to the snapshot",
                                  False, "no usable restore"))
        elif not live_db or not os.path.isfile(live_db):
            rep["checks"].append(("live database compared to the snapshot", False,
                                  "no live database given - run with --live"))
        else:
            try:
                live_hash = _hash_file(live_db, man.get("hash_format"))
            except (sqlite3.Error, UnicodeDecodeError, ValueError) as e:
                rep["checks"].append(("live database compared to the snapshot",
                                      False, "unreadable: %s" % _brief(e, 60)))
            else:
                rep["live_compared"] = True
                rep["live_moved"] = live_hash != restored_hash
                if not rep["live_moved"]:
                    rep["checks"].append(("live database compared to the snapshot",
                                          True, "identical"))
                else:
                    detail = _movement(counts, live_db)
                    ok = live_mode == "drift"
                    rep["checks"].append(("live database compared to the snapshot",
                                          ok, detail))

        # 7 - the files that travelled with the database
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
    """One verdict line. Names what was and was not compared, so it cannot mislead."""
    if rep["error"]:
        return "DRILL-FAIL %s" % rep["error"]
    snap_name = os.path.basename(rep["snapshot"] or "?")
    if not rep["live_compared"]:
        live = "live=uncompared"
    elif rep["live_moved"]:
        live = "live=moved"
    else:
        live = "live=identical"
    if rep["live_moved"] and rep["live_mode"] == "drift":
        live += "(tolerated)"
    return "DRILL-%s snapshot=%s checks=%d/%d %s capture=%s" % (
        "PASS" if rep["ok"] else "FAIL", snap_name, rep["passed"], rep["total"],
        live, rep.get("capture", "unmeasured"))
