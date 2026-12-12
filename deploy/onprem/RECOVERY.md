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
for the copy. Choose a new name for each snapshot. In the supplied Compose
layout the inventory and policy history share
`/app/data/security_findings_engine.db` inside the container on the
`aldeci-onprem_state` volume. The host path below is an example, not a
second database. The identity store is **not** in this file.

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

## Run a disposable restore drill

Use `drill` before a planned cutover and after transferring a snapshot to
independent storage. Supply at least one exact table name and expected row
count from an independent, approved record of the backup point. For example,
pause writers while recording the counts and taking the snapshot. Do not use
today's live counts for a historical backup. The names and counts here are
examples only; use the tables actually present in the selected database.
Count the entire table, not just a tenant or the open records in the console.

```sh
python3 sqlite_recovery.py drill /backups/run-001.db \
  --work-dir /rehearsal \
  --expect-rows security_findings 1250 \
  --expect-rows metadata_policy_events 3 \
  --json
```

Provide an existing private scratch directory with room for a database copy
and support for hard links. The drill runs the normal verified restore in a
new temporary subdirectory, then reopens the result read-only. It checks
declared foreign keys across the database and compares each requested
ordinary table's exact count, including zero if specified. Names are
case-sensitive. It removes the temporary copy on success and handled failures.
It does not open the live database, change the backup or restart the service.

Require exit code zero. With `--json`, success prints a receipt containing
`command`, `status`, the verified snapshot's `sha256` and `tables_checked`.
Retain it with the run time and approved expected counts in your operations
log. Failures go to standard error and may include table names and counts;
protect the logs. A mismatch is a reason to investigate, not to overwrite
the baseline. Counts cannot detect changed values that preserve row totals.
The drill does not test service startup, application logic or other databases.

## Restore to a retained file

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
