import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { apiGet } from "./api";
import { MetadataScreen } from "./screens/Metadata";

vi.mock("./api", () => ({ apiGet: vi.fn(), apiPost: vi.fn() }));

const digest = "c".repeat(64);
const snapshot = "a".repeat(64);
const rule = { name: "Ownership", fields: ["assigned_to"], max_age_days: 30 };
const report = {
  total: 1, complete: 1, gaps: 0, snapshot, rule, examples: [],
  counts: { assigned_to: 0, stale: 0, invalid_date: 0 }, as_of: "2026-12-01T12:00:00Z",
};

function show(change: Record<string, unknown>) {
  vi.mocked(apiGet).mockResolvedValue({
    state: "data", source: "metadata", error: null,
    data: {
      active: { digest, snapshot, rule, version: 1 }, report, pending: [], history: [],
      handoff: {
        schema: "aldeci.handoff.v1", status: "ready", current: report, approved_snapshot: snapshot,
        policy: { version: 1, proposal_digest: digest }, ...change,
      },
    },
  });
  render(<MetadataScreen />);
}

describe("Evidence handoff", () => {
  it("offers the receipt matching the approved rule and current report", async () => {
    show({});
    expect(await screen.findByText("Ready for handoff")).toBeVisible();
    expect(screen.getByRole("button", { name: "Export handoff summary" })).toBeEnabled();
  });

  it.each([
    { policy: { version: 1 } },
    { policy: { version: 1, proposal_digest: snapshot } },
    { approved_snapshot: digest },
    { current: { ...report, gaps: 1 } },
    { current: { ...report, snapshot: "e".repeat(64) } },
  ])("withholds a mismatched result and prevents its export: %j", async (change) => {
    show(change);
    expect(await screen.findByRole("alert")).toHaveTextContent("Handoff decision unavailable");
    expect(screen.queryByText("Ready for handoff")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Export handoff summary" })).not.toBeInTheDocument();
  });
});
