import { useEffect, useRef, useState } from "react";
import { Download, RefreshCw } from "lucide-react";
import { apiGet, apiPost } from "../api";
import { fmt } from "../portfolio";
import "../metadata.css";

const base = "/api/v1/findings/console/metadata";
const fields = { assigned_to: "Assignee", source_tool: "Source tool", asset_id: "Asset ID" };
type Field = keyof typeof fields;
type Rule = { name: string; fields: Field[]; max_age_days: number };
type Decision = "approved" | "rejected";
type Policy = {
  version: number;
  rule: Rule;
  snapshot: string;
  digest: string;
  author: string;
  created_at: string;
  status: "pending" | Decision;
  reviewer: string | null;
  reason: string | null;
  reviewed_at: string | null;
  baseline?: Baseline | null;
};
type Report = {
  total: number;
  complete: number;
  gaps: number;
  counts: Partial<Record<Field, number>> & { stale: number; invalid_date: number };
  examples: { id: string; missing: string[] }[];
  snapshot: string;
  as_of: string;
  rule: Rule;
};
type Baseline = Pick<Report, "total" | "complete" | "gaps" | "counts" | "as_of">;
type Handoff = {
  schema: "aldeci.handoff.v1";
  status: "ready" | "blocked" | "not_evaluated";
  reason: string;
  policy?: { version: number; proposal_digest: string };
  approved_snapshot?: string;
  current?: Baseline & { snapshot: string };
  change?: { gaps: number; total: number };
};
type Overview = {
  handoff?: Handoff;
  can_propose: boolean;
  can_review: boolean;
  actor: string | null;
  active: Policy | null;
  pending: Policy[];
  history: Policy[];
  report: Report | null;
};
const allFields = Object.keys(fields) as Field[];
const initialRule: Rule = { name: "Record completeness", fields: allFields, max_age_days: 30 };
const allowed = "Start with A-Z, a-z or 0-9. Spaces and . , : _ ( ) - also allowed. No links.";
const validText = (s: string, min: number, max: number) =>
  s.trim().length >= min &&
  s.length <= max &&
  /^[A-Za-z0-9][A-Za-z0-9 .,:_()-]*$/.test(s.trim()) &&
  !/www\./i.test(s);

function proposalBlock(data: Overview, report: Report) {
  if (report.total === 0) return "Add open records before submitting a proposal.";
  if (data.pending.length >= 25) return "Review pending proposals before adding another.";
  const preview = report.rule;
  const existing = [data.active, ...data.pending].find(
    (policy) =>
      policy &&
      policy.rule.name === preview.name &&
      policy.rule.max_age_days === preview.max_age_days &&
      policy.rule.fields.length === preview.fields.length &&
      policy.rule.fields.every((key) => preview.fields.includes(key)),
  );
  if (existing)
    return (
      "This rule is already " +
      (existing === data.active ? "active" : "pending") +
      " as v" +
      existing.version +
      "."
    );
  return null;
}

function ruleSummary(rule: Rule) {
  return (
    rule.fields.map((key) => fields[key]).join(", ") +
    " · Max age: " +
    fmt(rule.max_age_days) +
    (rule.max_age_days === 1 ? " day" : " days")
  );
}

function Timestamp({ value }: { value: string }) {
  return <time dateTime={value}>{new Date(value).toLocaleString()}</time>;
}

function exportReport(
  { total, complete, gaps, counts, examples, snapshot, as_of, rule }: Report,
  policy?: Policy,
) {
  const version = policy?.version;
  const data = {
    version,
    report_type: policy ? "active" : "preview",
    inputs_changed: policy ? policy.snapshot !== snapshot : undefined,
    approval_baseline: policy?.baseline ?? undefined,
    approved_snapshot: policy?.snapshot,
    rule,
    as_of,
    total,
    complete,
    gaps,
    counts,
    snapshot,
    examples: examples.slice(0, 10).map(({ id, missing }) => ({ id, missing })),
  };
  downloadJson(data, "aldeci-metadata-" + (version == null ? "preview" : "v" + version) + "-" + as_of.slice(0, 10));
}

function downloadJson(data: unknown, filename: string) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename + ".json";
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}

function HandoffSummary({ data }: { data: Overview }) {
  const { handoff, active, report } = data;
  if (!active) return null;
  if (!report || handoff?.schema !== "aldeci.handoff.v1" || handoff.policy?.version !== active.version ||
      !/^[0-9a-f]{64}$/.test(active.digest) || handoff.policy.proposal_digest !== active.digest ||
      handoff.approved_snapshot !== active.snapshot || handoff.current?.snapshot !== report.snapshot ||
      handoff.current?.total !== report.total || handoff.current?.gaps !== report.gaps ||
      handoff.current?.complete !== report.complete) {
    return <p role="alert">Handoff decision unavailable. Refresh to check the active policy.</p>;
  }
  const { change, status } = handoff;
  const ready = status === "ready" && report.total > 0 && report.gaps === 0;
  const blocked = status === "blocked";
  const title = ready ? "Ready for handoff" : blocked ? "Handoff blocked" : "Handoff not evaluated";
  return (
    <section className="al-surface mq-row mq-handoff" aria-label="Evidence handoff">
      <div>
        <h2 className={ready ? "mq-good" : "mq-warn"}>{title}</h2>
        <p>
          {ready
            ? "All " + fmt(report.total) + " open records meet the approved metadata checks."
            : blocked
              ? fmt(report.gaps) + " of " + fmt(report.total) + " open records need attention."
              : report.total ? "Approval evidence is missing." : "No open records to evaluate."}
          {change && (change.gaps === 0
            ? " Gap count unchanged since approval."
            : " Net change since approval: " + (change.gaps > 0 ? "+" : "") + fmt(change.gaps) + " records with gaps.")}
        </p>
        <small>Active policy v{active.version} only. This checks record quality, not whether an asset is secure.</small>
        <ProposalIdentifiers policy={active} />
      </div>
      <button className="al-control" onClick={() => downloadJson(handoff,
        "aldeci-handoff-v" + active.version + "-" + report.as_of.slice(0, 10))}>
        <Download aria-hidden size={15} /> Export handoff summary
      </button>
    </section>
  );
}

const gapLabels: Record<keyof Report["counts"], string> = {
  assigned_to: "Missing assignee",
  source_tool: "Missing source tool",
  asset_id: "Missing asset ID",
  stale: "Past maximum age",
  invalid_date: "Invalid last-seen date",
};

type GapFilter = "all" | keyof Report["counts"];
type RecordPage = {
  page: number;
  page_size: number;
  check: GapFilter;
  total: number;
  records: Report["examples"];
  snapshot: string;
};

// Read a single page on demand, keyed to the visible report. Do not add
// browsed identifiers to the ten-example JSON export or the approval history.
function GapRecords({ report }: { report: Report }) {
  const [open, setOpen] = useState(false);
  const [filter, setFilter] = useState<GapFilter>("all");
  const [page, setPage] = useState<RecordPage | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const last = page ? Math.ceil(page.total / page.page_size) : 0;
  const checks = [...report.rule.fields, "stale", "invalid_date"] as const;
  async function load(number: number, check: GapFilter) {
    setBusy(true);
    setError(null);
    setFilter(check);
    const { data, error: failure } = await apiPost<RecordPage>(base + "/records", {
      rule: report.rule,
      snapshot: report.snapshot,
      page: number,
      check,
    });
    setBusy(false);
    if (
      !data ||
      data.snapshot !== report.snapshot ||
      data.check !== check ||
      data.page !== number ||
      data.total !== (check === "all" ? report.gaps : report.counts[check]) ||
      !Array.isArray(data.records)
    ) {
      setPage(null);
      setError(failure || "The returned records did not match this report. Refresh and try again.");
      return;
    }
    setPage(data);
  }
  return (
    <div className="mq-records">
      <button
        type="button"
        className="al-link"
        aria-expanded={open}
        disabled={busy}
        onClick={() => {
          setOpen(!open);
          if (!open) void load(1, filter);
          else setPage(null);
        }}
      >
        {open ? "Hide records" : "Review records with gaps (" + fmt(report.gaps) + ")"}
      </button>
      {open && (
        <div className="mq-stack" aria-busy={busy}>
          <label>
            Filter by check
            <select
              className="al-control"
              value={filter}
              disabled={busy}
              onChange={(e) => void load(1, e.target.value as GapFilter)}
            >
              <option value="all">All gaps ({fmt(report.gaps)})</option>
              {checks.map((key) => (
                <option key={key} value={key} disabled={!report.counts[key]}>
                  {gapLabels[key]} ({fmt(report.counts[key] ?? 0)})
                </option>
              ))}
            </select>
          </label>
          {error && <p role="alert">{error}</p>}
          {busy && <p role="status">Loading records…</p>}
          {page && (
            <>
              <div className="mq-row">
                <p role="status">
                  Page {fmt(page.page)} of {fmt(last)} · {fmt(page.total)} records
                </p>
                <nav aria-label="Record pages">
                  <button
                    className="al-control"
                    disabled={busy || page.page === 1}
                    onClick={() => load(1, filter)}
                  >
                    First
                  </button>
                  <button
                    className="al-control"
                    disabled={busy || page.page === 1}
                    onClick={() => load(page.page - 1, filter)}
                  >
                    Previous
                  </button>
                  <button
                    className="al-control"
                    disabled={busy || page.page === last}
                    onClick={() => load(page.page + 1, filter)}
                  >
                    Next
                  </button>
                  <button
                    className="al-control"
                    disabled={busy || page.page === last}
                    onClick={() => load(last, filter)}
                  >
                    Last
                  </button>
                </nav>
              </div>
              {!busy && (
                <div className="mq-record-list" tabIndex={0} role="region" aria-label="Records with gaps">
                  <table aria-label="Records with gaps">
                    <thead>
                      <tr>
                        <th>Record ID</th>
                        <th>Gaps</th>
                      </tr>
                    </thead>
                    <tbody>
                      {page.records.map(({ id, missing }) => (
                        <tr key={id}>
                          <td>{id}</td>
                          <td>
                            {missing
                              .map((key) => gapLabels[key as keyof typeof gapLabels] ?? key)
                              .join(", ")}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              <small>
                Verify corrections in the source system. JSON exports include only the first ten examples.
              </small>
            </>
          )}
        </div>
      )}
    </div>
  );
}

function QualityReport({ report, policy }: { report: Report; policy?: Policy }) {
  const { total, complete, gaps, counts, rule } = report;
  const checks = [...rule.fields, "stale", "invalid_date"] as const;
  const baseline = policy?.baseline;
  return (
    <div className="mq-report">
      <div className="mq-row">
        <div>
          <h3>{rule.name}</h3>
          <p>{ruleSummary(rule)}</p>
        </div>
        <button className="al-control" onClick={() => exportReport(report, policy)}>
          <Download aria-hidden size={15} /> Export JSON
        </button>
      </div>
      {baseline && (
        <div className="mq-baseline">
          <h3>Compared with approval</h3>
          <p>
            At approval, {fmt(baseline.gaps)} of {fmt(baseline.total)} open records had gaps
            {" ("}
            {((100 * baseline.gaps) / baseline.total).toFixed(1)}%{"). "}
            {total ? (
              <>
                Today, {fmt(gaps)} of {fmt(total)} have gaps ({((100 * gaps) / total).toFixed(1)}%).
              </>
            ) : (
              "There are no open records to compare."
            )}
          </p>
          {policy?.snapshot !== report.snapshot && (
            <small>
              Inputs changed. A lower gap count does not necessarily mean records were corrected.
            </small>
          )}
        </div>
      )}
      {total === 0 ? (
        <p>No open records in this tenant. There is nothing to evaluate.</p>
      ) : (
        <>
          <dl className="mq-totals">
            <div>
              <dt>Open records</dt>
              <dd>{fmt(total)}</dd>
            </div>
            <div>
              <dt>Complete</dt>
              <dd className="mq-good">{fmt(complete)}</dd>
            </div>
            <div>
              <dt>With gaps</dt>
              <dd className={gaps ? "mq-warn" : undefined}>{fmt(gaps)}</dd>
            </div>
          </dl>
          <div>
            <h3>Gaps by check</h3>
            <p>A record can fail more than one check.</p>
            <dl className="mq-counts">
              {checks.map((key) => {
                const count = counts[key];
                return (
                  <div key={key}>
                    <dt>{gapLabels[key]}</dt>
                    <dd>
                      <span className="al-track" aria-hidden>
                        <i style={{ width: ((count ?? 0) * 100) / total + "%" }} />
                      </span>
                      {count == null ? "Unavailable" : fmt(count)}
                    </dd>
                  </div>
                );
              })}
            </dl>
          </div>
          {gaps > 0 && <GapRecords key={report.snapshot} report={report} />}
        </>
      )}
      <p>
        As of <Timestamp value={report.as_of} />
      </p>
    </div>
  );
}

type Actions = {
  busy: boolean;
  setBusy: (busy: boolean) => void;
  reload: (message?: string) => void;
};

// Keep an editable draft and each immutable proposal in separate preview contexts.
function usePreview({ setBusy, reload }: Actions) {
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState<string | null>(null);
  function clear() {
    setReport(null);
    setError(null);
  }
  async function preview(rule: Rule) {
    clear();
    setBusy(true);
    const result = await apiPost<Report>(base + "/preview", rule);
    setBusy(false);
    if (!result.data?.snapshot) {
      setError(result.error || "The server did not return a preview. Try again.");
      return;
    }
    setReport(result.data);
  }
  async function save(path: "/proposals" | "/review", body: unknown) {
    if (path === "/review") setError(null);
    setBusy(true);
    const result = await apiPost<Policy>(base + path, body);
    if (!result.data?.status) {
      setBusy(false);
      setError(result.error || "Could not confirm the change. Refresh before retrying.");
      return;
    }
    const { version, status } = result.data;
    reload("Version " + version + (status === "pending" ? " submitted for review." : " " + status + "."));
  }
  return { report, error, clear, preview, save };
}

function Draft({ data, actions, source }: { data: Overview; actions: Actions; source: Policy | null }) {
  const [draft, setDraft] = useState(source?.rule ?? data.active?.rule ?? initialRule);
  const { report, error, clear, preview, save } = usePreview(actions);
  const { busy } = actions;
  const validName = validText(draft.name, 3, 64);
  const validAge =
    Number.isInteger(draft.max_age_days) && draft.max_age_days >= 1 && draft.max_age_days <= 3650;
  const valid = validName && validAge && draft.fields.length > 0;
  const blocked = report && proposalBlock(data, report);
  function edit(change: Partial<Rule>) {
    clear();
    setDraft({ ...draft, ...change });
  }
  return (
    <div className="mq-grid">
      <section className="al-surface">
        <h2>Rule editor</h2>
        {source && (
          <p role="status">
            Copied v{source.version} to a draft. Preview it before submitting for a new review.
          </p>
        )}
        <form
          className="mq-stack"
          onSubmit={(event) => {
            event.preventDefault();
            if (!busy && valid) void preview({ ...draft, name: draft.name.trim() });
          }}
        >
          <label>
            Rule name
            <input
              className="al-control"
              required
              minLength={3}
              maxLength={64}
              value={draft.name}
              disabled={busy}
              aria-describedby="mq-name-help"
              aria-invalid={!validName}
              onChange={(e) => edit({ name: e.target.value })}
            />
          </label>
          <small id="mq-name-help" className={!validName ? "mq-warn" : undefined}>
            3 to 64 characters. {allowed}
          </small>
          <fieldset disabled={busy}>
            <legend>
              Required fields{" "}
              <span className={draft.fields.length ? undefined : "mq-warn"}>(select at least one)</span>
            </legend>
            <div className="al-tools">
              {allFields.map((key) => (
                <label className="mq-check" key={key}>
                  <input
                    type="checkbox"
                    checked={draft.fields.includes(key)}
                    onChange={(event) =>
                      edit({
                        fields: allFields.filter((f) =>
                          f === key ? event.target.checked : draft.fields.includes(f),
                        ),
                      })
                    }
                  />
                  {fields[key]}
                </label>
              ))}
            </div>
          </fieldset>
          <label>
            Maximum age (days)
            <input
              className="al-control"
              type="number"
              inputMode="numeric"
              required
              min={1}
              max={3650}
              value={Number.isNaN(draft.max_age_days) ? "" : draft.max_age_days}
              disabled={busy}
              aria-describedby="mq-age-help"
              aria-invalid={!validAge}
              onChange={(e) => edit({ max_age_days: e.target.valueAsNumber })}
            />
          </label>
          <small id="mq-age-help" className={!validAge ? "mq-warn" : undefined}>
            1 to 3,650 whole days since last seen (UTC).
          </small>
          <div className="al-tools">
            <button
              className={report ? "al-control" : "al-control al-primary"}
              type="submit"
              disabled={busy || !valid}
            >
              Preview rule
            </button>
            {report && (
              <button className="al-link" type="button" disabled={busy} onClick={clear}>
                {data.active ? "Show active report" : "Clear preview"}
              </button>
            )}
          </div>
          {(!data.can_propose || !data.actor) && (
            <p>
              {data.actor
                ? "You can preview rules but cannot submit proposals."
                : "A named account with permission is required to submit or review proposals."}
            </p>
          )}
          {!report && error && <p role="alert">{error}</p>}
        </form>
      </section>
      <section className="al-surface" aria-label="Quality report">
        <h2 aria-live="polite">
          {report
            ? "Draft preview"
            : data.active
              ? "Active report · v" + data.active.version
              : "No active policy"}
        </h2>
        {report ? (
          <>
            <QualityReport report={report} />
            {data.can_propose && data.actor && (
              <div className="mq-footer">
                <button
                  className="al-control al-primary"
                  disabled={busy || !!blocked}
                  onClick={() => save("/proposals", { rule: report.rule, snapshot: report.snapshot })}
                >
                  Submit proposal
                </button>
                <p>{blocked ?? "A different reviewer must approve the rule before it takes effect."}</p>
                {error && <p role="alert">{error}</p>}
              </div>
            )}
          </>
        ) : data.active ? (
          data.report ? (
            <QualityReport report={data.report} policy={data.active} />
          ) : (
            <p role="alert">The active policy report is unavailable. Refresh to try again.</p>
          )
        ) : (
          <div className="mq-stack">
            <p>
              Preview a rule to measure gaps without changing any records. An active report requires an
              approved policy.
            </p>
            <div className="mq-guide">
              <h3>How checks work</h3>
              <p>
                <b>Missing fields.</b> A required field is blank or has a placeholder such as “unknown”.
              </p>
              <p>
                <b>Past maximum age.</b> The last-seen date is older than the limit.
              </p>
              <p>
                <b>Invalid dates.</b> The last-seen date is missing, lacks a time zone or is more than five
                minutes in the future.
              </p>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}

function ProposalIdentifiers({ policy }: { policy: Policy }) {
  return (
    <details className="mq-identifiers">
      <summary>Proposal digest and data snapshot</summary>
      <p>For handoff verification, pin the proposal digest from review, not the data snapshot.</p>
      <dl>
        <dt>Proposal digest</dt>
        <dd><code aria-label="Proposal digest">{policy.digest}</code></dd>
        <dt>Data snapshot at submission</dt>
        <dd><code aria-label="Data snapshot at submission">{policy.snapshot}</code></dd>
      </dl>
    </details>
  );
}

function PolicyInfo({ policy }: { policy: Policy }) {
  return (
    <div>
      <h3>
        v{policy.version} · {policy.rule.name}
      </h3>
      <p>{ruleSummary(policy.rule)}</p>
      <p>
        Proposed by {policy.author} · <Timestamp value={policy.created_at} />
      </p>
      <ProposalIdentifiers policy={policy} />
    </div>
  );
}

function Proposal({ policy, data, actions }: { policy: Policy; data: Overview; actions: Actions }) {
  const { report, error, clear, preview, save } = usePreview(actions);
  const reviewAlert = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    // A pending decision disables its button. Restore only focus that was lost.
    if (report && error && document.activeElement === document.body) reviewAlert.current?.focus();
  }, [report, error]);
  const [reason, setReason] = useState("");
  const valid = validText(reason, 5, 200);
  const canReview = data.can_review && !!data.actor && data.actor !== policy.author;
  const superseded = data.active && data.active.version > policy.version;
  const stale = superseded || !report || report.snapshot !== policy.snapshot || !report.total;
  const { version, digest } = policy;
  function review(decision: Decision) {
    if (!canReview || !report || actions.busy || !valid || (decision === "approved" && stale)) return;
    void save("/review", { version, digest, decision, reason: reason.trim() });
  }
  return (
    <article className="mq-item">
      <div className="mq-row">
        <PolicyInfo policy={policy} />
        <button
          className="al-control"
          aria-expanded={!!report}
          aria-disabled={actions.busy}
          onClick={() => {
            // Native disabled blurs the button while its preview loads.
            if (actions.busy) return;
            if (report) clear();
            else void preview(policy.rule);
          }}
        >
          {report ? "Close preview" : "Preview proposal"} v{version}
        </button>
      </div>
      {report && (
        <div className="mq-review">
          <QualityReport report={report} />
          {stale && (
            <p className="mq-warn">
              {superseded
                ? "A newer version is already active."
                : "The records no longer match the submitted preview."}{" "}
              This version cannot be approved. A new proposal is required.
            </p>
          )}
          {canReview && (
            <div className="mq-stack">
              <label>
                Review reason
                <input
                  className="al-control"
                  value={reason}
                  required
                  minLength={5}
                  maxLength={200}
                  disabled={actions.busy}
                  aria-invalid={!!reason && !valid}
                  aria-describedby={"mq-reason-" + version}
                  onChange={(e) => setReason(e.target.value)}
                />
              </label>
              <small id={"mq-reason-" + version} className={reason && !valid ? "mq-warn" : undefined}>
                5 to 200 characters. {allowed}
              </small>
              <div className="al-tools">
                <button
                  className="al-control al-primary"
                  disabled={actions.busy || stale || !valid}
                  onClick={() => review("approved")}
                >
                  Approve v{version}
                </button>
                <button
                  className="al-control"
                  disabled={actions.busy || !valid}
                  onClick={() => review("rejected")}
                >
                  Reject v{version}
                </button>
              </div>
            </div>
          )}
        </div>
      )}
      {error && (
        <p ref={reviewAlert} role="alert" tabIndex={-1}>
          {error}
        </p>
      )}
    </article>
  );
}

export function MetadataScreen() {
  const [data, setData] = useState<Overview | null>(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const notice = useRef<HTMLDivElement>(null);
  const [revision, setRevision] = useState(0);
  const [source, setSource] = useState<Policy | null>(null);
  const [editId, setEditId] = useState(0);
  useEffect(() => {
    // A saved proposal or decision removes the control that triggered it.
    if (message && document.activeElement === document.body) notice.current?.focus();
  }, [message]);
  function reload(notice = "") {
    setSource(null);
    setBusy(true);
    setError(null);
    setData(null);
    setMessage(notice);
    setRevision((v) => v + 1);
  }
  useEffect(() => {
    let current = true;
    apiGet<Overview>(base).then((result) => {
      if (!current) return;
      setBusy(false);
      if (!result.data || !Array.isArray(result.data.pending) || !Array.isArray(result.data.history)) {
        setError(result.error || "Metadata quality is unavailable. Refresh to try again.");
        return;
      }
      setData(result.data);
    });
    return () => {
      current = false;
    };
  }, [revision]);

  const actions = { busy, setBusy, reload };
  const reviewFirst = data?.can_review && data.pending.some((p) => p.author !== data.actor);
  const draft = data && <Draft key={editId} data={data} actions={actions} source={source} />;
  return (
    <div className="mq">
      <div className="mq-row">
        <div ref={notice} role="status" tabIndex={-1}>
          {message && <span className="mq-good">{message} </span>}
          {busy
            ? data
              ? "Working…"
              : "Loading metadata quality…"
            : data &&
              (data.active
                ? "Active policy: v" + data.active.version + " · " + data.active.rule.name
                : data.can_propose && data.actor
                  ? "Preview a rule before submitting it for review."
                  : "Preview access")}
        </div>
        <button className="al-control" onClick={() => reload()} disabled={busy}>
          <RefreshCw aria-hidden size={15} /> Refresh
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
      {data && (
        <>
          <HandoffSummary data={data} />
          {!reviewFirst && draft}
          <section className="al-surface">
            <h2>Pending proposals ({data.pending.length})</h2>
            <p>
              {data.pending.length
                ? "Preview the submitted rule before review. Authors cannot review their own proposals."
                : "No proposals awaiting review."}
            </p>
            {data.pending.map((policy) => (
              <Proposal key={policy.version} policy={policy} actions={actions} data={data} />
            ))}
          </section>
          {reviewFirst && draft}
          <section className="al-surface">
            <h2>
              Policy history <small>Latest 20 decisions</small>
            </h2>
            {!data.history.length && <p>No decisions recorded.</p>}
            {data.history.map((policy) => (
              <article className="mq-item mq-history" key={policy.version}>
                <PolicyInfo policy={policy} />
                <div>
                  <h3 className={policy.status === "approved" ? "mq-good" : "mq-warn"}>
                    {policy.status === "approved"
                      ? "Approved"
                      : policy.status === "rejected"
                        ? "Rejected"
                        : "Pending"}
                  </h3>
                  {policy.reviewer && (
                    <p>
                      {policy.reviewer}{" "}
                      {policy.reviewed_at && (
                        <>
                          · <Timestamp value={policy.reviewed_at} />
                        </>
                      )}
                    </p>
                  )}
                  {policy.reason && <p>{policy.reason}</p>}
                  {data.can_propose && data.actor && policy.version !== data.active?.version && (
                    <button
                      className="al-link"
                      disabled={busy}
                      onClick={() => {
                        setSource(policy);
                        setEditId((i) => i + 1);
                        requestAnimationFrame(() =>
                          document.querySelector<HTMLInputElement>(".mq-grid input")?.focus(),
                        );
                      }}
                    >
                      Use v{policy.version} as draft
                    </button>
                  )}
                </div>
              </article>
            ))}
          </section>
        </>
      )}
    </div>
  );
}
