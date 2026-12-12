import { APP_BASENAME, PORTABLE } from "@/lib/app-root";
/**
 * The console shell: workflows and an overview, a command palette, and a persona lens.
 *
 * Gated by SignIn unless a stored session is present. The API enforces authorization on
 * every request; the gate exists because a production bundle carries no key.
 *
 * Navigation is by JOB, not by subsystem. The previous surface had ~300 pages
 * because every engine earned a page, so the product's shape mirrored its
 * implementation rather than its use.
 *
 * The persona lens filters which flows are offered. It never hides data the
 * person is entitled to — a lens is a default, not a permission. Permissions
 * live in the API, where they can be enforced.
 */

import { Command } from "cmdk";
import {
  Boxes,
  LogOut,
  Search,
  History,
  PanelsTopLeft,
  LayoutDashboard,
  Workflow,
  Inbox,
  FileInput,
  Scale,
  Landmark,
  ClipboardCheck,
  Settings2,
  Plug,
  Activity,
  ListChecks,
  ShieldCheck,
  type LucideIcon,
} from "lucide-react";
import { useEffect, useMemo, useState, type ReactElement } from "react";

import { useAuth } from "@/lib/auth";

import { API_BASE } from "./api";
import { Brand } from "./Brand";
import { OverviewScreen } from "./screens/Overview";
import { LineageScreen } from "./screens/Lineage";
import { AssetsScreen } from "./screens/Assets";
import { HistoryScreen } from "./screens/History";
import { configuredAssets, Scope, type Filters } from "./portfolio";
import "./console.css";
import "./workspace.css";
import { SignIn } from "./SignIn";
import { FLOWS, PERSONAS, flowsFor, type Flow, type Persona } from "./flows";

/** Read the flow out of /console/<id>, falling back to the overview. */
function flowIdFromUrl(): string {
  const route = PORTABLE ? window.location.hash.slice(1) : window.location.pathname;
  const last = route.split("?")[0].split("/").filter(Boolean).pop();
  return last && FLOWS.some((f) => f.id === last) ? last : "overview";
}
import { ConnectScreen } from "./screens/Connect";
import { CoverageScreen } from "./screens/Coverage";
import { ComplyScreen } from "./screens/Comply";
import { DeclareScreen } from "./screens/Declare";
import { DecideScreen } from "./screens/Decide";
import { IngestScreen } from "./screens/Ingest";
import { MetadataScreen } from "./screens/Metadata";
import { OperateScreen } from "./screens/Operate";
import { ProveScreen } from "./screens/Prove";
import { TriageScreen } from "./screens/Triage";

const SCREENS: Record<string, () => ReactElement> = {
  overview: OverviewScreen,
  assets: AssetsScreen,
  history: HistoryScreen,
  lineage: LineageScreen,
  ingest: IngestScreen,
  triage: TriageScreen,
  decide: DecideScreen,
  prove: ProveScreen,
  declare: DeclareScreen,
  comply: ComplyScreen,
  metadata: MetadataScreen,
  connect: ConnectScreen,
  coverage: CoverageScreen,
  operate: OperateScreen,
};

export default function Console() {
  const { isAuthenticated } = useAuth();
  if (!isAuthenticated) return <SignIn />;
  return <ConsoleShell />;
}

function ConsoleShell() {
  const [flowId, setFlowId] = useState<string>(flowIdFromUrl);
  const [persona, setPersona] = useState<Persona | "all">("all");
  const [paletteOpen, setPaletteOpen] = useState(false);

  const [portfolio, setPortfolio] = useState(configuredAssets.length > 0);
  const [filters, setFilters] = useState<Filters>({});
  const go = (id: string) => {
    setFilters({});
    setFlowId(id);
  };
  const drill = (next: Filters) => {
    setFilters(next);
    setFlowId("triage");
  };
  const visible = useMemo(() => flowsFor(persona), [persona]);

  // ⌘K / Ctrl-K. The palette is the primary navigation for anyone who works
  // here daily; the sidebar is for everyone else.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "k" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        setPaletteOpen((open) => !open);
        return;
      }
      if (e.key === "Escape") setPaletteOpen(false);
      if (paletteOpen) return;
      // Workflow hotkeys jump straight to a flow, but not while typing.
      const target = e.target as HTMLElement | null;
      const typing =
        target && (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName));
      if (!typing && !e.metaKey && !e.ctrlKey && !e.altKey && !e.isComposing && !e.repeat) {
        const flow = visible.find((f) => f.hotkey === e.key);
        if (flow) go(flow.id);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [visible, paletteOpen]);

  // A persona lens must never strand you on a flow it just hid.
  useEffect(() => {
    if (!visible.some((f) => f.id === flowId) && visible.length > 0) {
      setFlowId(visible[0].id);
    }
  }, [visible, flowId]);

  // Keep the address bar honest so a screen can be linked, bookmarked and
  // reported in a bug. Deliberately NOT an effect that re-derives flowId from
  // the URL on every render: that shape is what made 49 hubs ignore their own
  // tab clicks — the click set state, the effect read a not-yet-updated URL and
  // set it straight back. State leads; the URL follows it, and popstate is the
  // only thing allowed to push the other way.
  useEffect(() => {
    const want = PORTABLE ? `#/console/${flowId}` : `${APP_BASENAME}/console/${flowId}`;
    const current = PORTABLE ? window.location.hash : window.location.pathname;
    if (flowId === "overview" && (PORTABLE ? !current : current === APP_BASENAME + "/")) return;
    if (current !== want) {
      try {
        window.history.pushState({ flowId }, "", want);
      } catch {
        // Sandboxed/opaque-origin frames reject history writes; navigation
        // state lives in React, so the screen still changes.
      }
    }
  }, [flowId]);

  useEffect(() => {
    const onPop = () => go(flowIdFromUrl());
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  const active = FLOWS.find((f) => f.id === flowId);
  const Screen = SCREENS[flowId];

  return (
    <Scope.Provider
      value={{
        portfolio,
        setPortfolio: (v) => {
          setPortfolio(v);
          setFilters({});
        },
        filters,
        go,
        drill,
        available: visible.map((f) => f.id),
      }}
    >
      <div className="al-console min-h-screen text-slate-200 antialiased">
        <TopBar onSearch={() => setPaletteOpen(true)} persona={persona} setPersona={setPersona} />

        <div className="al-workspace">
          <Sidebar flows={visible} activeId={flowId} onSelect={go} />

          <main className="min-w-0 flex-1">
            {active && !["overview", "lineage", "assets", "history"].includes(flowId) && (
              <header className="al-heading mb-5">
                <h1 className="text-[19px] font-medium tracking-tight text-slate-100">{active.label}</h1>
                <p className="mt-1 max-w-2xl text-[13px] leading-relaxed text-slate-500">{active.purpose}</p>
              </header>
            )}
            {Screen ? <Screen key={flowId + String(portfolio) + JSON.stringify(filters)} /> : null}
          </main>
        </div>

        <Palette
          flows={visible}
          open={paletteOpen}
          onOpenChange={setPaletteOpen}
          onSelect={(id) => {
            go(id);
            setPaletteOpen(false);
          }}
        />
      </div>
    </Scope.Provider>
  );
}

function TopBar({
  onSearch,
  persona,
  setPersona,
}: {
  onSearch: () => void;
  persona: Persona | "all";
  setPersona: (p: Persona | "all") => void;
}) {
  return (
    <header className="sticky top-0 z-40 border-b border-white/8 bg-[#08090c]/90 backdrop-blur">
      <div className="al-bar">
        <Brand />

        <button
          aria-label="Search workflows"
          onClick={onSearch}
          className="group flex flex-1 items-center gap-2 rounded-md border border-white/8 bg-white/[0.02] px-3 py-1.5 text-left text-[12px] text-slate-500 transition hover:border-white/15 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400/40"
        >
          <Search className="h-3.5 w-3.5" />
          <span className="flex-1">Search workflows</span>
          <kbd className="rounded border border-white/10 bg-white/[0.03] px-1.5 py-0.5 font-mono text-[10px] text-slate-500">
            {navigator.platform.startsWith("Mac") ? "⌘ K" : "Ctrl K"}
          </kbd>
        </button>

        <label className="al-persona">
          <span className="uppercase tracking-wider">Viewing as</span>
          <select
            aria-label="Viewing as"
            value={persona}
            onChange={(e) => setPersona(e.target.value as Persona | "all")}
            className="rounded border border-white/10 bg-[#0d1117] px-2 py-1 text-[12px] text-slate-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400/40"
          >
            <option value="all">Everyone</option>
            {PERSONAS.map((p) => (
              <option key={p.id} value={p.id}>
                {p.label}
              </option>
            ))}
          </select>
        </label>

        {/* Where the numbers come from. An operator should never have to guess
            which deployment they are looking at. */}
        <span
          className="hidden max-w-[220px] truncate font-mono text-[10px] text-slate-600 lg:inline"
          title={PORTABLE ? "Hosted workspace" : "API host"}
        >
          {(() => {
            try {
              return PORTABLE ? "Hosted workspace" : new URL(API_BASE).host;
            } catch {
              return "API";
            }
          })()}
        </span>

        <Identity />
      </div>
    </header>
  );
}

/** Who the API says you are. Shown verbatim — the client never upgrades a role. */
function Identity() {
  const { user, logout } = useAuth();
  if (!user) return null;
  const name = user.email || [user.first_name, user.last_name].filter(Boolean).join(" ") || user.id;
  return (
    <div className="flex items-center gap-2 border-l border-white/8 pl-4 text-[11px]">
      <span className="text-slate-300">{name}</span>
      <span className="rounded border border-white/10 px-1.5 py-0.5 font-mono text-[10px] uppercase text-slate-500">
        {user.role}
      </span>
      <button
        onClick={logout}
        title="Sign out"
        aria-label="Sign out"
        className="rounded p-1 text-slate-500 transition hover:bg-white/[0.04] hover:text-slate-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-cyan-400/40"
      >
        <LogOut className="h-3.5 w-3.5" />
      </button>
    </div>
  );
}

function Sidebar({
  flows,
  activeId,
  onSelect,
}: {
  flows: Flow[];
  activeId: string;
  onSelect: (id: string) => void;
}) {
  const icons: Record<string, LucideIcon> = {
    overview: LayoutDashboard,
    assets: PanelsTopLeft,
    history: History,
    lineage: Workflow,
    ingest: FileInput,
    triage: Inbox,
    decide: Scale,
    prove: Landmark,
    declare: Settings2,
    comply: ListChecks,
    metadata: ClipboardCheck,
    connect: Plug,
    operate: Activity,
    coverage: ShieldCheck,
  };
  return (
    <nav className="al-nav" aria-label="Workflows">
      <select
        aria-label="Choose workflow"
        className="al-control"
        value={activeId}
        onChange={(e) => onSelect(e.target.value)}
      >
        {flows.map((f) => (
          <option key={f.id} value={f.id}>
            {f.label}
          </option>
        ))}
      </select>
      {[
        { name: "Intelligence hub", ids: ["overview", "assets", "lineage", "ingest"] },
        { name: "Decisions", ids: ["triage", "decide", "declare"] },
        { name: "Assurance centre", ids: ["metadata", "history", "comply", "prove"] },
        { name: "Platform", ids: ["connect", "operate", "coverage"] },
      ].map((group) => {
        const links = group.ids
          .map((id) => flows.find((f) => f.id === id))
          .filter((f): f is Flow => Boolean(f));
        if (!links.length) return null;
        return (
          <div key={group.name}>
            <div className="al-nav-heading">{group.name}</div>
            {links.map((f) => {
              const Icon = icons[f.id] ?? Boxes;
              return (
                <button
                  key={f.id}
                  aria-current={f.id === activeId ? "page" : undefined}
                  aria-keyshortcuts={f.hotkey}
                  onClick={() => onSelect(f.id)}
                >
                  <Icon size={17} />
                  <span>{f.label}</span>
                  <kbd aria-hidden>{f.hotkey}</kbd>
                </button>
              );
            })}
          </div>
        );
      })}
    </nav>
  );
}

function Palette({
  flows,
  open,
  onOpenChange,
  onSelect,
}: {
  flows: Flow[];
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSelect: (id: string) => void;
}) {
  if (!open) return null;
  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/60 pt-[12vh] backdrop-blur-sm"
      onClick={() => onOpenChange(false)}
    >
      <Command
        className="w-full max-w-xl overflow-hidden rounded-lg border border-white/10 bg-[#0d1117] shadow-2xl"
        onClick={(e) => e.stopPropagation()}
        loop
      >
        <Command.Input
          autoFocus
          placeholder="Where do you want to go?"
          className="w-full border-b border-white/8 bg-transparent px-4 py-3 text-[14px] text-slate-100 outline-none placeholder:text-slate-600"
        />
        <Command.List className="max-h-80 overflow-y-auto p-2">
          <Command.Empty className="px-3 py-6 text-center text-[12px] text-slate-500">
            Nothing matches that.
          </Command.Empty>
          <Command.Group
            heading="Flows"
            className="[&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:py-1.5 [&_[cmdk-group-heading]]:text-[10px] [&_[cmdk-group-heading]]:uppercase [&_[cmdk-group-heading]]:tracking-wider [&_[cmdk-group-heading]]:text-slate-600"
          >
            {flows.map((flow) => (
              <Command.Item
                key={flow.id}
                value={`${flow.label} ${flow.purpose} ${flow.id}`}
                keywords={flow.keywords}
                onSelect={() => onSelect(flow.id)}
                className="flex cursor-pointer items-center gap-3 rounded px-2.5 py-2 text-[13px] text-slate-300 data-[selected=true]:bg-cyan-400/10 data-[selected=true]:text-cyan-100"
              >
                <Boxes className="h-3.5 w-3.5 shrink-0 text-slate-600" />
                <span className="min-w-0 flex-1 truncate">{flow.label}</span>
                <kbd className="rounded border border-white/8 px-1 font-mono text-[10px] text-slate-600">
                  {flow.hotkey}
                </kbd>
              </Command.Item>
            ))}
          </Command.Group>
        </Command.List>
      </Command>
    </div>
  );
}
