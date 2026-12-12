import { useContext } from "react";
import {
  ArrowRight,
  ArrowUpRight,
  Download,
  RefreshCw,
  Layers,
  CircleAlert,
  Boxes,
  ClipboardCheck,
  ListChecks,
} from "lucide-react";
import {
  configuredAssets,
  endpoint,
  fmt,
  levels,
  Scope,
  ScopePicker,
  usePortfolio,
  type Summary,
} from "../portfolio";
import { Resolve } from "../primitives";

const colors: Record<string, string> = {
  critical: "#ff6a77",
  high: "#ffa361",
  medium: "#e3ce72",
  low: "#5dbeea",
};
const swatch = (name: string) => colors[name] ?? "#8795ab";

function download(d: Summary, portfolio: boolean) {
  const { findings, limit, offset, ...counts } = d;
  const report = {
    source: endpoint,
    status: "open",
    asset_scope: portfolio ? configuredAssets : "all",
    ...counts,
  };
  const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], { type: "application/json" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = "aldeci-open-findings-" + d.as_of.slice(0, 10) + ".json";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}

function PortfolioCharts({ d }: { d: Summary }) {
  const { drill, go, available } = useContext(Scope);
  const bySeverity = d.by_severity;
  const critical = bySeverity.critical ?? 0;
  const high = bySeverity.high ?? 0;
  const names = Array.from(new Set<string>([...levels, ...Object.keys(bySeverity)]));
  const noSignal = d.total - d.measured - d.estimated;
  const canQueue = available.includes("triage");
  let position = 0;
  const ring = names.flatMap((name) => {
    const count = bySeverity[name] ?? 0;
    if (!count) return [];
    const from = position;
    position += (100 * count) / d.total;
    return [swatch(name) + " " + from + "% " + position + "%"];
  });
  const stats = [
    { title: "Open findings", value: d.total, Icon: ListChecks, note: "Across the selected scope" },
    {
      title: "Critical",
      value: critical,
      Icon: CircleAlert,
      note: "Highest severity",
      color: colors.critical,
    },
    { title: "High", value: high, Icon: Layers, note: "High severity", color: colors.high },
    { title: "Affected assets", value: d.asset_count, Icon: Boxes, note: "With open findings" },
  ];
  return (
    <>
      <section className="al-stats" aria-label="Open findings summary">
        {stats.map(({ title, value, Icon, note, color }) => (
          <div key={title}>
            <div className="al-label">
              {title}
              <Icon size={17} color={color ?? "#78d4d3"} />
            </div>
            <strong style={{ color }}>{fmt(value)}</strong>
            <small>{note}</small>
          </div>
        ))}
      </section>
      <div className="al-charts">
        <section className="al-surface">
          <h2>Severity distribution</h2>
          <div className="al-donut-body">
            <div
              className="al-donut"
              aria-hidden="true"
              style={{ background: "conic-gradient(" + ring.join(",") + ")" }}
            >
              <div>
                <strong>{Math.round((100 * (critical + high)) / d.total)}%</strong>
                <small>Critical + high</small>
              </div>
            </div>
            <div className="al-legend">
              {names.map((name) => (
                <button
                  key={name}
                  disabled={!canQueue || !bySeverity[name] || !name}
                  onClick={() => drill({ severity: name })}
                >
                  <i style={{ background: swatch(name) }} />
                  <span>{name || "Unknown"}</span>
                  <b>{fmt(bySeverity[name] ?? 0)}</b>
                  {canQueue && <ArrowUpRight size={14} />}
                </button>
              ))}
            </div>
          </div>
        </section>
        <section className="al-surface">
          <h2>
            Open findings by asset <small>Top {d.top_assets.length}</small>
          </h2>
          <div className="al-asset-list">
            {d.top_assets.map((a) => (
              <button key={a.asset_id} disabled={!canQueue} onClick={() => drill({ asset: a.asset_id })}>
                <span title={a.asset_id}>{a.asset_id || "Unassigned"}</span>
                <span className="al-track" aria-hidden="true">
                  {levels.map((l) => (
                    <i
                      key={l}
                      style={{ background: swatch(l), width: (100 * a[l]) / d.top_assets[0].total + "%" }}
                    />
                  ))}
                  <i
                    style={{
                      background: "#8795ab",
                      width:
                        (100 * (a.total - levels.reduce((s, l) => s + a[l], 0))) / d.top_assets[0].total +
                        "%",
                    }}
                  />
                </span>
                <b>{fmt(a.total)}</b>
                {canQueue && <ArrowUpRight size={14} />}
              </button>
            ))}
          </div>
        </section>
      </div>
      <section className="al-surface">
        <h2>
          Decision evidence{" "}
          {available.includes("decide") && (
            <button className="al-link" onClick={() => go("decide")}>
              Review verdicts <ArrowRight size={15} />
            </button>
          )}
        </h2>
        <div className="al-proof">
          {[
            ["Measured", d.measured, "Based on recorded feed data"],
            ["Estimated", d.estimated, "Inferred from severity"],
            ["No measured or estimated signal", noSignal, "Insufficient or missing evidence"],
            ["Reachability undetermined", d.undetermined, "Of " + fmt(d.analysed) + " analysed"],
          ].map(([title, count, note]) => (
            <div key={title}>
              <span>{title}</span>
              <strong>{fmt(Number(count))}</strong>
              <small>{note}</small>
            </div>
          ))}
        </div>
      </section>
      <footer className="al-provenance">
        <span>
          Open findings only · Updated <time dateTime={d.as_of}>{new Date(d.as_of).toLocaleString()}</time>
        </span>
        <span>{endpoint}</span>
      </footer>
    </>
  );
}

export function OverviewScreen() {
  const { portfolio, go, available } = useContext(Scope);
  const { result, refresh } = usePortfolio(0);
  return (
    <div className="al-overview">
      <div className="al-title">
        <div>
          <h1>Security overview</h1>
          <p>Open findings, affected assets and decision evidence</p>
        </div>
        <div className="al-tools">
          <ScopePicker />
          <button
            className="al-control"
            disabled={result.state === "loading"}
            aria-label="Refresh summary"
            title="Refresh summary"
            onClick={refresh}
          >
            <RefreshCw size={16} />
          </button>
          <button
            className="al-control al-primary"
            disabled={!result.data}
            onClick={() => result.data && download(result.data, portfolio)}
          >
            <Download size={16} />
            Export summary
          </button>
        </div>
      </div>
      {available.includes("metadata") && (
        <section className="al-surface al-rule-entry" aria-labelledby="metadata-rules">
          <div>
            <h2 id="metadata-rules">
              <ClipboardCheck size={18} aria-hidden />
              Custom metadata rules
            </h2>
            <p>
              Check required fields and record age locally across all open records in this tenant.
              Inspect gaps and export JSON evidence. A separate reviewer must approve each rule
              before it takes effect.
            </p>
          </div>
          <div className="al-evidence-links">
            {available.includes("lineage") && (
              <button className="al-link" onClick={() => go("lineage")}>
                Open evidence map <ArrowRight size={16} aria-hidden />
              </button>
            )}
            <button className="al-link" onClick={() => go("metadata")}>
              Open metadata quality <ArrowRight size={16} aria-hidden />
            </button>
          </div>
        </section>
      )}
      <Resolve
        result={result}
        what="the portfolio"
        empty={{
          headline: "No open findings in this scope",
          because:
            "Check the selected assets and source coverage before interpreting this as a clean result.",
          action: available.includes("ingest")
            ? { label: "Bring findings in", onClick: () => go("ingest") }
            : undefined,
        }}
      >
        {(d) => <PortfolioCharts d={d} />}
      </Resolve>
    </div>
  );
}
