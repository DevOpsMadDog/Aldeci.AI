import { useContext, useEffect, useState } from "react";
import { ArrowUpRight, Boxes, ClipboardCheck, History, Workflow } from "lucide-react";
import { apiGet } from "./api";
import { fmt, Scope } from "./portfolio";

export const handoffPath = "/api/v1/findings/console/metadata/handoff";
type Metrics = { as_of: string; total: number; complete: number; gaps: number };
type Handoff = {
  schema: string;
  scope: string;
  status: string;
  reason: string;
  policy?: { version: number; proposal_digest: string };
  approved_snapshot?: string;
  approval_baseline?: Metrics;
  change?: { total: number; gaps: number };
  current?: Metrics & { snapshot: string };
};

function metrics(m?: Metrics): m is Metrics {
  return !!m && [m.total, m.complete, m.gaps].every(n => Number.isSafeInteger(n) && n >= 0)
    && m.total === m.complete + m.gaps && typeof m.as_of === "string" && Number.isFinite(Date.parse(m.as_of));
}

// Render a decision only when the aggregate receipt is internally consistent.
// Scope is fixed by the API. A portfolio selection must never narrow this panel.
function summarize(h: Handoff | null) {
  if (!h || h.schema !== "aldeci.handoff.v1" || h.scope !== "tenant_open_findings") return null;
  const { current, policy, status, reason, approval_baseline: baseline, change } = h;
  if (status === "not_evaluated") {
    if (reason === "no_approved_policy" && !policy && !current)
      return { title: "No approved policy", detail: "Preview a rule and request independent approval." };
    if (reason === "no_open_records" && metrics(current) && current.total === 0)
      return { title: "No open records", detail: "Handoff has not been evaluated." };
    if (reason === "approval_evidence_missing")
      return { title: "Approval evidence missing", detail: "Review the policy before handoff." };
    return null;
  }
  const digest = (v: unknown) => typeof v === "string" && /^[a-f0-9]{64}$/.test(v);
  if (!policy || !Number.isSafeInteger(policy.version) || policy.version < 1 ||
      !digest(policy.proposal_digest) || !digest(h.approved_snapshot) ||
      !metrics(current) || !digest(current.snapshot) || !current.total ||
      !metrics(baseline) || !baseline.total || !change ||
      current.gaps - baseline.gaps !== change.gaps || current.total - baseline.total !== change.total) return null;
  const ready = status === "ready" && reason === "all_records_complete" && current.gaps === 0;
  const blocked = status === "blocked" && reason === "metadata_gaps" && current.gaps > 0;
  if (!ready && !blocked) return null;
  return {
    title: ready ? "Ready for handoff" : "Handoff blocked",
    detail: "Policy v" + policy.version + " · " + fmt(current.total) + " open records",
    current,
    delta: change.gaps,
    status,
  };
}

export function TenantHandoff({ revision }: { revision: number }) {
  const { available, go } = useContext(Scope);
  const [result, setResult] = useState<ReturnType<typeof summarize> | undefined>();
  const [attempt, retry] = useState(0);
  useEffect(() => {
    let cancelled = false;
    setResult(undefined);
    apiGet<Handoff>(handoffPath).then(r => {
      if (!cancelled) setResult(r.state === "data" ? summarize(r.data) : null);
    });
    return () => { cancelled = true; };
  }, [revision, attempt]);
  const current = result?.current;
  const links = [
    { id: "metadata", Icon: ClipboardCheck, label: "Metadata quality" },
    { id: "history", Icon: History, label: "Assurance history" },
    { id: "lineage", Icon: Workflow, label: "Evidence map" },
    { id: "assets", Icon: Boxes, label: "Asset register" },
  ].filter(item => available.includes(item.id));
  return (
    <section className="al-surface al-rule-entry cc-entry" aria-labelledby="metadata-rules">
      <section aria-label="Tenant handoff" className="cc-handoff" aria-live="polite">
        <div>
          <h2 id="metadata-rules">Custom metadata rules</h2>
          <span>All open records in this tenant</span>
        </div>
        {result === undefined ? <p role="status">Checking handoff status…</p> :
          result === null ? (
            <div>
              <p role="alert">Handoff unavailable. No decision to display.</p>
              <button className="al-link" onClick={() => retry(n => n + 1)}>Retry handoff</button>
            </div>
          ) : (
            <>
              <div>
                <strong data-status={result.status}>{result.title}</strong>
                <span>{result.detail}</span>
              </div>
              {current ? (
                <>
                  <div className="cc-meter" aria-hidden>
                    <i style={{width: (current.complete / current.total) * 100 + "%"}} />
                  </div>
                  <dl>
                    <div><dt>Complete</dt><dd>{fmt(current.complete)}</dd></div>
                    <div><dt>With gaps</dt><dd>{fmt(current.gaps)}</dd></div>
                    <div><dt>Net gaps since approval</dt><dd>{result.delta > 0 ? "+" : ""}{fmt(result.delta)}</dd></div>
                  </dl>
                  <small>Metadata only · Checked <time dateTime={current.as_of}>{new Date(current.as_of).toLocaleString()}</time></small>
                </>
              ) : (
                <p>Check required fields and record age locally across all open records in this tenant.
                  Inspect gaps and export JSON evidence. A separate reviewer must approve each rule before it takes effect.</p>
              )}
            </>
          )}
      </section>
      <nav className="cc-shortcuts" aria-label="Review evidence">
        {links.map(({ id, Icon, label }) => (
          <button key={id} onClick={() => go(id)} aria-label={"Open " + label.toLowerCase()}>
            <Icon size={18} aria-hidden />{label}<ArrowUpRight size={16} aria-hidden />
          </button>
        ))}
      </nav>
    </section>
  );
}
