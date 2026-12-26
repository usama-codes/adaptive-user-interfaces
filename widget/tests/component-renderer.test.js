//-- copyright
// Adaptive UI for OpenProject
// Copyright (C) 2026 the Adaptive UI Team
//
// This program is free software; you can redistribute it and/or modify it under
// the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.
//++

"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const renderer = require("../component-renderer.js");
const {
  fakeFetch,
  fakeActions,
  changeBySomeoneElse,
  createStore,
  response,
  STATUSES,
} = require("./fixtures/component-api.js");

const EXAMPLES_DIR = path.join(__dirname, "../../adaptive_ui_service/schemas/component_examples");
const PROJECT_ID = 7;

function loadExamples() {
  return fs
    .readdirSync(EXAMPLES_DIR)
    .filter((name) => name.endsWith(".json"))
    .sort()
    .map((name) => JSON.parse(fs.readFileSync(path.join(EXAMPLES_DIR, name), "utf8")));
}

const EXAMPLES = loadExamples().filter((spec) => spec.spec_version === 1);
const EDITABLE_EXAMPLES = loadExamples().filter((spec) => spec.spec_version === 2);

function example(id) {
  const spec = EXAMPLES.find((item) => item.id === id);
  assert.ok(spec, `example ${id} exists`);
  return structuredClone(spec);
}

// ---- A minimal DOM. Setting HTML throws, so any use of it fails the test. ----

function htmlForbidden() {
  throw new Error("The renderer must never insert HTML");
}

class FakeText {
  constructor(text) {
    this.nodeType = 3;
    this.textContent = String(text);
  }
}

class FakeElement {
  constructor(document, tagName, namespaceURI = "http://www.w3.org/1999/xhtml") {
    this.ownerDocument = document;
    this.nodeType = 1;
    this.tagName = tagName.toUpperCase();
    this.namespaceURI = namespaceURI;
    this.childNodes = [];
    this.attributes = {};
    this.listeners = {};
    this.className = "";
  }

  get children() {
    return this.childNodes.filter((node) => node.nodeType === 1);
  }

  get textContent() {
    return this.childNodes.map((node) => node.textContent).join("");
  }

  set textContent(value) {
    this.childNodes = value === "" ? [] : [new FakeText(value)];
  }

  set innerHTML(value) {
    htmlForbidden();
  }

  get innerHTML() {
    return htmlForbidden();
  }

  set outerHTML(value) {
    htmlForbidden();
  }

  insertAdjacentHTML() {
    htmlForbidden();
  }

  appendChild(node) {
    assert.ok(node instanceof FakeElement || node instanceof FakeText, "only nodes are appended");
    this.childNodes.push(node);
    return node;
  }

  append(...nodes) {
    nodes.forEach((node) => this.appendChild(node));
  }

  replaceChildren(...nodes) {
    this.childNodes = [];
    nodes.forEach((node) => this.appendChild(node));
  }

  setAttribute(name, value) {
    this.attributes[name] = String(value);
  }

  getAttribute(name) {
    return this.attributes[name] ?? null;
  }

  addEventListener(type, listener) {
    (this.listeners[type] ??= []).push(listener);
  }

  click() {
    (this.listeners.click ?? []).forEach((listener) => listener({ type: "click" }));
  }
}

function fakeDocument() {
  const document = {
    documentElement: { lang: "en" },
    createElement: (tag) => new FakeElement(document, tag),
    createElementNS: (namespace, tag) => new FakeElement(document, tag, namespace),
    write: htmlForbidden,
  };
  return document;
}

function container() {
  return fakeDocument().createElement("div");
}

function all(node, predicate) {
  const found = [];
  (function walk(current) {
    current.children.forEach(function (child) {
      if (predicate(child)) {
        found.push(child);
      }
      walk(child);
    });
  })(node);
  return found;
}

function byClass(node, className) {
  return all(node, (child) => child.className.split(" ").includes(className));
}

function one(node, className) {
  const [found] = byClass(node, className);
  assert.ok(found, `.${className} is rendered`);
  return found;
}

async function draw(spec, fetch = fakeFetch(), options = {}) {
  const root = container();
  const handle = renderer.render(root, spec, { projectId: PROJECT_ID, fetch, ...options });
  await handle.ready;
  return { root, handle, fetch };
}

// A fetch whose answers can be changed between calls.
function switchableFetch(initial) {
  let current = initial;
  const fetch = (...args) => current(...args);
  fetch.use = (next) => {
    current = next;
  };
  return fetch;
}

// ---- The 10 example specs from T6.1 ----

test("T6.1 ships 10 example specs covering every block", () => {
  assert.equal(EXAMPLES.length, 10);
  assert.deepEqual(new Set(EXAMPLES.map((spec) => spec.block)), new Set(renderer.BLOCKS));
});

const EXPECTED = {
  "my-open-tasks": { rows: ["aiw-component__item", 4], text: ["Draft the release notes", "Due: "] },
  "overdue-card": { figure: "1", text: ["work package"] },
  "milestones-due": { rows: ["aiw-component__item", 1], text: ["Beta launch", "Due: "] },
  "open-bugs-board": { rows: ["aiw-component__board-card", 4], text: ["In progress", "New", "On hold", "Immediate"] },
  "open-versions": { rows: ["TR", 3], text: ["Name", "Start", "Finish", "1.0 Beta", "1.1"] },
  "week-time-entries": { rows: ["TR", 7], text: ["Date", "Work package", "1.5 h", "0.75 h", "Mobile app"] },
  "project-team": { rows: ["aiw-component__item", 4], text: ["Ayesha Khan", "Member, Reviewer"] },
  "upcoming-meetings": { rows: ["aiw-component__item", 3], text: ["Sprint review", "Planning <i>Q1</i>", "Room 2.14"] },
  "status-pie": { rows: ["aiw-component__legend-item", 4], text: ["New", "5", "In progress", "3", "Closed"] },
  "hours-by-project": { rows: ["RECT", 3], text: ["Website relaunch", "4.25 h", "Internal tools", "4 h"] },
};

for (const spec of EXAMPLES) {
  test(`example spec ${spec.id} (${spec.block}) renders with data`, async () => {
    const { root, handle } = await draw(structuredClone(spec));
    const expected = EXPECTED[spec.id];
    assert.ok(expected, `expectations exist for ${spec.id}`);

    assert.equal(handle.state, "ready");
    assert.equal(one(root, "aiw-component").getAttribute("data-block"), spec.block);
    assert.equal(one(root, "aiw-component__title").textContent, spec.title);

    if (expected.rows) {
      const [kind, count] = expected.rows;
      const rows = kind === kind.toUpperCase() ? all(root, (node) => node.tagName === kind) : byClass(root, kind);
      assert.equal(rows.length, count, `${spec.id} shows ${count} ${kind}`);
    }
    if (expected.figure) {
      assert.equal(one(root, "aiw-component__figure").textContent, expected.figure);
    }
    for (const text of expected.text) {
      assert.ok(root.textContent.includes(text), `${spec.id} shows "${text}"`);
    }
  });
}

test("every example spec renders with every chart drawn as SVG", async () => {
  for (const spec of EXAMPLES.filter((item) => item.block === "chart")) {
    const { root } = await draw(structuredClone(spec));
    const svg = all(root, (node) => node.tagName === "SVG");
    assert.equal(svg.length, 1);
    assert.equal(svg[0].namespaceURI, "http://www.w3.org/2000/svg");
    assert.equal(svg[0].getAttribute("role"), "img");
  }
});

// ---- Requests ----

test("reads from /api/v3 in the user's session with the spec's filters, sort and limit", async () => {
  const { fetch } = await draw(example("open-bugs-board"));
  assert.equal(fetch.calls.length, 1);
  const { url, init } = fetch.calls[0];
  const parsed = new URL(url, "http://op.test");

  assert.equal(parsed.pathname, `/api/v3/projects/${PROJECT_ID}/work_packages`);
  assert.deepEqual(JSON.parse(parsed.searchParams.get("filters")), [
    { type: { operator: "=", values: ["Bug"] } },
    { status: { operator: "o", values: [] } },
  ]);
  assert.deepEqual(JSON.parse(parsed.searchParams.get("sortBy")), [["priority", "desc"]]);
  assert.equal(parsed.searchParams.get("pageSize"), "50");
  assert.equal(init.method, "GET");
  assert.equal(init.credentials, "same-origin");
  assert.equal(init.headers["X-Requested-With"], "XMLHttpRequest");
});

test("each source reads its own endpoint, narrowed to the project when scoped to it", () => {
  const request = (id, projectId = PROJECT_ID) => renderer.buildRequest(example(id), { projectId });
  const parse = (url) => new URL(url, "http://op.test");

  assert.equal(parse(request("week-time-entries")).pathname, "/api/v3/time_entries");
  assert.ok(!request("week-time-entries").includes("project"), "all_projects adds no project filter");
  assert.equal(parse(request("open-versions")).pathname, `/api/v3/projects/${PROJECT_ID}/versions`);

  const meetings = parse(request("upcoming-meetings"));
  assert.equal(meetings.pathname, "/api/v3/meetings");
  assert.deepEqual(JSON.parse(meetings.searchParams.get("filters")).at(-1), {
    project: { operator: "=", values: [String(PROJECT_ID)] },
  });
  assert.equal(parse(request("project-team")).pathname, "/api/v3/memberships");

  const me = example("my-open-tasks");
  me.source = { name: "current_user" };
  assert.equal(renderer.buildRequest(me, {}), "/api/v3/users/me");
});

test("a project id that is not a number is never put into the request", () => {
  for (const projectId of ["../admin", "7/../../users", "", undefined]) {
    assert.throws(() => renderer.buildRequest(example("open-versions"), { projectId }), { kind: "no_project" });
  }
});

test("a project-scoped component outside a project says so and reads nothing", async () => {
  const fetch = fakeFetch();
  const { root, handle } = await draw(example("open-versions"), fetch, { projectId: "" });
  assert.equal(handle.state, "error");
  assert.equal(fetch.calls.length, 0);
  assert.ok(root.textContent.includes("Open it inside a project"));
});

// ---- Loading, empty and error states ----

test("shows a loading state while OpenProject answers", async () => {
  const root = container();
  const handle = renderer.render(root, example("my-open-tasks"), { projectId: PROJECT_ID, fetch: fakeFetch({ delay: 5 }) });
  assert.equal(handle.state, "loading");
  assert.equal(one(root, "aiw-component__state--loading").getAttribute("role"), "status");
  assert.equal(one(root, "aiw-component__body").getAttribute("aria-busy"), "true");
  await handle.ready;
  assert.equal(handle.state, "ready");
  assert.equal(one(root, "aiw-component__body").getAttribute("aria-busy"), "false");
});

test("shows an empty state when nothing matches", async () => {
  const empty = () => Promise.resolve(response(200, { _type: "Collection", total: 0, _embedded: { elements: [] } }));
  const { root, handle } = await draw(example("my-open-tasks"), empty);
  assert.equal(handle.state, "empty");
  assert.equal(one(root, "aiw-component__state--empty").textContent, "No work packages to show.");
});

test("a count card shows zero rather than an empty state", async () => {
  const empty = () => Promise.resolve(response(200, { _type: "Collection", total: 0, _embedded: { elements: [] } }));
  const { root, handle } = await draw(example("overdue-card"), empty);
  assert.equal(handle.state, "ready");
  assert.equal(one(root, "aiw-component__figure").textContent, "0");
  assert.equal(one(root, "aiw-component__caption").textContent, "work packages");
});

test("a 403 from OpenProject shows a clear permission message", async () => {
  const { root, handle } = await draw(example("week-time-entries"), fakeFetch({ status: 403 }));
  assert.equal(handle.state, "error");
  const error = one(root, "aiw-component__state--error");
  assert.equal(error.getAttribute("role"), "alert");
  assert.equal(
    one(error, "aiw-component__message").textContent,
    "You don't have permission to see this in OpenProject."
  );
});

test("acceptance: a 403 after a successful load never shows the earlier data", async () => {
  const fetch = switchableFetch(fakeFetch());
  const { root, handle } = await draw(example("my-open-tasks"), fetch);
  assert.equal(handle.state, "ready");
  assert.ok(root.textContent.includes("Draft the release notes"));

  fetch.use(fakeFetch({ status: 403 }));
  const refreshing = handle.refresh();
  assert.ok(!root.textContent.includes("Draft the release notes"), "old rows go before the request");
  await refreshing;

  assert.equal(handle.state, "error");
  assert.ok(root.textContent.includes("You don't have permission"));
  for (const subject of ["Draft the release notes", "Fix broken image upload", "Write onboarding copy"]) {
    assert.ok(!root.textContent.includes(subject), `"${subject}" is not shown`);
  }
  assert.equal(byClass(root, "aiw-component__item").length, 0);
});

test("acceptance: a slow earlier response arriving after a 403 is ignored", async () => {
  const fetch = switchableFetch(fakeFetch({ delay: 30 }));
  const root = container();
  const handle = renderer.render(root, example("my-open-tasks"), { projectId: PROJECT_ID, fetch });
  const first = handle.ready;

  fetch.use(fakeFetch({ status: 403 }));
  await handle.refresh();
  await first;
  await new Promise((resolve) => setTimeout(resolve, 40));

  assert.equal(handle.state, "error");
  assert.ok(!root.textContent.includes("Draft the release notes"));
  assert.ok(root.textContent.includes("You don't have permission"));
});

test("other failures say what happened, and Try again reloads", async () => {
  const fetch = switchableFetch(fakeFetch({ status: 500 }));
  const { root, handle } = await draw(example("open-versions"), fetch);
  assert.ok(root.textContent.includes("couldn't load this (error 500)"));

  fetch.use(() => Promise.reject(new TypeError("Failed to fetch")));
  one(root, "aiw-component__retry").click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.ok(root.textContent.includes("Couldn't reach OpenProject"));

  fetch.use(fakeFetch());
  one(root, "aiw-component__retry").click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(handle.state, "ready");
  assert.ok(root.textContent.includes("1.0 Beta"));
});

test("a 401 asks the user to sign in again", async () => {
  const { root } = await draw(example("open-versions"), fakeFetch({ status: 401 }));
  assert.ok(root.textContent.includes("Sign in again"));
});

test("a reply that is not a collection shows an error, not a crash", async () => {
  const odd = () => Promise.resolve(response(200, { _type: "Error" }));
  const { root, handle } = await draw(example("open-versions"), odd);
  assert.equal(handle.state, "error");
  assert.ok(root.textContent.includes("can't read"));
});

test("a spec this renderer does not support is refused without reading data", async () => {
  const unknownBlock = { ...example("open-versions"), block: "iframe" };
  const bugs = editable("edit-bug-status");
  const refused = [
    unknownBlock,
    null,
    { ...example("open-versions"), actions: [{ type: "change_status" }] },
    { ...bugs, spec_version: 3 },
    { ...bugs, actions: [] },
    { ...bugs, actions: [{ type: "delete_work_package" }] },
    { ...bugs, actions: [{ type: "change_status" }, { type: "change_status" }] },
    { ...bugs, actions: [{ type: "change_assignee" }] },
    { ...bugs, actions: [{ type: "log_time" }] },
    { ...bugs, source: { ...bugs.source, name: "versions" } },
    { ...editable("log-my-time"), card: { mode: "count" } },
    { ...editable("move-cards-by-status"), actions: [{ type: "change_assignee" }] },
  ];
  for (const spec of refused) {
    const fetch = fakeFetch();
    const { root, handle } = await draw(spec, fetch);
    assert.equal(handle.state, "error");
    assert.equal(fetch.calls.length, 0);
    assert.ok(root.textContent.includes("can't be shown"));
  }
});

test("destroy stops a pending request from drawing", async () => {
  const root = container();
  const handle = renderer.render(root, example("my-open-tasks"), { projectId: PROJECT_ID, fetch: fakeFetch({ delay: 5 }) });
  handle.destroy();
  await handle.ready;
  assert.equal(root.childNodes.length, 0);
});

// ---- Text is text ----

test("text from OpenProject and the spec is inserted as text, never as HTML", async () => {
  const board = example("open-bugs-board");
  board.title = "Bugs & more";
  const { root } = await draw(board);

  assert.ok(root.textContent.includes("Login fails when the name contains <script>alert(1)</script>"));
  assert.ok(root.textContent.includes("Search results are empty <b>sometimes</b>"));
  const injected = all(root, (node) => ["SCRIPT", "B", "IMG", "IFRAME"].includes(node.tagName));
  assert.deepEqual(injected, []);
  assert.equal(one(root, "aiw-component__title").textContent, "Bugs & more");
});

test("the renderer's source never touches an HTML sink", () => {
  const source = fs.readFileSync(path.join(__dirname, "../component-renderer.js"), "utf8");
  for (const sink of ["innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "DOMParser", "eval("]) {
    assert.ok(!source.includes(sink), `component-renderer.js does not use ${sink}`);
  }
});

// ---- Values ----

test("durations, links and labels are shown the way OpenProject shows them", () => {
  assert.equal(renderer.hoursFrom("PT1H30M"), 1.5);
  assert.equal(renderer.hoursFrom("P1DT2H"), 26);
  assert.equal(renderer.hoursFrom("PT45M"), 0.75);
  assert.equal(renderer.hoursFrom("soon"), null);

  const row = {
    hours: "PT2H15M",
    subject: "Plain",
    _links: { assignee: { href: null }, roles: [{ title: "Member" }, { title: "Reviewer" }], status: { title: "New" } },
  };
  assert.equal(renderer.displayValue(row, "hours"), "2.25 h");
  assert.equal(renderer.displayValue(row, "assignee"), "");
  assert.equal(renderer.displayValue(row, "roles"), "Member, Reviewer");
  assert.equal(renderer.displayValue(row, "status"), "New");

  assert.equal(renderer.humanize("dueDate"), "Due date");
  assert.equal(renderer.humanize("workPackage"), "Work package");
  assert.equal(renderer.humanize("customField12"), "Custom field 12");
});

test("charts group rows and sum durations", () => {
  const rows = [
    { hours: "PT1H", _links: { project: { title: "A" } } },
    { hours: "PT30M", _links: { project: { title: "A" } } },
    { hours: "PT2H", _links: { project: { title: "B" } } },
    { hours: "PT1H", _links: { project: { href: null } } },
  ];
  assert.deepEqual(renderer.aggregate(rows, "project", "sum", "hours"), [
    { label: "A", value: 1.5 },
    { label: "B", value: 2 },
    { label: "(none)", value: 1 },
  ]);
  assert.deepEqual(renderer.aggregate(rows, "project"), [
    { label: "A", value: 2 },
    { label: "B", value: 1 },
    { label: "(none)", value: 1 },
  ]);
});

// ---- Editing (T7.7) ----

function editable(id) {
  const spec = EDITABLE_EXAMPLES.find((item) => item.id === id);
  assert.ok(spec, `example ${id} exists`);
  return structuredClone(spec);
}

async function flush() {
  for (let i = 0; i < 10; i += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
}

const TODAY = new Date(2026, 11, 24, 12);

async function drawEditable(id, { mode, fetch = fakeFetch(), spec = editable(id) } = {}) {
  const runAction = fakeActions(fetch, { mode });
  const drawn = await draw(spec, fetch, { runAction, now: () => TODAY });
  return { ...drawn, runAction, spec };
}

function rowWith(root, text) {
  const rows = all(root, (node) => ["TR", "LI"].includes(node.tagName) && node.textContent.includes(text));
  assert.ok(rows.length, `a row with "${text}" is shown`);
  return rows[0];
}

function editButton(node, label) {
  const [button] = byClass(node, "aiw-edit__value").filter((item) =>
    item.getAttribute("aria-label").startsWith(`Change ${label} of`)
  );
  assert.ok(button, `${label} can be edited`);
  return button;
}

function noticeText(root) {
  return byClass(root, "aiw-component__notice")[0]?.textContent ?? "";
}

function key(node, name) {
  (node.listeners.keydown ?? []).forEach((listener) => listener({ key: name, preventDefault() {} }));
}

test("every T7.1 example spec renders, with edit controls only for its actions", async () => {
  assert.equal(EDITABLE_EXAMPLES.length, 6);
  const expected = {
    "comment-on-overdue": { cells: 0, forms: ["Comment"] },
    "edit-bug-status": { cells: ["Status"], forms: [] },
    "log-my-time": { cells: 0, forms: ["Log time"] },
    "move-cards-by-status": { cells: 0, forms: [] },
    "plan-dates": { cells: ["Assignee", "Start date", "Due date"], forms: [] },
    "update-my-progress": { cells: ["% complete"], forms: [] },
  };
  for (const spec of EDITABLE_EXAMPLES) {
    const { root, handle } = await drawEditable(spec.id);
    assert.equal(handle.state, "ready", spec.id);

    const labels = new Set(
      byClass(root, "aiw-edit__value").map((button) =>
        /^Change (.+?) of/.exec(button.getAttribute("aria-label"))[1]
      )
    );
    const want = expected[spec.id];
    assert.deepEqual([...labels].sort(), want.cells === 0 ? [] : [...want.cells].sort(), spec.id);
    const forms = new Set(byClass(root, "aiw-edit__open").map((button) => button.textContent));
    assert.deepEqual([...forms], want.forms, spec.id);
    assert.equal(byClass(root, "aiw-edit__move-open").length > 0, spec.block === "board", spec.id);
  }
});

test("without runAction a v2 spec renders read-only", async () => {
  for (const spec of EDITABLE_EXAMPLES) {
    const { root, handle } = await draw(structuredClone(spec));
    assert.equal(handle.state, "ready", spec.id);
    assert.equal(
      byClass(root, "aiw-edit").length + byClass(root, "aiw-edit__forms").length + byClass(root, "aiw-edit__move").length,
      0,
      spec.id
    );
    assert.equal(all(root, (node) => node.getAttribute("draggable") === "true").length, 0, spec.id);
  }
});

test("acceptance: a cell whose action the spec does not list is never editable", async () => {
  const spec = editable("plan-dates");
  spec.actions = [{ type: "change_start_date" }];
  const { root } = await drawEditable(null, { spec });

  const editableCells = all(root, (node) => node.tagName === "TD" && byClass(node, "aiw-edit").length);
  assert.ok(editableCells.length > 0);
  for (const cell of editableCells) {
    assert.match(byClass(cell, "aiw-edit__value")[0].getAttribute("aria-label"), /^Change Start date of/);
  }
  const bugs = await drawEditable("edit-bug-status");
  const columns = bugs.spec.fields.map((item) => item.field);
  for (const tr of all(bugs.root, (node) => node.tagName === "TR").slice(1)) {
    tr.children.forEach((td, index) => {
      assert.equal(byClass(td, "aiw-edit").length > 0, columns[index] === "status", columns[index]);
    });
  }
});

test("changing a status uses the form's choices, confirms old and new, then saves and reloads", async () => {
  const { root, fetch, runAction } = await drawEditable("edit-bug-status");
  const row = rowWith(root, "Fix broken image upload");

  editButton(row, "Status").click();
  await flush();

  const formCall = fetch.calls.find((call) => call.url.endsWith("/api/v3/work_packages/104/form"));
  assert.equal(formCall.init.method, "POST");
  assert.deepEqual(JSON.parse(formCall.init.body), { lockVersion: 1 });
  const [select] = byClass(row, "aiw-edit__input");
  assert.equal(select.tagName, "SELECT");
  assert.deepEqual(select.children.map((option) => option.textContent), Object.keys(STATUSES));
  assert.equal(select.value, "/api/v3/statuses/7");

  select.value = "/api/v3/statuses/4";
  one(row, "aiw-edit__next").click();
  assert.equal(
    one(row, "aiw-edit__question").textContent,
    'Change Status of "Fix broken image upload" from In progress to On hold?'
  );
  assert.equal(runAction.requests.length, 0, "nothing is sent before Confirm");

  one(row, "aiw-edit__confirm-yes").click();
  await flush();

  assert.deepEqual(runAction.requests, [
    {
      component: { id: "edit-bug-status", page: "work_packages" },
      action: "change_status",
      workPackageId: 104,
      lockVersion: 1,
      value: { href: "/api/v3/statuses/4" },
      summary: {
        done: 'Status of "Fix broken image upload" is now On hold.',
        undone: 'Status of "Fix broken image upload" is back to In progress.',
        what: 'Status of "Fix broken image upload"',
      },
    },
  ]);
  assert.equal(noticeText(root), 'Saved: Status of "Fix broken image upload" is now On hold.');
  assert.ok(rowWith(root, "Fix broken image upload").textContent.includes("On hold"));
});

test("Back, Cancel and Escape change nothing", async () => {
  const { root, runAction } = await drawEditable("edit-bug-status");
  const row = rowWith(root, "Fix broken image upload");

  editButton(row, "Status").click();
  await flush();
  byClass(row, "aiw-edit__input")[0].value = "/api/v3/statuses/4";
  one(row, "aiw-edit__next").click();
  one(row, "aiw-edit__back").click();
  assert.ok(byClass(row, "aiw-edit__input").length, "Back returns to the choice");
  one(row, "aiw-edit__cancel").click();
  assert.equal(editButton(row, "Status").textContent, "In progress");

  editButton(row, "Status").click();
  await flush();
  key(one(row, "aiw-edit__editor"), "Escape");
  assert.equal(editButton(row, "Status").textContent, "In progress");
  assert.equal(runAction.requests.length, 0);
});

test("Enter moves on from the choice, and picking the same value says so", async () => {
  const { root } = await drawEditable("edit-bug-status");
  const row = rowWith(root, "Fix broken image upload");
  editButton(row, "Status").click();
  await flush();

  const [select] = byClass(row, "aiw-edit__input");
  key(select, "Enter");
  assert.equal(one(row, "aiw-edit__error").textContent, "Status is already In progress.");

  select.value = "/api/v3/statuses/1";
  key(select, "Enter");
  assert.ok(byClass(row, "aiw-edit__confirm").length);
});

test("the assignee choices come from the form's allowed-values link and include Unassigned", async () => {
  const { root, fetch, runAction } = await drawEditable("plan-dates");
  const row = rowWith(root, "Draft the release notes");

  editButton(row, "Assignee").click();
  await flush();

  assert.ok(fetch.calls.some((call) => call.url.startsWith("/api/v3/projects/7/available_assignees?pageSize=100")));
  const [select] = byClass(row, "aiw-edit__input");
  assert.deepEqual(select.children.map((option) => option.textContent), [
    "Unassigned",
    "Sam Rivera",
    "Ayesha Khan",
    "Bilal Ahmed",
  ]);
  select.value = "";
  one(row, "aiw-edit__next").click();
  assert.equal(
    one(row, "aiw-edit__question").textContent,
    'Change Assignee of "Draft the release notes" from Sam Rivera to Unassigned?'
  );
  one(row, "aiw-edit__confirm-yes").click();
  await flush();

  assert.equal(runAction.requests[0].value, null);
  assert.ok(!rowWith(root, "Draft the release notes").textContent.includes("Sam Rivera"));
});

test("dates and progress are checked and sent as OpenProject expects", async () => {
  const dates = await drawEditable("plan-dates");
  const row = rowWith(dates.root, "Draft the release notes");
  editButton(row, "Due date").click();
  await flush();
  const [date] = byClass(row, "aiw-edit__input");
  assert.equal(date.getAttribute("type"), "date");
  date.value = "2027-01-15";
  one(row, "aiw-edit__next").click();
  one(row, "aiw-edit__confirm-yes").click();
  await flush();
  assert.equal(dates.runAction.requests[0].action, "change_finish_date");
  assert.equal(dates.runAction.requests[0].value, "2027-01-15");
  assert.ok(rowWith(dates.root, "Draft the release notes").textContent.includes("2027-01-15"));

  const progress = await drawEditable("update-my-progress");
  const item = rowWith(progress.root, "Draft the release notes");
  editButton(item, "% complete").click();
  await flush();
  const [number] = byClass(item, "aiw-edit__input");
  number.value = "150";
  one(item, "aiw-edit__next").click();
  assert.equal(one(item, "aiw-edit__error").textContent, "Enter a whole number from 0 to 100.");
  number.value = "60";
  one(item, "aiw-edit__next").click();
  assert.equal(
    one(item, "aiw-edit__question").textContent,
    'Change % complete of "Draft the release notes" from 30% to 60%?'
  );
  one(item, "aiw-edit__confirm-yes").click();
  await flush();
  assert.equal(progress.runAction.requests[0].value, 60);
});

test("a field the work package's form doesn't allow is not edited", async () => {
  const { root, runAction } = await drawEditable("plan-dates");
  const row = rowWith(root, "Beta launch");

  editButton(row, "Start date").click();
  await flush();

  assert.equal(noticeText(root), 'OpenProject doesn\'t let you change Start date on "Beta launch" here.');
  assert.equal(byClass(row, "aiw-edit__input").length, 0);
  assert.equal(runAction.requests.length, 0);
});

test("acceptance: after a 409 the old data is never shown as if it were current", async () => {
  const store = createStore();
  const fast = fakeFetch({ store });
  const fetch = switchableFetch(fast);
  fetch.store = store;
  const { root, handle } = await drawEditable("edit-bug-status", { fetch });
  const row = rowWith(root, "Fix broken image upload");
  editButton(row, "Status").click();
  await flush();
  byClass(row, "aiw-edit__input")[0].value = "/api/v3/statuses/1";
  one(row, "aiw-edit__next").click();

  changeBySomeoneElse(fast, 104, "status", { href: "/api/v3/statuses/4" });
  fetch.use(fakeFetch({ store, delay: 20 }));
  one(row, "aiw-edit__confirm-yes").click();
  await flush();

  assert.equal(
    noticeText(root),
    'Someone else changed "Fix broken image upload" since it loaded: Status is now On hold. The component now shows the latest data. Try again.'
  );
  assert.equal(handle.state, "loading", "the earlier rows are gone at once");
  assert.ok(!one(root, "aiw-component__body").textContent.includes("Fix broken image upload"));

  await new Promise((resolve) => setTimeout(resolve, 40));
  assert.equal(handle.state, "ready");
  assert.ok(rowWith(root, "Fix broken image upload").textContent.includes("On hold"));
});

test("a 403 from the action endpoint shows the error state", async () => {
  const { root, handle } = await drawEditable("edit-bug-status", { mode: () => "forbidden" });
  const row = rowWith(root, "Fix broken image upload");
  editButton(row, "Status").click();
  await flush();
  byClass(row, "aiw-edit__input")[0].value = "/api/v3/statuses/1";
  one(row, "aiw-edit__next").click();
  one(row, "aiw-edit__confirm-yes").click();
  await flush();

  assert.equal(handle.state, "error");
  assert.ok(root.textContent.includes("OpenProject didn't allow this change."));
  assert.ok(!root.textContent.includes("Fix broken image upload"));
  one(root, "aiw-component__retry").click();
  await flush();
  assert.equal(handle.state, "ready");
});

test("log time is a small form on the card, checked and confirmed before it is sent", async () => {
  const { root, runAction, fetch } = await drawEditable("log-my-time");
  const item = rowWith(root, "Draft the release notes");

  one(item, "aiw-edit__open--log_time").click();
  const hours = one(item, "aiw-edit__hours");
  assert.equal(one(item, "aiw-edit__date").value, "2026-12-24");
  hours.value = "30";
  one(item, "aiw-edit__next").click();
  assert.equal(one(item, "aiw-edit__error").textContent, "Enter hours between 0 and 24.");

  hours.value = "1.5";
  one(item, "aiw-edit__note").value = "Pairing on the notes";
  one(item, "aiw-edit__next").click();
  assert.equal(one(item, "aiw-edit__question").textContent, 'Log 1.5 h on 2026-12-24 to "Draft the release notes"?');
  assert.equal(one(item, "aiw-edit__quote").textContent, "Pairing on the notes");
  assert.equal(runAction.requests.length, 0);

  one(item, "aiw-edit__confirm-yes").click();
  await flush();

  assert.deepEqual(runAction.requests[0].value, {
    hours: 1.5,
    spent_on: "2026-12-24",
    comment: "Pairing on the notes",
  });
  assert.equal(runAction.requests[0].action, "log_time");
  assert.equal(fetch.store.logged.length, 1);
  assert.equal(noticeText(root), 'Logged 1.5 h on "Draft the release notes".');
});

test("a comment is confirmed with its text shown as text, never HTML", async () => {
  const { root, runAction, fetch } = await drawEditable("comment-on-overdue");
  const item = rowWith(root, "Fix broken image upload");

  one(item, "aiw-edit__open--add_comment").click();
  one(item, "aiw-edit__next").click();
  assert.equal(one(item, "aiw-edit__error").textContent, "Write a comment first.");

  one(item, "aiw-edit__comment").value = "  Is this <b>blocked</b>?  ";
  one(item, "aiw-edit__next").click();
  assert.equal(one(item, "aiw-edit__quote").textContent, "Is this <b>blocked</b>?");
  one(item, "aiw-edit__confirm-yes").click();
  await flush();

  assert.deepEqual(runAction.requests[0].value, { comment: "Is this <b>blocked</b>?" });
  assert.equal(fetch.store.comments.length, 1);
  assert.equal(noticeText(root), 'Added your comment to "Fix broken image upload".');
});

test("Escape closes a card form and only one edit is open at a time", async () => {
  const { root, runAction } = await drawEditable("comment-on-overdue");
  const first = rowWith(root, "Fix broken image upload");
  one(first, "aiw-edit__open--add_comment").click();
  key(one(first, "aiw-edit__form"), "Escape");
  assert.equal(byClass(first, "aiw-edit__form").length, 0);

  one(first, "aiw-edit__open--add_comment").click();
  const [other] = byClass(root, "aiw-edit__open--add_comment");
  other.click();
  assert.equal(byClass(root, "aiw-edit__form").length, 1);
  assert.equal(runAction.requests.length, 0);
});

test("edit controls are labelled buttons, so they work from the keyboard", async () => {
  const { root } = await drawEditable("edit-bug-status");
  const buttons = [...byClass(root, "aiw-edit__value"), ...byClass(root, "aiw-edit__open")];
  assert.ok(buttons.length > 0);
  for (const button of buttons) {
    assert.equal(button.tagName, "BUTTON");
    assert.equal(button.getAttribute("type"), "button");
    assert.match(button.getAttribute("aria-label"), /^Change Status of ".+", now .+$/);
  }
});

test("actionClient sends each edit to POST /actions/run in T7.4's shape", async () => {
  const sent = [];
  const runAction = renderer.actionClient(async (body) => {
    sent.push(body);
    return response(200, { edit_id: "e1", action: body.action.type, lock_version: 2 });
  });
  const component = { id: "plan-dates", page: "gantt" };
  const requests = [
    { action: "change_status", lockVersion: 1, value: { href: "/api/v3/statuses/7" } },
    { action: "change_assignee", lockVersion: 1, value: null },
    { action: "change_assignee", lockVersion: 1, value: { href: "/api/v3/users/6" } },
    { action: "change_finish_date", lockVersion: 4, value: "2027-01-15" },
    { action: "change_progress", lockVersion: 2, value: 60 },
    { action: "log_time", lockVersion: null, value: { hours: 1.5, spent_on: "2026-12-24", comment: "" } },
    { action: "add_comment", lockVersion: null, value: { comment: "Blocked?" } },
  ];

  for (const request of requests) {
    const result = await runAction({ component, workPackageId: 104, ...request });
    assert.equal(result.status, "ok");
  }

  assert.deepEqual(
    sent.map((body) => body.action),
    [
      { type: "change_status", value: 7, lock_version: 1 },
      { type: "change_assignee", value: null, lock_version: 1 },
      { type: "change_assignee", value: 6, lock_version: 1 },
      { type: "change_finish_date", value: "2027-01-15", lock_version: 4 },
      { type: "change_progress", value: 60, lock_version: 2 },
      { type: "log_time", hours: 1.5, spent_on: "2026-12-24", comment: "" },
      { type: "add_comment", comment: "Blocked?" },
    ]
  );
  assert.deepEqual(
    { ...sent[0], action: undefined },
    { page: "gantt", component_id: "plan-dates", work_package_id: 104, action: undefined }
  );
});

test("actionClient reads T7.4's conflict, permission and other errors", async () => {
  const error = (status, code, message, details) =>
    response(status, { error: { code, message, ...(details ? { details } : {}) } });
  const answers = [
    error(409, "EDIT_CONFLICT", "Someone else changed this work package; nothing was changed", {
      field: "status",
      current_value: { id: 4, name: "On hold" },
      lock_version: 3,
    }),
    error(409, "EDIT_CONFLICT", "changed", { field: "dueDate", current_value: null, lock_version: 3 }),
    error(403, "ACTION_FORBIDDEN", 'You need "Edit work packages" in this project'),
    error(422, "EDIT_REFUSED", "Status is invalid because no valid transition exists"),
    response(500, {}),
  ];
  const runAction = renderer.actionClient(async () => answers.shift());
  const request = {
    component: { id: "edit-bug-status", page: "work_packages" },
    action: "change_status",
    workPackageId: 104,
    lockVersion: 2,
    value: { href: "/api/v3/statuses/4" },
  };

  assert.deepEqual(await runAction(request), { status: "conflict", currentText: "On hold" });
  assert.deepEqual(await runAction(request), { status: "conflict", currentText: "none" });
  assert.deepEqual(await runAction(request), {
    status: "forbidden",
    message: 'You need "Edit work packages" in this project',
  });
  assert.deepEqual(await runAction(request), {
    status: "error",
    message: "Status is invalid because no valid transition exists",
  });
  assert.deepEqual(await runAction(request), { status: "error", message: undefined });
});

test("a refused edit says why and shows what OpenProject has", async () => {
  const fetch = fakeFetch();
  const runAction = async () => ({ status: "error", message: "Status is invalid because no valid transition exists" });
  const { root, handle } = await draw(editable("edit-bug-status"), fetch, { runAction });
  const row = rowWith(root, "Fix broken image upload");
  editButton(row, "Status").click();
  await flush();
  byClass(row, "aiw-edit__input")[0].value = "/api/v3/statuses/1";
  one(row, "aiw-edit__next").click();
  one(row, "aiw-edit__confirm-yes").click();
  await flush();

  assert.equal(
    noticeText(root),
    "Couldn't save the change. Status is invalid because no valid transition exists. The component now shows what OpenProject has."
  );
  assert.equal(handle.state, "ready");
});

test("a 403 names the missing permission beside the error state", async () => {
  const runAction = async () => ({ status: "forbidden", message: 'You need "Edit work packages" in this project' });
  const { root, handle } = await draw(editable("edit-bug-status"), fakeFetch(), { runAction });
  const row = rowWith(root, "Fix broken image upload");
  editButton(row, "Status").click();
  await flush();
  byClass(row, "aiw-edit__input")[0].value = "/api/v3/statuses/1";
  one(row, "aiw-edit__next").click();
  one(row, "aiw-edit__confirm-yes").click();
  await flush();

  assert.equal(handle.state, "error");
  assert.equal(noticeText(root), 'You need "Edit work packages" in this project');
});

// ---- Moving board cards (T7.8) ----

function fire(node, type, extra = {}) {
  const event = {
    type,
    defaultPrevented: false,
    preventDefault() {
      this.defaultPrevented = true;
    },
    dataTransfer: { setData() {} },
    ...extra,
  };
  (node.listeners[type] ?? []).forEach((listener) => listener(event));
  return event;
}

function boardColumn(root, name) {
  const [found] = byClass(root, "aiw-component__column").filter((node) => node.getAttribute("data-column") === name);
  assert.ok(found, `column ${name} is shown`);
  return found;
}

function boardCard(root, text) {
  const [found] = byClass(root, "aiw-component__board-card").filter((node) => node.textContent.includes(text));
  assert.ok(found, `card "${text}" is shown`);
  return found;
}

function columnOf(root, text) {
  return byClass(root, "aiw-component__column")
    .find((column) => byClass(column, "aiw-component__board-card").some((card) => card.textContent.includes(text)))
    ?.getAttribute("data-column");
}

function columnCount(root, name) {
  return one(boardColumn(root, name), "aiw-component__count").textContent;
}

async function dragCard(root, text, to) {
  fire(boardCard(root, text), "dragstart");
  const target = boardColumn(root, to);
  const over = fire(target, "dragover");
  fire(target, "drop");
  await flush();
  return over;
}

const FIX = "Fix broken image upload";

test("a card dragged to another column moves there once the move is confirmed", async () => {
  const { root, runAction, spec } = await drawEditable("move-cards-by-status");
  assert.equal(columnOf(root, FIX), "In progress");
  assert.equal(boardCard(root, FIX).getAttribute("draggable"), "true");
  const newBefore = Number(columnCount(root, "New"));

  const over = await dragCard(root, FIX, "New");

  assert.equal(over.defaultPrevented, true, "the other column accepts the drop");
  assert.equal(one(root, "aiw-edit__question").textContent, `Move "${FIX}" from In progress to New?`);
  assert.equal(columnOf(root, FIX), "New", "the card waits in its new column");
  assert.equal(columnCount(root, "New"), String(newBefore + 1));
  assert.deepEqual(runAction.requests, [], "nothing is sent before Confirm");

  one(root, "aiw-edit__confirm-yes").click();
  await flush();

  assert.deepEqual(runAction.requests, [
    {
      component: { id: spec.id, page: spec.page },
      action: "change_status",
      workPackageId: 104,
      lockVersion: 1,
      value: { href: "/api/v3/statuses/1" },
      summary: {
        done: `Status of "${FIX}" is now New.`,
        undone: `Status of "${FIX}" is back to In progress.`,
        what: `Status of "${FIX}"`,
      },
    },
  ]);
  assert.equal(noticeText(root), `Moved "${FIX}" to New.`);
  assert.equal(columnOf(root, FIX), "New", "the reloaded board has it in New");
});

test("Cancel, Escape or a drop on its own column leaves the card where it was", async () => {
  const { root, runAction } = await drawEditable("move-cards-by-status");
  const before = columnCount(root, "In progress");

  await dragCard(root, FIX, "New");
  one(root, "aiw-edit__back").click();
  assert.equal(columnOf(root, FIX), "In progress");
  assert.equal(columnCount(root, "In progress"), before);

  await dragCard(root, FIX, "New");
  key(one(root, "aiw-edit__confirm"), "Escape");
  assert.equal(columnOf(root, FIX), "In progress");

  const over = await dragCard(root, FIX, "In progress");
  assert.equal(over.defaultPrevented, false, "its own column doesn't take the drop");
  assert.equal(byClass(root, "aiw-edit__confirm").length, 0);
  assert.deepEqual(runAction.requests, []);
});

test("acceptance: a failed move puts the card back in its original column", async () => {
  const failures = {
    forbidden: async () => ({ status: "forbidden", message: "You need the Edit work packages permission." }),
    conflict: async () => ({ status: "conflict", currentText: "In progress" }),
    error: async () => ({ status: "error", message: "OpenProject is not answering" }),
    thrown: async () => {
      throw new TypeError("Failed to fetch");
    },
  };
  for (const [name, runAction] of Object.entries(failures)) {
    const fetch = fakeFetch();
    const { root, handle } = await draw(editable("move-cards-by-status"), fetch, { runAction });
    const counts = ["In progress", "New"].map((column) => columnCount(root, column));

    await dragCard(root, FIX, "New");
    one(root, "aiw-edit__confirm-yes").click();
    await flush();

    assert.equal(handle.state, "ready", name);
    assert.equal(columnOf(root, FIX), "In progress", name);
    assert.deepEqual(["In progress", "New"].map((column) => columnCount(root, column)), counts, name);
  }
});

test("a refused move keeps the board and says the card is back", async () => {
  const runAction = async () => ({ status: "forbidden", message: "You need the Edit work packages permission." });
  const { root } = await draw(editable("move-cards-by-status"), fakeFetch(), { runAction });

  await dragCard(root, FIX, "New");
  one(root, "aiw-edit__confirm-yes").click();
  await flush();

  assert.equal(byClass(root, "aiw-component__state--error").length, 0);
  assert.equal(
    noticeText(root),
    `You need the Edit work packages permission. "${FIX}" is back in In progress.`
  );
});

test("a move the workflow doesn't allow is refused before anything is asked", async () => {
  const base = fakeFetch();
  const fetch = async (url, init) => {
    const response = await base(url, init);
    if (!url.endsWith("/form")) return response;
    const body = await response.json();
    body._embedded.schema.status._links.allowedValues = body._embedded.schema.status._links.allowedValues.filter(
      (link) => link.title !== "New"
    );
    return { ok: true, status: 200, json: async () => body };
  };
  fetch.store = base.store;
  const { root, runAction } = await drawEditable("move-cards-by-status", { fetch });

  await dragCard(root, FIX, "New");

  assert.equal(columnOf(root, FIX), "In progress");
  assert.equal(byClass(root, "aiw-edit__confirm").length, 0);
  assert.equal(noticeText(root), `OpenProject doesn't allow moving "${FIX}" to New.`);
  assert.deepEqual(runAction.requests, []);
});

test("a card moves from the keyboard with its Move button", async () => {
  const { root, runAction } = await drawEditable("move-cards-by-status");
  const card = boardCard(root, FIX);
  const move = one(card, "aiw-edit__move-open");
  assert.equal(move.getAttribute("type"), "button");
  assert.equal(move.getAttribute("aria-label"), `Move "${FIX}" to another status`);

  move.click();
  const select = one(card, "aiw-edit__input");
  const names = select.children.map((option) => option.textContent);
  assert.ok(!names.includes("In progress"), "its own column isn't offered");
  select.value = String(names.indexOf("New"));
  key(select, "Enter");
  await flush();

  assert.equal(one(root, "aiw-edit__question").textContent, `Move "${FIX}" from In progress to New?`);
  one(root, "aiw-edit__confirm-yes").click();
  await flush();
  assert.equal(runAction.requests.length, 1);
  assert.equal(columnOf(root, FIX), "New");
});
