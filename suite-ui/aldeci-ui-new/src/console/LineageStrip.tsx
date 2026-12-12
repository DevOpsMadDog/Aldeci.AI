import { Box, Clock3, Files, PanelsTopLeft, UserRound } from "lucide-react";
import "./lineage-strip.css";

type LineageRow = {
  source: string | null;
  asset: string | null;
  owner: string | null;
  records: number;
  last_seen: string | null;
};

const stages = [
  { key: "source", label: "Reporting tool", icon: PanelsTopLeft, missing: "Tool not recorded" },
  { key: "asset", label: "Asset", icon: Box, missing: "Asset not recorded" },
  { key: "owner", label: "Assigned owner", icon: UserRound, missing: "Owner not recorded" },
] as const;

function ObservationTime({ value }: { value: string | null }) {
  const stamp = value?.trim();
  if (!stamp) return <span className="al-lineage-missing">Not recorded</span>;

  // Zone-less console timestamps are UTC, not the viewer's local time.
  const unzoned = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/;
  const time = Date.parse(unzoned.test(stamp) ? stamp.replace(" ", "T") + "Z" : stamp);
  if (!Number.isFinite(time)) return <span className="al-lineage-missing">Invalid timestamp</span>;
  const iso = new Date(time).toISOString();
  return <time dateTime={iso}>{iso.slice(0, 19).replace("T", " ")} UTC</time>;
}

export function LineageStrip({ row }: { row: LineageRow }) {
  return (
    <figure className="al-lineage" aria-label="Accountability chain for the selected group">
      <dl className="al-lineage-stages">
        {stages.map(({ key, label, icon: Icon, missing }) => {
          const value = row[key];
          return (
            <div key={key} className={`al-lineage-stage al-lineage-${key}`} data-missing={!value?.trim()}>
              <dt>
                <Icon aria-hidden="true" size={18} strokeWidth={1.75} />
                {label}
              </dt>
              <dd>{value?.trim() ? <bdi>{value}</bdi> : <span className="al-lineage-missing">{missing}</span>}</dd>
            </div>
          );
        })}
      </dl>
      <figcaption>
        <span>
          <Files aria-hidden="true" size={15} />
          {row.records.toLocaleString("en-US")} {row.records === 1 ? "record" : "records"}
        </span>
        <span>
          <Clock3 aria-hidden="true" size={15} />
          Most recent observation: <ObservationTime value={row.last_seen} />
        </span>
      </figcaption>
    </figure>
  );
}
