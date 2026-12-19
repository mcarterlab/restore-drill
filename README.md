# restore-drill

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
  database, table by table and file by file.

Python 3.8+ (tested on 3.8, 3.10 and 3.12, and on Windows with 3.12), standard
library only. The one external dependency is the `openssl`
command-line tool, which ships with Git for Windows, macOS and every mainstream
Linux.

## Try it in one command

```sh
git clone https://github.com/<you>/restore-drill
cd restore-drill
python -m restore_drill.demo
```

No install, no database of your own, no network. The demo creates a synthetic
database and a dozen attachments in a temporary directory, snapshots them to two
destinations, drills both (**7/7 checks**), then breaks four things on purpose
and shows which check catches each. Every scenario is asserted — if a deliberate
fault ever starts passing, the demo exits non-zero.

## The seven checks

| # | Check | The question it answers |
|---|-------|-------------------------|
| 1 | archive digest matches the manifest | has the stored file changed since it was written? |
| 2 | decrypts and unpacks | is the key right and the container intact? |
| 3 | `integrity_check` is ok | does the engine accept the restored database? |
| 4 | table counts match the manifest | is every table the size it was promised to be? |
| 5 | content matches the snapshot's **own fingerprint** | does the archive reproduce exactly what it captured? |
| 6 | live database, compared to the snapshot | how far has reality moved since then? |
| 7 | files match their digests | did everything that travelled with the database survive? |

Checks 1–4 read the container. Checks 5 and 7 read the **data**, and 5 is the
one that cannot lie: the snapshot records an order-independent fingerprint of
its own contents when it is written (table names, column names, every row's
values, hashed in sorted order), and the drill proves the archive reproduces
that fingerprint exactly. Row insertion order and page layout do not affect it;
a single added, changed or lost row does.

Check 6 answers the other question — *is this snapshot still current?* — and it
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
DRILL-PASS snapshot=20261218-031500 checks=7/7 live=moved(tolerated)
  [PASS] live database compared to the snapshot (live moved: notes 1894->1902)
```

`exact` is right when the comparison target is supposed to be frozen — a restore
into a fresh environment, an acceptance test, a quiet database. Turning the
tolerance off never weakens check 5: the archive's fidelity is measured against
the manifest, not against a database that keeps changing.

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

`--key` defaults to `~/.restore-drill/key`, created on first use with owner-only
permissions. Set `RESTORE_DRILL_KEY` or pass `--key` to move it. **Keep the key
off the backup medium**: a copy of the key next to the archive defeats the
encryption.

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
SNAPSHOT-OK dest=/mnt/backup-a/restore-drill bytes=2481762 tables=6 rows=1894 files=49 kept=14 pruned=1
DRILL-PASS snapshot=20261218-031500 checks=7/7 live=identical
```

Add `--json` for the full report, which is what a wrapper should parse.

## Design notes worth knowing before you trust it

**Pruning is bounded and reported.** Old snapshots are removed down to `--keep`
and the number removed is printed. A backup job that prunes silently is a job
that can delete the only good copy.

**The manifest can say "this was deliberately removed."** The manifest is written
per snapshot and never rewritten, so a later verification compares against what
was true when the snapshot was taken rather than against the current tree.

**Encryption here is confidentiality, not authenticity.** AES-256-CBC has no MAC
over the ciphertext, so a flipped byte may decrypt without complaint. The
integrity gate is the archive digest in the manifest (check 1) — and the demo
shows exactly that: it flips one byte and the digest check fails. Note what that
does and does not buy you: it catches rot and accidents, but an attacker with
write access to the backup medium could rewrite the archive *and* its manifest
digest together. If the threat model includes that, keep a copy of the manifest
off the medium, or put `age`/`gpg` in front of the archive and keep the drill.

**A drill without a live source says so.** Run `verify` without `--live` and check
6 fails with "no live database given", and the verdict line carries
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

44 tests. The interesting ones are the failures: a flipped byte in the archive, a
row written after the snapshot (reported as movement, and failed under
`--live-mode exact`), an attachment edited in place, a destination on the source's
own disk, an archive member that tries to escape the restore directory, a manifest
whose content digest was edited, and a corrupt database that must fail a check
rather than raise.

## Layout

```
restore_drill/
  crypto.py     AES-256-CBC at rest through the openssl CLI; key handling
  snapshot.py   consistent copy, manifest, destinations, pruning
  verify.py     the drill: seven checks, restore, live comparison in two modes
  cli.py        snapshot / verify / run, config file, exit codes
  synth.py      synthetic database and files (demo + tests only)
  demo.py       the one-command proof, including four deliberate faults
tests/          40 tests, standard library unittest
```

## Licence

MIT. See `LICENSE`.
