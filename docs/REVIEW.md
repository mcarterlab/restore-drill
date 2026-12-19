# Reviewing this repo

If you are here to find what is wrong with it: good. This file lists the claims the
tool makes, where each one is enforced, what would falsify it, and the soft spots we
already know about. Anything on that list is a conversation we want to have; anything
*not* on it is a finding.

Questions a reader tends to ask — why HMAC, why openssl, why not Litestream, what
`capture=proven` means — are answered in [FAQ.md](FAQ.md).

## Run it before reading it

```sh
git clone https://github.com/mcarterlab/restore-drill && cd restore-drill
python -m restore_drill.demo          # ~10 s, synthetic data only, no network
python -m unittest discover -s tests  # 74 tests, standard library unittest
```

Needs `openssl` on PATH (Git for Windows, macOS, every mainstream Linux). Nothing else.

## The claims, and where each one dies

| # | claim | enforced in | what would falsify it |
|---|-------|-------------|-----------------------|
| 0 | the manifest's digests are authenticated by a key that lives off the medium | `manifest.hmac`, HMAC-SHA256 over the manifest bytes; verify check 1 | a manifest whose digests were rewritten still passing |
| 1 | the snapshot is transactionally consistent, not a torn file grab | `snapshot.py` uses SQLite's online backup API against a read-only connection; `test_snapshot_is_readable_while_the_source_is_open` | an uncommitted row appearing in the copy, or a copy that fails `integrity_check` |
| 2 | the copy is verified before it is stored, and its measurements are recorded | `PRAGMA integrity_check` + per-table counts on the snapshot, written into the manifest | a manifest whose counts disagree with the archive |
| 3 | a destination on the source's own filesystem is refused by default | `same_device()`; `test_same_device_is_refused_by_default` | a snapshot landing beside its source without the explicit flag |
| 4 | snapshots are encrypted at rest | `crypto.py`, AES-256-CBC, PBKDF2 200k, random salt, key outside the archive | plaintext recoverable from the `.enc` without the key |
| 5 | a restore reproduces exactly what the snapshot captured | check 5 against `content_sha256`, recorded at snapshot time; `test_fingerprint*` (known-answer test) | a restore that passes while differing from the manifest's fingerprint |
| 6 | the live comparison is honest on a database taking writes | check 6 + `--live-mode drift\|exact`; four tests incl. the drift/exact pair | a drill that fails on an intact archive, or passes a stale one silently |
| 7 | every file that travels with the database is restored and matches | check 7, per-file sha256 vs the manifest and vs live | a missing or edited attachment passing |
| 8 | pruning is bounded and reported | `keep`, pruned count in every summary line; `test_prune_keeps_the_newest_n...` | a silent delete, or more than `keep` remaining |
| 9 | a scheduled run is visible without parsing output | exit codes 0/1/2/3, one line per destination, `--json` | a failure path that exits 0 |
| 10 | the README describes the code | `tests/test_docs.py` asserts flags both ways, test count, defaults, exit codes, sample log lines, version | any drift between doc and code |
| 11 | a corrupt archive fails a check instead of crashing the drill | fault injection: flipped byte, truncated ciphertext, undecodable restore | a traceback in place of a FAILED check |

## Soft spots — the ones we know about

1. **The manifest is authenticated, but only to the key holder.** `manifest.hmac` is
   HMAC-SHA256 under the backup key, so an attacker with write access to the medium
   cannot rewrite the archive's recorded digest and have it verify. It is symmetric:
   it proves nothing to a third party, and an attacker holding the key has the archives
   anyway. For public verifiability or an adversary who can reach the key, the answer is
   still external - a detached signature (`age`/`gpg`, `openssl dgst -sign`) with the
   public half published, or a copy of the manifest kept off the medium.
2. **`capture=proven` is a measurement of an instant, not a continuous property.** Live
   fingerprints are taken inside one read transaction on each side of the copy; equality
   on both sides pins the copy to a state live demonstrably had. If writers move the
   database between the second fingerprint and the manifest write, the record is one
   measurement stale — and it says `proven` about *that* instant, which is true.
3. **The content fingerprint is canonical, with a legacy path.** `canonical/1` tags and
   length-prefixes each value by SQLite type (reals as IEEE-754 bits), so no CPython
   release can move the digest; a known-answer test pins it. Manifests written in the
   earlier `repr` form still verify through their recorded `hash_format`, and one with no
   format at all is read as the older form rather than rehashed. A value type outside
   SQLite's five raises rather than being encoded by guesswork.
4. **The capture measurement costs two extra passes over the live database**, and on a
   rollback-journal database holds a shared lock for each pass. `--no-capture-check`
   exists for that reason and records `unmeasured`.
5. **Full snapshots only.** No incremental, no WAL shipping. Space and I/O scale with the
   database; retention is a count, not an age.
6. **It restores only in order to verify.** There is no "restore over the live file"
   command — deliberately, and it means a recovery is a manual copy plus a drill.
7. **Conservative dependency model.** `openssl` CLI rather than a Python crypto library:
   portable and dependency-rot-proof, at the price of a shell invocation per file and no
   authenticated encryption.
8. **Python 3.8 through 3.12 are tested** (CI: ubuntu 3.10, ubuntu 3.12, windows 3.12;
   3.8 verified locally and by a 3.8 CI leg on ubuntu-22.04). macOS is not in CI —
   LibreSSL is expected to work but is unproven here.

## Out of scope, please don't

Style preferences, type annotations, packaging extras (PyPI publishing, wheels per
platform), a plugin system, or support for other databases. Each is a decision, not an
omission.
