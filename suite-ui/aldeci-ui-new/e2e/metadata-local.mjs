// Run from this package after npm run build. Uses no running tenant, external
// service, inherited API key, browser storage state, or fixed test password.
import { strict as assert } from "node:assert";
import { spawn, spawnSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { once } from "node:events";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";
import { createInterface } from "node:readline";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

const root = fileURLToPath(new URL("../../../", import.meta.url));
const paths = [
  "suite-api",
  "suite-core",
  "suite-attack",
  "suite-feeds",
  "suite-evidence-risk",
  "suite-integrations",
  ".",
];
// Uvicorn may re-raise SIGTERM before Python's TemporaryDirectory can exit.
// Own a fresh parent so cleanup also works on forced termination or test failure.
const qaHome = await mkdtemp(join(homedir(), ".aldeci-metadata-qa-"));
const service = spawn("python", ["tests/onprem_metadata_server.py"], {
  cwd: root,
  stdio: ["pipe", "ignore", "ignore", "pipe"],
  env: {
    PATH: process.env.PATH,
    HOME: qaHome,
    PYTHONUSERBASE: process.env.PYTHONUSERBASE || join(homedir(), ".local"),
    PYTHONPATH: paths.map((s) => join(root, s)).join(":"),
  },
});
const channel = createInterface({ input: service.stdio[3] });
const startup = setTimeout(() => service.kill("SIGTERM"), 180000);
let browser;
const failures = [];
try {
  const [line] = await Promise.race([
    once(channel, "line"),
    once(service, "exit").then(() => {
      throw new Error("Isolated API stopped before startup");
    }),
  ]);
  const { port, identities } = JSON.parse(line);
  const host = "http://127.0.0.1:" + port;
  for (let i = 0; i < 180; i++) {
    const r = await fetch(host + "/health", { signal: AbortSignal.timeout(3000) }).catch(() => null);
    if (r?.ok) break;
    assert(service.exitCode === null && i < 179, "On-prem API not ready");
    await delay(500);
  }
  clearTimeout(startup);
  browser = await chromium.launch({ headless: true });
  async function blank(width, setup = false) {
    const page = await browser.newPage({ viewport: { width, height: 940 } });
    page.setDefaultTimeout(15000);
    await page.route("**/*", (route) => {
      const url = new URL(route.request().url());
      if (url.protocol.startsWith("http") && url.origin !== host) {
        failures.push("nonlocal request");
        return route.abort();
      }
      return route.continue();
    });
    page.on("pageerror", () => failures.push("page exception"));
    page.on("response", (res) => {
      if (setup && res.status() === 428 && res.url() === host + "/api/v1/auth/login") return;
      if (res.status() >= 400) failures.push(res.status());
    });
    return page;
  }
  async function open(user, width) {
    const page = await blank(width);
    await page.goto(host + "/console/metadata");
    await page.getByRole("button", { name: "API key", exact: true }).click();
    await page.locator("input[type=password]").fill(identities[user]);
    await page.locator("button[type=submit]").click();
    await page.getByRole("button", { name: "Preview rule" }).waitFor();
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    return page;
  }
  const click = (p, name) => p.getByRole("button", { name, exact: true }).click();
  const replacement = randomBytes(32).toString("base64url");
  for (const setup of [true, false]) {
    const page = await blank(setup ? 375 : 1440, setup);
    await page.goto(host + "/console/overview");
    await page.getByLabel("Username or email").fill("admin");
    await page.getByLabel("Password", { exact: true }).fill(setup ? "admin" : replacement);
    await click(page, "Sign in");
    if (setup) {
      await page.getByRole("heading", { name: "Set your admin password" }).waitFor();
      assert(await page.evaluate(() => !localStorage.getItem("aldeci.authToken")));
      await page.getByLabel("New password", { exact: true }).fill(replacement);
      await page.getByLabel("Confirm new password").fill(replacement + "x");
      await click(page, "Set password and sign in");
      await page.getByText("The new passwords do not match.").waitFor();
      await page.getByLabel("Confirm new password").fill(replacement);
      await click(page, "Set password and sign in");
    }
    await page.getByRole("heading", { name: "Custom metadata rules" }).waitFor();
    await page.getByText("No open findings in this scope", { exact: true }).waitFor();
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await click(page, "Open metadata quality");
    await page.getByRole("heading", { name: "Rule editor" }).waitFor();
    await page.getByRole("heading", { name: "No active policy" }).waitFor();
    assert.equal(new URL(page.url()).pathname, "/console/metadata");
    await page.close();
  }
  console.log("First login, password replacement, fresh session, desktop and mobile overview to metadata passed.");
  async function browse(page, capture = false) {
    await click(page, "Review records with gaps (5,000)");
    const rows = page.getByRole("table", { name: "Records with gaps" }).locator("tbody tr");
    await rows.first().getByText("qa-00000", { exact: true }).waitFor();
    assert.equal(await rows.count(), 25);
    await page.getByLabel("Filter by check").selectOption("assigned_to");
    await page.getByText("Page 1 of 200 · 5,000 records", { exact: true }).waitFor();
    const nav = page.getByRole("navigation", { name: "Record pages" });
    await click(nav, "Next");
    await rows.first().getByText("qa-00050", { exact: true }).waitFor();
    if (capture && process.env.ALDECI_QA_CAPTURE_DIR) {
      const viewport = page.viewportSize();
      await page.setViewportSize({ width: 1440, height: 1940 });
      await page.evaluate(() => window.scrollTo(0, 0));
      const content = await page.locator(".mq").boundingBox();
      assert(content && content.y + content.height < 1940, "Incomplete approval capture");
      await page.screenshot({
        path: join(process.env.ALDECI_QA_CAPTURE_DIR, "ALDECI-Metadata-Approval-QA.png"),
        animations: "disabled",
      });
      await page.setViewportSize(viewport);
    }
    await click(nav, "Last");
    await rows.last().getByText("qa-09998", { exact: true }).waitFor();
    assert(await nav.getByRole("button", { name: "Next" }).isDisabled());
    await click(nav, "Previous");
    await rows.last().getByText("qa-09948", { exact: true }).waitFor();
    await click(nav, "First");
    await rows.first().getByText("qa-00000", { exact: true }).waitFor();
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await click(page, "Hide records");
  }
  const author = await open("author", 1440);
  await click(author, "Preview rule");
  await author.getByText("10,000", { exact: true }).first().waitFor();
  if (process.env.ALDECI_QA_TIMING === "1") {
    const elapsed = [];
    const snapshots = new Set();
    for (let i = 0; i < 20; i++) {
      const response = author.waitForResponse((r) => r.url().endsWith("/metadata/preview"));
      const start = performance.now();
      await click(author, "Preview rule");
      const report = await (await response).json();
      await author.getByRole("button", { name: "Submit proposal" }).waitFor();
      elapsed.push(performance.now() - start);
      snapshots.add(report.snapshot);
      assert.equal(report.gaps, 5000);
    }
    elapsed.sort((a, b) => a - b);
    assert.equal(snapshots.size, 1);
    console.log("20 warm previews in ms:", JSON.stringify({
      median: Math.round((elapsed[9] + elapsed[10]) / 2),
      p95: Math.round(elapsed[18]),
      distinctSnapshots: snapshots.size,
    }));
  }
  const submission = author.waitForResponse((r) => r.url().endsWith("/metadata/proposals"));
  await click(author, "Submit proposal");
  const proposed = await (await submission).json();
  await click(author, "Preview proposal v1");
  await author.getByText("Gaps by check").waitFor();
  assert.equal(await author.getByRole("button", { name: "Approve v1" }).count(), 0);
  const reviewer = await open("reviewer", 375);
  const headings = await reviewer.locator(".mq h2").allTextContents();
  assert.equal(headings[0], "Pending proposals (1)");
  await click(reviewer, "Preview proposal v1");
  async function readProposalDigest(scope) {
    const toggle = scope.getByText("Proposal digest and data snapshot", { exact: true });
    await toggle.click();
    const digest = await scope.getByLabel("Proposal digest", { exact: true }).innerText();
    assert.match(digest, /^[0-9a-f]{64}$/);
    assert.equal(await scope.getByLabel("Data snapshot at submission").innerText(), proposed.snapshot);
    assert.notEqual(digest, proposed.snapshot);
    assert(await scope.page().evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await toggle.click();
    return digest;
  }
  const pinnedDigest = await readProposalDigest(reviewer.getByRole("article").filter({ hasText: "Close preview v1" }));
  assert.equal(pinnedDigest, proposed.digest);
  await reviewer.getByLabel("Review reason").fill("Checked completeness and attribution");
  await click(reviewer, "Approve v1");
  await reviewer.getByText("Approved", { exact: true }).waitFor();
  assert.equal(await readProposalDigest(reviewer.getByRole("article").filter({ hasText: "Approved" })), pinnedDigest);
  assert.equal(await readProposalDigest(reviewer.getByRole("region", { name: "Evidence handoff" })), pinnedDigest);
  assert(await reviewer.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await browse(reviewer);
  const reader = await open("reader", 1280);
  async function exported() {
    await reader.getByText("Approved", { exact: true }).waitFor();
    await reader.getByText("Compared with approval", { exact: true }).waitFor();
    const dl = reader.waitForEvent("download");
    await click(reader, "Export JSON");
    const report = JSON.parse(await readFile(await (await dl).path(), "utf8"));
    assert.deepEqual([report.total, report.complete, report.gaps, report.version], [10000, 5000, 5000, 1]);
    assert.equal(report.approved_snapshot, report.snapshot);
    assert.equal(report.approval_baseline.gaps, 5000);
    assert.equal(report.approval_baseline.examples, undefined);
    assert.equal(report.examples.length, 10);
    for (const row of report.examples) assert.deepEqual(Object.keys(row).sort(), ["id", "missing"]);
    return report.snapshot;
  }
  const approvedSnapshot = await exported();
  assert.equal(approvedSnapshot, proposed.snapshot);
  await browse(reader, true);
  assert.equal(await exported(), approvedSnapshot);
  await reader.reload();
  assert.equal(await exported(), approvedSnapshot);
  const corrected = once(channel, "line", { signal: AbortSignal.timeout(15000) });
  service.stdin.end("assign-100\n");
  assert.equal(JSON.parse((await corrected)[0]).changed, 100);
  await click(reader, "Refresh");
  await reader.getByText(/4,900 of 10,000 open records need attention/).waitFor();
  await reader.getByRole("heading", { name: "Handoff blocked" }).waitFor();
  const receipt = reader.waitForEvent("download");
  await click(reader, "Export handoff summary");
  const gate = JSON.parse(await readFile(await (await receipt).path(), "utf8"));
  assert.equal(gate.status, "blocked");
  assert.equal(gate.change.gaps, -100);
  assert.equal(gate.current.gaps, 4900);
  assert.equal(gate.approval_baseline.gaps, 5000);
  assert.equal(gate.policy.proposal_digest, pinnedDigest);
  assert.equal(gate.approved_snapshot, approvedSnapshot);
  assert.notEqual(gate.current.snapshot, approvedSnapshot);
  assert.equal(gate.inputs_changed, true);
  assert(!JSON.stringify(gate).includes("qa-") && !JSON.stringify(gate).includes("examples"));
  const check = spawnSync("python", ["deploy/onprem/handoff_gate.py", "--proposal-digest", pinnedDigest],
    { cwd: root, input: JSON.stringify(gate), encoding: "utf8" });
  assert.equal(check.status, 1);
  assert.deepEqual(JSON.parse(check.stdout), { status: "blocked", reason: "metadata_gaps" });
  const detailed = reader.waitForEvent("download");
  await click(reader, "Export JSON");
  const changedReport = JSON.parse(await readFile(await (await detailed).path(), "utf8"));
  assert.equal(changedReport.snapshot, gate.current.snapshot);
  assert.equal(changedReport.inputs_changed, true);
  assert.equal(changedReport.approval_baseline.gaps, 5000);
  assert.equal(changedReport.gaps, 4900);
  assert.equal(changedReport.examples.length, 10);
  if (process.env.ALDECI_QA_CAPTURE_DIR) {
    await reader.setViewportSize({ width: 1440, height: 1170 });
    await reader.evaluate(() => window.scrollTo(0, 0));
    await reader.screenshot({ path: join(process.env.ALDECI_QA_CAPTURE_DIR, "ALDECI-Handoff-QA.png"), animations: "disabled" });
  }
  console.log("Handoff export: 4,900 current gaps vs 5,000 at approval, no record IDs in summary.");
  await reader.getByLabel("Maximum age (days)").fill("14");
  await click(reader, "Preview rule");
  await reader.getByText(/cannot submit/).waitFor();
  assert.equal(await reader.getByRole("button", { name: "Submit proposal" }).count(), 0);
  await author.reload();
  await author.getByLabel("Maximum age (days)").fill("14");
  await click(author, "Preview rule");
  await click(author, "Submit proposal");
  await author.getByText("Pending proposals (1)").waitFor();
  await reviewer.reload();
  await click(reviewer, "Preview proposal v2");
  await reviewer.getByLabel("Review reason").fill("Approved revised freshness requirement");
  await click(reviewer, "Approve v2");
  await reviewer.getByText("Version 2 approved.", { exact: true }).waitFor();
  await author.reload();
  await click(author, "Use v1 as draft");
  await author.getByText(/Copied v1 to a draft/).waitFor();
  assert.equal(await author.getByLabel("Maximum age (days)").inputValue(), "30");
  await author.getByText("Active report · v2", { exact: true }).waitFor();
  assert.equal(await author.getByRole("button", { name: "Submit proposal" }).count(), 0);
  await click(author, "Preview rule");
  await click(author, "Submit proposal");
  await author.getByRole("button", { name: "Preview proposal v3" }).waitFor();
  await reviewer.reload();
  await click(reviewer, "Preview proposal v3");
  await reviewer.getByLabel("Review reason").fill("Retain current freshness requirement");
  await click(reviewer, "Reject v3");
  await reviewer.getByText("Rejected", { exact: true }).waitFor();
  await reviewer.getByText("Active report · v2", { exact: true }).waitFor();
  assert.deepEqual(failures, []);
  console.log(
    "Metadata acceptance: 10,000 records, three roles, mobile, filtered pages, reload, bounded export, baseline, version reuse and rejection passed.",
  );
} finally {
  clearTimeout(startup);
  channel.close();
  try {
    await browser?.close();
  } finally {
    if (service.pid && service.exitCode === null && service.signalCode === null) {
      const force = setTimeout(() => service.kill("SIGKILL"), 12000);
      const closed = once(service, "close");
      service.kill("SIGTERM");
      await closed;
      clearTimeout(force);
    }
    await rm(qaHome, { recursive: true, force: true });
  }
}
