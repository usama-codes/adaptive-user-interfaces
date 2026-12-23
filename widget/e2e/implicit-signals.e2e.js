//-- copyright
// Adaptive UI for OpenProject
// Copyright (C) 2026 the Adaptive UI Team
//
// This program is free software; you can redistribute it and/or modify it under
// the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.
//++

"use strict";

// The implicit-signals demo script (docs/spikes/spike-T4.7-implicit-signals.md)
// in a live OpenProject. Run it with OpenProject and the adaptive UI service up;
// see docs/evaluation/implicit-signals-e2e.md for the setup and the last result.

const fs = require("node:fs");
const path = require("node:path");

const REPO = path.resolve(__dirname, "../..");
const { chromium } = require(path.join(REPO, "frontend/node_modules/playwright"));

const BASE_URL = (process.env.OP_URL ?? "http://localhost:3000").replace(/\/$/, "");
const LOGIN = process.env.OP_LOGIN;
const PASSWORD = process.env.OP_PASSWORD;
const PROJECT = process.env.OP_PROJECT ?? "demo-project";
const IS_ADMIN = process.env.OP_ADMIN === "true";
const REPORT = process.env.E2E_REPORT ?? path.join(REPO, "docs/evaluation/implicit-signals-e2e.md");
const COLUMN_CANDIDATES = ["author", "priority", "type", "assignee"];
const SIGNAL_SETTLE_MS = 4000;
const PLUGIN_SETTINGS = "/admin/settings/plugin/openproject_adaptive_intent_widget";
const WELCOME_NOTICE = "I also notice changes you repeat on the work-package list";

const results = [];

function check(name, passed, detail = "") {
  results.push({ name, passed: Boolean(passed), detail: String(detail) });
  console.log(`${passed ? "PASS" : "FAIL"} ${name}${detail ? ` (${detail})` : ""}`);
}

async function signIn(page) {
  await page.goto(`${BASE_URL}/login`, { waitUntil: "domcontentloaded" });
  await page.locator("#username").fill(LOGIN);
  await page.locator("#password").fill(PASSWORD);
  await Promise.all([
    page.waitForURL((url) => !url.pathname.startsWith("/login")),
    page.locator("#password").press("Enter"),
  ]);
}

async function widget(page) {
  await page.waitForSelector("#adaptive-intent-widget-root .aiw-launcher");
  return page.$eval("#adaptive-intent-widget-root", (root) => ({
    user: (root.dataset.userAssertion ?? "").split(".")[0],
    projectId: root.dataset.projectId,
    implicitSignals: root.dataset.implicitSignals ?? "on",
  }));
}

function tableUrl(columns) {
  const props = encodeURIComponent(JSON.stringify({ c: columns }));
  return `${BASE_URL}/projects/${PROJECT}/work_packages?query_props=${props}`;
}

async function defaultColumns(page, projectId) {
  return page.evaluate(async (id) => {
    const response = await fetch(`/api/v3/projects/${id}/queries/default`, {
      headers: { Accept: "application/hal+json" },
    });
    const query = await response.json();
    return (query._links?.columns ?? []).map((link) => link.href.split("/").pop());
  }, projectId);
}

// Each visit is a fresh page load, as when the user comes back to the list.
async function visitWithout(page, columns, column) {
  await page.goto(tableUrl(columns.filter((name) => name !== column)), { waitUntil: "domcontentloaded" });
  await page.waitForSelector("#adaptive-intent-widget-root .aiw-launcher");
  await page.waitForTimeout(SIGNAL_SETTLE_MS);
}

function storedSignals(page) {
  return page.evaluate(() =>
    Object.fromEntries(
      Object.keys(localStorage)
        .filter((key) => key.startsWith("aiw-signals"))
        .map((key) => [key, localStorage.getItem(key)])
    )
  );
}

// Two earlier visits with the change, as in the demo script, so the next
// visit with it brings up the suggestion.
function seedTwoVisits(page, key, column) {
  return page.evaluate(
    ([storageKey, signalKey]) => {
      const at = Date.now() - 60000;
      localStorage.setItem(
        storageKey,
        JSON.stringify({ visits: [at, at + 1], seen: { [signalKey]: [at, at + 1] }, snoozed: {} })
      );
    },
    [key, `column_hidden:${column}`]
  );
}

async function openChat(page) {
  if (await page.locator(".aiw-panel").isHidden()) {
    await page.locator(".aiw-launcher").click();
  }
  // The replies above the command bar fade after a few seconds unless the
  // pointer is on the bar (T7.10).
  await page.locator(".aiw-form").hover();
}

async function lastMessageAfter(page, action) {
  const before = await page.locator(".aiw-messages .aiw-message").count();
  await action();
  await page.waitForFunction(
    (count) => document.querySelectorAll(".aiw-messages .aiw-message").length > count,
    before,
    { timeout: 30000 }
  );
  return page.locator(".aiw-messages .aiw-message").last().textContent();
}

async function hasSuggestion(page) {
  try {
    await page.waitForSelector('.aiw-launcher[data-suggestion="true"]', { timeout: 30000 });
    return true;
  } catch {
    return false;
  }
}

async function setAdminSuggestions(page, on) {
  await page.goto(`${BASE_URL}${PLUGIN_SETTINGS}`, { waitUntil: "domcontentloaded" });
  const box = page.locator('input[type="checkbox"][name="settings[implicit_signals]"]');
  await box.setChecked(on);
  await Promise.all([
    page.waitForURL((url) => url.pathname === PLUGIN_SETTINGS),
    page.getByRole("button", { name: "Apply", exact: true }).click(),
  ]);
}

async function run(page) {
  await signIn(page);
  await page.goto(`${BASE_URL}/projects/${PROJECT}/work_packages`, { waitUntil: "domcontentloaded" });
  const ids = await widget(page);
  check("Widget is signed for the user", /^\d+$/.test(ids.user), `user ${ids.user || "none"}`);
  check("Suggestions are on by default", ids.implicitSignals === "on");
  if (!/^\d+$/.test(ids.user)) return;

  const key = `aiw-signals:${ids.user}:${ids.projectId}`;
  const columns = await defaultColumns(page, ids.projectId);
  const column = COLUMN_CANDIDATES.find((name) => columns.includes(name));
  check("Default table has a column to hide", column, `columns ${columns.join(", ")}`);
  if (!column) return;

  await page.evaluate(() => {
    for (const name of Object.keys(localStorage)) {
      if (name.startsWith("aiw-signals")) localStorage.removeItem(name);
    }
  });

  await openChat(page);
  const welcome = await page.locator(".aiw-messages .aiw-message").first().textContent();
  check("Welcome message says repeated changes are noticed", welcome.includes(WELCOME_NOTICE));
  check("Panel shows the suggestion switch, on", await page.locator(".aiw-signal-switch").isChecked());

  // Demo steps 2-4: the change by hand on three visits, then Hide it.
  for (let visit = 1; visit <= 3; visit += 1) {
    await visitWithout(page, columns, column);
  }
  check(`Suggestion after hiding ${column} by hand on 3 visits`, await hasSuggestion(page));
  await openChat(page);
  const card = await page.locator(".aiw-suggestion .aiw-suggestion-text").textContent();
  check("Suggestion card counts the visits", /\b3 of your last \d visits\b/.test(card), card);
  const accepted = await lastMessageAfter(page, () => page.locator(".aiw-suggestion-accept").click());
  check("Hide it is applied by the assistant", !/can't|couldn't|error/i.test(accepted), accepted);

  // Demo step 5: Undo, then Not now and Stop suggestions on further runs.
  await openChat(page);
  const undone = await lastMessageAfter(page, () => page.locator(".aiw-undo").click());
  check("Undo reverts the accepted change", !/can't|couldn't|error|nothing to undo/i.test(undone), undone);

  await seedTwoVisits(page, key, column);
  await visitWithout(page, columns, column);
  await openChat(page);
  const notNow = await lastMessageAfter(page, () => page.locator(".aiw-suggestion-dismiss").click());
  const snoozed = JSON.parse((await storedSignals(page))[key] ?? "{}").snoozed ?? {};
  check("Not now snoozes the suggestion", `column_hidden:${column}` in snoozed, notNow);

  await seedTwoVisits(page, key, column);
  await visitWithout(page, columns, column);
  await openChat(page);
  const stopped = await lastMessageAfter(page, () => page.locator(".aiw-suggestion-off").click());
  check("Stop suggestions deletes the counts", !(key in (await storedSignals(page))), stopped);
  check("Stop suggestions turns the panel switch off", !(await page.locator(".aiw-signal-switch").isChecked()));
  await visitWithout(page, columns, column);
  check("Nothing is counted while suggestions are off", !(key in (await storedSignals(page))));

  // T5.3: the panel switch turns suggestions back on, and the counts can be deleted.
  await openChat(page);
  const on = await lastMessageAfter(page, () => page.locator(".aiw-signal-switch").check());
  check("Panel switch turns suggestions back on", on.startsWith("Suggestions are on"), on);
  await page.waitForTimeout(SIGNAL_SETTLE_MS);
  check("Counting starts again on the current page", key in (await storedSignals(page)));
  const cleared = await lastMessageAfter(page, () => page.locator(".aiw-signal-clear").click());
  check("Delete what you noted removes the counts", !(key in (await storedSignals(page))), cleared);

  if (!IS_ADMIN) {
    check("Administrator setting (skipped: OP_ADMIN is not true)", true);
    return;
  }

  await setAdminSuggestions(page, false);
  try {
    await page.goto(`${BASE_URL}/projects/${PROJECT}/work_packages`, { waitUntil: "domcontentloaded" });
    await widget(page);
    await seedTwoVisits(page, key, column);
    await visitWithout(page, columns, column);
    const off = await widget(page);
    check("Administrator setting renders data-implicit-signals=off", off.implicitSignals === "off");
    check("With the setting off nothing is stored", Object.keys(await storedSignals(page)).length === 0);
    check("With the setting off the panel shows no switch", await page.locator(".aiw-signal-settings").isHidden());
    await openChat(page);
    const offWelcome = await page.locator(".aiw-messages .aiw-message").first().textContent();
    check("With the setting off the welcome line is left out", !offWelcome.includes(WELCOME_NOTICE));
  } finally {
    await setAdminSuggestions(page, true);
  }
}

function writeReport(error) {
  const passed = results.filter((result) => result.passed).length;
  const rows = results.map(
    (result) =>
      `| ${result.passed ? "Pass" : "**Fail**"} | ${result.name} | ${result.detail.replace(/\s+/g, " ").replace(/\|/g, "\\|")} |`
  );
  const lines = [
    `## Result: ${passed} of ${results.length} checks passed${error ? ", run stopped early" : ""}`,
    "",
    `Run ${new Date().toISOString()} against ${BASE_URL}, project \`${PROJECT}\`.`,
    "",
    "| Result | Check | Detail |",
    "|---|---|---|",
    ...rows,
    ...(error ? ["", "Stopped with:", "", "```", String(error.stack ?? error), "```"] : []),
    "",
  ];

  const marker = "<!-- e2e-result -->";
  const current = fs.existsSync(REPORT) ? fs.readFileSync(REPORT, "utf8") : `${marker}\n`;
  const head = current.includes(marker) ? current.slice(0, current.indexOf(marker)) : current;
  fs.writeFileSync(REPORT, `${head}${marker}\n\n${lines.join("\n")}`);
  console.log(`Report written to ${path.relative(REPO, REPORT)}`);
}

async function main() {
  if (!LOGIN || !PASSWORD) {
    console.error("Set OP_LOGIN and OP_PASSWORD for a member of the project.");
    process.exit(2);
  }

  let browser = null;
  let failure = null;

  try {
    browser = await chromium.launch({ headless: process.env.HEADED !== "true" });
    const page = await browser.newPage();
    // A development OpenProject compiles assets on the first requests.
    page.setDefaultTimeout(60000);
    page.setDefaultNavigationTimeout(180000);
    await run(page);
  } catch (error) {
    failure = error;
    console.error(error);
  } finally {
    await browser?.close();
  }

  writeReport(failure);
  process.exit(failure || results.some((result) => !result.passed) ? 1 : 0);
}

main();
