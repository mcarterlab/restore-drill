"""Capture one real drill on synthetic data into docs/demo/run.json.

Run this by hand when the output format changes, then re-render the page and the
strip (``tools/render_docs.py``). The fixture is deliberately frozen: it keeps the
committed artefacts byte-reproducible, so a stale screenshot is impossible — a
changed claim has to be re-captured and re-committed on purpose.
"""
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from restore_drill import snapshot as snap          # noqa: E402
from restore_drill import synth, verify as ver      # noqa: E402


def capture():
    work = tempfile.mkdtemp(prefix="capture-")
    try:
        db = synth.make_db(os.path.join(work, "app.db"), rows=(6, 30))
        files = synth.make_files(os.path.join(work, "attachments"), count=12)
        key = os.path.join(work, "key")
        dests = [os.path.join(work, "copy-a"), os.path.join(work, "copy-b")]
        reports = []
        for d in dests:
            rep = snap.snapshot(db, d, files_dir=files, key=key, allow_same_device=True)
            if not rep["ok"]:
                raise SystemExit("capture failed: %s" % rep["error"])
            reports.append(rep)
        drill = ver.verify(dests[0], live_db=db, live_files=files, key=key)
        manifest_path = reports[0]["manifest"]
        with open(manifest_path, encoding="utf-8") as f:
            manifest = json.load(f)
        return {
            "captured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "note": ("One real run of restore_drill on synthetic data - a generated SQLite "
                     "database and twelve attachment files. No real database was touched."),
            "manifest": {
                "tables": manifest["tables"],
                "bytes": manifest["bytes"],
                "sha256": manifest["sha256"],
                "content_sha256": manifest["content_sha256"],
                "hash_format": manifest["hash_format"],
                "capture": manifest["capture"],
                "files": len(manifest["files"]),
                "cipher": manifest["cipher"],
            },
            "summary": ver.summary_line(drill),
            "snapshot_line": snap.summary_line(reports[0]),
            "checks": [{"name": n, "passed": bool(ok), "detail": d}
                       for n, ok, d in drill["checks"]],
            "passed": drill["passed"],
            "total": drill["total"],
        }
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main():
    data = capture()
    out = os.path.join(ROOT, "docs", "runs", "latest.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.write("\n")
    print("captured %d/%d checks into %s" % (data["passed"], data["total"], out))


if __name__ == "__main__":
    main()
