/**
 * Console golden path — the product UI a customer actually gets.
 *
 * Real end to end, no stubs and no route mocking:
 *   1. push a real SARIF document into the ingest API,
 *   2. sign in through the console's own sign-in form with an API key,
 *   3. see that finding in "Work the queue", served by /api/v1/findings,
 *   4. walk the other flows and fail on any 5xx from the API.
 *
 * Needs FIXOPS_API_TOKEN (the backend's bootstrap admin key). There is no
 * fallback token: a missing key must fail the run, not quietly pass it.
 */
import { test, expect, type APIRequestContext } from "@playwright/test";

const API_BASE = process.env.VITE_API_URL || "http://localhost:8000";
const API_KEY = process.env.FIXOPS_API_TOKEN || "";
const MARKER = `E2E golden path finding ${Date.now()}`;

function sarif(): string {
  return JSON.stringify({
    version: "2.1.0",
    runs: [
      {
        tool: { driver: { name: "Semgrep", rules: [{ id: "e2e.golden-path" }] } },
        results: [
          {
            ruleId: "e2e.golden-path",
            level: "error",
            message: { text: MARKER },
            locations: [
              {
                physicalLocation: {
                  artifactLocation: { uri: "src/e2e/golden.ts" },
                  region: { startLine: 7 },
                },
              },
            ],
          },
        ],
      },
    ],
  });
}

async function ingest(request: APIRequestContext): Promise<void> {
  const resp = await request.post(`${API_BASE}/api/v1/scanner-ingest/upload`, {
    headers: { "X-API-Key": API_KEY },
    multipart: {
      file: { name: "golden.sarif", mimeType: "application/json", buffer: Buffer.from(sarif()) },
      scanner_type: "sarif",
      app_id: "e2e-golden",
      component: "e2e-golden",
    },
    timeout: 120_000,
  });
  expect(resp.status(), await resp.text()).toBeLessThan(300);
}

test.describe("Console golden path", () => {
  test.beforeAll(() => {
    expect(API_KEY, "FIXOPS_API_TOKEN must be set for the console E2E").not.toBe("");
  });

  test("ingest → sign in → finding in the queue → every flow answers", async ({ page, request }) => {
    test.setTimeout(240_000);
    await ingest(request);

    const serverErrors: string[] = [];
    page.on("response", (r) => {
      if (r.url().includes("/api/") && r.status() >= 500) {
        serverErrors.push(`${r.status()} ${new URL(r.url()).pathname}`);
      }
    });

    await page.goto("/console/triage");
    await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible({ timeout: 30_000 });
    await page.getByRole("button", { name: "API key" }).click();
    await page.locator('input[type="password"]').fill(API_KEY);

    const findingsCall = page.waitForResponse(
      (r) => r.url().includes("/api/v1/findings") && r.status() === 200,
      { timeout: 60_000 },
    );
    await page.locator('button[type="submit"]').click();
    await findingsCall;

    await expect(page.getByRole("heading", { name: "Work the queue" })).toBeVisible({ timeout: 30_000 });
    await expect(page.getByText(MARKER).first()).toBeVisible({ timeout: 60_000 });

    const snapshotCall = page.waitForResponse(
      (r) => r.url().includes("/api/v1/findings/console/open?limit=0") && r.status() === 200,
    );
    await page.goto("/console/overview");
    const snapshot = await (await snapshotCall).json();
    expect(snapshot.total).toBeGreaterThan(0);
    expect(snapshot.findings).toEqual([]);
    await expect(page.getByRole("heading", { name: "Command centre" })).toBeVisible();
    await expect(page.locator(".al-stats strong").first()).toHaveText(snapshot.total.toLocaleString("en-US"));
    await page.getByRole("button", { name: "Open metadata quality" }).click();
    const preview = page.waitForResponse(
      (r) => r.url().endsWith("/api/v1/findings/console/metadata/preview") && r.status() === 200,
    );
    await page.getByRole("button", { name: "Preview rule" }).click();
    expect((await (await preview).json()).total).toBeGreaterThan(0);
    await expect(page.getByRole("heading", { name: "Gaps by check" })).toBeVisible();
    await page.goto("/console/overview");
    await page.locator(".al-asset-list button").first().click();
    await expect(page.getByRole("heading", { name: "Work the queue" })).toBeVisible();
    await expect(page.getByText("Clear filters")).toBeVisible();
    await page.getByText("Clear filters").click();
    await page.getByLabel("Search findings").fill(MARKER);
    await page.getByRole("button", { name: "Search", exact: true }).click();
    await expect(page.getByText("1 record", { exact: true })).toBeVisible();
    await expect(page.locator("summary").filter({ hasText: MARKER })).toBeVisible();

    for (const flow of ["assets", "lineage", "history", "ingest", "decide", "prove", "declare", "comply", "connect", "coverage", "operate"]) {
      await page.goto(`/console/${flow}`);
      await page.waitForLoadState("networkidle", { timeout: 45_000 }).catch(() => {});
      await expect(page.locator("main")).not.toBeEmpty();
      await expect(page.getByRole("heading", { name: "Sign in" })).toHaveCount(0);
      if (flow === "coverage") {
        const cloud = page.getByRole("listitem").filter({ hasText: "Cloud posture (CSPM)" });
        await expect(cloud).toContainText(/Needs a source|Active/i);
        await expect(page.getByText("Findings inventory", { exact: true })).toBeVisible();
      }
    }

    expect(serverErrors, "API 5xx responses while walking the console").toEqual([]);
  });
});
