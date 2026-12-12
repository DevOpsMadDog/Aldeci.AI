import { useEffect, useRef, useState } from "react";
import { Box, ChevronLeft, ChevronRight, Database, RefreshCw, Search, Users } from "lucide-react";
import { apiGet } from "../api";
import { fmt } from "../portfolio";
import "../assets.css";

const endpoint = "/api/v1/findings/console/assets";
const limit = 25;
type Asset = {
  asset: string | null;
  records: number;
  unassigned: number;
  missing_source_records: number;
  last_seen: string | null;
  owner_count: number;
  source_count: number;
  owners: { owner: string; records: number }[];
  sources: { source: string | null; records: number }[];
};
type Register = {
  as_of: string;
  limit: number;
  offset: number;
  total: number;
  assets: number;
  records: number;
  sources: number;
  owners: number;
  unassigned: number;
  unlinked_records: number;
  rows: Asset[];
};
type Count = { name: string; records: number };
const count = (n: number) => Number.isSafeInteger(n) && n >= 0;
const label = (s: unknown) => typeof s === "string" && s.trim().length > 0;
const date = (s: string) => typeof s === "string" && /^\d{4}-\d{2}-\d{2}T/.test(s) && Number.isFinite(Date.parse(s));
const utc = (s: string) => new Date(s).toISOString().slice(0, 16).replace("T", " ") + " UTC";
const nameOf = (row: Asset) => row.asset ?? "No asset ID";
const ownersOf = (row: Asset) => row.owners.map(({ owner, records }) => ({ name: owner, records }));
const sourcesOf = (row: Asset) => row.sources.flatMap(({ source, records }) =>
  source === null ? [] : [{ name: source, records }]);

// Lists are ranked and bounded. Never present the first ten labels as a full
// total, or a partial/malformed response as evidence of complete ownership.
function validCounts(entries: Count[], distinct: number, records: number, slots: number) {
  if (distinct > records || entries.length !== Math.min(distinct, slots)) return false;
  const seen = new Set<string>();
  for (const entry of entries) {
    if (!label(entry.name) || seen.has(entry.name) || !count(entry.records) || !entry.records) return false;
    seen.add(entry.name);
    records -= entry.records;
  }
  const remaining = distinct - entries.length;
  return remaining ? records >= remaining : records === 0;
}

function valid(d: Register | null, offset: number, gaps: boolean): d is Register {
  if (!d || !date(d.as_of) || d.offset !== offset || d.limit !== limit || !Array.isArray(d.rows) ||
      ![d.total, d.assets, d.records, d.owners, d.sources, d.unassigned, d.unlinked_records].every(count) ||
      d.total !== d.assets + Number(d.unlinked_records > 0) || d.total > d.records ||
      d.unlinked_records + d.assets > d.records || d.sources > d.records ||
      d.owners > d.records - d.unassigned || (gaps && d.unassigned < d.total) ||
      d.rows.length !== Math.min(limit, Math.max(0, d.total - offset))) return false;
  let records = 0, unassigned = 0;
  const names = new Set<string | null>();
  for (const row of d.rows) {
    if (!row || names.has(row.asset) || (row.asset !== null && !label(row.asset)) ||
        (row.asset === null && row.records !== d.unlinked_records) ||
        (row.last_seen !== null && !date(row.last_seen)) ||
        ![row.records, row.unassigned, row.owner_count, row.source_count, row.missing_source_records].every(count) ||
        !row.records || (gaps && !row.unassigned) || row.owner_count > d.owners || row.source_count > d.sources ||
        !Array.isArray(row.owners) || !Array.isArray(row.sources)) return false;
    const missing = row.sources.filter(item => item.source === null);
    if (missing.length > 1 || (missing.length && (!row.missing_source_records ||
        missing[0].records !== row.missing_source_records)) ||
        !validCounts(ownersOf(row), row.owner_count, row.records - row.unassigned, 10) ||
        !validCounts(sourcesOf(row), row.source_count, row.records - row.missing_source_records, 10 - missing.length))
      return false;
    names.add(row.asset);
    records += row.records;
    unassigned += row.unassigned;
  }
  const unseen = d.total - d.rows.length;
  return unseen ? records + unseen <= d.records && unassigned <= d.unassigned &&
    records - unassigned <= d.records - d.unassigned : records === d.records && unassigned === d.unassigned;
}

function Breakdown({ title, entries, distinct, total, missing = 0 }: {
  title: "Owners" | "Reporting sources";
  entries: Count[];
  distinct: number;
  total: number;
  missing?: number;
}) {
  const Icon = title === "Owners" ? Users : Database;
  return (
    <section className="ar-breakdown" aria-label={title}>
      <h3><Icon size={16} aria-hidden /> {title} <span>{fmt(distinct)}</span></h3>
      <dl>
        {entries.map(({ name, records }) => (
          <div key={name}>
            <dt>{name}</dt>
            <dd>{fmt(records)}</dd>
            <span className="ar-track" aria-hidden><i style={{ width: (records / total) * 100 + "%" }} /></span>
          </div>
        ))}
      </dl>
      {!distinct && <p>{title === "Owners" ? "No owner recorded" : "No source recorded"}</p>}
      {distinct > entries.length && <p>Showing the top {fmt(entries.length)} by record count.</p>}
      {missing > 0 && <p>Source not recorded: {fmt(missing)}</p>}
    </section>
  );
}

function Details({ row }: { row: Asset }) {
  const assigned = row.records - row.unassigned;
  return (
    <>
      <div className="ar-identity">
        <h2><Box size={19} aria-hidden />{nameOf(row)}</h2>
        <p><b>{fmt(row.records)}</b> open {row.records === 1 ? "record" : "records"}</p>
        <span className="ar-track ar-ownership" aria-hidden>
          <i style={{ width: (assigned / row.records) * 100 + "%" }} />
        </span>
        <div className="ar-key">
          <span>Assigned <b>{fmt(assigned)}</b></span>
          <span>Unassigned <b className={row.unassigned ? "ar-gap" : undefined}>{fmt(row.unassigned)}</b></span>
        </div>
        <p>Last seen: {row.last_seen ? <time dateTime={row.last_seen}>{utc(row.last_seen)}</time> : "Not recorded"}</p>
      </div>
      <Breakdown title="Owners" entries={ownersOf(row)} distinct={row.owner_count} total={row.records} />
      <Breakdown title="Reporting sources" entries={sourcesOf(row)} distinct={row.source_count}
        total={row.records} missing={row.missing_source_records} />
    </>
  );
}

function preview(entries: Count[], distinct: number) {
  if (!distinct) return "Not recorded";
  return <>{entries[0].name}{distinct > 1 && <span className="ar-more"> +{fmt(distinct - 1)}</span>}</>;
}

export function AssetsScreen() {
  const [text, setText] = useState("");
  const [query, setQuery] = useState("");
  const [gaps, setGaps] = useState(false);
  const [offset, setOffset] = useState(0);
  const [revision, setRevision] = useState(0);
  const [choice, setChoice] = useState<string | null>();
  const [result, setResult] = useState<{ key: string; data: Register | null }>();
  const details = useRef<HTMLElement>(null);
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  if (query) params.set("q", query);
  if (gaps) params.set("unassigned", "true");
  const path = endpoint + "?" + params.toString();
  const key = path + "#" + revision;
  const loading = result?.key !== key;
  const data = loading ? null : result?.data;
  const selected = data?.rows.find(row => row.asset === choice) ?? data?.rows[0];
  const refresh = () => setRevision(r => r + 1);
  function navigate(start: number) {
    setOffset(start);
    setChoice(undefined);
    refresh();
  }
  function clear() {
    setText("");
    setQuery("");
    setGaps(false);
    navigate(0);
  }
  useEffect(() => {
    let current = true;
    apiGet<Register>(path).then(({ state, data }) => {
      if (current) setResult({
        key, data: (state === "data" || state === "empty") && valid(data, offset, gaps) ? data : null,
      });
    }).catch(() => {
      if (current) setResult({ key, data: null });
    });
    return () => { current = false; };
  }, [key, path, offset, gaps]);

  return (
    <div className="ar-register">
      <div className="al-title">
        <div>
          <h1>Asset register</h1>
          <p>Recorded owners and sources for imported open records across this tenant.</p>
        </div>
        <button className="al-control" onClick={refresh} disabled={loading}>
          <RefreshCw size={15} aria-hidden /> Refresh
        </button>
      </div>
      <form className="ar-filter" role="search" onSubmit={event => {
        event.preventDefault();
        setQuery(text.trim());
        navigate(0);
      }}>
        <input type="search" aria-label="Search assets" placeholder="Search by asset ID" maxLength={120}
          value={text} onChange={event => setText(event.target.value)} />
        <button className="al-control" type="submit"><Search size={16} aria-hidden /> Search</button>
        <label><input type="checkbox" checked={gaps} onChange={event => {
          setGaps(event.target.checked);
          navigate(0);
        }} />Missing ownership</label>
        <button type="button" className="al-link" onClick={clear}>Clear filters</button>
      </form>
      <div className="ar-status" role="status">
        {loading ? "Loading asset register…" : data && <>
          <span>{fmt(data.total)} {data.total === 1 ? "group" : "groups"}{query && <> matching “{query}”</>}
            {gaps && " · All records in groups with an unassigned record"}</span>
          <span>Updated <time dateTime={data.as_of}>{utc(data.as_of)}</time></span>
        </>}
      </div>
      {!loading && !data && <section className="al-surface ar-message" role="alert">
        <h2>Could not load the asset register.</h2>
        <p>Check your connection and tenant access. Counts are unavailable.</p>
        <button className="al-control" onClick={refresh}>Try again</button>
      </section>}
      {data && !selected && <section className="al-surface ar-message">
        <h2>{data.total ? "This page is no longer available" :
          query || gaps ? "No matching assets" : "No open records in this tenant"}</h2>
        {data.total ? <button className="al-control" onClick={() => navigate(0)}>First page</button> :
          <p>{query || gaps ? "Clear the filters to see all open records." :
            "The register lists assets from imported open records only."}</p>}
      </section>}
      {data && selected && <>
        <dl className="ar-summary" aria-label="Matching records">
          {([["Assets", data.assets], ["Open records", data.records], ["Reporting sources", data.sources],
            ["Owners", data.owners], ["Unassigned records", data.unassigned]] as const).map(([title, value]) =>
            <div key={title}><dt>{title}</dt>
              <dd className={title === "Unassigned records" && value ? "ar-gap" : undefined}>{fmt(value)}</dd>
            </div>)}
        </dl>
        {data.unlinked_records > 0 && <p className="ar-notice">
          Records without an asset ID: {fmt(data.unlinked_records)}. These count toward open records, not assets.
        </p>}
        <section ref={details} className="al-surface ar-details" aria-label="Selected asset" aria-live="polite">
          <Details row={selected} />
        </section>
        <section className="al-surface ar-list" aria-label="Asset list">
          <h2>Asset list <small>Largest groups first</small></h2>
          <div className="ar-grid ar-head" aria-hidden>
            <span>Asset ID</span><span>Owners</span><span>Reporting sources</span>
            <span>Records</span><span>Unassigned</span>
          </div>
          {data.rows.map(row => (
            <button className="ar-grid ar-row" key={JSON.stringify(row.asset)} aria-pressed={row === selected}
              onClick={() => {
                setChoice(row.asset);
                if (details.current && details.current.getBoundingClientRect().top < 80)
                  details.current.scrollIntoView({ block: "start" });
              }}>
              <span>{nameOf(row)}</span>
              <span><small>Owners</small>{preview(ownersOf(row), row.owner_count)}</span>
              <span><small>Reporting sources</small>{preview(sourcesOf(row), row.source_count)}</span>
              <span><small>Records</small>{fmt(row.records)}</span>
              <span className={row.unassigned ? "ar-gap" : undefined}><small>Unassigned</small>{fmt(row.unassigned)}</span>
            </button>
          ))}
          <div className="al-pager">
            <span>Page {fmt(1 + offset / limit)} of {fmt(Math.ceil(data.total / limit))}</span>
            <button className="al-control" disabled={!offset} onClick={() => navigate(offset - limit)}>
              <ChevronLeft size={15} aria-hidden /> Previous
            </button>
            <button className="al-control" disabled={offset + limit >= data.total} onClick={() => navigate(offset + limit)}>
              Next <ChevronRight size={15} aria-hidden />
            </button>
          </div>
        </section>
      </>}
    </div>
  );
}
