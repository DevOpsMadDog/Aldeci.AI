import { useContext, useEffect, useState } from "react";
import { ArrowRight, ChevronLeft, ChevronRight, Download, RefreshCw, Search } from "lucide-react";
import { apiGet } from "../api";
import { Scope, fmt } from "../portfolio";
import { LineageStrip } from "../LineageStrip";
import "../lineage.css";

const endpoint = "/api/v1/findings/console/lineage";
const limit = 25;
type Group = {
  source: string | null;
  asset: string | null;
  owner: string | null;
  records: number;
  last_seen: string | null;
};
type Page = {
  total: number;
  groups: number;
  sources: number;
  assets: number;
  owners: number;
  unassigned: number;
  offset: number;
  limit: number;
  rows: Group[];
  as_of: string;
};

function valid(page: Page | null, offset: number, missing: boolean): page is Page {
  const date = (s: unknown) => typeof s === "string" && /^\d{4}-\d{2}-\d{2}T/.test(s) && Number.isFinite(Date.parse(s));
  if (!page || !Array.isArray(page.rows) || !date(page.as_of) ||
      page.limit !== limit || page.offset !== offset ||
      ![page.total, page.groups, page.sources, page.assets, page.owners, page.unassigned]
        .every(n => Number.isSafeInteger(n) && n >= 0) ||
      page.groups > page.total || page.unassigned > page.total ||
      (page.groups === 0) !== (page.total === 0) ||
      Math.max(page.sources, page.assets, page.owners) > page.groups ||
      page.rows.length !== Math.min(limit, Math.max(0, page.groups - offset)) ||
      (missing && (page.unassigned !== page.total || page.owners !== 0))) return false;
  const seen = new Set<string>();
  let items = 0;
  let unowned = 0;
  for (const row of page.rows) {
    if (!row || !Number.isSafeInteger(row.records) || row.records <= 0 ||
        (row.last_seen !== null && !date(row.last_seen))) return false;
    const fields = [row.source, row.asset, row.owner];
    if (!fields.every(s => s === null || (typeof s === "string" && s.trim().length > 0))) return false;
    const key = JSON.stringify(fields);
    if (seen.has(key)) return false;
    seen.add(key);
    items += row.records;
    if (row.owner === null) unowned += row.records;
  }
  const unseen = page.groups - page.rows.length;
  if (items + unseen > page.total || unowned > page.unassigned || items - unowned > page.total - page.unassigned) return false;
  for (const [field, count] of [["source", page.sources], ["asset", page.assets], ["owner", page.owners]] as const) {
    const unique = new Set(page.rows.map(row => row[field]).filter(value => value !== null)).size;
    if (unique > count || count > unique + unseen) return false;
  }
  if (page.groups === page.rows.length && (items !== page.total || unowned !== page.unassigned)) return false;
  return true;
}

function saveGroup({ source, asset, owner, records, last_seen }: Group, as_of: string) {
  // Do not serialize the whole server response or the search text.
  const report = { schema: "aldeci.evidence-group.v1", as_of, group: { source, asset, owner, records, last_seen } };
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], { type: "application/json" }));
  a.download = "aldeci-evidence-group-" + as_of.slice(0, 10) + ".json";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

export function LineageScreen() {
  const { available, go } = useContext(Scope);
  const [text, setText] = useState("");
  const [query, setQuery] = useState("");
  const [missing, setMissing] = useState(false);
  const [offset, setOffset] = useState(0);
  const [revision, setRevision] = useState(0);
  const [selection, setSelection] = useState(0);
  const [result, setResult] = useState<{ key: string; data: Page | null }>();
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  if (query) params.set("q", query);
  if (missing) params.set("unassigned", "true");
  const path = endpoint + "?" + params.toString();
  const key = path + "#" + revision;
  const loading = result?.key !== key;
  const data = !loading ? result?.data : null;
  const selected = data?.rows[selection];
  function reload(start = 0) {
    setOffset(start);
    setSelection(0);
    setRevision(r => r + 1);
  }
  function clear() {
    setText("");
    setQuery("");
    setMissing(false);
    reload();
  }
  useEffect(() => {
    let current = true;
    apiGet<Page>(path).then(({ state, data: report }) => {
      if (current) setResult({
        key,
        data: (state === "data" || state === "empty") && valid(report, offset, missing) ? report : null,
      });
    }).catch(() => {
      if (current) setResult({ key, data: null });
    });
    return () => { current = false; };
  }, [key, path, offset, missing]);
  return (
    <div className="lm">
      <div className="al-title">
        <div>
          <h1>Evidence map</h1>
          <p>Follow open records from reporting tool to asset and owner, across this tenant.</p>
        </div>
        <button className="al-control" onClick={() => reload(offset)} disabled={loading}>
          <RefreshCw size={15} aria-hidden /> Refresh
        </button>
      </div>
      <form className="lm-filter" role="search" onSubmit={event => {
        event.preventDefault();
        setQuery(text.trim());
        reload();
      }}>
        <input type="search" value={text} onChange={event => setText(event.target.value)} maxLength={120}
          aria-label="Search reporting tools, assets or owners" placeholder="Search reporting tools, assets or owners" />
        <button className="al-control" type="submit"><Search size={15} aria-hidden /> Search</button>
        <label><input type="checkbox" checked={missing} onChange={event => {
          setMissing(event.target.checked);
          reload();
        }} />Unassigned only</label>
        <button type="button" className="al-link" onClick={clear}>Clear filters</button>
      </form>
      <div role="status" className="lm-state">
        {loading ? "Loading evidence…" : data ? (
          <>{fmt(data.groups)} groups{query && <> matching “{query}”</>} · {new Date(data.as_of).toISOString().replace("T", " ").slice(0, 19)} UTC</>
        ) : null}
      </div>
      {!loading && !data && <section className="al-surface lm-empty" role="alert">
        <h2>Could not load the evidence map.</h2>
        <p>Check your connection and access to this tenant, then refresh. No group is available for export.</p>
        <button className="al-control" onClick={() => reload(offset)}>Try again</button>
      </section>}
      {data && !selected && <section className="al-surface lm-empty">
        <h2>{data.groups ? "This page is no longer available" : "No matching records"}</h2>
        <p>{query || missing ? "Clear the filters to see all open records." : "Only open records with data from this tenant are included."}</p>
        {data.groups > 0 && <button className="al-control" onClick={() => reload()}>First page</button>}
      </section>}
      {data && selected && <>
        <dl className="lm-metrics">
          {([["Open records", data.total], ["Reporting tools", data.sources], ["Assets", data.assets],
            ["Owners", data.owners], ["Unassigned", data.unassigned]] as const).map(([label, n]) =>
            <div key={label}><dt>{label}</dt><dd className={label === "Unassigned" && n > 0 ? "lm-gap" : ""}>{fmt(n)}</dd></div>
          )}
        </dl>
        <section className="al-surface lm-detail" aria-label="Selected group">
          <div className="lm-title">
            <h2>Selected group</h2>
            <button className="al-control" onClick={() => saveGroup(selected, data.as_of)}>
              <Download size={15} aria-hidden /> Export selected group
            </button>
          </div>
          <LineageStrip row={selected} />
          <div className="lm-tip">
            <p>{selected.owner === null
              ? "No assignee was recorded. Confirm the owner with the reporting team before handoff."
              : "The owner comes from the imported record. Assignment does not confirm acceptance."}</p>
            {available.includes("metadata") && <button className="al-link" onClick={() => go("metadata")}>
              Review tenant rules <ArrowRight size={15} aria-hidden />
            </button>}
          </div>
        </section>
        <section className="al-surface lm-list" aria-label="Record groups">
          <div className="lm-title"><h2>Record groups</h2><span>Largest groups first</span></div>
          <div className="lm-grid lm-labels" aria-hidden="true"><span>Reporting tool</span><span>Asset</span><span>Assigned owner</span><span>Records</span></div>
          {data.rows.map((row, i) => (
            <button className="lm-grid lm-row" key={JSON.stringify([row.source, row.asset, row.owner])}
              aria-pressed={selection === i} onClick={() => setSelection(i)}>
              <span><small>Reporting tool </small>{row.source ?? "Not recorded"}</span>
              <span><small>Asset </small>{row.asset ?? "Not recorded"}</span>
              <span className={row.owner ? "" : "lm-gap"}><small>Assigned owner </small>{row.owner ?? "Unassigned"}</span>
              <span><small>Records </small>{fmt(row.records)}</span>
            </button>
          ))}
          <div className="al-pager">
            <span>Page {fmt(1 + offset / limit)} of {fmt(Math.ceil(data.groups / limit))}</span>
            <button className="al-control" disabled={!offset} onClick={() => reload(offset - limit)}>
              <ChevronLeft size={15} aria-hidden /> Previous
            </button>
            <button className="al-control" disabled={offset + limit >= data.groups} onClick={() => reload(offset + limit)}>
              Next <ChevronRight size={15} aria-hidden />
            </button>
          </div>
        </section>
      </>}
    </div>
  );
}
