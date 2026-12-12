import { describe, expect, it } from "vitest";
import { cloudSourceStatus } from "./source-status";

describe("Cloud reporting status", () => {
  it("distinguishes a missing source from a missing baseline", () => {
    expect(cloudSourceStatus({ status: "no_baseline", current_score: null })).toBe("unconfigured");
    expect(cloudSourceStatus({ status: "no_baseline", current_score: 82 })).toBe("active");
    expect(cloudSourceStatus({ status: "not_configured" })).toBe("unconfigured");
  });
  it("recognizes a real score of zero", () => {
    expect(cloudSourceStatus({ status: "ok", current_score: 0 })).toBe("active");
  });
  it("does not turn missing, invalid or failed data into coverage or a setup prompt", () => {
    for (const data of [
      null,
      {},
      { status: "no_baseline" },
      { status: "ok", current_score: null },
      { status: "error", current_score: 80 },
      { status: "ok", current_score: 101 },
    ]) {
      expect(cloudSourceStatus(data)).toBe("unreachable");
    }
  });
});
