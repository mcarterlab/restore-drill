"""Snapshot a live SQLite database into an encrypted archive, with a manifest.

The properties this module exists to guarantee, in the order they matter:

- **The copy is consistent, not torn.** The snapshot goes through SQLite's online
  backup API, so it is a valid database even while the application is writing.
  Copying ``app.db`` with ``cp`` while it is open is how a database ends up as a
  backup that is the right size and unusable.
- **The copy is checked before it is stored.** ``PRAGMA integrity_check`` and the
  per-table row counts run against the snapshot itself and are recorded, so the
  drill later has something to compare against that was not read back out of the
  archive it is checking.
- **The destination is a different device.** By default a destination on the same
  filesystem as the source is refused: two copies on one disk survive an accidental
  delete and nothing else. ``allow_same_device`` exists for a demo or a one-disk
  laptop, and the fact is recorded in the manifest rather than quietly dropped.
- **Pruning is bounded and reported.** Old snapshots are removed down to ``keep`` and
  the count is returned; silent pruning is how a backup job eats its only good copy.
"""
import glob
import hashlib
import json
import os
import shutil
import sqlite3
import struct
import tarfile
import tempfile
import time

from . import crypto

SCHEMA_VERSION = 1
DEFAULT_KEEP = 20
ARCHIVE = "snapshot.tar.gz.enc"
MANIFEST = "manifest.json"
MANIFEST_MAC = "manifest.hmac"

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

def _quote(name):
    return '"%s"' % name.replace('"', '""')

def _lp(payload):
    """Length-prefix, so concatenation can never be misread as a different value."""
    return len(payload).to_bytes(8, "big") + payload


def _encode_value(value):
    """One SQLite value as bytes, with no dependence on repr() or the interpreter.

    SQLite hands back exactly five types. Each is tagged and length-prefixed:
    integers as decimal ASCII, reals as their IEEE-754 bits, text as UTF-8, blobs as
    their bytes, NULL as a tag alone. A float written with struct.pack cannot be
    reformatted by a future CPython, which is the point: a snapshot taken by 3.8 and
    drilled by 3.12 must produce the same digest.
    """
    if value is None:
        return b"\x00"
    if isinstance(value, bool):          # sqlite3 does not return bools; be explicit
        raise TypeError("unsupported column value: bool")
    if isinstance(value, int):
        return b"\x01" + _lp(str(value).encode("ascii"))
    if isinstance(value, float):
        return b"\x02" + struct.pack(">d", value)
    if isinstance(value, str):
        return b"\x03" + _lp(value.encode("utf-8"))
    if isinstance(value, (bytes, bytearray, memoryview)):
        return b"\x04" + _lp(bytes(value))
    raise TypeError("unsupported column value of type %r" % type(value).__name__)


HASH_FORMAT = "canonical/1"


def logical_hash_conn(conn):
    """Order-independent fingerprint of every row in every table, on `conn`.

    Table and column names, then every row's tagged values, sorted by their encoded
    bytes so insertion order and page layout cannot matter.
    """
    h = hashlib.sha256()
    h.update(b"restore-drill/" + HASH_FORMAT.encode("ascii") + b"\n")
    names = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    for name in names:
        q = _quote(name)
        cols = [r[1] for r in conn.execute("PRAGMA table_info(%s)" % q)]
        h.update(b"\x05" + _lp(name.encode("utf-8"))
                 + _lp(",".join(cols).encode("utf-8")))
        rows = conn.execute("SELECT * FROM %s" % q).fetchall()
        encoded = sorted(b"".join(_encode_value(v) for v in row) for row in rows)
        for row_bytes in encoded:
            h.update(_lp(row_bytes))
    return h.hexdigest()


def legacy_repr_hash_conn(conn):
    """The v1 fingerprint: repr() of each row. Kept only to verify old manifests."""
    h = hashlib.sha256()
    names = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    for name in names:
        q = _quote(name)
        cols = [r[1] for r in conn.execute("PRAGMA table_info(%s)" % q)]
        h.update(("T:%s|%s\n" % (name, ",".join(cols))).encode())
        rows = conn.execute("SELECT * FROM %s" % q).fetchall()
        for row in sorted(repr(r) for r in rows):
            h.update((row + "\n").encode())
    return h.hexdigest()


def hash_for(conn, fmt=None):
    """Pick the hasher a manifest asks for.

    Anything that is not a canonical format tag is read as the v1 repr form, because a
    manifest written before the format was recorded has a repr digest in it. Guessing
    "canonical" for a manifest that never said so would make an old snapshot compare
    equal only by luck.
    """
    canonical = bool(fmt) and str(fmt).startswith("canonical")
    return (logical_hash_conn if canonical else legacy_repr_hash_conn)(conn)


def logical_hash(db_path):
    """Order-independent fingerprint of every row in every table.

    Table names, column names and each row's values, hashed in sorted order, so it
    ignores insertion order and page layout and changes the moment a row is added,
    changed or lost. The snapshot records one for itself when it is written, so the
    drill can prove the archive reproduces exactly what it captured, and one on each
    side of the copy so the capture can be pinned to a measured live state.
    """
    conn = sqlite3.connect(db_path)
    try:
        return logical_hash_conn(conn)
    finally:
        conn.close()


def legacy_repr_hash(db_path):
    """The v1 fingerprint of a database file (see legacy_repr_hash_conn)."""
    conn = sqlite3.connect(db_path)
    try:
        return legacy_repr_hash_conn(conn)
    finally:
        conn.close()


def live_fingerprint(db_path):
    """Fingerprint of the live database inside one read transaction.

    The transaction is what makes the reading a measurement: every table is read
    from a single consistent view, so a writer committing mid-scan cannot produce a
    fingerprint of a state the database never had. On a WAL database readers do not
    block writers; on a rollback-journal database this holds a shared lock for the
    length of one pass, which is why `verify_capture` can be turned off.
    """
    uri = "file:%s?mode=ro" % os.path.abspath(db_path).replace("\\", "/")
    conn = sqlite3.connect(uri, uri=True, isolation_level=None)
    try:
        conn.execute("BEGIN")
        return logical_hash_conn(conn)
    finally:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        conn.close()

def capture_verdict(snap_hash, before, after):
    """How tightly the copy is pinned to a measured live state.

    proven     the live content was identical before AND after the copy, and the
               copy equals it: the database did not move while it was being copied
    pinned     the copy equals the live state measured on one side of the copy, so
               it is a real, measured live state - just not a quiet window
    midflight  the copy equals neither measurement: it is a consistent state from
               inside the window (SQLite guarantees that much), unpinned by measurement
    unmeasured the capture was not checked at all
    """
    if before is None or after is None:
        return "unmeasured"
    if snap_hash == before == after:
        return "proven"
    if snap_hash in (before, after):
        return "pinned"
    return "midflight"

def table_counts(conn):
    out = {}
    for (name,) in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
        out[name] = conn.execute(
            "SELECT count(*) FROM %s" % _quote(name)).fetchone()[0]
    return out

def device_of(path):
    """A stable identity for the filesystem holding `path` (the path need not exist)."""
    p = os.path.abspath(path)
    while not os.path.exists(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    if os.name == "nt":
        return os.path.splitdrive(p)[0].upper()
    try:
        return os.stat(p).st_dev
    except OSError:
        return None

def same_device(a, b):
    da, db = device_of(a), device_of(b)
    return da is not None and da == db

def _snapshot_name(dest_root):
    base = time.strftime("%Y%m%d-%H%M%S")
    name, n = base, 1
    while os.path.exists(os.path.join(dest_root, name)):
        n += 1
        name = "%s-%d" % (base, n)
    return name

def _list_files(files_dir):
    """Every regular file under `files_dir`, as [{path, sha256, bytes}]."""
    out = []
    if not files_dir:
        return out
    for root, _dirs, names in os.walk(files_dir):
        for name in sorted(names):
            p = os.path.join(root, name)
            if not os.path.isfile(p):
                continue
            out.append({"path": os.path.relpath(p, files_dir).replace("\\", "/"),
                        "sha256": sha256_file(p),
                        "bytes": os.path.getsize(p)})
    return out

def snapshot(db, dest_root, files_dir=None, keep=DEFAULT_KEEP, scratch=None,
             key=None, allow_same_device=False, verify_capture=True):
    """Write one encrypted snapshot into `dest_root`; return a report dict.

    The report is the machine-readable form of the printed line: ``ok``, ``dest``,
    ``bytes``, ``sha256``, ``tables``, ``files``, ``kept``, ``pruned``,
    ``manifest``, ``same_device`` and, on failure, ``error``.
    """
    rep = {"ok": False, "dest": dest_root, "error": None, "bytes": 0,
           "sha256": None, "tables": {}, "files": 0, "kept": 0, "pruned": 0,
           "manifest": None, "same_device": None, "capture": "unmeasured"}

    if not os.path.isfile(db):
        rep["error"] = "source database not found: %s" % db
        return rep
    if files_dir and not os.path.isdir(files_dir):
        rep["error"] = "files directory not found: %s" % files_dir
        return rep

    rep["same_device"] = same_device(db, dest_root)
    if rep["same_device"] and not allow_same_device:
        rep["error"] = ("destination is on the same filesystem as the source: %s; "
                        "two copies on one disk survive an accidental delete and "
                        "nothing else - use another device, or pass "
                        "--allow-same-device to accept that" % dest_root)
        return rep

    try:
        os.makedirs(dest_root, exist_ok=True)
    except OSError as e:
        rep["error"] = "destination not available: %s" % e
        return rep

    work = tempfile.mkdtemp(prefix="snapshot-", dir=scratch)
    try:
        snap_dir = os.path.join(dest_root, _snapshot_name(dest_root))
        os.makedirs(snap_dir, exist_ok=True)

        # --- fingerprint the live side BEFORE the copy, inside one read transaction ---
        live_before, live_after = None, None
        if verify_capture:
            try:
                live_before = live_fingerprint(db)
            except sqlite3.Error:
                live_before = None

        # --- consistent copy through the online backup API (read-only source) ---
        tmp_db = os.path.join(work, "app.db")
        uri = "file:%s?mode=ro" % os.path.abspath(db).replace("\\", "/")
        src = sqlite3.connect(uri, uri=True)
        try:
            dst = sqlite3.connect(tmp_db)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()

        # --- and the same measurement AFTER it ---
        if verify_capture:
            try:
                live_after = live_fingerprint(db)
            except sqlite3.Error:
                live_after = None

        # --- check the snapshot itself, don't just trust the copy call ---
        chk = sqlite3.connect(tmp_db)
        try:
            integrity = chk.execute("PRAGMA integrity_check").fetchone()[0]
            counts = table_counts(chk)
        finally:
            chk.close()
        if integrity != "ok":
            rep["error"] = "snapshot failed integrity_check: %s" % integrity
            shutil.rmtree(snap_dir, ignore_errors=True)
            return rep

        files = _list_files(files_dir)

        # --- archive, then encrypt into the destination ---
        tar_path = os.path.join(work, "snapshot.tar.gz")
        with tarfile.open(tar_path, "w:gz") as tar:
            tar.add(tmp_db, arcname="app.db")
            if files_dir:
                tar.add(files_dir, arcname="files")
        enc_path = os.path.join(snap_dir, ARCHIVE)
        crypto.encrypt_file(tar_path, enc_path, key=key)

        content_sha256 = logical_hash(tmp_db)
        verdict = capture_verdict(content_sha256, live_before, live_after)
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "source": os.path.basename(db),
            "archive": ARCHIVE,
            "cipher": "aes-256-cbc/pbkdf2-%d" % crypto.ITERATIONS,
            "bytes": os.path.getsize(enc_path),
            "sha256": sha256_file(enc_path),
            "integrity": integrity,
            "tables": counts,
            "content_sha256": content_sha256,
            "hash_format": HASH_FORMAT,
            "capture": {
                "verdict": verdict,
                "live_before_sha256": live_before,
                "live_after_sha256": live_after,
                "live_unchanged": (None if live_before is None or live_after is None
                                   else live_before == live_after),
                "equals_before": None if live_before is None else content_sha256 == live_before,
                "equals_after": None if live_after is None else content_sha256 == live_after,
            },
            "files": files,
            "same_device_warning": bool(rep["same_device"]),
        }
        manifest_path = os.path.join(snap_dir, MANIFEST)
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2, sort_keys=True)
        # authenticate the manifest itself, with the key that never lands on the
        # medium: without it, "the archive changed" is an assertion the medium's
        # writer can rewrite
        with open(os.path.join(snap_dir, MANIFEST_MAC), "w", encoding="ascii") as f:
            f.write(crypto.mac_file(manifest_path, key=key))

        # --- prune to `keep`, and report how many went ---
        snaps = sorted(d for d in glob.glob(os.path.join(dest_root, "*"))
                       if os.path.isdir(d) and os.path.basename(d)[:8].isdigit())
        doomed = snaps[:-keep] if keep > 0 else []
        for old in doomed:
            shutil.rmtree(old, ignore_errors=True)
            rep["pruned"] += 1

        rep.update(ok=True, bytes=manifest["bytes"], sha256=manifest["sha256"],
                   tables=counts, files=len(files),
                   kept=len(snaps) - rep["pruned"], manifest=manifest_path,
                   capture=verdict)
        return rep
    except Exception as e:                      # noqa: BLE001 - report, never raise
        rep["error"] = "%s: %s" % (type(e).__name__, e)
        return rep
    finally:
        shutil.rmtree(work, ignore_errors=True)

def summary_line(rep):
    """One line per destination, for a cron log or a terminal."""
    if not rep["ok"]:
        return "SNAPSHOT-FAIL dest=%s error=%s" % (rep["dest"], rep["error"])
    line = ("SNAPSHOT-OK dest=%s bytes=%d tables=%d rows=%d files=%d kept=%d pruned=%d"
            " capture=%s"
            % (rep["dest"], rep["bytes"], len(rep["tables"]),
               sum(rep["tables"].values()), rep["files"], rep["kept"], rep["pruned"],
               rep["capture"]))
    if rep["same_device"]:
        line += " warning=same-device"
    return line
