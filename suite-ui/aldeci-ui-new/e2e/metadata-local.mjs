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
  const heading = (p, name) => p.getByRole("heading", { name, exact: true }).waitFor();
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
    await heading(page, "Command centre");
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
  // Use real keyboard events from sign-in through the first decision. Locator
  // .press() or .focus() would skip any unreachable controls in the tab order.
  const reviewer = await blank(375);
  const decisions = [];
  reviewer.on("request", (request) => {
    if (request.method() === "POST" && request.url() === host + "/api/v1/findings/console/metadata/review") {
      const { version, decision } = request.postDataJSON();
      decisions.push([version, decision]);
    }
  });
  const key = (name) => reviewer.keyboard.press(name);
  const control = (name) => reviewer.getByRole("button", { name, exact: true });
  async function visibleFocus(target) {
    const result = await target.evaluate((el) => {
      const style = getComputedStyle(el);
      const box = el.getBoundingClientRect();
      const hit = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
      return {
        focused: document.activeElement === el && el.matches(":focus-visible"),
        ring: parseFloat(style.outlineWidth) >= 2 && style.outlineStyle !== "none" &&
          style.outlineColor !== "rgba(0, 0, 0, 0)",
        visible: box.left >= 0 && box.right <= innerWidth && box.top >= 0 && box.bottom <= innerHeight &&
          el.contains(hit),
        fits: document.documentElement.scrollWidth <= innerWidth && innerWidth === 375,
      };
    });
    assert.deepEqual(result, { focused: true, ring: true, visible: true, fits: true }, target.toString());
  }
  async function tabTo(target, limit = 8) {
    await target.waitFor();
    for (let i = 0; i < limit; i++) {
      await key("Tab");
      if (await target.evaluate((el) => document.activeElement === el)) return visibleFocus(target);
    }
    assert.fail("Tab did not reach " + target.toString());
  }
  await reviewer.goto(host + "/console/overview");
  await tabTo(control("API key"));
  await key("Enter");
  await tabTo(reviewer.locator("input[type=password]"));
  await reviewer.keyboard.type(identities.reviewer);
  await key("Enter");
  await heading(reviewer, "Command centre");
  const menu = reviewer.getByRole("combobox", { name: "Choose workflow" });
  await tabTo(menu);
  assert.equal(await menu.inputValue(), "overview");
  await key("m"); // Native select type-ahead, not the console's global shortcut.
  await reviewer.getByRole("heading", { name: "Metadata quality" }).waitFor();
  assert.equal(await menu.inputValue(), "metadata");
  assert.equal(new URL(reviewer.url()).pathname, "/console/metadata");
  await control("Preview rule").waitFor();
  await visibleFocus(menu);
  const headings = await reviewer.locator(".mq h2").allTextContents();
  assert.equal(headings[0], "Pending proposals (1)");
  async function readProposalDigest(scope, keyboard = false) {
    const toggle = scope.getByText("Proposal digest and data snapshot", { exact: true });
    if (keyboard) await tabTo(toggle);
    const expand = () => keyboard ? key("Enter") : toggle.click();
    await expand();
    if (keyboard) await visibleFocus(toggle);
    const digest = await scope.getByLabel("Proposal digest", { exact: true }).innerText();
    assert.match(digest, /^[0-9a-f]{64}$/);
    assert.equal(await scope.getByLabel("Data snapshot at submission").innerText(), proposed.snapshot);
    assert.notEqual(digest, proposed.snapshot);
    assert(await scope.page().evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await expand();
    return digest;
  }
  const pending = reviewer.getByRole("article").filter({ has: control("Preview proposal v1") });
  const pinnedDigest = await readProposalDigest(pending, true);
  assert.equal(pinnedDigest, proposed.digest);
  await tabTo(control("Preview proposal v1"), 1);
  await key("Enter");
  const reason = reviewer.getByRole("textbox", { name: "Review reason" });
  await reason.waitFor();
  await visibleFocus(control("Close preview v1"));
  const approve = control("Approve v1");
  const reject = control("Reject v1");
  assert(await approve.isDisabled() && await reject.isDisabled());
  await tabTo(reason);
  await reviewer.keyboard.type("Checked v1 completeness and attribution");
  await tabTo(approve, 1);
  await tabTo(reject, 1);
  await key("Shift+Tab");
  await visibleFocus(approve);
  assert.deepEqual(decisions, []);
  await key("Enter");
  await reviewer.getByText("Approved", { exact: true }).waitFor();
  await visibleFocus(reviewer.getByRole("status").filter({ hasText: "Version 1 approved." }));
  assert.deepEqual(decisions, [[1, "approved"]]);
  assert.equal(await reject.count(), 0);
  assert.equal(await approve.count(), 0);
  console.log("375px keyboard-only reviewer: menu, digest, preview, reason, both controls and one approval passed.");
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
  const widths = [1440, 375];
  async function fits(width) {
    assert(await reader.evaluate((expected) =>
      innerWidth === expected && document.documentElement.scrollWidth <= innerWidth, width),
    `Overflow or incorrect viewport at ${width}px on ${new URL(reader.url()).pathname}`);
  }
  async function capture(name, width) {
    await fits(width);
    if (!process.env.ALDECI_QA_CAPTURE_DIR) return;
    await reader.evaluate(async () => {
      await document.fonts.ready;
      document.activeElement?.blur();
      window.scrollTo(0, 0);
    });
    await reader.screenshot({
      path: join(process.env.ALDECI_QA_CAPTURE_DIR, `ALDECI-${name}${width === 375 ? "-Mobile" : ""}.png`),
      animations: "disabled",
      fullPage: true,
    });
  }
  async function screen(path, title) {
    await heading(reader, title);
    await reader.waitForURL(host + "/console/" + path);
  }
  const later = reader.getByRole("combobox", { name: "Later version", exact: true });
  async function historyRow(table, label, expected) {
    const row = reader.getByRole("table", { name: table, exact: true })
      .getByRole("row").filter({ has: reader.getByText(label, { exact: true }) });
    await row.waitFor();
    const cells = await row.locator("th, td").allInnerTexts();
    assert.deepEqual(cells.map((s) => s.trim().replace("−", "-")), [label, ...expected]);
  }
  // Before changing the freshness rule, the corrected records still have a comparable baseline.
  for (const width of widths) {
    await reader.setViewportSize({ width, height: 1100 });
    await reader.goto(host + "/console/history");
    await screen("history", "Assurance history");
    await heading(reader, "Baseline comparison");
    assert.equal(await later.inputValue(), "current");
    await historyRow("Record counts", "Open records", ["10,000", "10,000", "0"]);
    await historyRow("Record counts", "Complete", ["5,000", "5,100", "+100"]);
    await historyRow("Record counts", "With gaps", ["5,000", "4,900", "-100"]);
    await historyRow("Changes by check", "Missing assignee", ["5,000", "4,900", "-100"]);
    await capture("Assurance-History", width);
    const comparison = reader.waitForEvent("download");
    await click(reader, "Export comparison");
    const json = await readFile(await (await comparison).path(), "utf8");
    const report = JSON.parse(json);
    assert.equal(report.schema, "aldeci.metadata.comparison.v1");
    assert.equal(report.scope, "tenant_open_findings");
    assert.equal(report.from.version, 1);
    assert.deepEqual([report.from.gaps, report.to.gaps], [5000, 4900]);
    assert.deepEqual([report.change.total, report.change.complete, report.change.gaps], [0, 100, -100]);
    assert(!/qa-\d{5}|"examples"/.test(json));
  }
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
  assert.deepEqual(decisions, [[1, "approved"], [2, "approved"], [3, "rejected"]]);
  for (const width of widths) {
    await reader.setViewportSize({ width, height: 940 });
    const overview = async () => {
      await reader.goto(host + "/console/overview");
      await screen("overview", "Command centre");
      const handoff = reader.getByRole("region", { name: "Tenant handoff", exact: true });
      await handoff.getByText("Handoff blocked", { exact: true }).waitFor();
      for (const [label, value] of [["Complete", "5,100"], ["With gaps", "4,900"]]) {
        const metric = handoff.getByText(label, { exact: true }).locator("..");
        await metric.getByText(value, { exact: true }).waitFor();
      }
      const meter = handoff.locator(".cc-meter");
      const track = await meter.boundingBox();
      const fill = await meter.locator("i").boundingBox();
      assert(track && fill && track.height > 0 && track.width > 0, "Missing handoff meter");
      assert.equal(fill.height, track.height);
      assert(Math.abs(fill.width - track.width * 0.51) < 1, "Handoff meter should show 51% complete");
    };
    await overview();
    await capture("Command-Centre", width);
    await click(reader, "Open metadata quality");
    await screen("metadata", "Metadata quality");
    await reader.getByText("Active report · v2", { exact: true }).waitFor();
    await heading(reader, "Handoff blocked");
    await fits(width);
    await overview();
    await click(reader, "Open assurance history");
    await screen("history", "Assurance history");
    await heading(reader, "Baseline comparison");
    await historyRow("Record counts", "With gaps", ["4,900", "4,900", "0"]);
    await later.selectOption("2");
    await heading(reader, "Not comparable");
    await fits(width);
    await overview();
    await click(reader, "Open asset register");
    await screen("assets", "Asset register");
    const assetList = reader.getByRole("region", { name: "Asset list", exact: true });
    const asset = assetList.getByRole("button", { pressed: true }).filter({ hasText: "qa-asset" });
    await asset.waitFor();
    const selected = reader.getByRole("region", { name: "Selected asset", exact: true });
    await heading(selected, "qa-asset");
    for (const value of ["10,000", "4,900", "ops", "5,100", "inventory"]) {
      await selected.getByText(value, { exact: true }).first().waitFor();
    }
    await capture("Asset-Register", width);
    await overview();
    await click(reader, "Open evidence map");
    await screen("lineage", "Evidence map");
    const rows = reader.locator(".lm-row");
    const unowned = rows.filter({ hasText: /inventory.*qa-asset.*Unassigned.*4,900/ });
    const total = reader.locator(".lm-metrics div").filter({ hasText: "Open records" }).locator("dd");
    const allGroups = async () => {
      await reader.locator(".lm-state").filter({ hasText: /^2 groups\b/ }).waitFor();
      assert.equal(await total.innerText(), "10,000");
      assert.equal(await rows.count(), 2);
      await rows.filter({ hasText: /inventory.*qa-asset.*ops.*5,100/ }).waitFor();
      await unowned.waitFor();
      await fits(width);
    };
    await allGroups();
    await capture("Evidence-Map", width);
    const unassigned = reader.getByRole("checkbox", { name: "Unassigned only", exact: true });
    await unassigned.check();
    const chain = reader.getByRole("figure", { name: "Accountability chain for the selected group" });
    await chain.getByText("Owner not recorded", { exact: true }).waitFor();
    await chain.getByText("4,900 records", { exact: true }).waitFor();
    await unowned.waitFor();
    assert.equal(await rows.count(), 1);
    assert.equal(await total.innerText(), "4,900");
    await fits(width);
    const download = reader.waitForEvent("download");
    await click(reader, "Export selected group");
    const json = await readFile(await (await download).path(), "utf8");
    const summary = JSON.parse(json);
    assert(!/qa-\d{5}/.test(json));
    const last_seen = summary.group.last_seen;
    assert(last_seen === null || typeof last_seen === "string");
    assert.equal(typeof summary.as_of, "string");
    assert(Number.isFinite(Date.parse(summary.as_of)));
    assert.deepEqual(summary, {
      schema: "aldeci.evidence-group.v1",
      as_of: summary.as_of,
      group: { source: "inventory", asset: "qa-asset", owner: null, records: 4900, last_seen },
    });
    const search = reader.getByRole("searchbox", {
      name: "Search reporting tools, assets or owners", exact: true,
    });
    await search.fill("no-such-qa-asset");
    await search.press("Enter");
    await reader.getByText("No matching records", { exact: true }).waitFor();
    await fits(width);
    await click(reader, "Clear filters");
    await allGroups();
    assert.equal(await search.inputValue(), "");
    assert.equal(await unassigned.isChecked(), false);
  }
  console.log("Command centre: desktop and mobile metadata, history deltas, changed rules and asset ownership passed.");
  console.log("Evidence map: desktop and mobile groups, aggregate-only export, search and reset passed.");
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
