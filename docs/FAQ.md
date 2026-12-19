# Questions this gets asked

Real ones, with the trade-off in the answer rather than a defence. If a question is missing
here, that is a gap worth reporting.

**Why HMAC and not a signature?**

Because the tag only has to convince the person holding the key, and HMAC needs no public-key
machinery, no certificate, and no new file format. The cost is real: a third party cannot
verify anything, and whoever holds the key can forge a tag — but whoever holds the key already
holds the archives, because the same key decrypts them. If you need to prove an archive to
someone who does not have the key, sign the manifest with `openssl dgst -sha256 -sign` and
publish the public half; the drill's check 1 is the only thing that has to change.

**Why the openssl CLI instead of a cryptography library?**

Because the requirement was a tool that still runs years from now on a machine nobody
maintains, and `openssl` is on Git for Windows, macOS and every mainstream Linux. A pinned
wheel or a system binding can rot; a binary that ships with the OS rarely does. The cost: a
process per file, no AEAD, and the integrity story has to be built outside the cipher — which
is why the manifest digest and its HMAC exist.

**Why not Litestream, restic, borg, or `sqlite3 .backup`?**

They solve different problems. Litestream ships WAL frames to keep a replica current; restic
and borg dedupe and encrypt an archive tree; `.backup` makes a copy. None of them answer *can
this copy stand in for the database?* — that question needs the live database, a restore, and
a comparison. Use them together if you like; the drill only cares that something produced an
archive it can restore.

**Why full snapshots instead of incremental?**

Incremental means tracking a base, and tracking a base means a daemon that can be wrong in
ways nobody notices until a restore. For the range this targets — megabytes to low gigabytes
— a full archive is small, simple, and independently restorable. The cost is linear growth in
bytes written and space used; `--keep` bounds it, and every summary line prints the archive
size so the growth is visible rather than theoretical.

**Why hash every row instead of comparing file bytes or pages?**

Page layout and file bytes differ between two copies of the same logical database — free
pages, vacuum state, page order — so a byte comparison produces false mismatches. The
fingerprint sorts rows and ignores layout, so it changes exactly when data changes. The cost
is a full table scan: it is the expensive check, which is why row counts run first as the
cheap one.

**Why not simply fail when the live database differs from the snapshot?**

Because on a database taking writes it always differs, sooner or later, and an alarm that
fires on normal operation is an alarm people learn to ignore. The archive's fidelity is judged
against the fingerprint the snapshot took of itself (check 6); the live comparison (check 7)
is a separate question with two modes — `drift` names the movement and passes, `exact` fails
on it. Nothing about the archive's correctness depends on which mode you pick.

**What does `capture=proven` actually prove?**

That the live database's content was identical before and after the copy, and that the copy
equals it — measured inside one read transaction on each side. It is a statement about a
measured instant, not a claim that the copy was atomic across a long window. If writers move
the database between the second fingerprint and the manifest write, the manifest is one
measurement stale and says so by describing that instant.

**Why refuse a destination on the same filesystem?**

Because two copies on one disk survive an accidental delete and nothing else — not a dead
controller, not theft, not ransomware walking mounted paths. The refusal is the tool saying
the thing the user may not have thought about. `--allow-same-device` exists for a demo or a
one-disk laptop, and the manifest records that the choice was made.

**What happens if the key is lost?**

Every archive is unreadable and every manifest tag is unverifiable — there is no recovery
path, by design. That is also why the key must not live on the medium beside the archives: it
is both the confidentiality boundary and the tamper-detection boundary now.

**Does it work with WAL databases?**

Yes. The snapshot uses SQLite's online backup API, which reads committed state, and the
capture fingerprints use a read transaction that blocks nothing in WAL mode. On a
rollback-journal database that read transaction holds a shared lock for the length of one
pass, which is why `--no-capture-check` exists.

**How do you know the tool itself is right?**

Fault injection rather than assertion: a flipped byte, a stale row, an edited attachment, a
same-device destination, a path-traversal archive member, an undecodable restore, a rewritten
manifest, a legacy-format manifest. A demo that breaks four things on purpose and asserts each
one is caught. A known-answer test that pins the fingerprint so an interpreter change cannot
silently move it. What is *not* claimed: no formal verification, no third-party audit, and no
production years behind it.

**Is this only for SQLite?**

Yes, deliberately. The interesting checks lean on SQLite's own guarantees — online backup
consistency, `integrity_check`, stable row semantics — and a version that pretended to work
for Postgres would be a different tool with different failure modes.

**Was this written by an AI?**

Yes: written by an AI agent at a human operator's direction, then handed to a frontier model
three times with the instruction to break it. Each round produced a real defect — comparing a
restore to a moving target, a `repr()`-dependent fingerprint, an unauthenticated manifest —
and each is fixed in a commit you can read. Judge the artifact on whether it runs and whether
its claims survive being tested; that is what the rest of this repo exists to make possible.
