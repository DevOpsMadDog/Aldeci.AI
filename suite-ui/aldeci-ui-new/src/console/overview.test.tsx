import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiGet, type Result } from "./api";
import { endpoint, Scope } from "./portfolio";
import { OverviewScreen } from "./screens/Overview";
import { handoffPath } from "./TenantHandoff";

vi.mock("./api", () => ({ apiGet: vi.fn() }));

const base = { schema: "aldeci.handoff.v1", scope: "tenant_open_findings" };
const noRule = { ...base, status: "not_evaluated", reason: "no_approved_policy" };
const metrics = { as_of: "2026-12-12T15:30:00Z", complete: 2, gaps: 0, total: 2 };
const approved = {
  ...base, status: "ready", reason: "all_records_complete",
  policy: { version: 2, proposal_digest: "e".repeat(64) },
  approved_snapshot: "c".repeat(64),
  current: { ...metrics, snapshot: "d".repeat(64) },
  approval_baseline: { ...metrics, gaps: 1, complete: 1 },
  change: { total: 0, gaps: -1 },
};
const noPortfolio: Result<unknown> = { state: "empty", source: endpoint, data: null, error: null };
function showOverview(result: Result<unknown>, available = ["overview", "metadata"], receipt: unknown = noRule) {
  const go = vi.fn();
  vi.mocked(apiGet).mockImplementation(async path => path === handoffPath
    ? { state: "data", source: path, data: receipt, error: null } : result);
  render(
    <Scope.Provider
      value={{ portfolio: true, setPortfolio: vi.fn(), drill: vi.fn(), filters: {}, go, available }}
    >
      <OverviewScreen />
    </Scope.Provider>,
  );
  return go;
}

describe("Command centre", () => {
  beforeEach(() => vi.clearAllMocks());

  it("opens the tenant-wide workflow even when the selected portfolio is empty", async () => {
    const user = userEvent.setup();
    const go = showOverview({
      state: "empty",
      source: endpoint,
      data: { total: 0, findings: [], top_assets: [], by_severity: {}, by_verdict: {} },
      error: null,
    });
    expect(await screen.findByText("No open findings in this scope")).toBeVisible();
    const rules = screen.getByRole("region", { name: "Custom metadata rules" });
    expect(rules).toHaveTextContent("locally across all open records in this tenant");
    expect(rules).toHaveTextContent("A separate reviewer must approve each rule");
    expect(rules).toHaveTextContent("Inspect gaps and export JSON evidence");
    expect(apiGet).toHaveBeenCalledTimes(2);
    expect(apiGet).toHaveBeenCalledWith(handoffPath);
    expect(apiGet).toHaveBeenCalledWith(expect.stringContaining(endpoint + "?"));
    await user.click(within(rules).getByRole("button", { name: "Open metadata quality" }));
    expect(go).toHaveBeenCalledWith("metadata");
  });

  it("keeps the entry separate from portfolio failures", async () => {
    showOverview({ state: "error", source: endpoint, data: null, error: "Portfolio unavailable" });
    expect(await screen.findByText("Portfolio unavailable")).toBeVisible();
    expect(screen.getByRole("button", { name: "Open metadata quality" })).toBeEnabled();
  });

  it("does not offer a workflow outside the current view", async () => {
    showOverview({ state: "empty", source: endpoint, data: null, error: null }, ["overview"]);
    expect(await screen.findByText("No open findings in this scope")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Open metadata quality" })).not.toBeInTheDocument();
    expect(apiGet).not.toHaveBeenCalledWith(handoffPath);
  });

  it("separates tenant status from portfolio filters and connects each review action", async () => {
    const user = userEvent.setup();
    const go = showOverview(noPortfolio, ["metadata", "history", "assets", "lineage"], approved);
    const handoff = within(screen.getByRole("region", { name: "Tenant handoff" }));
    expect(await handoff.findByText("Ready for handoff")).toBeVisible();
    expect(handoff.getByText("-1")).toBeVisible();
    for (const [action, id] of [["asset register", "assets"], ["assurance history", "history"], ["evidence map", "lineage"]]) {
      await user.click(screen.getByRole("button", { name: "Open " + action }));
      expect(go).toHaveBeenLastCalledWith(id);
    }
    vi.mocked(apiGet).mockResolvedValue({ ...noPortfolio, state: "error" });
    await user.click(screen.getByRole("button", { name: "Refresh summary" }));
    expect(await handoff.findByRole("alert")).toBeVisible();
    expect(handoff.queryByText("Ready for handoff")).not.toBeInTheDocument();
    vi.mocked(apiGet).mockResolvedValue({ ...noPortfolio, state: "data", data: approved });
    await user.click(handoff.getByRole("button", { name: "Retry handoff" }));
    expect(await handoff.findByText("Ready for handoff")).toBeVisible();
    expect(apiGet).toHaveBeenLastCalledWith(handoffPath);
  });

  it.each([
    { scope: "selected" }, { status: "blocked" }, { reason: "metadata_gaps" }, { change: { gaps: 0, total: 0 } },
    { current: { ...approved.current, gaps: 1 } }, { approval_baseline: null }, { approved_snapshot: "bad" },
    { current: { ...approved.current, total: 0, complete: 0 }, change: { total: -2, gaps: -1 } },
  ])("does not display a ready decision on an invalid receipt: %j", async patch => {
    showOverview(noPortfolio, undefined, { ...approved, ...patch });
    expect(await screen.findByRole("alert")).toHaveTextContent("Handoff unavailable");
    expect(screen.queryByText("Ready for handoff")).not.toBeInTheDocument();
  });
});
