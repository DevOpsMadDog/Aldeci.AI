import { useContext, useState } from "react";
import { Search } from "lucide-react";
import { levels, Scope, ScopePicker, usePortfolio, fmt, Pager, type Finding } from "../portfolio";
import { Metric, Panel, Resolve, Severity, Verdict } from "../primitives";

function Evidence({ epss, kev }: { epss?: number | null; kev?: number | boolean | null }) {
  const checked = epss !== null && epss !== undefined ? true : kev !== null && kev !== undefined;
  if (!checked) {
    return <span className="text-[11px] text-slate-600">not checked</span>;
  }
  const inKev = kev === true || kev === 1;
  return (
    <span className="flex items-center gap-2 text-[11px]">
      {inKev && (
        <span className="rounded border border-rose-400/30 bg-rose-400/12 px-1.5 py-0.5 font-medium text-rose-200">
          CISA KEV
        </span>
      )}
      {epss !== null && epss !== undefined ? (
        <span className="tabular-nums text-slate-400">EPSS {(epss * 100).toFixed(1)}%</span>
      ) : (
        <span className="text-slate-600">EPSS —</span>
      )}
    </span>
  );
}

export function TriageScreen() {
  return <Queue />;
}

function EvidenceSource({ row }: { row: Finding }) {
  return <Evidence epss={row.epss_score} kev={row.kev_listed} />;
}

export function Queue({ decisions = false }: { decisions?: boolean }) {
  const { filters } = useContext(Scope);
  const [severity, setSeverity] = useState(decisions ? "" : (filters.severity ?? ""));
  const [asset, setAsset] = useState(decisions ? undefined : filters.asset);
  const [draft, setDraft] = useState("");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const { result, refresh } = usePortfolio(25, offset, { asset, severity }, query);
  const reset = () => {
    setAsset(undefined);
    setSeverity("");
    setQuery("");
    setDraft("");
    setOffset(0);
  };
  return (
    <div className="space-y-5">
      <form
        className="al-tools"
        onSubmit={(e) => {
          e.preventDefault();
          setOffset(0);
          setQuery(draft.trim());
        }}
      >
        <ScopePicker />
        <select
          aria-label="Filter severity"
          className="al-control"
          value={severity}
          onChange={(e) => {
            setOffset(0);
            setSeverity(e.target.value);
          }}
        >
          <option value="">All severities</option>
          {Array.from(new Set([...levels, severity]))
            .filter(Boolean)
            .map((s) => (
              <option key={s} value={s}>
                {s[0].toUpperCase() + s.slice(1)}
              </option>
            ))}
        </select>
        <input
          className="al-control al-query"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          aria-label="Search findings"
          maxLength={150}
          placeholder="Search title, asset, CVE or package"
        />
        <button className="al-control" type="submit">
          <Search size={15} />
          Search
        </button>
        <button className="al-control" type="button" onClick={refresh}>
          Refresh
        </button>
        {(severity || asset !== undefined || query || draft || offset > 0) && (
          <button className="al-link" type="button" onClick={reset}>
            Clear filters
          </button>
        )}
      </form>
      {(asset !== undefined || query) && (
        <p className="text-sm text-cyan-200 break-all">
          {asset !== undefined && "Asset: " + (asset || "Unassigned")} {query && "Search: " + query}
        </p>
      )}
      <Resolve
        result={result}
        what="open findings"
        empty={{
          headline: "No open findings in this view.",
          because: "Check the asset scope or clear your filters to see other records.",
        }}
      >
        {(d) => {
          const counts = d.by_verdict;
          const stats: [string, number, string][] = decisions
            ? [
                ["Verdict recorded", d.assessed, "Including insufficient evidence"],
                ["Measured", d.measured, "KEV or EPSS data"],
                ["Estimated", d.estimated, "From severity"],
                ["Not assessed", d.total - d.assessed, "No verdict recorded"],
              ]
            : [
                ["Act now", counts.act_now ?? 0, "Recorded verdict"],
                ["Schedule", counts.schedule ?? 0, "Recorded verdict"],
                ["Watch", counts.watch ?? 0, "Recorded verdict"],
                ["Reach unknown", counts.exploited_unknown_reach ?? 0, "Flagged for review"],
                ["Open total", d.total, "All matching records"],
              ];
          return (
            <>
              <div className={"grid grid-cols-2 gap-3 " + (decisions ? "xl:grid-cols-4" : "xl:grid-cols-5")}>
                {stats.map(([title, n, label]) => (
                  <Panel key={title} title={title}>
                    <Metric value={fmt(n)} label={label} />
                  </Panel>
                ))}
              </div>
              {decisions && (
                <Panel title="Reachability" subtitle="Undetermined records remain in the queue.">
                  <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
                    <Metric value={fmt(d.analysed)} label="Analysed" />
                    <Metric value={fmt(d.reachable)} label="Reachable" />
                    <Metric value={fmt(d.unreachable)} label="Unreachable" />
                    <Metric value={fmt(d.undetermined)} label="Undetermined" />
                  </div>
                </Panel>
              )}
              <Panel
                title={decisions ? "Decision evidence" : "Open findings"}
                subtitle="Newest first. Counts cover all matching records."
                right={fmt(d.total) + (d.total === 1 ? " record" : " records")}
              >
                <div className="overflow-x-auto">
                  <table className="al-list">
                    <thead>
                      <tr>
                        <th>Finding</th>
                        <th>Severity</th>
                        <th>Asset</th>
                        <th>Verdict</th>
                        <th>Evidence</th>
                        <th>{decisions ? "Reachability" : "Source"}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {d.findings.map((f) => (
                        <tr key={f.id}>
                          <td>
                            <details>
                              <summary title={f.title}>{f.title || f.id}</summary>
                              <div className="al-detail">
                                <p>{f.title}</p>
                                <p>Record: {f.id}</p>
                                <p>Package: {f.package_name || "Not recorded"}</p>
                                <p>Created: {f.created_at || "Not recorded"}</p>
                              </div>
                            </details>
                            {f.cve_id && <small>{f.cve_id}</small>}
                          </td>
                          <td>
                            <Severity level={f.severity} />
                          </td>
                          <td>{f.asset_id || "Unassigned"}</td>
                          <td>
                            <Verdict verdict={f.exploitability} confidence={f.exploitability_confidence} />
                          </td>
                          <td>
                            <EvidenceSource row={f} />
                          </td>
                          <td>{(decisions ? f.reachability_verdict : f.source_tool) || "Not recorded"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <Pager
                  data={d}
                  change={(n) => {
                    setOffset(n);
                    window.scrollTo(0, 0);
                  }}
                />
              </Panel>
            </>
          );
        }}
      </Resolve>
    </div>
  );
}
