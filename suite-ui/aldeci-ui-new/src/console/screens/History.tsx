import { useContext, useEffect, useState } from "react";
import { ArrowRight, Download, RefreshCw } from "lucide-react";
import { apiGet } from "../api";
import { Scope, fmt } from "../portfolio";
import "../history.css";

const limit = 20;
const endpoint = "/api/v1/findings/console/metadata/history?limit=" + limit;
const fields = { assigned_to: "Assignee", source_tool: "Source tool", asset_id: "Asset ID" };
type Field = keyof typeof fields;
type Check = Field | "stale" | "invalid_date";
const labels: Record<Check, string> = {
  assigned_to: "Missing assignee",
  source_tool: "Missing source tool",
  asset_id: "Missing asset ID",
  stale: "Past maximum age",
  invalid_date: "Invalid last-seen date",
};
const totals = { total: "Open records", complete: "Complete", gaps: "With gaps" };
type Rule = { name: string; fields: Field[]; max_age_days: number };
type Counts = Record<keyof typeof totals, number> & { counts: Record<Check, number> };
type Metrics = Counts & { as_of: string };
type Comparison = {
  from_version: number;
  reason: "comparable" | "rule_changed" | "no_open_records";
  change: Counts | null;
};
type Approval = {
  version: number;
  reviewed_at: string;
  rule: Rule;
  baseline: Metrics;
  comparison: Comparison | null;
};
type History = {
  schema: "aldeci.metadata.history.v1";
  scope: "tenant_open_findings";
  total_approvals: number;
  approvals: Approval[];
  current: { version: number; report: Metrics; comparison: Comparison } | null;
};
type Point = {
  version: number;
  reviewed_at: string | null;
  rule: Rule;
  metrics: Metrics;
  comparison: Comparison | null;
};

const checks = (rule: Rule): Check[] => [...rule.fields, "stale", "invalid_date"];
const count = (n: number) => Number.isSafeInteger(n) && n >= 0;
const date = (s: string) =>
  typeof s === "string" && /^\d{4}-\d\d-\d\dT.*(Z|[+-]\d\d:\d\d)$/.test(s) && Number.isFinite(Date.parse(s));
const signed = (n: number) => (n > 0 ? "+" : "") + fmt(n);
const stamp = (s: string) => new Date(s).toISOString().slice(0, 19).replace("T", " ") + " UTC";
const title = (point: Point) => (point.reviewed_at ? "v" + point.version : "Current");

function validMetrics(m: Metrics, rule: Rule) {
  if (
    !m ||
    !date(m.as_of) ||
    ![m.total, m.complete, m.gaps].every(count) ||
    m.total !== m.complete + m.gaps ||
    !m.counts
  )
    return false;
  const values = checks(rule).map((key) => m.counts[key]);
  return (
    values.every((n) => count(n) && n <= m.gaps) &&
    m.counts.stale + m.counts.invalid_date <= m.gaps &&
    values.reduce((sum, n) => sum + n, 0) >= m.gaps
  );
}

// A different rule name alone does not change what was measured.
function validPair(later: Point, earlier: Point) {
  const comparison = later.comparison;
  if (!comparison || comparison.from_version !== earlier.version) return false;
  const { change, reason } = comparison;
  const left = earlier.metrics;
  const right = later.metrics;
  if (!right.total) return reason === "no_open_records" && change === null;
  const same =
    earlier.rule.max_age_days === later.rule.max_age_days &&
    earlier.rule.fields.length === later.rule.fields.length &&
    earlier.rule.fields.every((key) => later.rule.fields.includes(key));
  if (!same) return reason === "rule_changed" && change === null;
  return (
    reason === "comparable" &&
    !!change?.counts &&
    change.total === right.total - left.total &&
    change.complete === right.complete - left.complete &&
    change.gaps === right.gaps - left.gaps &&
    checks(later.rule).every((key) => change.counts[key] === right.counts[key] - left.counts[key])
  );
}

// Keep the live measurement first. Only offer pairs with both sides available.
function readHistory(data: History | null) {
  if (
    data?.schema !== "aldeci.metadata.history.v1" ||
    data.scope !== "tenant_open_findings" ||
    !count(data.total_approvals) ||
    !Array.isArray(data.approvals) ||
    data.approvals.length !== Math.min(limit, data.total_approvals)
  )
    return null;
  const { approvals, current, total_approvals: total } = data;
  const points: Point[] = [];
  if (!total) return current === null ? { points, total } : null;
  for (const item of approvals) {
    const rule = item?.rule;
    if (
      !rule ||
      typeof rule.name !== "string" ||
      !rule.name.trim() ||
      !Array.isArray(rule.fields) ||
      !rule.fields.length ||
      new Set(rule.fields).size !== rule.fields.length ||
      !rule.fields.every(
        (key) => typeof key === "string" && Object.prototype.hasOwnProperty.call(fields, key),
      ) ||
      !Number.isInteger(rule.max_age_days) ||
      rule.max_age_days < 1 ||
      rule.max_age_days > 3650 ||
      !count(item.version) ||
      !item.version ||
      !date(item.reviewed_at) ||
      !validMetrics(item.baseline, rule) ||
      !item.baseline.total
    )
      return null;
    const previous = points[points.length - 1];
    if (previous && previous.version <= item.version) return null;
    points.push({
      version: item.version,
      reviewed_at: item.reviewed_at,
      rule,
      metrics: item.baseline,
      comparison: item.comparison,
    });
  }
  const latest = points[0];
  if (!current || current.version !== latest.version || !validMetrics(current.report, latest.rule))
    return null;
  const first = points[points.length - 1];
  if (total <= limit && first.comparison !== null) return null;
  points.unshift({
    version: current.version,
    reviewed_at: null,
    rule: latest.rule,
    metrics: current.report,
    comparison: current.comparison,
  });
  if (!points.slice(1).every((earlier, i) => validPair(points[i], earlier))) return null;
  return { points, total };
}

function exportPair(from: Point, to: Point, change: Counts) {
  // Project the aggregate fields explicitly. Never export free-text policy names or raw API objects.
  const aggregate = ({ total, complete, gaps, counts }: Counts) => ({
    total,
    complete,
    gaps,
    counts: Object.fromEntries(checks(to.rule).map((key) => [key, counts[key]])),
  });
  const side = ({ version, reviewed_at, metrics }: Point) => ({
    version,
    reviewed_at,
    as_of: metrics.as_of,
    ...aggregate(metrics),
  });
  const summary = {
    schema: "aldeci.metadata.comparison.v1",
    scope: "tenant_open_findings",
    fields: to.rule.fields,
    max_age_days: to.rule.max_age_days,
    from: side(from),
    to: side(to),
    change: aggregate(change),
  };
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([JSON.stringify(summary, null, 2)], { type: "application/json" }));
  a.download =
    "aldeci-comparison-v" +
    from.version +
    "-to-" +
    title(to).toLowerCase() +
    "-" +
    to.metrics.as_of.slice(0, 10) +
    ".json";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

function Summary({ point }: { point: Point }) {
  const { metrics, rule, reviewed_at } = point;
  const value = reviewed_at ?? metrics.as_of;
  const rate = metrics.total ? (metrics.complete * 100) / metrics.total : null;
  return (
    <div className="ah-side">
      <div className="ah-kicker">
        {reviewed_at ? "Approved v" + point.version : "Current · v" + point.version}
      </div>
      <time dateTime={value}>{stamp(value)}</time>
      <h3>{rule.name}</h3>
      <p>
        {rule.fields.map((key) => fields[key]).join(", ")} · {fmt(rule.max_age_days)}{" "}
        {rule.max_age_days === 1 ? "day" : "days"} max age
      </p>
      {rate !== null && (
        <>
          <div className="ah-rate">
            <strong>{rate < 100 && rate > 99.9 ? ">99.9" : rate.toFixed(1)}%</strong> complete
          </div>
          <div className="ah-meter" aria-hidden>
            <span style={{ width: rate + "%" }} />
          </div>
        </>
      )}
    </div>
  );
}

function ComparisonTable({ from, to, byCheck = false }: { from: Point; to: Point; byCheck?: boolean }) {
  const change = to.comparison?.change;
  const a = from.metrics;
  const b = to.metrics;
  function row(label: string, left: number, right: number, delta?: number, direction = -1) {
    const tone = delta && direction ? (delta * direction > 0 ? "ah-good" : "ah-warn") : "";
    return (
      <tr key={label}>
        <th scope="row">{label}</th>
        <td>{fmt(left)}</td>
        <td>{fmt(right)}</td>
        {delta !== undefined && <td className={tone}>{signed(delta)}</td>}
      </tr>
    );
  }
  return (
    <table aria-label={byCheck ? "Changes by check" : "Record counts"}>
      <thead>
        <tr>
          <th scope="col">{byCheck ? "Check" : "Metric"}</th>
          <th scope="col">{title(from)}</th>
          <th scope="col">{title(to)}</th>
          {change && <th scope="col">Change</th>}
        </tr>
      </thead>
      <tbody>
        {byCheck
          ? checks(to.rule).map((key) => row(labels[key], a.counts[key], b.counts[key], change?.counts[key]))
          : (Object.keys(totals) as (keyof typeof totals)[]).map((key) =>
              row(
                totals[key],
                a[key],
                b[key],
                change?.[key],
                key === "total" ? 0 : key === "complete" ? 1 : -1,
              ),
            )}
      </tbody>
    </table>
  );
}

function Timeline({
  points,
  selected,
  select,
  total,
}: {
  points: Point[];
  selected: number;
  select: (index: number) => void;
  total: number;
}) {
  return (
    <aside className="al-surface ah-timeline" aria-label="Approval timeline">
      <h2>Approval timeline</h2>
      <p>
        {total > limit
          ? "Latest " + limit + " of " + fmt(total) + " approvals"
          : fmt(total) + (total === 1 ? " approved baseline" : " approved baselines")}
      </p>
      <ol>
        {points.map((point, i) => {
          const value = point.reviewed_at ?? point.metrics.as_of;
          const prior = points[i + 1];
          const content = (
            <>
              <span className="ah-event">
                <b>{title(point)}</b>
                <time dateTime={value}>{stamp(value).slice(0, 10)}</time>
              </span>
              <span>{point.rule.name}</span>
              <small>
                {fmt(point.metrics.gaps)} with gaps · {fmt(point.metrics.total)} open
              </small>
            </>
          );
          return (
            <li key={title(point)} data-selected={i === selected} data-paired={i === selected + 1}>
              {prior ? (
                <button
                  aria-pressed={i === selected}
                  aria-label={"Compare " + title(point) + " with " + title(prior)}
                  onClick={() => select(i)}
                >
                  {content}
                </button>
              ) : (
                <div>{content}</div>
              )}
            </li>
          );
        })}
      </ol>
    </aside>
  );
}

export function HistoryScreen() {
  const { available, go } = useContext(Scope);
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState<ReturnType<typeof readHistory>>();
  const [selected, setSelected] = useState(0);
  const loading = result === undefined;
  function refresh() {
    setResult(undefined);
    setSelected(0);
    setRevision((n) => n + 1);
  }
  useEffect(() => {
    let current = true;
    apiGet<History>(endpoint)
      .then(({ data, state }) => {
        if (current) setResult(state === "data" || state === "empty" ? readHistory(data) : null);
      })
      .catch(() => {
        if (current) setResult(null);
      });
    return () => {
      current = false;
    };
  }, [revision]);
  const points = result?.points ?? [];
  const to = points[selected];
  const from = points[selected + 1];
  const comparison = to?.comparison;
  const change = comparison?.change;
  const noRecords = comparison?.reason === "no_open_records";
  const metadata = available.includes("metadata") && (
    <button className="al-link" onClick={() => go("metadata")}>
      Open metadata quality <ArrowRight size={15} aria-hidden />
    </button>
  );
  return (
    <div className="ah">
      <header className="al-title">
        <div>
          <h1>Assurance history</h1>
          <p>Compare metadata quality across approvals and current open records in this tenant.</p>
        </div>
        <div className="al-tools">
          <button className="al-control" disabled={loading} onClick={refresh}>
            <RefreshCw size={15} aria-hidden /> Refresh
          </button>
          {change && (
            <button className="al-control al-primary" onClick={() => exportPair(from, to, change)}>
              <Download size={15} aria-hidden /> Export comparison
            </button>
          )}
        </div>
      </header>
      {loading && (
        <div className="al-surface ah-message" role="status">
          Loading assurance history…
        </div>
      )}
      {result === null && (
        <section className="al-surface ah-message" role="alert">
          <h2>Could not load assurance history.</h2>
          <p>Check your connection and access to this tenant. No comparison is available.</p>
          <button className="al-control" onClick={refresh}>
            Try again
          </button>
        </section>
      )}
      {result && !to && (
        <section className="al-surface ah-message">
          <h2>No approved baselines</h2>
          <p>
            Approve a metadata rule to record the first baseline. Drafts and rejected versions do not appear
            here.
          </p>
          {metadata}
        </section>
      )}
      {result && to && from && (
        <div className="ah-layout">
          <section className="al-surface ah-panel" aria-label="Selected comparison">
            <div className="ah-controls">
              <div aria-live="polite">
                <h2>{change ? "Baseline comparison" : noRecords ? "No open records" : "Not comparable"}</h2>
                <p>
                  {change
                    ? title(from) + " to " + title(to) + " · Net change in records"
                    : noRecords
                      ? "An empty current report is not an improvement."
                      : "Required fields or maximum age changed. Only the original counts are shown."}
                </p>
              </div>
              <label>
                Later version
                <select
                  className="al-control"
                  aria-label="Later version"
                  value={selected === 0 ? "current" : String(to.version)}
                  onChange={(e) => setSelected(e.target.selectedIndex)}
                >
                  {points.slice(0, -1).map((point, i) => (
                    <option key={title(point)} value={i === 0 ? "current" : String(point.version)}>
                      {title(point)} vs {title(points[i + 1])}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <div className="ah-pair">
              <Summary point={from} />
              <ArrowRight aria-hidden size={18} />
              <Summary point={to} />
            </div>
            <ComparisonTable from={from} to={to} />
            {change && (
              <>
                <h3>Gaps by check</h3>
                <ComparisonTable from={from} to={to} byCheck />
                <p className="ah-note">
                  A record may fail several checks. A lower gap count does not prove that records were
                  corrected.
                </p>
              </>
            )}
            {metadata}
          </section>
          <Timeline points={points} total={result.total} selected={selected} select={setSelected} />
        </div>
      )}
    </div>
  );
}
