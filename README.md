# restore-drill

[![tests](https://github.com/mcarterlab/restore-drill/actions/workflows/tests.yml/badge.svg)](https://github.com/mcarterlab/restore-drill/actions/workflows/tests.yml)

Snapshot a SQLite database into an encrypted archive, then **prove the archive
restores** — by restoring it and comparing the contents to the live database.

> A backup you have never restored is a hope, not a backup.

Most backup scripts answer "did the copy run?". This one answers "can this copy
stand in for the database?", and it treats those as different questions:

- the copy is taken through SQLite's **online backup API**, so it is a valid
  database even while the application is writing (a `cp` of an open `app.db` is
  how people get a file of the right size that will not open);
- the copy is **checked before it is stored** — `PRAGMA integrity_check` plus the
  row count of every table — and those numbers are recorded in a manifest;
- it is **encrypted at rest** (AES-256-CBC, PBKDF2 200k iterations, per-key salt)
  before it lands on the destination;
- it lands on **another device**, and a destination on the source's own
  filesystem is refused by default, because two copies on one disk survive an
  accidental delete and nothing else;
- a **drill restores it** into a throwaway directory and compares it to the live
  database, table by table and file by file;
- the capture is **measured, not assumed**: live fingerprints are taken in one read
  transaction on each side of the copy, so the manifest can say whether the copy is
  provably identical to a real state the live database had (`capture=proven`), or
  admit that writers were active and claim nothing.

![one real drill run: eight checks, all passing](docs/strip.svg)

*That strip is generated from a real run on synthetic data — the fixture is committed,
the renderer is in `tools/`, and a test fails if either stops matching. There is also a
rendered page of the same run: <https://mcarterlab.github.io/restore-drill/>.*

Python 3.8+ (CI: 3.8, 3.10, 3.12 and Windows 3.12), standard library only. The one external dependency is the `openssl`
command-line tool, which ships with Git for Windows, macOS and every mainstream
Linux.

## Try it in one command

```sh
git clone https://github.com/mcarterlab/restore-drill
cd restore-drill
python -m restore_drill.demo
```

No install, no database of your own, no network. The demo creates a synthetic
database and a dozen attachments in a temporary directory, snapshots them to two
destinations, drills both (**8/8 checks**), then breaks four things on purpose
and shows which check catches each. Every scenario is asserted — if a deliberate
fault ever starts passing, the demo exits non-zero.

## The eight checks

| # | Check | The question it answers |
|---|-------|-------------------------|
| 1 | **manifest is authenticated** | did the digests on this medium come from us, or from whoever can write it? |
| 2 | archive digest matches the manifest | has the stored file changed since it was written? |
| 3 | decrypts and unpacks | is the key right and the container intact? |
| 4 | `integrity_check` is ok | does the engine accept the restored database? |
| 5 | table counts match the manifest | is every table the size it was promised to be? |
| 6 | content matches the snapshot's **own fingerprint** | does the archive reproduce exactly what it captured? |
| 7 | live database, compared to the snapshot | how far has reality moved since then? |
| 8 | files match their digests | did everything that travelled with the database survive? |

Checks 1–5 read the container and its records. Checks 6 and 8 read the **data**, and
6 is the one that cannot lie: the snapshot records an order-independent fingerprint of
its own contents when it is written (table names, column names, every row's
values, hashed in sorted order), and the drill proves the archive reproduces
that fingerprint exactly. Row insertion order and page layout do not affect it;
a single added, changed or lost row does. The encoding is canonical — integers as
decimal, reals as their IEEE-754 bits, text as UTF-8, blobs as their bytes — so the
digest cannot be changed by a Python release; a known-answer test pins it, and manifests
written in the older `repr`-based format still verify through a recorded
`hash_format`.

Check 7 answers the other question — *is this snapshot still current?* — and it
is the one that cannot be a plain equality test on a database in use. `verify`
therefore has two modes:

```
--live-mode drift    (default)  live differs -> PASS, with the movement named
--live-mode exact               live differs -> FAIL
```

`drift` is right for a scheduled drill against a database taking writes, because
a row written while the drill runs makes the copy legitimately differ from live,
and paging someone at 3am for it teaches them to ignore the alarm. The movement
is reported, never hidden:

```
DRILL-PASS snapshot=20261218-031500 checks=8/8 live=moved(tolerated) capture=proven
  [PASS] live database compared to the snapshot (live moved: notes 1894->1902)
```

`exact` is right when the comparison target is supposed to be frozen — a restore
into a fresh environment, an acceptance test, a quiet database. Turning the
tolerance off never weakens check 6: the archive's fidelity is measured against
the manifest, not against a database that keeps changing.

## What the snapshot proves about its own moment

A copy is only worth as much as the claim attached to it, so the snapshot
measures its own capture instead of asserting one. Three fingerprints go into the
manifest: one of the copy, and one of the live database taken inside a single
read transaction immediately before and immediately after the copy. Together they
produce a verdict that says exactly how tight the claim is:

| verdict | what was measured, and what may be claimed |
|---------|--------------------------------------------|
| `proven` | live content was identical before **and** after the copy, and the copy equals it. The database did not move while it was being copied, and the archive is provably identical to the live database at that moment. |
| `pinned` | the copy equals the live state measured on one side of the copy. It is a real state the database had — but the window was not quiet, so nothing more is claimed. |
| `midflight` | the copy equals neither measurement. It is a consistent state from inside the window (SQLite guarantees that), but no measurement pins it. Nothing is claimed. |
| `unmeasured` | the check was skipped with `--no-capture-check`, or the live side could not be read. |

The rule the tool holds itself to: **no row in the manifest asserts something
that was not read.** If the capture could not be pinned, the manifest says so and
the verdict line carries `capture=midflight`, rather than a hopeful `proven`.

```
SNAPSHOT-OK dest=/mnt/backup-a/restore-drill bytes=832 tables=2 rows=25 files=4 kept=1 pruned=0 capture=proven
```

The cost is two extra passes over the live database per destination set, taken
inside one read transaction each. On a WAL database that blocks nothing; on a
rollback-journal database it holds a shared lock for the length of one pass, so a
busy writer may wait briefly. `--no-capture-check` turns it off and records
`capture=unmeasured` — the claim goes, the copy does not change.

## Use it on your own database

```sh
# one driver, several copies
restore-drill snapshot --db /srv/app/app.db \
                       --files /srv/app/attachments \
                       --dest /mnt/backup-a/restore-drill \
                       --dest /mnt/backup-b/restore-drill \
                       --key ~/.keys/restore.key --keep 14

# prove them
restore-drill verify --root /mnt/backup-a/restore-drill \
                     --root /mnt/backup-b/restore-drill \
                     --live /srv/app/app.db \
                     --live-files /srv/app/attachments \
                     --key ~/.keys/restore.key

# or do both, which is what a scheduled job should call
restore-drill run --config restore-drill.json
```

`--files` is optional: point it at the directory of attachments, blobs or
documents that belongs with the database and it travels inside the same archive,
gets the same digest treatment, and is restored and compared with the same drill.

The flags that are not in the examples:

| flag | what it is for |
|------|----------------|
| `--keep N` | snapshots kept per destination (default 20); the count pruned is always printed |
| `--snapshot DIR` | drill one specific snapshot instead of the newest one under `--root` |
| `--scratch DIR` | where the temporary copy and restore work happens (default: the system temp dir) |
| `--allow-same-device` | accept a destination on the source's own filesystem; recorded as a warning in the manifest |
| `--no-capture-check` | skip the fingerprints that pin the copy to a live state (`capture=unmeasured`) |
| `--allow-unsigned-manifests` | drill a snapshot written before manifests were authenticated (records the check as allowed, not as passed) |
| `--json` | print the full report instead of summary lines |

`--key` defaults to `~/.restore-drill/key`, created on first use with owner-only
permissions. Set `RESTORE_DRILL_KEY` or pass `--key` to move it. **Keep the key off
the backup medium** — it carries two jobs now: it is what makes the archive
unreadable, and it is what makes the manifest's digests unforgeable. A copy of it
beside the archive gives an attacker both.

An example config:

```json
{
  "db": "/srv/app/app.db",
  "files": "/srv/app/attachments",
  "destinations": ["/mnt/backup-a/restore-drill", "/mnt/backup-b/restore-drill"],
  "key": "/home/me/.keys/restore.key",
  "keep": 14
}
```

## Exit codes, because it belongs in a scheduler

| code | meaning |
|------|---------|
| 0 | everything asked for passed |
| 1 | a drill failed — a snapshot is damaged, incomplete, or out of date |
| 2 | bad usage or an unreadable config |
| 3 | a snapshot could not be written (destination missing, source missing, key trouble) |

A scheduled run is therefore visible without parsing its output:

```
0 3 * * *  restore-drill run --config /etc/restore-drill.json >> /var/log/restore-drill.log 2>&1
```

Each run prints one line per destination, so the log is readable a year later:

```
SNAPSHOT-OK dest=/mnt/backup-a/restore-drill bytes=2481762 tables=6 rows=1894 files=49 kept=14 pruned=1 capture=proven
DRILL-PASS snapshot=20261218-031500 checks=8/8 live=identical capture=proven
```

Add `--json` for the full report, which is what a wrapper should parse.

## Design notes worth knowing before you trust it

**Pruning is bounded and reported.** Old snapshots are removed down to `--keep`
and the number removed is printed. A backup job that prunes silently is a job
that can delete the only good copy.

**The manifest can say "this was deliberately removed."** The manifest is written
per snapshot and never rewritten, so a later verification compares against what
was true when the snapshot was taken rather than against the current tree.

**The ciphertext is not authenticated; the manifest is.** AES-256-CBC has no MAC
over the archive, so a flipped byte may decrypt without complaint — the archive digest
is what catches it, and the demo shows exactly that. That digest lives in the
manifest, and the manifest is HMAC-SHA256-signed with the backup key, which stays off
the medium. So rewriting the archive *and* its recorded digest no longer helps: the
tag will not match without the key. What this does not buy you: the tag is symmetric,
so it authenticates to the key holder, not to a third party; and an attacker who has
the key has the archives too.

**A drill without a live source says so.** Run `verify` without `--live` and check
7 fails with "no live database given", and the verdict line carries
`live=uncompared`. It never reports a pass it did not earn.

## What this does not do

- **Not off-site by itself.** It guarantees the copy on the destination you name;
  whether that destination is in another building is your call.
- **Not incremental.** Each snapshot is a full archive, so bytes written and space
  used scale with the database: megabytes to low gigabytes is comfortable, tens of
  gigabytes wants a longer interval and a look at `--keep`. The summary line always
  prints the archive size, so the growth is visible rather than theoretical.
- **Not a key manager.** The key file is created once with owner-only permissions
  and never leaves the machine unless you move it. Losing it loses every archive.
- **Not a schema differ.** Check 5 proves equality, not *what* changed; a failing
  drill names the check, not the row.
- **Single writer assumption on the source.** The online backup API is safe
  against concurrent writers; it is not a substitute for application-level
  consistency if your app writes multi-statement transactions you need intact.

## Tests

```sh
python -m unittest discover -s tests
```

74 tests. The interesting ones are the failures: a flipped byte in the archive, a
row written after the snapshot (reported as movement, and failed under
`--live-mode exact`), an attachment edited in place, a destination on the source's
own disk, an archive member that tries to escape the restore directory, a manifest
whose content digest was edited, and a corrupt database that must fail a check
rather than raise. The capture verdict has its own tests too: a quiet database
comes out `proven`, a copy taken inside a writing window comes out `midflight` and
claims nothing, and skipping the measurement comes out `unmeasured`.

## Layout

```
restore_drill/
  crypto.py     AES-256-CBC at rest through the openssl CLI; key handling
  snapshot.py   consistent copy, capture measurement, manifest, pruning
  verify.py     the drill: eight checks, restore, live comparison in two modes
  cli.py        snapshot / verify / run, config file, exit codes
  synth.py      synthetic database and files (demo + tests only)
  demo.py       the one-command proof, including four deliberate faults
tests/          74 tests, standard library unittest
```

## Reviewing this repo

`docs/FAQ.md` answers the questions this actually gets asked — why HMAC and not a
signature, why openssl and not a crypto library, why not Litestream, what `capture=proven`
does and does not prove — with the trade-off rather than a defence.

`docs/REVIEW.md` lists every claim, where it is enforced, what would falsify it, and the
soft spots we already know about — the manifest's trust model, the instant that
`capture=proven` covers, the `repr()`-based fingerprint, the two extra passes, and the
things deliberately out of scope. Read that before reading the code, then break it.

## Licence

MIT. See `LICENSE`.
