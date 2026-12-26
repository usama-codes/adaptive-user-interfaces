//-- copyright
// Adaptive UI for OpenProject
// Copyright (C) 2026 the Adaptive UI Team
//
// This program is free software; you can redistribute it and/or modify it under
// the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.
//++

"use strict";

// Places a component in every slot of widget/component-slots.js on a live
// OpenProject. See docs/evaluation/component-slots-e2e.md for the setup and the
// last result. The adaptive UI service does not need to run.

const fs = require("node:fs");
const path = require("node:path");

const REPO = path.resolve(__dirname, "../..");
const { chromium } = require(path.join(REPO, "frontend/node_modules/playwright"));
const Slots = require(path.join(REPO, "widget/component-slots.js"));

const BASE_URL = (process.env.OP_URL ?? "http://localhost:3000").replace(/\/$/, "");
const LOGIN = process.env.OP_LOGIN;
const PASSWORD = process.env.OP_PASSWORD;
const PROJECT = process.env.OP_PROJECT ?? "demo-project";
const REPORT = process.env.E2E_REPORT ?? path.join(REPO, "docs/evaluation/component-slots-e2e.md");
const EXAMPLES_DIR = path.join(REPO, "adaptive_ui_service/schemas/component_examples");
// Generous because a development OpenProject draws its Angular pages slowly.
const PLACE_WAIT_MS = 60000;
const LOAD_WAIT_MS = 45000;
// The page's own table, board or calendar keeps at least this much height in view.
const MIN_CONTENT_PX = 150;

const results = [];
const pageErrors = [];
let collectErrors = false;

function check(name, passed, detail = "") {
  results.push({ name, passed: Boolean(passed), detail: String(detail) });
  console.log(`${passed ? "PASS" : "FAIL"} ${name}${detail ? ` (${detail})` : ""}`);
}

function slotSpec(pageName, slot) {
  return {
    spec_version: 1,
    id: `e2e-${pageName}-${slot}`.replace(/_/g, "-"),
    page: pageName,
    slot,
    title: `E2E ${pageName} ${slot}`,
    block: "card",
    card: { mode: "count" },
    source: { name: "work_packages", scope: "all_projects", limit: 1 },
    fields: [{ field: "subject" }],
    actions: [],
  };
}

function examples() {
  return fs
    .readdirSync(EXAMPLES_DIR)
    .filter((name) => name.endsWith(".json"))
    .map((name) => JSON.parse(fs.readFileSync(path.join(EXAMPLES_DIR, name), "utf8")));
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

async function firstLink(page, indexPath, pattern) {
  await page.goto(`${BASE_URL}${indexPath}`, { waitUntil: "domcontentloaded" });
  const hrefs = await page.$$eval("a[href]", (links) => links.map((link) => link.getAttribute("href")));
  return hrefs.map((href) => href.replace(BASE_URL, "")).find((href) => pattern.test(href)) ?? null;
}

async function firstWorkPackage(page) {
  await page.goto(`${BASE_URL}/projects/${PROJECT}`, { waitUntil: "domcontentloaded" });
  return page.evaluate(async (project) => {
    const response = await fetch(`/api/v3/projects/${project}/work_packages?pageSize=1`, {
      headers: { Accept: "application/hal+json" },
    });
    const body = await response.json();
    return body._embedded?.elements?.[0]?.id ?? null;
  }, PROJECT);
}

async function stops(page) {
  const wp = await firstWorkPackage(page);
  if (!wp) throw new Error(`Project ${PROJECT} has no work package; the work package page needs one.`);
  const board = await firstLink(page, `/projects/${PROJECT}/boards`, /^\/projects\/[^/]+\/boards\/\d+$/);
  const calendar =
    (await firstLink(page, `/projects/${PROJECT}/calendars`, /^\/projects\/[^/]+\/calendars\/\d+$/)) ??
    `/projects/${PROJECT}/calendars/new`;

  return [
    { url: `/projects/${PROJECT}/work_packages`, pages: ["work_packages"] },
    { url: `/projects/${PROJECT}/work_packages/details/${wp}/overview`, pages: ["work_packages", "work_package"], only: { work_package: ["details_panel"] } },
    { url: `/projects/${PROJECT}/work_packages/${wp}/activity`, pages: ["work_package"] },
    { url: `/projects/${PROJECT}/gantt`, pages: ["gantt"] },
    board ? { url: board, pages: ["boards"] } : { missing: "boards", reason: `project ${PROJECT} has no board` },
    { url: calendar, pages: ["calendar"] },
    { url: `/projects/${PROJECT}`, pages: ["project_overview"] },
    { url: "/my/page", pages: ["my_page"] },
    { url: "/my/work", pages: ["time_tracking"] },
    { url: `/projects/${PROJECT}/meetings`, pages: ["meetings"] },
  ];
}

function specsFor(stop, allExamples) {
  const specs = [];
  for (const pageName of stop.pages) {
    const slots = stop.only?.[pageName] ?? Object.keys(Slots.SLOTS[pageName]);
    slots.forEach((slot) => specs.push({ spec: slotSpec(pageName, slot), kind: "slot" }));
    allExamples
      .filter((example) => example.page === pageName && slots.includes(example.slot))
      .forEach((example) => specs.push({ spec: example, kind: "example" }));
  }
  return specs;
}

async function mount(page, specs) {
  return page.evaluate(
    async ({ specs, placeMs, loadMs }) => {
      const root = document.getElementById("adaptive-intent-widget-root");
      const projectId = Number(root?.dataset.projectId) || undefined;
      window.__aiwE2eSlots?.stop();
      const unplaced = [];
      const slots = window.AdaptiveComponentSlots.create({
        projectId,
        unplacedAfterMs: placeMs,
        onUnplaced: (spec, reason) => unplaced.push(`${spec.id}: ${reason}`),
      });
      window.__aiwE2eSlots = slots;
      slots.sync(specs);
      const placements = await Promise.all(specs.map((spec) => slots.placement(spec)));
      const started = Date.now();
      const busy = () => document.querySelector('.aiw-slot [data-state="loading"]');
      while (busy() && Date.now() - started < loadMs) {
        await new Promise((resolve) => setTimeout(resolve, 250));
      }
      return specs.map((spec, index) => {
        const host = document.querySelector(`[data-aiw-component="${spec.id}"]`);
        const box = host?.getBoundingClientRect();
        const component = host?.querySelector(".aiw-component");
        return {
          id: spec.id,
          status: placements[index].status,
          visible: Boolean(host && box.width > 0 && box.height > 0),
          state: component?.getAttribute("data-state") ?? "none",
          parent: host?.parentElement
            ? `${host.parentElement.tagName.toLowerCase()}${host.parentElement.id ? `#${host.parentElement.id}` : ""}`
            : "",
          unplaced,
        };
      });
    },
    { specs, placeMs: PLACE_WAIT_MS, loadMs: LOAD_WAIT_MS }
  );
}

// How much of the list pages' own content is on screen; null on other pages.
function visibleContent(page) {
  return page.evaluate(() => {
    const content = document.querySelector(".work-packages-partitioned-page--content-container");
    if (!content) return null;
    const box = content.getBoundingClientRect();
    const frame = content.parentElement.getBoundingClientRect();
    const bottom = Math.min(box.bottom, frame.bottom, window.innerHeight);
    return Math.max(0, Math.round(bottom - Math.max(box.top, frame.top, 0)));
  });
}

async function checkStop(page, stop, allExamples) {
  if (stop.missing) {
    check(`${stop.missing}: page found`, false, stop.reason);
    return;
  }

  await page.goto(`${BASE_URL}${stop.url}`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("#adaptive-intent-widget-root .aiw-launcher");
  const loaded = await page.evaluate(() => typeof window.AdaptiveComponentSlots === "object");
  if (!loaded) {
    check(`${stop.url}: slots module loaded`, false, "window.AdaptiveComponentSlots is missing");
    return;
  }

  const wanted = specsFor(stop, allExamples);
  const placed = await mount(page, wanted.map((entry) => entry.spec));
  placed.forEach((result, index) => {
    const { spec, kind } = wanted[index];
    const label = kind === "slot" ? `${spec.page} / ${spec.slot}` : `example ${spec.id} (${spec.page} / ${spec.slot})`;
    check(
      `${label} at ${stop.url}`,
      result.status === "placed" && result.visible,
      `placement ${result.status}, ${result.visible ? "visible" : "not visible"}, state ${result.state}, in ${result.parent || "nothing"}`
    );
  });

  const content = await visibleContent(page);
  if (content !== null) {
    check(
      `${stop.url}: the page's own content stays in view under ${placed.length} component(s)`,
      content >= MIN_CONTENT_PX,
      `${content}px in view`
    );
  }

  await page.evaluate(() => window.__aiwE2eSlots.sync([]));
  const left = await page.$$eval(".aiw-slot", (hosts) => hosts.length);
  check(`${stop.url}: removing the components leaves nothing behind`, left === 0, `${left} left`);
}

async function checkInPageNavigation(page) {
  await page.goto(`${BASE_URL}/projects/${PROJECT}/work_packages`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("#adaptive-intent-widget-root .aiw-launcher");
  const specs = [slotSpec("work_packages", "page_top"), slotSpec("work_package", "details_panel")];
  const before = await mount(page, specs);
  check(
    "Before in-page navigation, only the table's component shows",
    before[0].visible && before[1].status === "elsewhere",
    `table ${before[0].status}, details panel ${before[1].status}`
  );

  await page.evaluate(() => {
    window.__aiwE2eSamePage = true;
  });
  const opened = await page.evaluate(() => {
    const link = document.querySelector(".wp-table--details-link");
    link?.click();
    return Boolean(link);
  });
  if (!opened) {
    check("In-page navigation to the details panel", false, "no work package row with a details link");
    return;
  }

  const shown = await page
    .waitForFunction(
      (ids) => {
        const panel = document.querySelector(`[data-aiw-component="${ids[1]}"]`);
        return Boolean(
          location.pathname.includes("/details/") &&
            panel?.getBoundingClientRect().height > 0 &&
            document.querySelector(`[data-aiw-component="${ids[0]}"]`)
        );
      },
      specs.map((spec) => spec.id),
      { timeout: PLACE_WAIT_MS }
    )
    .then(() => true)
    .catch(() => false);
  const samePage = await page.evaluate(() => window.__aiwE2eSamePage === true);
  check(
    "After opening the details panel in the page, its component appears and the table's stays",
    shown && samePage,
    `${shown ? "both shown" : "not both shown"}, ${samePage ? "no page load" : "the page reloaded"}`
  );
}

async function checkMissingSlot(page) {
  await page.goto(`${BASE_URL}/projects/${PROJECT}/meetings`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector("#adaptive-intent-widget-root .aiw-launcher");
  const errorsBefore = pageErrors.length;
  const outcome = await page.evaluate(async () => {
    document.querySelector("turbo-frame#meetings-index-results")?.remove();
    const unplaced = [];
    const slots = window.AdaptiveComponentSlots.create({
      unplacedAfterMs: 500,
      onUnplaced: (spec, reason) => unplaced.push(reason),
    });
    const spec = {
      spec_version: 1, id: "e2e-missing", page: "meetings", slot: "page_top", title: "Missing",
      block: "card", card: { mode: "count" }, source: { name: "work_packages" }, fields: [{ field: "subject" }], actions: [],
    };
    slots.sync([spec]);
    const placement = await slots.placement(spec);
    slots.stop();
    return { status: placement.status, unplaced };
  });
  check(
    "A slot missing from the page is reported, without an error",
    outcome.status === "unplaced" && outcome.unplaced.join() === "missing_slot" && pageErrors.length === errorsBefore,
    `placement ${outcome.status}, reported ${outcome.unplaced.join() || "nothing"}`
  );
}

async function run(page) {
  await signIn(page);
  collectErrors = true;
  const allExamples = examples();
  for (const stop of await stops(page)) {
    await checkStop(page, stop, allExamples);
  }
  await checkInPageNavigation(page);
  await checkMissingSlot(page);
  check("No script errors on any page", pageErrors.length === 0, pageErrors.slice(0, 3).join(" / "));
}

function writeReport(error) {
  const passed = results.filter((result) => result.passed).length;
  const rows = results.map(
    (result) =>
      `| ${result.passed ? "Pass" : "**Fail**"} | ${result.name.replace(/\|/g, "\\|")} | ${result.detail.replace(/\s+/g, " ").replace(/\|/g, "\\|")} |`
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
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    page.on("pageerror", (error) => {
      if (collectErrors) pageErrors.push(`${new URL(page.url()).pathname}: ${error.message}`);
    });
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
