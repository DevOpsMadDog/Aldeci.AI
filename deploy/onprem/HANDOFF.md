# ALDECI metadata handoff gate

Use this check before handing a tenant's open records to a downstream team.
Only exit **0** permits the handoff. It means the current, nonempty set met
the approved [metadata requirements](METADATA.md) at evaluation time. It
does not certify security, ownership, remediation or inventory coverage.

## Connect a site job

1. Use your site's authenticated reader for the intended tenant, with
   `read:findings`, to make a fresh
   `GET /api/v1/findings/console/metadata/handoff`. Require a successful
   HTTP 200 response from the trusted service. Stop on transport errors,
   redirects, timeouts or any other status. Do not cache or log the body.
2. Feed just the response body to the gate's standard input, then close
   the stream. Do not pass a credential, full metadata export, desk response
   or HTTP headers. The gate uses Python 3.11+ standard library only. It
   makes no network requests and does not read the ALDECI database.
3. Run the downstream step only on success. Stop on missing output, a
   process failure or any unexpected result. Set a job timeout that covers
   both the reader and the gate.

From the verified offline kit's `onprem/` directory (or `deploy/onprem/`
in a source checkout), with the job's stdin connected to the response:

```sh
python3 -I -S handoff_gate.py --max-age-seconds 120 \
  --proposal-digest "${APPROVED_DIGEST:?set the approved proposal digest}"
```

The optional pin is the approved **proposal digest**, not a snapshot or
review event digest. In Metadata quality, expand **Proposal digest and data
snapshot** under the pending proposal. Check it again in Policy history after
approval. Use **Proposal digest**, not **Data snapshot at submission**.
Record all 64 lowercase hexadecimal characters in
site-controlled job configuration during approval, independently of the
incoming response. Update it through change control after a new approval.
Omit the entire option to accept whichever approved policy is currently
active. If using a shell pipeline, enable `pipefail` and require both
commands to succeed, even if the gate prints `ready`.

**Trust boundary:** this JSON is unsigned. A digest match is a consistency
check, not proof of provenance, tenant identity, review or freshness. An
arbitrary file can be fabricated, and a valid receipt can be replayed.
Keep the transfer inside a trusted job and fetch again for each handoff.

For operator sign-off, record `policy.version`, `policy.proposal_digest`
and `policy.reviewed_at` alongside the separate named approval record.
Compare `approved_snapshot` with `current.snapshot`. A snapshot hash can
change without a data edit: as time passes, an observation can cross the
policy's age limit and change from current to stale. A different hash alone
does not mean a rule failed. The gate checks current gaps and requires a
nonempty inventory. Do not infer a reviewer's identity or a signature from
the handoff JSON.

## Interpret the result

The gate writes one JSON line, for example
`{"status":"blocked","reason":"metadata_gaps"}`. It does not echo inputs.

| Exit | Status | Reason and action |
| --- | --- | --- |
| 0 | `ready` | `all_records_complete`: continue the metadata handoff. |
| 1 | `blocked` | `metadata_gaps`: review gaps, correct the source and refresh. |
| 2 | `not_evaluated` | `no_approved_policy`, `approval_evidence_missing` or `no_open_records`: check review history or inventory before retrying. |
| 3 | `invalid` | `stale_receipt` or `future_receipt`: check synchronized clocks and request a new response. |
| 3 | `invalid` | `proposal_mismatch`: verify the active approval against the job configuration. Never auto-update the pin. |
| 3 | `invalid` | `invalid_receipt` or `invalid_options`: check the response contract or invocation. Usage errors print help to stderr. |

The maximum age of `current.as_of` is 300 seconds by default, configurable
from 1 to 86,400 seconds. Future timestamps fail. This limit is separate
from the policy's record age in days. A response without an approved
policy has no evaluation timestamp and cannot pass.

The gate accepts one UTF-8 `aldeci.handoff.v1` object up to 16 KiB. It
checks exact fields, timestamps, counts, baseline deltas and snapshot
consistency. Duplicate keys and unsupported versions fail. A changed
snapshot alone does not block a handoff: records can change after review.
The gate cannot recompute snapshots from aggregates or verify the ledger.

## Offline smoke test

Run this check in the installed kit's `onprem/` directory. The example
uses synthetic input and should print `not_evaluated` with
`no_approved_policy` and exit 2. It requires no running server.

```sh
printf '%s\n' '{"schema":"aldeci.handoff.v1","scope":"tenant_open_findings","status":"not_evaluated","reason":"no_approved_policy"}' |
  python3 -I -S handoff_gate.py
```

## Source checkout only

The offline release tar does not include the `tests/` directory. To run the
full synthetic suite on a build host, run `python3 -I -S tests/test_handoff_gate.py`
from the repository root.
