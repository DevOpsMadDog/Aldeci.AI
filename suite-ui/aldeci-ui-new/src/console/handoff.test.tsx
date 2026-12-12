import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { apiGet, apiPost } from "./api";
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

describe("Failed metadata reviews", () => {
  async function openReview() {
    const user = userEvent.setup();
    vi.mocked(apiGet).mockResolvedValue({
      state: "data", source: "metadata", error: null,
      data: {
        can_review: true, actor: "reviewer", active: null, report: null, history: [],
        pending: [{ version: 1, digest, snapshot, rule, author: "author", created_at: report.as_of }],
      },
    });
    vi.mocked(apiPost).mockResolvedValueOnce({ state: "data", source: "preview", error: null, data: report });
    render(<MetadataScreen />);
    await user.click(await screen.findByRole("button", { name: "Preview proposal v1" }));
    await user.type(await screen.findByLabelText("Review reason"), "Reviewed ownership");
    return user;
  }

  async function submit(user: ReturnType<typeof userEvent.setup>, name: string) {
    let fail!: () => void;
    vi.mocked(apiPost).mockImplementationOnce(() => new Promise((resolve) => {
      fail = () => resolve({ state: "error", source: "review", error: "Review unavailable", data: null });
    }));
    const decision = screen.getByRole("button", { name });
    // jsdom won't blur a disabled button. Simulate Chromium's blur just before React disables it.
    decision.addEventListener("click", () => decision.blur(), { once: true });
    await user.click(decision);
    expect(decision).toBeDisabled();
    expect(document.body).toHaveFocus();
    return () => act(async () => fail());
  }

  it("returns lost focus to the proposal alert on each identical failure", async () => {
    const user = await openReview();
    for (let attempt = 0; attempt < 2; attempt++) {
      const fail = await submit(user, "Approve v1");
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
      await fail();
      const alert = screen.getByRole("alert");
      expect(alert).toHaveTextContent("Review unavailable");
      expect(alert).toHaveAttribute("tabindex", "-1");
      expect(alert).toHaveFocus();
      expect(screen.getByLabelText("Review reason")).toHaveValue("Reviewed ownership");
      expect(screen.getByRole("button", { name: "Approve v1" })).toBeEnabled();
    }
  });

  it("does not move focus if the reviewer navigates away while the request is pending", async () => {
    const user = await openReview();
    const fail = await submit(user, "Reject v1");
    const preview = screen.getByRole("button", { name: "Close preview v1" });
    preview.focus();
    expect(preview).toHaveFocus();
    await fail();
    expect(screen.getByRole("alert")).toHaveTextContent("Review unavailable");
    expect(preview).toHaveFocus();
  });
});
