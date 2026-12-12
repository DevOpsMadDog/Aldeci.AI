import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiGet, type Result } from "./api";
import { Scope } from "./portfolio";
import { LineageScreen } from "./screens/Lineage";

vi.mock("./api", () => ({ apiGet: vi.fn() }));

const endpoint = "/api/v1/findings/console/lineage";
const first = endpoint + "?limit=25&offset=0";
const as_of = "2026-07-10T13:00:00Z";
const row = { source: "Ledger", asset: "Invoices", owner: "Finance", records: 2, last_seen: as_of };
const single = {
  as_of, total: 2, groups: 1, unassigned: 0, sources: 1, assets: 1, owners: 1,
  limit: 25, offset: 0, rows: [row],
};
const empty = {
  ...single, total: 0, groups: 0, sources: 0, assets: 0, owners: 0, rows: [],
};
const rows = Array.from({ length: 26 }, (_, i) => ({
  ...row, asset: "Account " + (i + 1), owner: i < 24 ? row.owner : null,
}));
const page = (offset: number) => ({
  ...single, total: 52, groups: 26, assets: 26, unassigned: 4,
  offset, rows: rows.slice(offset, offset + 25),
});

function response(data: unknown, state: "data" | "empty" = "data"): Result<unknown> {
  return { state, data, source: endpoint, error: null };
}

const get = vi.mocked(apiGet);
const search = () => screen.getByRole("searchbox", { name: "Search reporting tools, assets or owners" });
const button = (name: string) => screen.getByRole("button", { name });
const selected = () => within(screen.getByRole("region", { name: "Selected group" }));
function expectNoExport() {
  const action = screen.queryByRole("button", { name: "Export selected group" });
  if (action) expect(action).toBeDisabled();
  expect(screen.queryByRole("link", { name: "Export selected group" })).not.toBeInTheDocument();
}

describe("Evidence map", () => {
  beforeEach(() => { get.mockReset(); });

  it("keeps full-result counts on the last page and returns to the first page", async () => {
    const user = userEvent.setup();
    get.mockResolvedValueOnce(response(page(0))).mockResolvedValueOnce(response(page(25)))
      .mockResolvedValueOnce(response(page(0)));
    render(<LineageScreen />);
    expect(await screen.findByRole("heading", { name: "Evidence map" })).toBeVisible();
    await screen.findAllByText("Account 1");
    expect(get).toHaveBeenCalledWith(first);
    expect(button("Previous")).toBeDisabled();
    expect(screen.queryByText("Account 26")).not.toBeInTheDocument();
    await user.click(button("Next"));
    await screen.findAllByText("Account 26");
    expect(get).toHaveBeenLastCalledWith(endpoint + "?limit=25&offset=25");
    expect(screen.queryByText("Account 1")).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(/^26 groups/);
    for (const [metric, count] of Object.entries({
      "Open records": 52, "Reporting tools": 1, Assets: 26, Owners: 1, Unassigned: 4,
    })) {
      const value = screen.getByText(metric, { selector: "dt" }).nextElementSibling;
      expect(value).toBeVisible();
      expect(value).toHaveTextContent(new RegExp("^" + count + "$"));
    }
    expect(button("Next")).toBeDisabled();
    await user.click(button("Previous"));
    await screen.findAllByText("Account 1");
    expect(get).toHaveBeenLastCalledWith(first);
  });

  it("retries a failed second page with the same submitted search and owner filter", async () => {
    const user = userEvent.setup();
    const unassigned = (offset: number) => {
      const data = page(offset);
      return response({
        ...data, owners: 0, unassigned: data.total, rows: data.rows.map(r => ({ ...r, owner: null })),
      });
    };
    get.mockResolvedValueOnce(response(page(0))).mockResolvedValueOnce(response(page(0)))
      .mockResolvedValueOnce(unassigned(0))
      .mockResolvedValueOnce({ state: "error", source: endpoint, error: "Unavailable", data: null })
      .mockResolvedValueOnce(unassigned(25));
    render(<LineageScreen />);
    await screen.findAllByText("Account 1");
    await user.type(search(), "Account{Enter}");
    await user.click(screen.getByRole("checkbox", { name: "Unassigned only" }));
    await user.click(button("Next"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load the evidence map.");
    expectNoExport();
    const second = endpoint + "?limit=25&offset=25&q=Account&unassigned=true";
    expect(get).toHaveBeenLastCalledWith(second);
    await user.click(button("Try again"));
    expect(get).toHaveBeenLastCalledWith(second);
    expect(get).toHaveBeenCalledTimes(5);
    expect(await screen.findByText("Page 2 of 2")).toBeVisible();
    expect(selected().getByText("Account 26")).toBeVisible();
    expect(button("Export selected group")).toBeEnabled();
  });

  it("selects a different group locally and opens the available tenant rules view", async () => {
    const user = userEvent.setup();
    const go = vi.fn();
    get.mockResolvedValue(response(page(0)));
    render(
      <Scope.Provider value={{
        portfolio: false, setPortfolio: vi.fn(), drill: vi.fn(), filters: {}, go, available: ["metadata"],
      }}>
        <LineageScreen />
      </Scope.Provider>,
    );
    await screen.findAllByText("Account 1");
    expect(selected().getByText("Finance")).toBeVisible();
    const list = within(screen.getByRole("region", { name: "Record groups" }));
    const original = list.getByRole("button", { pressed: true });
    const other = list.getByRole("button", { name: /Account 25/ });
    await user.click(other);
    expect(other).toHaveAttribute("aria-pressed", "true");
    expect(original).toHaveAttribute("aria-pressed", "false");
    expect(selected().getByText("Account 25")).toBeVisible();
    expect(selected().getByText("Owner not recorded")).toBeVisible();
    expect(selected().queryByText("Finance")).not.toBeInTheDocument();
    await user.click(button("Review tenant rules"));
    expect(go).toHaveBeenCalledWith("metadata");
    expect(get).toHaveBeenCalledTimes(1);
  });

  it("resets pagination for a submitted search and combines it with the owner filter", async () => {
    const user = userEvent.setup();
    const match = { ...row, asset: "A&B + C", owner: null, last_seen: null };
    const result = response({ ...single, owners: 0, unassigned: 2, rows: [match] });
    get.mockResolvedValueOnce(response(page(0))).mockResolvedValueOnce(response(page(25)))
      .mockResolvedValue(result);
    render(<LineageScreen />);
    await screen.findAllByText("Account 1");
    await user.click(button("Next"));
    await screen.findAllByText("Account 26");
    await user.type(search(), match.asset);
    expect(get).toHaveBeenCalledTimes(2);
    await user.click(button("Search"));
    await screen.findAllByText(match.asset);
    expect(get).toHaveBeenLastCalledWith(first + "&" + new URLSearchParams({ q: match.asset }));
    const checkbox = screen.getByRole("checkbox", { name: "Unassigned only" });
    await user.click(checkbox);
    expect(checkbox).toBeChecked();
    const url = new URL(get.mock.calls[get.mock.calls.length - 1][0], "https://example.test");
    expect(Object.fromEntries(url.searchParams)).toEqual({
      limit: "25", offset: "0", q: match.asset, unassigned: "true",
    });
    expect(button("Export selected group")).toBeEnabled();
    expect(selected().getByText("Not recorded")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Review tenant rules" })).not.toBeInTheDocument();
    await user.click(button("Clear filters"));
    expect(search()).toHaveValue("");
    expect(checkbox).not.toBeChecked();
    expect(get).toHaveBeenLastCalledWith(first);
  });

  it("ignores a late response after a newer search succeeds", async () => {
    const user = userEvent.setup();
    let finish!: (value: Result<unknown>) => void;
    const pending = new Promise<Result<unknown>>((resolve) => { finish = resolve; });
    get.mockResolvedValueOnce(response(single)).mockReturnValueOnce(pending)
      .mockResolvedValueOnce(response({ ...single, rows: [{ ...row, asset: "Payroll" }] }));
    render(<LineageScreen />);
    await screen.findAllByText("Invoices");
    await user.type(search(), "Old{Enter}");
    expect(get).toHaveBeenLastCalledWith(first + "&q=Old");
    expectNoExport();
    await user.clear(search());
    await user.type(search(), "Payroll{Enter}");
    await screen.findAllByText("Payroll");
    await act(async () => finish(response({ ...single, rows: [{ ...row, asset: "Old" }] })));
    expect(screen.queryByText("Old")).not.toBeInTheDocument();
    expect(screen.getAllByText("Payroll")[0]).toBeVisible();
    expect(button("Export selected group")).toBeEnabled();
  });

  it("distinguishes a valid empty result from an error", async () => {
    get.mockResolvedValue(response(empty, "empty"));
    render(<LineageScreen />);
    expect(await screen.findByText("No matching records")).toBeVisible();
    expect(screen.queryByText("Could not load the evidence map.")).not.toBeInTheDocument();
    expectNoExport();
  });

  it.each([
    ["missing rows", response({ ...single, rows: null })],
    ["zero-sized group", response({ ...single, rows: [{ ...row, records: 0 }] })],
    ["invalid owner", response({ ...single, rows: [{ ...row, owner: 10 }] })],
    ["owner omitted from distinct count", response({ ...single, owners: 0 })],
    ["no records left for off-page groups", response({ ...page(0), total: 50, unassigned: 2 })],
    ["duplicate group", response({ ...single, total: 4, groups: 2, rows: [row, row] })],
    ["invalid observation", response({ ...single, rows: [{ ...row, last_seen: "unknown" }] })],
    ["invalid empty response", response({ ...empty, rows: [row] }, "empty")],
  ] as const)("rejects %s without offering a download", async (_, result) => {
    get.mockResolvedValue(result);
    render(<LineageScreen />);
    expect(await screen.findByText("Could not load the evidence map.")).toBeVisible();
    expect(screen.queryByText("No matching records")).not.toBeInTheDocument();
    expectNoExport();
  });
});
