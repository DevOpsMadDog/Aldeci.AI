import { expect, type Page } from "@playwright/test";

/** Sign in through the shipped form. Never manufacture a role in storage. */
export async function signInLegacy(page: Page, role: "developer" | "admin" = "admin") {
  const key = process.env["ALDECI_E2E_" + role.toUpperCase() + "_KEY"];
  if (!key) throw new Error("Use tests/run_legacy_browser.py to provision a disposable local identity.");
  await page.goto("/login");
  const origin = new URL(page.url()).origin;
  if (origin !== "http://localhost:15173") throw new Error("Expected isolated local UI");
  await page.getByRole("button", { name: "API Key", exact: true }).click();
  await page.locator("#apikey").fill(key);
  const [response] = await Promise.all([
    page.waitForResponse(r => r.url() === origin + "/api/v1/auth/me" && r.request().method() === "GET"),
    page.getByRole("button", { name: "Continue with API Key", exact: true }).click(),
  ]);
  expect(response.status()).toBe(200);
  const identity = await response.json();
  expect(identity.role).toBe(role);
  expect(identity.id).toBe("local-qa-" + role);
  await expect(page).toHaveURL("/executive");
  await expect(page.locator("main").first()).toBeVisible();
}
