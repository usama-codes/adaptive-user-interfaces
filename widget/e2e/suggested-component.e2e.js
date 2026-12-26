//-- copyright
// Adaptive UI for OpenProject
// Copyright (C) 2026 the Adaptive UI Team
//
// This program is free software; you can redistribute it and/or modify it under
// the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.
//++

"use strict";

// A suggested component (T7.9) in a live OpenProject: a view set up by hand on three
// days is previewed in the chat, and Not now, Add and Stop suggestions each run in a
// fresh browser session. See docs/evaluation/suggested-component-e2e.md.

const fs = require("node:fs");
const path = require("node:path");

const REPO = path.resolve(__dirname, "../..");
const { chromium } = require(path.join(REPO, "frontend/node_modules/playwright"));

const BASE_URL = (process.env.OP_URL ?? "http://localhost:3000").replace(/\/$/, "");
const SERVICE_URL = (process.env.AIW_SERVICE_URL ?? "http://localhost:8000").replace(/\/$/, "");
const LOGIN = process.env.OP_LOGIN;
const PASSWORD = process.env.OP_PASSWORD;
const PROJECT = process.env.OP_PROJECT ?? "demo-project";
const REPORT = process.env.E2E_REPORT ?? path.join(REPO, "docs/evaluation/suggested-component-e2e.md");
// The view set up by hand: open work packages assigned to me, by due date.
const VIEW = {
  f: [
    { n: "status", o: "o", v: [] },
    { n: "assignee", o: "=", v: ["me"] },
  ],
  t: "dueDate:asc",
};
// Generous because a development OpenProject draws its Angular pages slowly and the
// suggestion waits for the language model.
const LOAD_WAIT_MS = 120000;
const ANSWER_WAIT_MS = 300000;
const SAVE_WAIT_MS = 45000;
const DAY_MS = 24 * 60 * 60 * 1000;
const PLACED = ".aiw-component:not(.aiw-panel .aiw-component)";

const results = [];
const pageErrors = [];

function check(name, passed, detail = "") {
  results.push({ name, passed: Boolean(passed), detail: String(detail) });
  console.log(`${passed ? "PASS" : "FAIL"} ${name}${detail ? ` (${detail})` : ""}`);
}

function viewUrl() {
  return `${BASE_URL}/projects/${PROJECT}/work_packages?query_props=${encodeURIComponent(JSON.stringify(VIEW))}`;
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

// Each part runs in its own browser session: the widget offers a view once per session.
async function freshPage(browser) {
  const context = await browser.newContext({ viewport: { width: 1400, height: 1000 } });
  const page = await context.newPage();
  page.setDefaultNavigationTimeout(180000);
  page.setDefaultTimeout(LOAD_WAIT_MS);
  await signIn(page);
  // OpenProject's own sign-in page throws for API calls made before signing in.
  page.on("pageerror", (error) => pageErrors.push(`${error.message} at ${new URL(page.url()).pathname}`));
  const requests = [];
  page.on("request", function (request) {
    if (!request.url().startsWith(SERVICE_URL)) return;
    requests.push({ path: new URL(request.url()).pathname, method: request.method(), body: request.postData() });
  });
  return { context, page, requests };
}

async function openView(page) {
  await page.goto(viewUrl(), { waitUntil: "domcontentloaded" });
  await page.locator(".aiw-launcher").waitFor({ timeout: LOAD_WAIT_MS });
}

// The widget notes the view once it has read the saved query, which takes a while on a
// development build.
function viewNoted(page) {
  return page
    .waitForFunction(
      () =>
        Object.keys(localStorage).some(
          (name) => name.startsWith("aiw-signals:") && JSON.parse(localStorage.getItem(name)).views?.length > 0
        ),
      null,
      { timeout: LOAD_WAIT_MS }
    )
    .then(
      () => true,
      () => false
    );
}

function storedSignals(page) {
  return page.evaluate(function () {
    const key = Object.keys(localStorage).find((name) => name.startsWith("aiw-signals:"));
    return key ? JSON.parse(localStorage.getItem(key)) : null;
  });
}

// The view noted on this visit is copied to the two days before, as if the user had set
// the table up the same way then.
function backdateView(page) {
  return page.evaluate(function (day) {
    const key = Object.keys(localStorage).find((name) => name.startsWith("aiw-signals:"));
    if (!key) return 0;
    const signals = JSON.parse(localStorage.getItem(key));
    const today = signals.views?.at(-1);
    if (!today) return 0;
    const earlier = [2, 1].map((days) => ({ ...today, at: today.at - days * day }));
    signals.views = [...earlier, ...signals.views];
    signals.visits = [...earlier.map((view) => view.at), ...signals.visits];
    localStorage.setItem(key, JSON.stringify(signals));
    return new Set(signals.views.map((view) => new Date(view.at).toDateString())).size;
  }, DAY_MS);
}

async function openChat(page) {
  if (await page.locator(".aiw-panel").isHidden()) {
    await page.locator(".aiw-launcher").click();
  }
  await page.locator(".aiw-form").hover();
}

async function messages(page) {
  return page.locator(".aiw-messages > .aiw-message").allTextContents();
}

async function waitForMessage(page, pattern, timeout = SAVE_WAIT_MS) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    const found = (await messages(page)).find((text) => pattern.test(text));
    if (found) return found;
    await page.waitForTimeout(500);
  }
  return null;
}

function outcomes(requests) {
  return requests
    .filter((request) => request.path === "/suggestions/events")
    .map((request) => JSON.parse(request.body))
    .filter((event) => event.signal?.type === "view_repeated")
    .map((event) => event.outcome);
}

function stores(requests) {
  return requests.filter(
    (request) =>
      request.path === "/components/accept" || (request.method === "POST" && request.path.startsWith("/diffs"))
  );
}

// Sets up the view on "three days" and waits for the suggested component's preview.
async function suggest(browser, part) {
  const session = await freshPage(browser);
  const { page, requests } = session;
  await openView(page);
  const days = (await viewNoted(page)) ? await backdateView(page) : 0;
  await openView(page);
  const preview = page.locator(".aiw-preview");
  const shown = await preview
    .locator(".aiw-preview-reason")
    // The preview waits in the closed chat panel, with a dot on the launcher.
    .waitFor({ state: "attached", timeout: ANSWER_WAIT_MS })
    .then(
      () => true,
      () => false
    );
  const asked = requests.filter((request) => request.path === "/suggestions/component").length;
  check(
    `${part}: the view set up on ${days} days is previewed as a component`,
    shown,
    shown ? await preview.getAttribute("aria-label") : `${asked} proposal request(s); chat: ${(await messages(page)).at(-1)}`
  );
  if (!shown) {
    await session.context.close();
    return null;
  }
  check(
    `${part}: the launcher shows there is a suggestion`,
    (await page.locator(".aiw-launcher").getAttribute("data-suggestion")) === "true"
  );
  await openChat(page);
  return session;
}

async function notNow(browser) {
  const session = await suggest(browser, "Not now");
  if (!session) return;
  const { page, requests, context } = session;
  const preview = page.locator(".aiw-preview");

  const reason = await preview.locator(".aiw-preview-reason").textContent();
  check("the preview says why it was suggested", /^Suggested because you set up the table this way on /.test(reason), reason);
  const buttons = await preview.locator(".aiw-preview-actions button").allTextContents();
  check(
    "the preview offers Add, Not now and Stop suggestions",
    buttons.join("|") === "Add|Not now|Stop suggestions",
    buttons.join(", ")
  );
  const drawn = await preview
    .locator(".aiw-preview-body .aiw-component:not([data-state='loading'])")
    .waitFor({ timeout: LOAD_WAIT_MS })
    .then(
      () => preview.locator(".aiw-preview-body .aiw-component").getAttribute("data-state"),
      () => null
    );
  check("the preview reads live data from OpenProject", drawn && drawn !== "error", drawn ?? "still loading");
  check(
    "nothing is stored or placed while the preview is open",
    stores(requests).length === 0 && (await page.locator(PLACED).count()) === 0,
    `${stores(requests).length} store request(s), ${await page.locator(PLACED).count()} placed`
  );
  check("the shown suggestion is counted (T5.5)", outcomes(requests).includes("shown"), outcomes(requests).join(", "));

  await preview.locator(".aiw-suggestion-dismiss").click();
  const said = await waitForMessage(page, /^OK\. I won't suggest /);
  const snoozed = Object.keys((await storedSignals(page))?.snoozed ?? {});
  check(
    "Not now closes the preview and snoozes the view",
    Boolean(said) && (await preview.count()) === 0 && snoozed.some((key) => key.startsWith("view:")),
    said ?? (await messages(page)).at(-1)
  );
  check(
    "Not now stores nothing and is counted",
    stores(requests).length === 0 && outcomes(requests).includes("not_now"),
    outcomes(requests).join(", ")
  );
  await context.close();
}

async function add(browser) {
  const session = await suggest(browser, "Add");
  if (!session) return;
  const { page, requests, context } = session;
  check("nothing is stored before Add", stores(requests).length === 0, `${stores(requests).length} store request(s)`);

  await page.locator(".aiw-preview .aiw-preview-add").click();
  const done = await waitForMessage(page, /^Done: /);
  const placed = await page
    .locator(PLACED)
    .first()
    .waitFor({ timeout: LOAD_WAIT_MS })
    .then(
      () => page.locator(PLACED).first().getAttribute("data-component-id"),
      () => null
    );
  check(
    "Add stores the component and places it on the page",
    Boolean(done) && Boolean(placed) && requests.some((request) => request.path === "/components/accept"),
    `${placed ?? "nothing placed"}; ${done ?? (await messages(page)).at(-1)}`
  );
  check("Add is counted (T5.5)", outcomes(requests).includes("accepted"), outcomes(requests).join(", "));

  if (placed) {
    await page.locator(".aiw-undo").click();
    const removed = await page
      .locator(`${PLACED}[data-component-id="${placed}"]`)
      .waitFor({ state: "detached", timeout: SAVE_WAIT_MS })
      .then(
        () => true,
        () => false
      );
    check("Undo removes the added component", removed, (await messages(page)).at(-1));
  }
  await context.close();
}

async function stop(browser) {
  const session = await suggest(browser, "Stop suggestions");
  if (!session) return;
  const { page, requests, context } = session;

  await page.locator(".aiw-preview .aiw-suggestion-off").click();
  const said = await waitForMessage(page, /^Suggestions are off/);
  check(
    "Stop suggestions closes the preview and deletes what was noted",
    Boolean(said) && (await page.locator(".aiw-preview").count()) === 0 && (await storedSignals(page)) === null,
    said ?? (await messages(page)).at(-1)
  );
  check("Stop suggestions turns the panel switch off", !(await page.locator(".aiw-signal-switch").isChecked()));
  check(
    "Stop suggestions stores nothing and is counted",
    stores(requests).length === 0 && outcomes(requests).includes("stopped"),
    outcomes(requests).join(", ")
  );

  await page.locator(".aiw-signal-switch").check();
  await waitForMessage(page, /^Suggestions are on/);
  await context.close();
}

function writeReport(startedAt) {
  const passed = results.filter((result) => result.passed).length;
  const rows = results
    .map((result) => `| ${result.passed ? "pass" : "FAIL"} | ${result.name} | ${result.detail.replace(/\|/g, "\\|")} |`)
    .join("\n");
  const report = `# Suggested component E2E (T7.9)

Run on ${startedAt.slice(0, 10)} against ${BASE_URL} with the service at ${SERVICE_URL},
project \`${PROJECT}\`. ${passed} of ${results.length} checks passed.

The view set up by hand: \`${JSON.stringify(VIEW)}\` (open work packages assigned to me,
by due date). Each part opens it once, copies the view the widget noted to the two days
before, as T5.3's run seeds earlier visits, and opens it again in the same browser session.

| Result | Check | Detail |
|---|---|---|
${rows}

## Running it

OpenProject, the adaptive UI service (migrated to the latest revision, with a language
model key) and its database must be up, with suggestions on for the account
(Administration → Plugins → Adaptive intent widget). The account must not use two-factor
authentication.

    OP_LOGIN=… OP_PASSWORD=… OP_PROJECT=demo-project node widget/e2e/suggested-component.e2e.js

\`HEADED=true\` shows the browser. Each of the three parts asks the model for one
component. The run leaves no component and turns suggestions back on.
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
    for (const part of [notNow, add, stop]) {
      try {
        await part(browser);
      } catch (error) {
        check(`${part.name} finishes`, false, error.message.split("\n")[0]);
      }
    }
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
