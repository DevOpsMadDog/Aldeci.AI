# ALDECI local SQLite recovery

Use this offline CLI for **one explicitly selected operational metadata database**.
It does not discover databases, schedule jobs, back up credentials, or recover
other services. It copies the whole selected database without filtering rows.
Do not select a file containing credentials or other data outside the approved
backup scope.

## Create and verify a snapshot

Run from the transferred on-premises directory (in a source checkout,
`cd deploy/onprem`) with Python 3.11+ and its standard SQLite module.
Use local paths visible to the operator, not container paths unless running
inside that container. Replace the example paths below. Prepare private output
directories on a local filesystem supporting hard links, with enough free space
for the copy. Choose a new name for each snapshot.

```sh
python3 sqlite_recovery.py backup /data/metadata.db /backups/run-001.db
python3 sqlite_recovery.py verify /backups/run-001.db
```

The source opens read-only. SQLite's online backup API includes committed WAL
changes, not uncommitted writes. Leave the source and its journal files together.
SQLite may require access to shared memory in the source directory. If writers
keep the backup from completing, pause them and retry with a fresh output name.
For consistency across multiple databases, quiesce all related writers first.

Retain both `run-001.db` and `run-001.db.sha256`. The latter is a lowercase hex
SHA-256 digest followed by a newline. Keep the pair private and inactive; copy
both to approved independent storage and verify again there. Verification
checks the digest and SQLite's `PRAGMA integrity_check`. This detects corruption
but does not authenticate the pair, encrypt data, or validate application logic.

## Rehearse a restore

Use a new, unused path in an isolated directory. The CLI will not replace a
database or reuse a path with leftover SQLite journals. It verifies the snapshot
and checks the staged copy before making the new file available.

```sh
python3 sqlite_recovery.py restore /backups/run-001.db /rehearsal/new.db
```

Check representative records and application compatibility in isolation.
For a real cutover, stop writers, retain the original database and journals
together for rollback, confirm ownership and permissions, and explicitly point
the service at the validated new file before restarting. The CLI does not
switch services or modify deployment configuration.

On a nonzero exit, do not use the output. A process or host interruption can
leave a temporary directory or an unmatched checksum. Preserve the originals,
investigate the failure and retry with a fresh destination. Never delete live
journals to force a restore.

From the repository root on the build host, run the synthetic recovery tests
without application dependencies:

```sh
python3 tests/test_onprem_recovery.py -v
```
