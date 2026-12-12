import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiGet, type Result } from "./api";
import { HistoryScreen } from "./screens/History";

vi.mock("./api", () => ({ apiGet: vi.fn() }));

const get = vi.mocked(apiGet);
const source = "/api/v1/findings/console/metadata/history?limit=20";
const later = () => screen.getByRole("combobox", { name: "Later version" });
const changes = () => screen.queryByRole("table", { name: "Changes by check" });
const exportControl = () => screen.queryByRole("button", { name: "Export comparison" });
const success = (data: unknown): Result<unknown> => ({ data, source, state: "data", error: null });
const empty = {
  schema: "aldeci.metadata.history.v1", scope: "tenant_open_findings",
  total_approvals: 0, approvals: [], current: null,
};
const counts = (assigned_to: number, stale: number) => ({ assigned_to, stale, invalid_date: 0 });
const metrics = (day: number, total: number, gaps: number, stale: number) => ({
  as_of: `2026-12-0${day}T14:01:00Z`, total, complete: total - gaps, gaps, counts: counts(gaps - stale, stale),
});
const approval = (version: number, max_age_days: number, gaps: number) => ({
  version, reviewed_at: `2026-12-0${version}T14:02:00Z`,
  rule: { name: "Ownership " + version, fields: ["assigned_to"], max_age_days },
  baseline: metrics(version, 10, gaps, 1),
});
const latest = {
  ...approval(5, 30, 2),
  comparison: {
    from_version: 3, reason: "comparable",
    change: { total: 0, complete: 3, gaps: -3, counts: counts(-3, 0) },
  },
};
const history = {
  ...empty, total_approvals: 3,
  approvals: [
    latest,
    { ...approval(3, 30, 5), comparison: { from_version: 1, reason: "rule_changed", change: null } },
    { ...approval(1, 60, 4), comparison: null },
  ],
  current: {
    version: 5, report: metrics(6, 11, 4, 2),
    comparison: {
      from_version: 5, reason: "comparable",
      change: { total: 1, complete: -1, gaps: 2, counts: counts(1, 1) },
    },
  },
};

function values(table: string, row: RegExp) {
  const grid = within(screen.getByRole("table", { name: table }));
  const cells = within(grid.getByRole("row", { name: row })).getAllByRole("cell");
  return cells.map(cell => cell.textContent?.trim());
}

function readJson(blob: Blob) {
  return new Promise<unknown>((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(reader.error);
    reader.onload = () => resolve(reader.result);
    reader.readAsText(blob);
  }).then(text => JSON.parse(String(text)));
}

describe("Assurance history", () => {
  beforeEach(() => { get.mockReset(); });

  it("keeps loading and failure distinct from empty history and retries the request", async () => {
    const user = userEvent.setup();
    let finish!: (result: Result<unknown>) => void;
    get.mockReturnValueOnce(new Promise(resolve => { finish = resolve; }))
      .mockResolvedValueOnce(success(history));
    render(<HistoryScreen />);
    expect(screen.getByRole("status")).toBeVisible();
    expect(screen.queryByText("No approved baselines")).not.toBeInTheDocument();
    expect(get).toHaveBeenCalledWith(source);
    await act(async () => finish({ source, state: "error", error: "Unavailable", data: null }));
    expect(screen.getByRole("alert")).toBeVisible();
    expect(screen.queryByText("No approved baselines")).not.toBeInTheDocument();
    expect(changes()).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "Baseline comparison" })).toBeVisible();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(get).toHaveBeenCalledTimes(2);
    expect(get).toHaveBeenLastCalledWith(source);
  });

  it("shows no invented comparison when no approvals exist", async () => {
    get.mockResolvedValue(success(empty));
    render(<HistoryScreen />);
    expect(await screen.findByRole("heading", { name: "No approved baselines" })).toBeVisible();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("does not present inconsistent history as an empty result", async () => {
    get.mockResolvedValue(success({ ...empty, total_approvals: 1 }));
    render(<HistoryScreen />);
    expect(await screen.findByRole("alert")).toBeVisible();
    expect(screen.queryByText("No approved baselines")).not.toBeInTheDocument();
    expect(changes()).not.toBeInTheDocument();
  });

  it("removes the previous comparison and export if refreshed deltas contradict the totals", async () => {
    const user = userEvent.setup();
    const { current } = history;
    get.mockResolvedValueOnce(success(history)).mockResolvedValueOnce(success({
      ...history,
      current: {
        ...current,
        comparison: { ...current.comparison, change: { ...current.comparison.change, gaps: -2 } },
      },
    }));
    render(<HistoryScreen />);
    await screen.findByRole("heading", { name: "Baseline comparison" });
    expect(exportControl()).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Refresh" }));
    expect(await screen.findByRole("alert")).toBeVisible();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(exportControl()).not.toBeInTheDocument();
  });

  it("defaults to current and selects adjacent approvals without fetching again", async () => {
    const user = userEvent.setup();
    get.mockResolvedValue(success(history));
    render(<HistoryScreen />);
    await screen.findByRole("heading", { name: "Baseline comparison" });
    expect(later()).toHaveValue("current");
    expect(values("Record counts", /With gaps/)).toEqual(["2", "4", "+2"]);
    expect(values("Changes by check", /Past maximum age/)).toEqual(["1", "2", "+1"]);
    await user.selectOptions(later(), "5");
    expect(later()).toHaveValue("5");
    expect(values("Record counts", /Open records/)).toEqual(["10", "10", "0"]);
    expect(values("Record counts", /Complete/)).toEqual(["5", "8", "+3"]);
    expect(values("Record counts", /With gaps/)).toEqual(["5", "2", "-3"]);
    expect(values("Changes by check", /Missing assignee/)).toEqual(["4", "1", "-3"]);
    expect(get).toHaveBeenCalledTimes(1);
  });

  it("downloads only the selected pair's aggregate comparison", async () => {
    const user = userEvent.setup();
    get.mockResolvedValue(success(history));
    render(<HistoryScreen />);
    await screen.findByRole("heading", { name: "Baseline comparison" });
    await user.selectOptions(later(), "5");
    const create = vi.mocked(URL.createObjectURL);
    create.mockClear();
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    try {
      await user.click(screen.getByRole("button", { name: "Export comparison" }));
      expect(click).toHaveBeenCalledTimes(1);
      expect(create).toHaveBeenCalledTimes(1);
      const prior = history.approvals[1];
      expect(await readJson(create.mock.calls[0][0] as Blob)).toEqual({
        schema: "aldeci.metadata.comparison.v1", scope: history.scope,
        fields: ["assigned_to"], max_age_days: 30,
        from: { version: 3, reviewed_at: prior.reviewed_at, ...prior.baseline },
        to: { version: 5, reviewed_at: latest.reviewed_at, ...latest.baseline },
        change: latest.comparison.change,
      });
    } finally {
      click.mockRestore();
    }
  });

  it("keeps raw counts but suppresses deltas across a changed age threshold", async () => {
    const user = userEvent.setup();
    get.mockResolvedValue(success(history));
    render(<HistoryScreen />);
    await screen.findByRole("heading", { name: "Baseline comparison" });
    await user.selectOptions(later(), "3");
    expect(screen.getByRole("heading", { name: "Not comparable" })).toBeVisible();
    expect(values("Record counts", /With gaps/)).toEqual(["4", "5"]);
    expect(screen.queryByRole("columnheader", { name: "Change" })).not.toBeInTheDocument();
    expect(exportControl()).not.toBeInTheDocument();
    expect(changes()).not.toBeInTheDocument();
  });

  it("does not count an empty current report as an improvement over the only baseline", async () => {
    get.mockResolvedValue(success({
      ...history, total_approvals: 1, approvals: [{ ...latest, comparison: null }],
      current: {
        version: 5, report: metrics(6, 0, 0, 0),
        comparison: { from_version: 5, reason: "no_open_records", change: null },
      },
    }));
    render(<HistoryScreen />);
    expect(await screen.findByRole("heading", { name: "No open records" })).toBeVisible();
    expect(later()).toHaveValue("current");
    expect(screen.queryByRole("columnheader", { name: "Change" })).not.toBeInTheDocument();
    expect(exportControl()).not.toBeInTheDocument();
    expect(changes()).not.toBeInTheDocument();
  });
});
