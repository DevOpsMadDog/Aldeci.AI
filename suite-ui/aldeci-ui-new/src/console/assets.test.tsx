import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiGet } from "./api";
import { AssetsScreen } from "./screens/Assets";

vi.mock("./api", () => ({ apiGet: vi.fn() }));
const get = vi.mocked(apiGet);
const path = "/api/v1/findings/console/assets?limit=25&offset=";
const row = {
  asset: "Billing", records: 5, unassigned: 2, missing_source_records: 1, last_seen: null,
  owner_count: 1, source_count: 1, owners: [{ owner: "Finance", records: 3 }],
  sources: [{ source: "Import", records: 4 }, { source: null, records: 1 }],
};
function page(total = 1, offset = 0) {
  const rows = Array.from({length: Math.min(25, total-offset)}, (_, i) =>
    ({ ...row, asset: "Billing " + (offset + i + 1) }));
  return {
    as_of: "2026-12-01T13:00:00Z", total, offset, limit: 25, records: total*5,
    assets: total, unassigned: total*2, unlinked_records: 0, owners: +!!total, sources: +!!total, rows,
  };
}
const ok = (data: unknown) => ({ source: path, data, state: "data" as const, error: null });

describe("Asset register", () => {
  beforeEach(() => get.mockReset());
  it("shows full group ownership even with the missing ownership filter", async () => {
    const user = userEvent.setup();
    get.mockResolvedValue(ok(page(2)));
    render(<AssetsScreen />);
    const details = within(await screen.findByRole("region", {name: "Selected asset"}));
    expect(details.getByText("Billing 1")).toBeVisible();
    await user.click(screen.getByRole("button", {name: /Billing 2/}));
    expect(details.getByText("Billing 2")).toBeVisible();
    await user.click(screen.getByLabelText("Missing ownership"));
    expect(get).toHaveBeenLastCalledWith(path + "0&unassigned=true");
    expect(await screen.findByRole("heading", {name: "Billing 1"})).toBeVisible();
    const owners = within(screen.getByRole("region", {name: "Owners"}));
    expect(owners.getByText("Finance")).toBeVisible();
    expect(owners.getByText("3")).toBeVisible();
    expect(screen.getByText("Source not recorded: 1")).toBeVisible();
  });
  it("retains literal query and offset on a failed second page, without stale counts", async () => {
    const user = userEvent.setup();
    get.mockResolvedValueOnce(ok(page(26))).mockResolvedValueOnce(ok(page(26)))
      .mockResolvedValueOnce({ state: "error", error: "Offline", source: path, data: null })
      .mockResolvedValueOnce(ok(page(26,25)));
    render(<AssetsScreen />);
    await screen.findByText("Page 1 of 2");
    await user.type(screen.getByRole("searchbox"), "Billing_%");
    await user.click(screen.getByRole("button", { name: "Search" }));
    await user.click(await screen.findByRole("button", { name: "Next" }));
    expect(await screen.findByRole("alert")).toBeVisible();
    expect(screen.queryByRole("region", {name: "Selected asset"})).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", {name: "Try again"}));
    expect(await screen.findByRole("heading", {name: "Billing 26"})).toBeVisible();
    expect(get.mock.calls.slice(-2)).toEqual(Array(2).fill([path + "25&q=Billing_%25"]));
  });
  it("distinguishes empty inventory from incomplete ownership counts", async () => {
    const user = userEvent.setup();
    get.mockResolvedValueOnce(ok(page(0))).mockResolvedValueOnce(ok({...page(), unassigned: 0}));
    render(<AssetsScreen />);
    expect(await screen.findByText("No open records in this tenant")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Refresh" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Counts are unavailable");
  });
});
