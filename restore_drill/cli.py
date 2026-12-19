"""Command line: snapshot, verify, or both.

Exit codes are the interface, because this belongs in a scheduler:

    0  everything asked for passed
    1  a drill failed (a snapshot is damaged or out of date)
    2  bad usage or unreadable configuration
    3  a snapshot could not be written

Every command prints one line per destination or snapshot. ``--json`` prints the
full report instead, which is what a wrapper script should read.
"""
import argparse
import json
import os
import sys

from . import verify as verify_mod
from . import snapshot as snap

EXIT_OK, EXIT_DRILL, EXIT_USAGE, EXIT_SNAPSHOT = 0, 1, 2, 3

CONFIG_KEYS = ("db", "files", "destinations", "keep", "scratch", "key",
               "live", "live_files", "live_mode", "verify_capture")

cfg_holder = {}

def load_config(path):
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    if not isinstance(cfg, dict):
        raise ValueError("config must be a JSON object")
    unknown = sorted(set(cfg) - set(CONFIG_KEYS))
    if unknown:
        raise ValueError("unknown config key(s): %s" % ", ".join(unknown))
    return cfg


def _destinations(args):
    dests = args.dest or cfg_holder.get("destinations") or []
    return list(dests)

def cmd_snapshot(args):
    db = args.db or cfg_holder.get("db")
    if not db:
        print("error: --db is required (or \"db\" in the config)", file=sys.stderr)
        return EXIT_USAGE
    dests = _destinations(args)
    if not dests:
        print("error: at least one --dest is required", file=sys.stderr)
        return EXIT_USAGE
    files = args.files if args.files is not None else cfg_holder.get("files")
    keep = args.keep if args.keep is not None else cfg_holder.get("keep", snap.DEFAULT_KEEP)
    scratch = args.scratch or cfg_holder.get("scratch")
    key = args.key or cfg_holder.get("key")

    capture = bool(cfg_holder.get("verify_capture", True)) \
        and not getattr(args, "no_capture_check", False)
    reports = [snap.snapshot(db, d, files_dir=files, keep=keep, scratch=scratch,
                             key=key, allow_same_device=args.allow_same_device,
                             verify_capture=capture)
               for d in dests]
    _emit(reports, snap.summary_line, args)
    if not all(r["ok"] for r in reports):
        return EXIT_SNAPSHOT
    return EXIT_OK

def cmd_verify(args):
    roots = args.root or cfg_holder.get("destinations") or []
    if not roots:
        print("error: at least one --root is required", file=sys.stderr)
        return EXIT_USAGE
    live = args.live or cfg_holder.get("live") or cfg_holder.get("db")
    live_files = args.live_files or cfg_holder.get("live_files") or cfg_holder.get("files")
    key = args.key or cfg_holder.get("key")
    scratch = args.scratch or cfg_holder.get("scratch")
    mode = getattr(args, "live_mode", None) or cfg_holder.get("live_mode") \
        or verify_mod.DEFAULT_LIVE_MODE

    reports = [verify_mod.verify(r, live_db=live, live_files=live_files,
                                 snapshot=getattr(args, "snapshot", None),
                                 key=key, scratch=scratch, live_mode=mode,
                                 allow_unsigned=getattr(args, "allow_unsigned", False))
               for r in roots]
    _emit(reports, verify_mod.summary_line, args)
    if not all(r["ok"] for r in reports):
        return EXIT_DRILL
    return EXIT_OK

def cmd_run(args):
    """Snapshot to every destination, then drill every destination.

    The drill compares against the database that was just backed up, because that
    is the only comparison worth making on a scheduled run.
    """
    rc = cmd_snapshot(args)
    if rc != EXIT_OK:
        return rc
    args.root = _destinations(args)
    if not getattr(args, "live", None):
        args.live = args.db or cfg_holder.get("live") or cfg_holder.get("db")
    if not getattr(args, "live_files", None):
        args.live_files = getattr(args, "files", None) or cfg_holder.get("live_files") \
            or cfg_holder.get("files")
    return cmd_verify(args)

def _emit(reports, line_fn, args):
    if args.json:
        print(json.dumps(reports, indent=2, sort_keys=True))
        return
    for rep in reports:
        print(line_fn(rep))
        for name, ok, detail in rep.get("checks", []):
            print("  [%s] %s%s" % ("PASS" if ok else "FAIL", name,
                                   (" (%s)" % detail) if detail else ""))

def build_parser():
    p = argparse.ArgumentParser(
        prog="restore-drill",
        description="Back up a SQLite database, then prove the backup restores.")
    p.add_argument("--config", default=None,
                   help="JSON file of defaults (db, files, destinations, keep, key)")
    p.add_argument("--json", action="store_true", help="print the report as JSON")
    sub = p.add_subparsers(dest="command")

    def common(sp):
        sp.add_argument("--key", default=None, help="encryption key file")
        sp.add_argument("--scratch", default=None, help="temporary directory")
        sp.add_argument("--json", action="store_true", help=argparse.SUPPRESS)

    sp = sub.add_parser("snapshot", help="write an encrypted snapshot to each destination")
    sp.add_argument("--db", default=None, help="path to the SQLite database")
    sp.add_argument("--files", default=None,
                    help="optional directory of files to travel with the database")
    sp.add_argument("--dest", action="append", default=None,
                    help="destination root; repeat for each copy")
    sp.add_argument("--keep", type=int, default=None,
                    help="snapshots to keep per destination (default 20)")
    sp.add_argument("--allow-same-device", action="store_true",
                    help="accept a destination on the source's own filesystem")
    sp.add_argument("--no-capture-check", action="store_true",
                    help="skip the capture fingerprints. Use this if the database is a "
                         "rollback-journal file whose writers cannot wait: measuring "
                         "capture reads every table twice and holds a shared lock for "
                         "each pass. The manifest then records capture=unmeasured")
    common(sp)

    vp = sub.add_parser("verify", help="restore each snapshot and compare it to the live data")
    sp_common = {"root": dict(action="append", default=None,
                              help="snapshot root; repeat for each copy"),
                 "live": dict(default=None, help="live database to compare against"),
                 "live_files": dict(default=None, help="live files directory"),
                 "snapshot": dict(default=None, help="one specific snapshot directory"),
                 "live_mode": dict(default=None, choices=list(verify_mod.LIVE_MODES),
                                   help="drift (default) reports live movement; "
                                        "exact fails on it")}
    for name, kw in sp_common.items():
        vp.add_argument("--" + name.replace("_", "-"), dest=name, **kw)
    vp.add_argument("--allow-unsigned-manifests", dest="allow_unsigned",
                    action="store_true",
                    help="drill snapshots whose manifest has no manifest.hmac "
                         "(written before the manifest was authenticated)")
    common(vp)

    rp = sub.add_parser("run", help="snapshot, then drill, in one command")
    rp.add_argument("--db", default=None)
    rp.add_argument("--files", default=None)
    rp.add_argument("--dest", action="append", default=None)
    rp.add_argument("--keep", type=int, default=None)
    rp.add_argument("--allow-same-device", action="store_true")
    rp.add_argument("--no-capture-check", action="store_true",
                    help="skip the capture fingerprints (see: shared lock on "
                         "rollback-journal databases) - records capture=unmeasured")
    rp.add_argument("--live", default=None)
    rp.add_argument("--live-files", dest="live_files", default=None)
    rp.add_argument("--live-mode", dest="live_mode", default=None,
                    choices=list(verify_mod.LIVE_MODES))
    rp.add_argument("--allow-unsigned-manifests", dest="allow_unsigned",
                    action="store_true",
                    help="drill snapshots written before manifests were authenticated")
    common(rp)
    return p

def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # a top-level --json has to survive subparser parsing
    wants_json = "--json" in argv
    parser = build_parser()
    args = parser.parse_args(argv)
    if wants_json:
        args.json = True
    if not args.command:
        parser.print_help()
        return EXIT_USAGE

    cfg_holder.clear()
    if args.config:
        if not os.path.isfile(args.config):
            print("error: config not found: %s" % args.config, file=sys.stderr)
            return EXIT_USAGE
        try:
            cfg_holder.update(load_config(args.config))
        except (ValueError, OSError) as e:
            print("error: %s" % e, file=sys.stderr)
            return EXIT_USAGE

    return {"snapshot": cmd_snapshot, "verify": cmd_verify, "run": cmd_run}[args.command](args)

if __name__ == "__main__":
    raise SystemExit(main())
