//-- copyright
// Adaptive UI for OpenProject
// Copyright (C) 2026 the Adaptive UI Team
//
// This program is free software; you can redistribute it and/or modify it under
// the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.
//++

"use strict";

// Adds an editable component through the chat on a live OpenProject, edits a work
// package through it, undoes the edit, then undoes the component. Needs OpenProject and
// the adaptive UI service; see docs/evaluation/component-edits-e2e.md.

const fs = require("node:fs");
const path = require("node:path");

const REPO = path.resolve(__dirname, "../..");
const { chromium } = require(path.join(REPO, "frontend/node_modules/playwright"));

const BASE_URL = (process.env.OP_URL ?? "http://localhost:3000").replace(/\/$/, "");
const SERVICE_URL = (process.env.AIW_SERVICE_URL ?? "http://localhost:8000").replace(/\/$/, "");
const LOGIN = process.env.OP_LOGIN;
const PASSWORD = process.env.OP_PASSWORD;
const PROJECT = process.env.OP_PROJECT ?? "demo-project";
const REQUEST =
  process.env.E2E_REQUEST ?? "Add a table of the open work packages above the table where I can change their status";
const REPORT = process.env.E2E_REPORT ?? path.join(REPO, "docs/evaluation/component-edits-e2e.md");
// Generous because a development OpenProject draws its Angular pages slowly and the
// first request to the service may wait for the language model.
const LOAD_WAIT_MS = 120000;
const ANSWER_WAIT_MS = 120000;
const SAVE_WAIT_MS = 45000;

const results = [];
const pageErrors = [];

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
  if (new URL(page.url()).pathname.includes("two_factor")) {
    throw new Error("The account asks for a second factor; use one without 2FA for the E2E run.");
  }
}

async function statuses(page) {
  return page.evaluate(async (project) => {
    const response = await fetch(`/api/v3/projects/${project}/work_packages?pageSize=100&filters=[]`, {
      headers: { Accept: "application/hal+json" },
    });
    const body = await response.json();
    return Object.fromEntries(
      (body._embedded?.elements ?? []).map((item) => [item.id, item._links.status.title])
    );
  }, PROJECT);
}

function changed(before, after) {
  return Object.keys(after).filter((id) => before[id] !== after[id]);
}

async function messages(page) {
  return page.locator(".aiw-messages > *").allTextContents();
}

async function waitForMessage(page, pattern, timeout = ANSWER_WAIT_MS) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    const found = (await messages(page)).find((text) => pattern.test(text));
    if (found) return found;
    await page.waitForTimeout(500);
  }
  return null;
}

// Components placed on the page, not the preview inside the chat.
const PLACED = ".aiw-component:not(.aiw-panel .aiw-component)";

function placed(page) {
  return page.locator(PLACED);
}

// Earlier runs may have left changes on the test account; Undo takes them all back.
async function clearHistory(page) {
  const undo = page.locator(".aiw-undo");
  for (let i = 0; i < 20 && (await undo.isEnabled()); i += 1) {
    const count = (await messages(page)).length;
    await undo.click();
    await page.waitForFunction(
      (before) => document.querySelectorAll(".aiw-messages > *").length > before,
      count,
      { timeout: SAVE_WAIT_MS }
    );
  }
}

async function describePlaced(page) {
  const found = await page.locator(PLACED).evaluateAll((nodes) =>
    nodes.map((node) => `${node.dataset.componentId} ${node.dataset.block} ${node.dataset.state}: ${node.textContent.slice(0, 160)}`)
  );
  return found.length ? found.join(" / ") : `nothing placed; chat: ${(await messages(page)).at(-1)}`;
}

async function run(browser) {
  const page = await browser.newPage({ viewport: { width: 1400, height: 1000 } });
  page.setDefaultNavigationTimeout(180000);
  page.setDefaultTimeout(LOAD_WAIT_MS);

  await signIn(page);
  // OpenProject's own sign-in page throws for API calls made before signing in.
  page.on("pageerror", (error) => pageErrors.push(`${error.message} at ${new URL(page.url()).pathname} ${String(error.stack ?? "").split("\n").slice(1, 3).join(" ").trim()}`));
  await page.goto(`${BASE_URL}/projects/${PROJECT}/work_packages`, { waitUntil: "domcontentloaded" });
  await page.locator(".aiw-launcher").waitFor({ timeout: LOAD_WAIT_MS });
  const before = await statuses(page);
  check("the project has work packages to edit", Object.keys(before).length > 0, `${Object.keys(before).length} found`);

  if ((await page.locator(".aiw-launcher").getAttribute("aria-expanded")) !== "true") {
    await page.locator(".aiw-launcher").click();
  }
  await clearHistory(page);
  await page.locator(".aiw-input").fill(REQUEST);
  await page.locator(".aiw-input").press("Enter");

  // A new component is previewed and added; one the library already holds is placed
  // at once with "Done: …" (T6.3).
  const add = page.locator(".aiw-preview .aiw-preview-add");
  const answer = await Promise.race([
    add.waitFor({ timeout: ANSWER_WAIT_MS }).then(() => "preview", () => null),
    waitForMessage(page, /^Done: /).then((text) => (text ? "library" : null)),
  ]);
  check("the chat adds an editable component", Boolean(answer), answer ?? (await messages(page)).at(-1));
  if (!answer) return;
  if (answer === "preview") await add.click();

  const component = placed(page).first();
  const shown = await component
    .locator(".aiw-edit__value[aria-label^='Change Status of']")
    .first()
    .waitFor({ timeout: LOAD_WAIT_MS })
    .then(
      () => true,
      () => false
    );
  const componentId = shown ? await component.getAttribute("data-component-id") : null;
  check("Add places it on the page with editable status cells", shown, componentId ?? (await describePlaced(page)));
  if (!shown) {
    if (process.env.E2E_SCREENSHOT) await page.screenshot({ path: process.env.E2E_SCREENSHOT, fullPage: true });
    return;
  }

  const cell = component.locator(".aiw-edit__value[aria-label^='Change Status of']").first();
  const label = await cell.getAttribute("aria-label");
  await cell.click();
  const select = component.locator("select.aiw-edit__input");
  await select.waitFor({ timeout: SAVE_WAIT_MS });
  const current = await select.inputValue();
  const options = await select.locator("option").evaluateAll((nodes) =>
    nodes.map((node) => ({ value: node.value, text: node.textContent }))
  );
  const target = options.find((option) => option.value !== current);
  check("the status choices come from the work package's form", Boolean(target), `${options.length} choices`);
  if (!target) return;
  await select.selectOption(target.value);
  await component.locator(".aiw-edit__next").click();
  const question = await component.locator(".aiw-edit__question").textContent();
  check("the change is confirmed with its old and new value", question.includes(target.text), question);
  await component.locator(".aiw-edit__confirm-yes").click();

  const saved = await component
    .locator(".aiw-component__notice--success")
    .waitFor({ timeout: SAVE_WAIT_MS })
    .then(
      () => true,
      async () => false
    );
  const notice = await component.locator(".aiw-component__notice").textContent().catch(() => "");
  check("the edit is saved through POST /actions/run", saved, notice);
  if (!saved) return;

  const afterEdit = await statuses(page);
  const edited = changed(before, afterEdit);
  check(
    "OpenProject holds the new status",
    edited.length === 1 && afterEdit[edited[0]] === target.text,
    edited.map((id) => `#${id}: ${before[id]} → ${afterEdit[id]}`).join(", ") || label
  );
  const offered = await waitForMessage(page, /Undo changes it back\.$/, SAVE_WAIT_MS);
  check("the chat offers to undo the edit", Boolean(offered), offered ?? "");

  await page.locator(".aiw-undo").click();
  const undone = await waitForMessage(page, /^Undid your edit: /, SAVE_WAIT_MS);
  const afterUndo = await statuses(page);
  check(
    "Undo in the chat writes the old status back",
    Boolean(undone) && edited.every((id) => afterUndo[id] === before[id]),
    undone ?? (await messages(page)).at(-1)
  );

  await page.locator(".aiw-undo").click();
  const removed = await page
    .locator(`${PLACED}[data-component-id="${componentId}"]`)
    .waitFor({ state: "detached", timeout: SAVE_WAIT_MS })
    .then(
      () => true,
      () => false
    );
  check("the next Undo removes the component again", removed, (await messages(page)).at(-1));
}

function writeReport(startedAt) {
  const passed = results.filter((result) => result.passed).length;
  const rows = results
    .map((result) => `| ${result.passed ? "pass" : "FAIL"} | ${result.name} | ${result.detail.replace(/\|/g, "\\|")} |`)
    .join("\n");
  const report = `# Component edits E2E (T7.8)

Run on ${startedAt.slice(0, 10)} against ${BASE_URL} with the service at ${SERVICE_URL},
project \`${PROJECT}\`. ${passed} of ${results.length} checks passed.

Request typed in the chat: "${REQUEST}"

| Result | Check | Detail |
|---|---|---|
${rows}

## Running it

OpenProject, the adaptive UI service (migrated to the latest revision) and its database
must be up, with the service on the same host name as OpenProject so the browser sends
the OpenProject session cookie with each edit (T7.4). The account must be able to edit
work packages in the project and must not use two-factor authentication.

    OP_LOGIN=… OP_PASSWORD=… OP_PROJECT=demo-project node widget/e2e/component-edits.e2e.js

\`HEADED=true\` shows the browser. \`E2E_REQUEST\` changes what is typed in the chat.
The run changes one work package's status and puts it back, and leaves no component.
`;
  fs.writeFileSync(REPORT, report);
}

async function main() {
  if (!LOGIN || !PASSWORD) {
    throw new Error("Set OP_LOGIN and OP_PASSWORD.");
  }
  const health = await fetch(`${SERVICE_URL}/health`).catch(() => null);
  if (!health?.ok) {
    throw new Error(`The adaptive UI service doesn't answer at ${SERVICE_URL}/health.`);
  }

  const startedAt = new Date().toISOString();
  const browser = await chromium.launch({ headless: process.env.HEADED !== "true" });
  try {
    await run(browser);
  } catch (error) {
    check("the run finishes", false, error.message);
  } finally {
    await browser.close();
  }
  check("no script errors on the page", pageErrors.length === 0, pageErrors.slice(0, 3).join("; ").slice(0, 600));
  writeReport(startedAt);
  const failed = results.filter((result) => !result.passed).length;
  console.log(`${results.length - failed} of ${results.length} checks passed`);
  process.exitCode = failed ? 1 : 0;
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
