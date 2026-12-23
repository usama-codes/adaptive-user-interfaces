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
const { fakeFetch, response } = require("./fixtures/component-api.js");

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
  assert.equal(EDITABLE_EXAMPLES.length, 6);
  for (const spec of [unknownBlock, ...EDITABLE_EXAMPLES, null]) {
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
