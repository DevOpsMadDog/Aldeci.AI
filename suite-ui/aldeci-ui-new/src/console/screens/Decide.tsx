import { useEffect, useState } from "react";
import { apiGet, type Result } from "../api";
import { Mono, Panel, Resolve } from "../primitives";
import { Queue } from "./Triage";

export function DecideScreen() {
  const [stages, setStages] = useState<Result<Record<string, unknown>>>({
    state:"loading", data:null, error:null, source:"/api/v1/pipeline/stages",
  });
  useEffect(() => {
    apiGet<Record<string, unknown>>("/api/v1/pipeline/stages").then(setStages);
  }, []);
  return (
    <div className="space-y-5">
      <Queue decisions />
      <details><summary className="al-link">View pipeline stages</summary>
      <Panel title="Pipeline stages" right={<Mono>{stages.source}</Mono>}>
        <Resolve
          result={stages}
          what="pipeline stages"
          empty={{ headline: "No stages reported.", because: "The pipeline answered but listed no stages." }}
        >
          {(data) => (
            <pre className="max-h-56 overflow-auto font-mono text-[11px] leading-relaxed text-slate-500">
              {JSON.stringify(data, null, 2)}
            </pre>
          )}
        </Resolve>
      </Panel></details>
    </div>
  );
}
