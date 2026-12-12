# ALDECI metadata quality

Open **Intelligence hub > Command centre** at `/console/overview`. Check
**Custom metadata rules** for the current decision and counts under the active
rule. The portfolio filter does not narrow this tenant-wide decision.
Choose **Metadata quality** to inspect the rule and any gaps, or go to
**Assurance centre > Metadata quality** at `/console/metadata`.

## Check ownership by asset

Choose **Asset register** from Command centre or visit
`/console/assets`. Enter part of an asset label in **Search assets**.
Select **Missing ownership** to keep assets with at least one unassigned
record. The register still counts **all** open records for those assets,
including assigned ones. Totals cover all matching pages.

Select a row to compare recorded owners and sources. Each list shows up
to ten entries. **No asset ID** groups records without a usable asset
label; it does not represent a single asset. The register reflects imported
open records only. Verify ownership against your authoritative inventory,
correct it there and refresh after the next import.

The read-only API is `GET /api/v1/findings/console/assets` with
`read:findings`. Use `q` for an asset label, `unassigned=true` for the
ownership filter, and `limit` and `offset` for paging.

## Trace incoming evidence

Under **Intelligence hub > Evidence map** at `/console/lineage`, select a
group to see the reporting tool, asset and owner labels supplied on open
records. The same view is available from **Command centre > Evidence
map**. It covers the whole
authenticated tenant, not just selected portfolio assets. This is a record of
who supplied what and where an assignment is missing, not a diagram of
network connections or a claim that an owner accepted responsibility.

Use **Unassigned only** to isolate records without a meaningful owner label.
Like the approval rule, the map treats blanks and the placeholders `unknown`,
`none`, `unassigned`, `null`, `n/a` and `-` as missing, ignoring case and
surrounding whitespace for all three labels.
Search for part of a tool, asset or owner label and press Enter. Counts apply
to all matching records, not just the current page. A group is an exact
combination of three trimmed labels. Empty fields stay unknown. The observation
time is the latest valid recorded time in that group, not a guarantee that
all records are current. Select **Refresh** after a source correction.

**Export selected group** downloads a local JSON summary with the labels,
count, latest observation and evaluation time. The file contains no row IDs
or individual findings, but asset and owner names can still be sensitive.
Keep it under site controls. It is not signed and is not a release decision.
**Review tenant rules** opens the independent metadata workflow. Filtering
the map never changes the scope of the policy or the handoff gate.

The authenticated, read-only API is `GET /api/v1/findings/console/lineage`
with `read:findings`. Optional query parameters: `q` (up to 120 characters),
`unassigned` (boolean), `limit` (1–100, default 25) and `offset` (group index,
starting at zero). Keep identifiers in trusted logs only, including access
logs that record search terms. An unavailable store is an error, not a
successful zero-count response.

## Accounts

Use site-managed identities with a stable unique user ID and the same tenant as
the inventory. For managed keys, an authorized administrator uses the existing
`POST /api/v1/auth/keys` operation for that tenant. Specify a distinct `user_id`,
`name`, `role`, `scopes` and site-approved `ttl_days` for each person. The tenant
comes from the administrator's credential, not a body or header override.
Check the returned organization before distribution. Deliver the one-time
value using the site's secret manager. Never use one shared identity or put a
credential in this repository, browser URL, report or ticket.

| Function | Suggested role | Explicit scopes |
| --- | --- | --- |
| Read and preview | viewer | `read:findings` |
| Propose | security_analyst | `read:findings`, `metadata:propose` |
| Decide | security_analyst | `read:findings`, `metadata:review` |

The metadata scopes are local to this workflow. They do not add a general
inventory-write scope. Existing named analysts with findings write rights
can propose; named administrators with read and write access can also review.
An operator token without a named user can read but cannot propose or review.
Two IDs are not proof of two humans: enforce individual identity, provisioning
controls and separation of duties through your organization's access process.
The console's persona selector affects navigation, not authorization.

## First record and handoff check

Use an authenticated, tenant-bound, named inventory writer authorized by
your site for `read:findings` and `write:findings`. This is a separate
inventory write, not part of metadata review. On a fresh tenant, submit
one **currently observed** operations record with
`POST /api/v1/security-findings/findings` and `Content-Type: application/json`.
Replace the example values with verified local facts. Both `org_id` and
`title` are required strings; use the credential's own organization.

```json
{
  "org_id": "example-tenant",
  "title": "Service catalog owner missing",
  "finding_type": "compliance-gap",
  "source_tool": "custom",
  "asset_id": "catalog-service-01",
  "severity": "informational"
}
```

Save the returned `id` and verify the tenant. A new record is open and
unassigned. The server sets `last_seen` to now; do not backload historical
data or resubmit to make a record look current. Within a tenant, repeating
the title, source tool and asset ID can update an unresolved record's
occurrence count and observation time instead of adding a row. Check
before retrying. For live assignments, use the site's authoritative workflow.

For a repeatable check, use **only a dedicated fixture in an isolated,
empty tenant** with a single writer, never a live customer record:

1. Create one fixture as above. Follow **First decision** below with
   `assigned_to` as the sole required field and a 30-day age limit. After
   independent approval, `GET /api/v1/findings/console/metadata/handoff`
   should show `blocked`, `current.total=1`, `complete=0`, `gaps=1` and
   `current.counts.assigned_to=1`.
2. Hold exclusive write access throughout. Check
   `GET /api/v1/security-findings/findings/{id}` for the expected tenant,
   fixture ID, open status and blank assignment. Only then send
   `PATCH /api/v1/security-findings/findings/{id}/status` with
   `{"status":"open","assigned_to":"catalog-team"}`. The status field is
   mandatory. There is no conditional update: a prior GET cannot prevent
   overwriting a concurrent change. Stop on any discrepancy or if another
   writer could act. Never reopen or close a record to change the counts.
3. Repeat both GETs. Verify the same open record now has the intended
   assignment and unchanged `last_seen`. Expect `ready`, `current.total=1`,
   `complete=1`, `gaps=0`, `current.counts.assigned_to=0`, `change.gaps=-1`
   and `inputs_changed=true` under the same approved policy.

## First decision

1. Start with approved local inventory. An empty tenant is not proof of
   completeness; it cannot activate a rule. This screen always evaluates
   **all open records in the authenticated tenant**, not a portfolio subset.
2. As author, choose one or more of assignee, source tool and asset ID.
   Enter a name and a whole number of days from 1 through 3,650. Preview.
   A blank or a placeholder such as `unknown` is missing. Last-seen dates
   with no time zone, a parsing error or over five minutes of future skew
   are invalid, not stale. A record is counted once in the total with gaps
   even if it contributes to several checks.
3. Submit the preview for review. The service recomputes it inside the write
   transaction. A different person opens the pending proposal, previews it,
   records a short reason without sensitive text and approves or rejects it.
   If inputs or age classification changed, reject and resubmit a fresh preview.
   The service limits each tenant to 25 pending versions and one active version.
4. As reader, refresh. Compare the current gap fraction with the approval
   baseline. Records can enter or leave scope; a falling count alone is not
   evidence that assignments were corrected. Return to the source of record
   to verify the change. Metadata quality shows the latest 20 review decisions.
5. To revisit a previous version choose **Use vN as draft**. This replaces
   the unsaved editor contents, not the active policy. Preview, submit and
   obtain a new approval. A rejection never displaces an active rule.

## Compare approved baselines

Choose **Assurance history** from Command centre or visit
**Assurance centre > Assurance history** at `/console/history`. Select
**Refresh** to fetch the latest counts. Under **Later version**, choose:

- **Current** to compare the live tenant report with the active approval.
- **An approved version** to compare its saved counts with the immediately
  preceding approval. Rejected proposals are skipped.

Read changes as later minus earlier. Compare **Open records** alongside
**With gaps**: fewer gaps can mean fewer records, not corrected assignments.
Changed required fields or maximum age make approvals **Not comparable**.
An empty current inventory is not an improvement. Neither case shows a
change or offers **Export comparison**. The aggregate JSON is not a handoff
decision.

The read-only API is `GET /api/v1/findings/console/metadata/history` with
`read:findings`. It returns newest approvals first (`limit` 1–50, default
20). No approvals means no baseline. An unavailable history is an error,
not an empty result.

## Work through the records

Choose **Review records with gaps** on a preview or active report. Filter
by a check and use the page controls to reach each matching record ID.
The list shows all gaps for each displayed record, even when filtering by
one check. Resolve the assignment or data issue in the authoritative system,
then refresh the local inventory. The list does not edit source records.

The read-only `POST /records` operation under the metadata base accepts
`rule`, `snapshot`, a one-based integer `page` and an optional `check`
(`all`, a selected field, `stale` or `invalid_date`). Each request rechecks
the tenant's report. It returns at most 25 IDs and gap labels, ordered by
ID, along with the matching total. A changed snapshot returns 409 instead
of mixing records from different evaluations. Refresh or preview again.
Each page reads the whole evaluation scope; measure large inventories before
rollout. Browsing pages does not expand the report export.

## Record handling

**Export handoff summary** contains the active decision, approved policy version,
timing, snapshot digests, counts and net change where available. There are no
example IDs, account IDs, rule names or review comments in this aggregate
format. The [handoff gate](HANDOFF.md) describes the decision contract and
offline pipeline interface. Only a nonempty set of open findings with zero
metadata gaps under an independently approved rule is ready. A preview is
not an approval. If the active policy is narrower than expected, pin the
approved proposal digest before accepting a handoff.

The authenticated base is `/api/v1/findings/console/metadata`. GET returns the
current state. POST `/preview` accepts a rule; POST `/proposals` accepts the rule
and preview snapshot. POST `/review` takes a version, proposal digest, decision
and reason. Use the console or the local OpenAPI schema for request models.
Conflicts return 409; do not blindly retry a decision. If the history cannot
be verified, suspend changes and investigate before restoring a known copy.

The separate **Export JSON** detail report contains rule details, timestamps, totals, checks, snapshot identifiers,
an approval baseline when applicable, and up to ten example IDs and gap labels.
Protect exports as internal data. Source descriptions and record payloads are
not exported. The event history is in the local findings database, alongside
the inventory. SHA-256 chaining detects accidental changes but does not prove
authenticity or protect against a privileged rewrite or truncation.

## Acceptance test

On a build host with the project Python environment active as `python`,
Node, access to an approved dependency mirror and Playwright Chromium
installed, run from `suite-ui/aldeci-ui-new`:

```sh
npm ci
npm run build
node e2e/metadata-local.mjs
```

This is a build-time test, not an installation step. It uses a new temporary
data root, local test identities and 10,000 disposable records. The runner
rejects nonlocal HTTP requests from the pages under test. This is not a
whole-host egress test. Do not load the test database on a customer host.
