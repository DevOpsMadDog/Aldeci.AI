import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiGet, type Result } from "./api";
import { endpoint, Scope } from "./portfolio";
import { OverviewScreen } from "./screens/Overview";

vi.mock("./api", () => ({ apiGet: vi.fn() }));

function showOverview(result: Result<unknown>, available = ["overview", "metadata"]) {
  const go = vi.fn();
  vi.mocked(apiGet).mockResolvedValue(result);
  render(
    <Scope.Provider
      value={{ portfolio: true, setPortfolio: vi.fn(), drill: vi.fn(), filters: {}, go, available }}
    >
      <OverviewScreen />
    </Scope.Provider>,
  );
  return go;
}

describe("Metadata quality on Security overview", () => {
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
    expect(apiGet).toHaveBeenCalledTimes(1);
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
  });
});
