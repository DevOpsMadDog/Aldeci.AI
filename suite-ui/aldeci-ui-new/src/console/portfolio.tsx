import { createContext, useContext, useEffect, useState } from "react";
import { apiGet, type Result } from "./api";

export const endpoint = "/api/v1/findings/console/open";
export const configuredAssets = Array.from(
  new Set<string>(
    String(import.meta.env.VITE_PORTFOLIO_ASSETS || "")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean),
  ),
);
export type Filters = { severity?: string; asset?: string };
export const Scope = createContext({
  portfolio: false,
  setPortfolio: (_value: boolean) => {},
  drill: (_filters: Filters) => {},
  filters: {} as Filters,
  go: (_id: string) => {},
  available: [] as string[],
});
export interface Finding {
  id: string;
  title: string;
  asset_id: string;
  package_name: string;
  cve_id: string;
  status: string;
  severity: string;
  exploitability: string;
  exploitability_confidence: string;
  epss_score: number | null;
  kev_listed: number | boolean | null;
  reachability_verdict: string;
  source_tool: string;
  created_at: string;
}
export const levels = ["critical", "high", "medium", "low"] as const;
export type Level = (typeof levels)[number];
export type Asset = Record<Level, number> & { asset_id: string; total: number };
export type Summary = {
  total: number;
  asset_count: number;
  assessed: number;
  measured: number;
  estimated: number;
  analysed: number;
  undetermined: number;
  reachable: number;
  unreachable: number;
  by_symbol: number;
  with_method: number;
  as_of: string;
  by_severity: Record<string, number>;
  by_verdict: Record<string, number>;
  top_assets: Asset[];
  findings: Finding[];
  limit: number;
  offset: number;
};
export const fmt = (n: number) => n.toLocaleString("en-US");

export function usePortfolio(limit: number, offset = 0, filters: Filters = {}, search = "") {
  const { portfolio } = useContext(Scope);
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  const assets = filters.asset !== undefined ? [filters.asset] : portfolio ? configuredAssets : [];
  for (const asset of assets) params.append("asset", asset);
  if (filters.severity) params.set("severity", filters.severity);
  if (search) params.set("q", search);
  const path = endpoint + "?" + params.toString();
  const [version, setVersion] = useState(0);
  const [last, setLast] = useState<{ key: string; result: Result<Summary> }>();
  const key = path + "#" + version;
  useEffect(() => {
    let active = true;
    apiGet<Summary>(path).then((result) => {
      if (!active) return;
      const d = result.data;
      if (
        d &&
        (!Number.isInteger(d.total) ||
          !Array.isArray(d.findings) ||
          !Array.isArray(d.top_assets) ||
          !d.by_severity ||
          !d.by_verdict ||
          Object.values(d.by_severity).reduce((a, b) => a + b, 0) !== d.total)
      ) {
        setLast({
          key,
          result: {
            state: "error",
            data: null,
            error: "The portfolio summary is incomplete.",
            source: endpoint,
          },
        });
      } else setLast({ key, result: { ...result, source: endpoint } });
    });
    return () => {
      active = false;
    };
  }, [path, key]);
  const result: Result<Summary> =
    last?.key === key ? last.result : { state: "loading", error: null, data: null, source: endpoint };
  return { result, refresh: () => setVersion((v) => v + 1) };
}

export function ScopePicker() {
  const { portfolio, setPortfolio } = useContext(Scope);
  if (!configuredAssets.length) return <span className="al-label">All assets</span>;
  return (
    <select
      className="al-control"
      aria-label="Asset scope"
      value={portfolio ? "portfolio" : "all"}
      onChange={(e) => setPortfolio(e.target.value === "portfolio")}
      title={portfolio ? configuredAssets.join(", ") : "All tenant assets"}
    >
      <option value="portfolio">Portfolio ({configuredAssets.length} assets)</option>
      <option value="all">All tenant assets</option>
    </select>
  );
}

export function Pager({ data, change }: { data: Summary; change: (offset: number) => void }) {
  const { total, limit, offset, findings } = data;
  if (!limit || (total <= limit && offset === 0)) return null;
  return (
    <div className="al-pager">
      <span>
        {findings.length ? fmt(offset + 1) + "–" + fmt(offset + findings.length) : "No rows"} of {fmt(total)}
      </span>
      <button className="al-control" disabled={!offset} onClick={() => change(Math.max(0, offset - limit))}>
        Previous
      </button>
      <button
        className="al-control"
        disabled={offset + limit >= total}
        onClick={() => change(offset + limit)}
      >
        Next
      </button>
    </div>
  );
}
