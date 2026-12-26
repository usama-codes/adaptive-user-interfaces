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
const vm = require("node:vm");

const widgetSource = fs.readFileSync(
  path.join(__dirname, "../adaptive-intent-widget.js"),
  "utf8"
);

class FakeElement {
  constructor(tagName) {
    this.tagName = tagName;
    this.dataset = {};
    this.children = [];
    this.attributes = {};
    this.listeners = {};
    this.className = "";
    this.textContent = "";
    this.value = "";
    this.disabled = false;
    this.hidden = false;
    this.scrollTop = 0;
    this.scrollHeight = 0;
    this.style = {};
    this.rect = { left: 0, top: 0, width: 0, height: 0 };
    this.classList = {
      add: (name) => {
        if (!this.className.split(" ").includes(name)) this.className += ` ${name}`;
      },
      remove: (name) => {
        this.className = this.className.split(" ").filter((part) => part !== name).join(" ");
      },
    };
  }

  getBoundingClientRect() {
    return this.rect;
  }

  append(...elements) {
    this.children.push(...elements);
  }

  replaceChildren(...elements) {
    this.children = [...elements];
  }

  appendChild(element) {
    this.children.push(element);
    return element;
  }

  setAttribute(name, value) {
    this.attributes[name] = String(value);
  }

  removeAttribute(name) {
    delete this.attributes[name];
  }

  getAttribute(name) {
    return this.attributes[name] ?? null;
  }

  addEventListener(name, callback) {
    this.listeners[name] = callback;
  }

  focus() {}

  remove() {
    this.removed = true;
  }

  findByClass(className) {
    if (this.className.split(" ").includes(className)) {
      return this;
    }

    for (const child of this.children) {
      const found = child.findByClass(className);
      if (found) return found;
    }

    return null;
  }

  findAllByClass(className, results = []) {
    if (this.className.split(" ").includes(className)) {
      results.push(this);
    }

    for (const child of this.children) {
      child.findAllByClass(className, results);
    }

    return results;
  }
}

function createResponse(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function createWidget(
  fetchMock,
  {
    projectId,
    userAssertion,
    pageSelectors = [],
    pathname = "/projects/demo/overview",
    search = "",
    headChildren = [],
    storage,
    tabStorage,
    implicitSignals,
    dispatched,
    page = {},
    observers = [],
    timers = {},
    viewport,
    globals = {},
    elements = {},
  } = {}
) {
  const root = new FakeElement("div");
  const assistantSettings = new FakeElement("div");
  if (dispatched) root.dispatchEvent = (event) => dispatched.push(event);
  root.dataset.bffBaseUrl = "http://localhost:8000";
  if (projectId !== undefined) root.dataset.projectId = projectId;
  if (userAssertion !== undefined) root.dataset.userAssertion = userAssertion;
  if (implicitSignals !== undefined) root.dataset.implicitSignals = implicitSignals;

  const head = new FakeElement("head");
  head.children.push(...headChildren);
  const visits = [];
  const warnings = [];

  const document = {
    readyState: "complete",
    head,
    getElementById(id) {
      if (id === "adaptive-intent-widget-root") return root;
      if (id === "aiw-assistant-settings") return assistantSettings;
      if (id in elements) return elements[id];
      return head.children.find((child) => child.id === id) ?? null;
    },
    querySelector(selector) {
      return pageSelectors.includes(selector) ? {} : null;
    },
    querySelectorAll(selector) {
      return typeof page[selector] === "function" ? page[selector]() : page[selector] ?? [];
    },
    body: new FakeElement("body"),
    createElement(tagName) {
      return new FakeElement(tagName);
    },
    listeners: {},
    addEventListener(name, callback) {
      this.listeners[name] = callback;
    },
    removeEventListener(name, callback) {
      if (this.listeners[name] === callback) delete this.listeners[name];
    },
  };

  vm.runInNewContext(widgetSource, {
    document,
    fetch: fetchMock,
    location: {
      pathname,
      search,
      assign: (url) => visits.push(url),
      replace: (url) => visits.push(url),
    },
    URLSearchParams,
    Turbo: { visit: (url) => visits.push(url) },
    console: { error() {}, warn: (...args) => warnings.push(args) },
    localStorage: storage,
    sessionStorage: tabStorage,
    CustomEvent: dispatched ? CustomEvent : undefined,
    MutationObserver: class {
      constructor(callback) {
        this.callback = callback;
        this.connected = false;
        observers.push(this);
      }

      observe() {
        this.connected = true;
      }

      disconnect() {
        this.connected = false;
      }
    },
    setTimeout: timers.setTimeout ?? (() => 0),
    clearTimeout: timers.clearTimeout ?? (() => {}),
    innerWidth: viewport?.width,
    innerHeight: viewport?.height,
    ...globals,
  });

  return {
    root,
    assistantSettings,
    launcher: root.findByClass("aiw-launcher"),
    head,
    visits,
    warnings,
    appliedCss: () =>
      head.children.find((child) => child.id === "aiw-applied-changes")
        ?.textContent ?? "",
    form: root.findByClass("aiw-form"),
    input: root.findByClass("aiw-input"),
    sendButton: root.findByClass("aiw-send"),
    messages: root.findByClass("aiw-messages"),
    undoButton: root.findByClass("aiw-undo"),
    panel: root.findByClass("aiw-panel"),
    header: root.findByClass("aiw-header"),
    closeButton: root.findByClass("aiw-close"),
    document,
  };
}

function messageTexts(widget) {
  return widget.messages.children.map((message) => message.textContent);
}

function sessionResponse(id = "session-123") {
  return createResponse({ session_id: id });
}

function intentResponse(status, extra = {}) {
  return createResponse({
    status,
    intent: {},
    capability: null,
    message: "",
    ...extra,
  });
}

async function submit(widget, message = "Show a chart of work over time") {
  widget.input.value = message;

  await widget.form.listeners.submit({
    preventDefault() {},
  });
}

test("ok response without a change displays name and description on one line", async () => {
  const calls = [];

  const widget = createWidget(async (url, options) => {
    calls.push({ url, options });

    if (url.endsWith("/session")) return sessionResponse();

    return intentResponse("ok", {
      capability: {
        name: "Work Over Time",
        description: "Displays work trends over time.",
      },
    });
  });

  await submit(widget);

  assert.equal(calls.length, 2);
  assert.equal(calls[1].url, "http://localhost:8000/intent");
  assert.deepEqual(JSON.parse(calls[1].options.body), {
    session_id: "session-123",
    raw_text: "Show a chart of work over time",
  });

  assert.ok(
    messageTexts(widget).includes(
      "Work Over Time: Displays work trends over time."
    )
  );
});

test("each chat result is announced for the study recorder", async () => {
  const dispatched = [];
  let fail = false;
  const widget = createWidget(
    async (url) => {
      if (url.endsWith("/session")) return sessionResponse();
      if (fail) throw new TypeError("Failed to fetch");
      return intentResponse("fallback", { message: "Try rephrasing." });
    },
    { dispatched }
  );

  await submit(widget, "asdf");
  fail = true;
  await submit(widget, "qwer");

  const results = dispatched.filter((event) => event.type === "aiw:intent-result");
  assert.deepEqual(
    results.map((event) => event.detail.status),
    ["fallback", "error"]
  );
  assert.ok(results.every((event) => event.bubbles));
});

test("fallback response displays the rephrasing message", async () => {
  const widget = createWidget(async (url) => {
    if (url.endsWith("/session")) return sessionResponse();

    return intentResponse("fallback", {
      message: "I couldn't understand that request. Try rephrasing.",
    });
  });

  await submit(widget, "asdf qwer");

  assert.ok(
    messageTexts(widget).includes(
      "I couldn't understand that request. Try rephrasing."
    )
  );
});

test("rejected response displays the permission message", async () => {
  const widget = createWidget(async (url) => {
    if (url.endsWith("/session")) return sessionResponse();

    return intentResponse("rejected", {
      message: "You do not have permission to perform this action.",
    });
  });

  await submit(widget, "Move the project summary widget");

  assert.ok(
    messageTexts(widget).includes(
      "You do not have permission to perform this action."
    )
  );
});

test("expired session is refreshed and intent is retried once", async () => {
  const calls = [];
  let intentAttempts = 0;
  let sessionAttempts = 0;

  const widget = createWidget(async (url, options) => {
    calls.push({ url, options });

    if (url.endsWith("/session")) {
      sessionAttempts += 1;
      return sessionResponse(`session-${sessionAttempts}`);
    }

    intentAttempts += 1;

    if (intentAttempts === 1) {
      return createResponse(
        { error: { code: "SESSION_NOT_FOUND", message: "Session not found" } },
        401
      );
    }

    return intentResponse("ok", {
      capability: {
        name: "Work Over Time",
        description: "Displays work trends.",
      },
    });
  });

  await submit(widget);

  assert.equal(sessionAttempts, 2);
  assert.equal(intentAttempts, 2);
  assert.equal(
    JSON.parse(calls[1].options.body).session_id,
    "session-1"
  );
  assert.equal(
    JSON.parse(calls[3].options.body).session_id,
    "session-2"
  );
  assert.ok(messageTexts(widget).some((text) => text.includes("Work Over Time")));
});

test("network errors show a friendly message and restore the input", async () => {
  const widget = createWidget(async (url) => {
    if (url.endsWith("/session")) return sessionResponse();

    throw new Error("Connection refused");
  });

  await submit(widget, "Show my work");

  assert.ok(
    messageTexts(widget).some((text) =>
      text.includes("check your connection and try again")
    )
  );
  assert.equal(widget.input.value, "Show my work");
  assert.equal(widget.input.disabled, false);
  assert.equal(widget.sendButton.disabled, false);
});

test("input and send button remain disabled while intent is in flight", async () => {
  let releaseIntent;
  const intentPending = new Promise((resolve) => {
    releaseIntent = resolve;
  });

  const widget = createWidget(async (url) => {
    if (url.endsWith("/session")) return sessionResponse();

    return intentPending;
  });

  const submission = submit(widget);

  // Allow session initialization and the intent request to begin.
  await new Promise((resolve) => setImmediate(resolve));

  assert.equal(widget.input.disabled, true);
  assert.equal(widget.sendButton.disabled, true);
  assert.equal(widget.sendButton.textContent, "Sending…");
  assert.equal(widget.form.getAttribute("aria-busy"), "true");

  releaseIntent(
    intentResponse("fallback", {
      message: "Please rephrase your request.",
    })
  );

  await submission;

  assert.equal(widget.input.disabled, false);
  assert.equal(widget.sendButton.disabled, false);
  assert.equal(widget.sendButton.textContent, "Send");
  assert.equal(widget.form.getAttribute("aria-busy"), null);
});

test("a slow reply shows that the assistant is working, then removes it", async () => {
  let releaseIntent;
  const intentPending = new Promise((resolve) => {
    releaseIntent = resolve;
  });
  const scheduled = [];
  const cleared = [];
  const widget = createWidget(
    async (url) => {
      if (url.endsWith("/session")) return sessionResponse();
      return intentPending;
    },
    {
      timers: {
        setTimeout: (callback, delay) => scheduled.push({ callback, delay }),
        clearTimeout: (id) => cleared.push(id),
      },
    }
  );

  const submission = submit(widget);
  await new Promise((resolve) => setImmediate(resolve));

  const working = scheduled.find((timer) => timer.delay === 1000);
  assert.ok(working, "a working timer is scheduled");
  working.callback();
  const bubble = widget.messages.findByClass("aiw-working");
  assert.equal(bubble.textContent, "Working on it…");

  releaseIntent(intentResponse("fallback", { message: "Please rephrase your request." }));
  await submission;

  assert.equal(bubble.removed, true);
  // Timer ids are the fake's push count; the bar's fade timers are cleared too.
  assert.ok(cleared.includes(scheduled.indexOf(working) + 1));
});

test("a second 401 does not trigger another session refresh", async () => {
  let sessionAttempts = 0;
  let intentAttempts = 0;

  const widget = createWidget(async (url) => {
    if (url.endsWith("/session")) {
      sessionAttempts += 1;
      return sessionResponse(`session-${sessionAttempts}`);
    }

    intentAttempts += 1;

    return createResponse(
      { error: { code: "SESSION_NOT_FOUND", message: "Session not found" } },
      401
    );
  });

  await submit(widget, "Show my work");

  assert.equal(sessionAttempts, 2);
  assert.equal(intentAttempts, 2);
  assert.ok(
    messageTexts(widget).some((text) =>
      text.includes("refresh the page and try again")
    )
  );
});

test("session initialization failure is handled without sending intent", async () => {
  let intentAttempts = 0;

  const widget = createWidget(async (url) => {
    if (url.endsWith("/session")) {
      return createResponse(
        { error: { code: "OPENPROJECT_AUTH_ERROR", message: "Unauthorized" } },
        401
      );
    }

    intentAttempts += 1;
    return intentResponse("ok");
  });

  await submit(widget, "Show my work");

  assert.equal(intentAttempts, 0);
  assert.ok(
    messageTexts(widget).some((text) =>
      text.includes("couldn't start an assistant session")
    )
  );
  assert.equal(widget.input.disabled, false);
  assert.equal(widget.sendButton.disabled, false);
});

test("a later submission retries session initialization after it fails", async () => {
  let sessionAttempts = 0;
  let intentAttempts = 0;

  const widget = createWidget(async (url) => {
    if (url.endsWith("/session")) {
      sessionAttempts += 1;

      if (sessionAttempts === 1) {
        return createResponse(
          { error: { code: "OPENPROJECT_AUTH_ERROR", message: "Unauthorized" } },
          401
        );
      }

      return sessionResponse("session-recovered");
    }

    intentAttempts += 1;

    return intentResponse("ok", {
      capability: {
        name: "Work Over Time",
        description: "Displays work trends.",
      },
    });
  });

  await submit(widget, "Show my work");

  assert.equal(sessionAttempts, 1);
  assert.equal(intentAttempts, 0);

  await submit(widget, "Show my work again");

  assert.equal(sessionAttempts, 2);
  assert.equal(intentAttempts, 1);
  assert.ok(
    messageTexts(widget).some((text) => text.includes("Work Over Time"))
  );
});

const VERSION_2 = "0d3c7a2e-6a51-4b7e-9a39-2f0b6f3f1c55";
const VERSION_1 = "9b1e1d0a-1f4c-4a63-8a4e-5f7f3c2b8d11";

function undoFetch({ active, rollback, rollbackStatus = 200, calls = [] }) {
  return async (url, options = {}) => {
    calls.push({ url, method: options.method, body: options.body });

    if (url.endsWith("/session")) return sessionResponse();
    if (url.includes("/diffs/active")) return createResponse(active);
    if (url.endsWith("/rollback")) return createResponse(rollback, rollbackStatus);

    throw new Error(`unexpected request ${url}`);
  };
}

async function clickUndo(widget) {
  await widget.undoButton.listeners.click();
}

test("undo is hidden outside a project and the session has no project", async () => {
  const calls = [];
  const widget = createWidget(async (url, options) => {
    calls.push({ url, options });
    if (url.endsWith("/session")) return sessionResponse();
    return intentResponse("fallback", { message: "Try rephrasing." });
  });

  await submit(widget);

  assert.equal(widget.undoButton.hidden, true);
  assert.equal(calls[0].options.body, undefined);
});

test("on a project page the session is created for that project", async () => {
  const calls = [];
  const widget = createWidget(
    async (url, options) => {
      calls.push({ url, options });
      if (url.endsWith("/session")) return sessionResponse();
      return intentResponse("fallback", { message: "Try rephrasing." });
    },
    { projectId: "1" }
  );

  await submit(widget);

  assert.equal(widget.undoButton.hidden, false);
  assert.deepEqual(JSON.parse(calls[0].options.body), { project_id: 1 });
});

test("the session is created for the signed-in user", async () => {
  const calls = [];
  const widget = createWidget(
    async (url, options) => {
      calls.push({ url, options });
      if (url.endsWith("/session")) return sessionResponse();
      return intentResponse("fallback", { message: "Try rephrasing." });
    },
    { projectId: "1", userAssertion: "31.1700000000.abc123" }
  );

  await submit(widget);

  assert.deepEqual(JSON.parse(calls[0].options.body), {
    project_id: 1,
    user_assertion: "31.1700000000.abc123",
  });
});

test("undo rolls back the active version", async () => {
  const calls = [];
  const widget = createWidget(
    undoFetch({
      active: { version_id: VERSION_2, diffs: [] },
      rollback: { rolled_back_version_id: VERSION_2, version_id: VERSION_1 },
      calls,
    }),
    { projectId: "1" }
  );

  await settle();
  await clickUndo(widget);

  const active = "http://localhost:8000/diffs/active?session_id=session-123";
  assert.deepEqual(
    calls.map((call) => call.url),
    [
      "http://localhost:8000/session",
      active,
      active,
      `http://localhost:8000/diffs/${VERSION_2}/rollback`,
      active,
    ]
  );
  assert.equal(calls[2].method, "GET");
  assert.deepEqual(JSON.parse(calls[3].body), { session_id: "session-123" });
  assert.ok(messageTexts(widget).includes("Undid the last change."));
  assert.equal(widget.undoButton.disabled, false);
});

test("undoing the first change returns to the default view", async () => {
  const widget = createWidget(
    undoFetch({
      active: { version_id: VERSION_1, diffs: [] },
      rollback: { rolled_back_version_id: VERSION_1, version_id: null },
    }),
    { projectId: "1" }
  );

  await clickUndo(widget);

  assert.ok(
    messageTexts(widget).includes(
      "Undid the last change. Your view is back to the default."
    )
  );
});

test("undo with no history does not call rollback", async () => {
  const calls = [];
  const widget = createWidget(
    undoFetch({ active: { version_id: null, diffs: [] }, calls }),
    { projectId: "1" }
  );

  await clickUndo(widget);

  assert.ok(!calls.some((call) => call.url.endsWith("/rollback")));
  assert.ok(messageTexts(widget).includes("There's nothing to undo."));
});

test("undo reports a conflicting change", async () => {
  const widget = createWidget(
    undoFetch({
      active: { version_id: VERSION_2, diffs: [] },
      rollback: { error: { code: "VERSION_NOT_ACTIVE", message: "" } },
      rollbackStatus: 409,
    }),
    { projectId: "1" }
  );

  await clickUndo(widget);

  assert.ok(
    messageTexts(widget).includes(
      "Another change was saved at the same time. Please try undo again."
    )
  );
});

test("a failed undo shows a friendly message", async () => {
  const widget = createWidget(
    undoFetch({
      active: { version_id: VERSION_2, diffs: [] },
      rollback: { error: { code: "INTERNAL_ERROR", message: "" } },
      rollbackStatus: 500,
    }),
    { projectId: "1" }
  );

  await clickUndo(widget);

  assert.ok(
    messageTexts(widget).includes(
      "I couldn't undo the last change. Please try again."
    )
  );
  assert.equal(widget.undoButton.disabled, false);
});

async function settle() {
  for (let i = 0; i < 5; i += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
}

const HIDE_ASSIGNEE = {
  action: "set_column_visibility",
  target: "assignedTo",
  value: false,
};
const HIDE_TIME_CHART = {
  action: "toggle_visibility",
  target: "#time-chart-panel",
  value: false,
};
const MOVE_SUMMARY = { action: "move_widget", target: "project_summary" };
const MOVE_DESCRIPTION = { action: "move_widget", target: "project_description" };

function overviewOrder(css) {
  return [...css.matchAll(/#([\w-]+-box) \{ order: (\d+); \}/g)]
    .sort((a, b) => Number(a[2]) - Number(b[2]))
    .map((match) => match[1]);
}

function chain(...payloads) {
  return {
    version_id: payloads.length ? VERSION_2 : null,
    diffs: payloads.map((payload, index) => ({
      diff_id: `diff-${index}`,
      version_id: `version-${index}`,
      payload,
      created_at: "2026-12-06T10:00:00Z",
    })),
  };
}

function approvedIntent(uiChange, name = "Hide the Assignee column") {
  return intentResponse("ok", {
    capability: { name, description: `${name} in the list.` },
    version_id: VERSION_2,
    ui_change: uiChange,
  });
}

function pageFetch({ active = chain(), intent, calls = [], api = {}, rollbackStatus = 200 } = {}) {
  return async (url, options = {}) => {
    calls.push({ url, method: options.method, body: options.body });

    if (url.startsWith("/api/v3/")) {
      if (!(url in api)) throw new Error(`unexpected API request ${url}`);
      return createResponse(api[url]);
    }

    if (url.endsWith("/session")) return sessionResponse();
    if (url.includes("/diffs/active")) {
      return createResponse(typeof active === "function" ? active() : active);
    }
    if (url.endsWith("/intent")) return intent;
    if (url.endsWith("/rollback")) {
      return rollbackStatus === 200
        ? createResponse({ rolled_back_version_id: VERSION_2, version_id: null })
        : createResponse({ error: { code: "INTERNAL_ERROR", message: "" } }, rollbackStatus);
    }

    throw new Error(`unexpected request ${url}`);
  };
}

test("an approved column change hides the column without a reload", async () => {
  const widget = createWidget(
    pageFetch({ intent: approvedIntent(HIDE_ASSIGNEE) }),
    { projectId: "1", pageSelectors: [".wp-table--cell-td.assignee"] }
  );
  await settle();

  await submit(widget, "hide the assignee column");

  assert.match(
    widget.appliedCss(),
    /\.wp-table--cell-td\.assignee, th\.wp-table--table-header:has\(a#assignee\) \{ display: none !important; \}/
  );
  assert.ok(
    messageTexts(widget).includes(
      "Done: Hide the Assignee column (version 0d3c7a2e)."
    )
  );
  assert.deepEqual(widget.visits, []);
});

test("a change for another page says where it will show", async () => {
  const widget = createWidget(
    pageFetch({ intent: approvedIntent(HIDE_ASSIGNEE) }),
    { projectId: "1" }
  );
  await settle();

  await submit(widget);

  assert.ok(
    messageTexts(widget).includes(
      "Done: Hide the Assignee column (version 0d3c7a2e). You'll see it on the work packages table."
    )
  );
});

test("the active version is restored on page load", async () => {
  const widget = createWidget(
    pageFetch({ active: chain(HIDE_ASSIGNEE, HIDE_TIME_CHART, MOVE_SUMMARY) }),
    { projectId: "1" }
  );

  await settle();

  const css = widget.appliedCss();
  assert.match(css, /\.wp-table--cell-td\.assignee/);
  assert.match(css, /#grids-widgets-project-timeline-box \{ display: none !important; \}/);
  assert.equal(overviewOrder(css)[0], "grids-widgets-project-status-box");
});

test("later changes win when the same thing changes twice", async () => {
  const showAssignee = { ...HIDE_ASSIGNEE, value: true };
  const widget = createWidget(
    pageFetch({
      active: chain(HIDE_ASSIGNEE, MOVE_SUMMARY, MOVE_DESCRIPTION, showAssignee),
    }),
    { projectId: "1" }
  );

  await settle();

  const css = widget.appliedCss();
  assert.doesNotMatch(css, /assignee/);
  assert.deepEqual(overviewOrder(css).slice(0, 2), [
    "grids-widgets-description-box",
    "grids-widgets-project-status-box",
  ]);
});

test("widgets from other modules can be hidden and moved", async () => {
  const widget = createWidget(
    pageFetch({
      active: chain(
        { action: "move_widget", target: "meetings" },
        { action: "move_widget", target: "members" },
        {
          action: "toggle_visibility",
          target: "#budgets-widgets-budget-totals-box",
          value: false,
        }
      ),
    }),
    { projectId: "1" }
  );

  await settle();

  const css = widget.appliedCss();
  assert.deepEqual(overviewOrder(css).slice(0, 2), [
    "grids-widgets-members-box",
    "meetings-widgets-meetings-box",
  ]);
  assert.match(
    css,
    /#budgets-widgets-budget-totals-box \{ display: none !important; \}/
  );
});

test("undo re-reads the active version and removes the change", async () => {
  const calls = [];
  const rolledBack = () => calls.some((call) => call.url.endsWith("/rollback"));
  const widget = createWidget(
    pageFetch({
      active: () => (rolledBack() ? chain() : chain(HIDE_ASSIGNEE)),
      calls,
    }),
    { projectId: "1" }
  );
  await settle();
  assert.match(widget.appliedCss(), /assignee/);

  await clickUndo(widget);

  assert.equal(widget.appliedCss(), "");
  assert.ok(
    messageTexts(widget).includes(
      "Undid the last change. Your view is back to the default."
    )
  );
});

test("switching view navigates once and is not replayed on load", async () => {
  const gantt = { action: "select_view", target: "work_packages", value: "gantt" };
  const widget = createWidget(
    pageFetch({ intent: approvedIntent(gantt, "Show work packages as a Gantt chart") }),
    { projectId: "1", pathname: "/projects/demo-project/work_packages" }
  );
  await settle();

  await submit(widget);
  assert.deepEqual(widget.visits, ["/projects/demo-project/gantt"]);

  const reloaded = createWidget(pageFetch({ active: chain(gantt) }), {
    projectId: "1",
  });
  await settle();
  assert.deepEqual(reloaded.visits, []);
  assert.deepEqual(reloaded.warnings, []);
});

test("unknown change types are reported, not applied", async () => {
  const unknown = { action: "teleport", target: "everything" };
  const widget = createWidget(
    pageFetch({
      active: chain(unknown, HIDE_ASSIGNEE),
      intent: approvedIntent(unknown, "Teleport everything"),
    }),
    { projectId: "1" }
  );
  await settle();

  assert.match(widget.appliedCss(), /assignee/);
  assert.equal(widget.warnings.length, 1);

  await submit(widget);

  assert.ok(
    messageTexts(widget).includes(
      'I can\'t apply "Teleport everything" yet, so I didn\'t save it.'
    )
  );
});

test("unsafe targets are rejected instead of injected into the page", async () => {
  const widget = createWidget(
    pageFetch({
      active: chain(
        { action: "set_column_visibility", target: "x} body {display:none", value: false },
        { action: "toggle_visibility", target: "body", value: false }
      ),
      rollbackStatus: 500,
    }),
    { projectId: "1" }
  );

  await settle();

  assert.equal(widget.appliedCss(), "");
  assert.equal(widget.warnings.length, 1);
});

test("a rejected request shows the reason and changes nothing", async () => {
  const widget = createWidget(
    pageFetch({
      intent: intentResponse("rejected", {
        message: "You do not have permission to perform this action.",
      }),
    }),
    { projectId: "1" }
  );
  await settle();

  await submit(widget);

  assert.equal(widget.appliedCss(), "");
  assert.ok(
    messageTexts(widget).includes(
      "You do not have permission to perform this action."
    )
  );
});

test("a page outside any project drops changes left by a previous project", async () => {
  let removed = false;
  const staleStyle = Object.assign(new FakeElement("style"), {
    id: "aiw-applied-changes",
    remove() {
      removed = true;
    },
  });
  const widget = createWidget(pageFetch(), {
    headChildren: [staleStyle],
  });
  await settle();

  assert.equal(removed, true);
  assert.equal(widget.undoButton.hidden, true);
});

const GANTT = { action: "select_view", target: "work_packages", value: "gantt" };
const BOARD = { action: "select_view", target: "work_packages", value: "board" };

test("undoing a view switch goes back to the previous view", async () => {
  const widget = createWidget(pageFetch({ active: chain(BOARD, HIDE_ASSIGNEE, GANTT) }), {
    projectId: "1",
  });
  await settle();

  await clickUndo(widget);

  assert.deepEqual(widget.visits, ["/projects/demo/boards"]);
});

test("undoing the only view switch goes back to the list", async () => {
  const widget = createWidget(pageFetch({ active: chain(HIDE_ASSIGNEE, GANTT) }), {
    projectId: "1",
  });
  await settle();

  await clickUndo(widget);

  assert.deepEqual(widget.visits, ["/projects/demo/work_packages"]);
});

test("undoing another change does not navigate", async () => {
  const widget = createWidget(pageFetch({ active: chain(GANTT, HIDE_ASSIGNEE) }), {
    projectId: "1",
  });
  await settle();

  await clickUndo(widget);

  assert.deepEqual(widget.visits, []);
});

const LIST_PAGE = "/projects/demo/work_packages";
const SHOW_POINTS = { action: "set_column_visibility", target: "storyPoints", value: true };
const DEFAULT_QUERY = {
  showHierarchies: true,
  sums: false,
  includeSubprojects: true,
  filters: [
    {
      _links: {
        filter: { href: "/api/v3/queries/filters/status" },
        operator: { href: "/api/v3/queries/operators/o" },
        values: [],
      },
    },
  ],
  _links: {
    columns: ["id", "subject", "type", "status", "assignee"].map((id) => ({
      href: `/api/v3/queries/columns/${id}`,
    })),
    sortBy: [{ href: "/api/v3/queries/sort_bys/id-asc" }],
    groupBy: { href: null },
  },
};
const DEFAULT_PROPS = {
  c: ["id", "subject", "type", "status", "assignee"],
  hi: true,
  g: "",
  t: "id:asc",
  f: [{ n: "status", o: "o", v: [] }],
  is: true,
};
const QUERY_FORM = {
  _type: "Form",
  _embedded: {
    schema: {
      columns: {
        _links: {
          allowedValues: ["id", "subject", "type", "status", "assignee", "storyPoints"].map(
            (id) => ({ href: `/api/v3/queries/columns/${id}` })
          ),
        },
      },
    },
  },
};
const QUERY_API = {
  "/api/v3/projects/1/queries/default": DEFAULT_QUERY,
  "/api/v3/queries/form": QUERY_FORM,
};

function visitedProps(widget) {
  assert.equal(widget.visits.length, 1);
  const url = new URL(widget.visits[0], "http://openproject.local");
  assert.equal(url.pathname, LIST_PAGE);
  return JSON.parse(url.searchParams.get("query_props"));
}

test("showing a column that is not in the table adds it to the query", async () => {
  const calls = [];
  const widget = createWidget(
    pageFetch({
      intent: approvedIntent(SHOW_POINTS, "Show the Story Points column"),
      api: QUERY_API,
      calls,
    }),
    { projectId: "1", pathname: LIST_PAGE }
  );
  await settle();
  assert.deepEqual(widget.visits, []);

  await submit(widget, "need points on the table");

  assert.deepEqual(visitedProps(widget), {
    ...DEFAULT_PROPS,
    c: [...DEFAULT_PROPS.c, "storyPoints"],
  });
  assert.ok(
    messageTexts(widget).includes("Done: Show the Story Points column (version 0d3c7a2e).")
  );

  const formCall = calls.find((call) => call.url === "/api/v3/queries/form");
  assert.equal(formCall.method, "POST");
  assert.deepEqual(JSON.parse(formCall.body), {
    _links: { project: { href: "/api/v3/projects/1" } },
  });
});

test("no column is added when the allowed columns cannot be read", async () => {
  const widget = createWidget(
    pageFetch({
      intent: approvedIntent(SHOW_POINTS, "Show the Story Points column"),
      api: {
        ...QUERY_API,
        "/api/v3/queries/form": { _type: "Form", _embedded: { schema: { columns: {} } } },
      },
    }),
    { projectId: "1", pathname: LIST_PAGE }
  );
  await settle();

  await submit(widget, "need points on the table");

  assert.deepEqual(widget.visits, []);
  assert.ok(
    messageTexts(widget).includes(
      'Saved "Show the Story Points column" (version 0d3c7a2e), but I couldn\'t update the work packages table. Reload the page to see it.'
    )
  );
});

test("a shown column is added again when the list is opened later", async () => {
  const widget = createWidget(pageFetch({ active: chain(SHOW_POINTS), api: QUERY_API }), {
    projectId: "1",
    pathname: LIST_PAGE,
  });
  await settle();

  assert.deepEqual(visitedProps(widget).c, [...DEFAULT_PROPS.c, "storyPoints"]);
});

test("a query already in the URL is kept on page load", async () => {
  const calls = [];
  const search = `?query_props=${encodeURIComponent(JSON.stringify(DEFAULT_PROPS))}`;
  const widget = createWidget(pageFetch({ active: chain(SHOW_POINTS), calls }), {
    projectId: "1",
    pathname: LIST_PAGE,
    search,
  });
  await settle();

  assert.deepEqual(widget.visits, []);
  assert.ok(!calls.some((call) => call.url.startsWith("/api/v3/")));
});

test("a new column is added to the query already in the URL", async () => {
  const urlProps = { ...DEFAULT_PROPS, g: "status" };
  const widget = createWidget(
    pageFetch({ intent: approvedIntent(SHOW_POINTS, "Show the Story Points column"), api: QUERY_API }),
    {
      projectId: "1",
      pathname: LIST_PAGE,
      search: `?query_props=${encodeURIComponent(JSON.stringify(urlProps))}`,
    }
  );
  await settle();

  await submit(widget, "add story points");

  assert.deepEqual(visitedProps(widget), { ...urlProps, c: [...urlProps.c, "storyPoints"] });
});

test("showing a column that is already in the table does not reload", async () => {
  const showStatus = { action: "set_column_visibility", target: "status", value: true };
  const widget = createWidget(
    pageFetch({
      active: chain({ ...showStatus, value: false }),
      intent: approvedIntent(showStatus, "Show the Status column"),
      api: QUERY_API,
    }),
    { projectId: "1", pathname: LIST_PAGE }
  );
  await settle();

  await submit(widget, "show status again");

  assert.deepEqual(widget.visits, []);
  assert.doesNotMatch(widget.appliedCss(), /status/);
  assert.ok(messageTexts(widget).includes("Done: Show the Status column (version 0d3c7a2e)."));
});

test("a column the project does not offer is not added", async () => {
  const showBudget = { action: "set_column_visibility", target: "budget", value: true };
  const widget = createWidget(
    pageFetch({ intent: approvedIntent(showBudget, "Show the Budget column"), api: QUERY_API }),
    { projectId: "1", pathname: LIST_PAGE }
  );
  await settle();

  await submit(widget, "add the budget column");

  assert.deepEqual(widget.visits, []);
  assert.ok(
    messageTexts(widget).includes(
      'That column isn\'t available in this project, so I didn\'t save "Show the Budget column".'
    )
  );
});

test("a stored change the widget cannot draw is rolled back on page load", async () => {
  const calls = [];
  const unsafe = { action: "toggle_visibility", target: "body", value: false };
  const widget = createWidget(
    pageFetch({ active: chain(HIDE_ASSIGNEE, unsafe), calls }),
    { projectId: "1" }
  );
  await settle();

  const rollbacks = calls.filter((call) => call.url.endsWith("/rollback"));
  assert.equal(rollbacks.length, 1);
  assert.ok(rollbacks[0].url.endsWith("/diffs/version-1/rollback"));
  assert.match(widget.appliedCss(), /assignee/);
  assert.equal(widget.warnings.length, 0);
});

test("a change that was not applied is counted apart in the study", async () => {
  const dispatched = [];
  const widget = createWidget(
    pageFetch({ intent: approvedIntent({ action: "teleport", target: "everything" }, "Teleport") }),
    { projectId: "1", dispatched }
  );
  await settle();

  await submit(widget, "teleport");

  const results = dispatched
    .filter((event) => event.type === "aiw:intent-result")
    .map((event) => event.detail.status);
  assert.deepEqual(results, ["not_applied"]);
});

test("showing a column on another page says where it will show", async () => {
  const widget = createWidget(
    pageFetch({ intent: approvedIntent(SHOW_POINTS, "Show the Story Points column") }),
    { projectId: "1" }
  );
  await settle();

  await submit(widget, "need points on the table");

  assert.deepEqual(widget.visits, []);
  assert.ok(
    messageTexts(widget).includes(
      "Done: Show the Story Points column (version 0d3c7a2e). You'll see it on the work packages table."
    )
  );
});

test("undoing an added column reloads the list without it", async () => {
  const calls = [];
  const rolledBack = () => calls.some((call) => call.url.endsWith("/rollback"));
  const withPoints = { ...DEFAULT_PROPS, c: [...DEFAULT_PROPS.c, "storyPoints"] };
  const widget = createWidget(
    pageFetch({
      active: () => (rolledBack() ? chain() : chain(SHOW_POINTS)),
      calls,
      api: QUERY_API,
    }),
    {
      projectId: "1",
      pathname: LIST_PAGE,
      search: `?query_props=${encodeURIComponent(JSON.stringify(withPoints))}`,
    }
  );
  await settle();

  await clickUndo(widget);

  assert.deepEqual(widget.visits, [LIST_PAGE]);
});

test("a widget can be moved to the bottom of the overview", async () => {
  const widget = createWidget(
    pageFetch({ active: chain({ ...MOVE_SUMMARY, value: "bottom" }) }),
    { projectId: "1" }
  );
  await settle();

  const css = widget.appliedCss();
  assert.equal(overviewOrder(css).at(-1), "grids-widgets-project-status-box");
  assert.match(css, /section\.widget-boxes > \* \{ order: 11; \}/);
});

test("a widget can be moved above or below another widget", async () => {
  const widget = createWidget(
    pageFetch({
      active: chain(
        { action: "move_widget", target: "news", value: "before:project_description" },
        { action: "move_widget", target: "members", value: "after:news" }
      ),
    }),
    { projectId: "1" }
  );
  await settle();

  assert.deepEqual(overviewOrder(widget.appliedCss()).slice(0, 4), [
    "grids-widgets-news-box",
    "grids-widgets-members-box",
    "grids-widgets-description-box",
    "grids-widgets-project-status-box",
  ]);
});

test("several moves are replayed in order", async () => {
  const widget = createWidget(
    pageFetch({
      active: chain(
        { action: "move_widget", target: "news", value: "top" },
        { action: "move_widget", target: "project_summary", value: "after:news" },
        { action: "move_widget", target: "news", value: "bottom" }
      ),
    }),
    { projectId: "1" }
  );
  await settle();

  const order = overviewOrder(widget.appliedCss());
  assert.equal(order[0], "grids-widgets-project-status-box");
  assert.equal(order.at(-1), "grids-widgets-news-box");
});

test("a move to an unknown position is not applied", async () => {
  const widget = createWidget(
    pageFetch({
      active: chain({ action: "move_widget", target: "news", value: "sidebar" }),
      rollbackStatus: 500,
    }),
    { projectId: "1" }
  );
  await settle();

  assert.equal(widget.appliedCss(), "");
  assert.equal(widget.warnings.length, 1);
});

const MY_TASKS = {
  action: "set_query",
  target: "work_packages",
  value: { filters: [{ field: "assigneeOrGroup", operator: "=", values: ["me"] }] },
};

test("a filter is added to the work-package query", async () => {
  const widget = createWidget(
    pageFetch({ intent: approvedIntent(MY_TASKS, "Show only my work packages"), api: QUERY_API }),
    { projectId: "1", pathname: LIST_PAGE }
  );
  await settle();

  await submit(widget, "only my tasks");

  assert.deepEqual(visitedProps(widget).f, [
    { n: "status", o: "o", v: [] },
    { n: "assigneeOrGroup", o: "=", v: ["me"] },
  ]);
  assert.ok(messageTexts(widget).includes("Done: Show only my work packages (version 0d3c7a2e)."));
});

test("a filter replaces the filter on the same field", async () => {
  const closed = {
    action: "set_query",
    target: "work_packages",
    value: { filters: [{ field: "status", operator: "c", values: [] }] },
  };
  const widget = createWidget(pageFetch({ active: chain(closed), api: QUERY_API }), {
    projectId: "1",
    pathname: LIST_PAGE,
  });
  await settle();

  assert.deepEqual(visitedProps(widget).f, [{ n: "status", o: "c", v: [] }]);
});

test("sorting and grouping replace the table's", async () => {
  const widget = createWidget(
    pageFetch({
      active: chain(
        {
          action: "set_query",
          target: "work_packages",
          value: { sort_by: { field: "dueDate", direction: "asc" } },
        },
        { action: "set_query", target: "work_packages", value: { group_by: "assignee" } }
      ),
      api: QUERY_API,
    }),
    { projectId: "1", pathname: LIST_PAGE }
  );
  await settle();

  const props = visitedProps(widget);
  assert.equal(props.t, "dueDate:asc");
  assert.equal(props.g, "assignee");
  assert.equal(props.hi, false);
});

test("a filter can be removed and grouping cleared", async () => {
  const urlProps = {
    ...DEFAULT_PROPS,
    g: "status",
    f: [...DEFAULT_PROPS.f, { n: "assigneeOrGroup", o: "=", v: ["me"] }],
  };
  const everyone = {
    action: "set_query",
    target: "work_packages",
    value: { remove_filters: ["assigneeOrGroup"], group_by: null },
  };
  const widget = createWidget(
    pageFetch({ intent: approvedIntent(everyone, "Show everyone's work packages"), api: QUERY_API }),
    {
      projectId: "1",
      pathname: LIST_PAGE,
      search: `?query_props=${encodeURIComponent(JSON.stringify(urlProps))}`,
    }
  );
  await settle();

  await submit(widget, "show everyone's tasks");

  const props = visitedProps(widget);
  assert.deepEqual(props.f, DEFAULT_PROPS.f);
  assert.equal(props.g, "");
});

test("a query change with unsafe values is not applied", async () => {
  const widget = createWidget(
    pageFetch({
      active: chain({
        action: "set_query",
        target: "work_packages",
        value: { filters: [{ field: "status", operator: "=", values: ['1"}]'] }] },
      }),
      api: QUERY_API,
      rollbackStatus: 500,
    }),
    { projectId: "1", pathname: LIST_PAGE }
  );
  await settle();

  assert.deepEqual(widget.visits, []);
  assert.equal(widget.warnings.length, 1);
});

test("a status id, text with spaces and a date range are applied as OpenProject filters", async () => {
  const change = {
    action: "set_query",
    target: "work_packages",
    value: {
      filters: [
        { field: "status", operator: "=", values: ["7"] },
        { field: "subject", operator: "~", values: ["login page"] },
        { field: "dueDate", operator: "<>d", values: ["2027-01-01", ""] },
      ],
    },
  };
  const widget = createWidget(
    pageFetch({ intent: approvedIntent(change, "Show only In progress work"), api: QUERY_API }),
    { projectId: "1", pathname: LIST_PAGE }
  );
  await settle();

  await submit(widget, "only in progress work about the login page");

  const filters = visitedProps(widget).f;
  assert.deepEqual(filters.slice(-3), [
    { n: "status", o: "=", v: ["7"] },
    { n: "subject", o: "~", v: ["login page"] },
    { n: "dueDate", o: "<>d", v: ["2027-01-01", ""] },
  ]);
});

test("undoing a filter rebuilds the query without it", async () => {
  const calls = [];
  const rolledBack = () => calls.some((call) => call.url.endsWith("/rollback"));
  const urlProps = { ...DEFAULT_PROPS, t: "dueDate:asc" };
  const sortByDueDate = {
    action: "set_query",
    target: "work_packages",
    value: { sort_by: { field: "dueDate", direction: "asc" } },
  };
  const widget = createWidget(
    pageFetch({
      active: () => (rolledBack() ? chain(MY_TASKS) : chain(MY_TASKS, sortByDueDate)),
      calls,
      api: QUERY_API,
    }),
    {
      projectId: "1",
      pathname: LIST_PAGE,
      search: `?query_props=${encodeURIComponent(JSON.stringify(urlProps))}`,
    }
  );
  await settle();

  await clickUndo(widget);

  const props = visitedProps(widget);
  assert.equal(props.t, "id:asc");
  assert.deepEqual(props.f.at(-1), { n: "assigneeOrGroup", o: "=", v: ["me"] });
});

// Composite views (T4.4): several changes in one stored version.

const OVERDUE = {
  action: "set_query",
  target: "work_packages",
  value: { filters: [{ field: "dueDate", operator: "<t-", values: ["1"] }] },
};
const SORT_BY_DUE_DATE = {
  action: "set_query",
  target: "work_packages",
  value: { sort_by: { field: "dueDate", direction: "asc" } },
};
const FOCUS = {
  action: "composite",
  target: "view",
  value: [MY_TASKS, OVERDUE, SORT_BY_DUE_DATE, HIDE_ASSIGNEE],
};

function compositeIntent(uiChange, name, steps) {
  return intentResponse("ok", {
    capability: { name, description: steps },
    version_id: VERSION_2,
    ui_change: uiChange,
  });
}

test("a composite view applies every step and lists them", async () => {
  const widget = createWidget(
    pageFetch({
      intent: compositeIntent(
        FOCUS,
        "Focus on my overdue work",
        "Show only my work packages; Show overdue work packages; Sort by due date; Hide the Assignee column"
      ),
      api: QUERY_API,
    }),
    { projectId: "1", pathname: LIST_PAGE }
  );
  await settle();

  await submit(widget, "focus mode for my overdue tasks");

  const props = visitedProps(widget);
  assert.deepEqual(props.f, [
    { n: "status", o: "o", v: [] },
    { n: "assigneeOrGroup", o: "=", v: ["me"] },
    { n: "dueDate", o: "<t-", v: ["1"] },
  ]);
  assert.equal(props.t, "dueDate:asc");
  assert.match(widget.appliedCss(), /\.wp-table--cell-td\.assignee/);
  assert.ok(
    messageTexts(widget).includes(
      "Done: Focus on my overdue work (Show only my work packages; Show overdue work packages; Sort by due date; Hide the Assignee column) (version 0d3c7a2e)."
    )
  );
});

test("a composite view is replayed on load", async () => {
  const overview = {
    action: "composite",
    target: "view",
    value: [HIDE_TIME_CHART, MOVE_DESCRIPTION, { ...MOVE_SUMMARY, value: "bottom" }],
  };
  const widget = createWidget(pageFetch({ active: chain(overview) }), { projectId: "1" });
  await settle();

  const css = widget.appliedCss();
  assert.match(css, /#grids-widgets-project-timeline-box \{ display: none !important; \}/);
  const order = overviewOrder(css);
  assert.equal(order[0], "grids-widgets-description-box");
  assert.equal(order.at(-1), "grids-widgets-project-status-box");
  assert.deepEqual(widget.warnings, []);
});

test("one undo reverts a whole composite view", async () => {
  const calls = [];
  const rolledBack = () => calls.some((call) => call.url.endsWith("/rollback"));
  const widget = createWidget(
    pageFetch({
      active: () => (rolledBack() ? chain(MY_TASKS) : chain(MY_TASKS, FOCUS)),
      calls,
      api: QUERY_API,
    }),
    {
      projectId: "1",
      pathname: LIST_PAGE,
      search: `?query_props=${encodeURIComponent(JSON.stringify(DEFAULT_PROPS))}`,
    }
  );
  await settle();
  assert.match(widget.appliedCss(), /assignee/);

  await clickUndo(widget);

  assert.equal(calls.filter((call) => call.url.endsWith("/rollback")).length, 1);
  assert.equal(widget.appliedCss(), "");
  const props = visitedProps(widget);
  assert.equal(props.t, "id:asc");
  assert.deepEqual(props.f.at(-1), { n: "assigneeOrGroup", o: "=", v: ["me"] });
});

test("a composite with one step the widget cannot apply changes nothing", async () => {
  const broken = {
    action: "composite",
    target: "view",
    value: [HIDE_ASSIGNEE, { action: "toggle_visibility", target: "body { color: red }", value: false }],
  };
  const calls = [];
  const widget = createWidget(
    pageFetch({ intent: compositeIntent(broken, "Tidy up", "Hide the Assignee column; Hide it"), calls }),
    { projectId: "1" }
  );
  await settle();

  await submit(widget, "tidy up");

  assert.equal(widget.appliedCss(), "");
  assert.ok(messageTexts(widget).some((text) => text.endsWith("yet, so I didn't save it.")));
  const rollbacks = calls.filter((call) => call.url.endsWith("/rollback"));
  assert.equal(rollbacks.length, 1);
  assert.ok(rollbacks[0].url.endsWith(`/diffs/${VERSION_2}/rollback`));
});

test("a stored change the widget cannot apply is rolled back", async () => {
  const calls = [];
  const widget = createWidget(
    pageFetch({
      intent: approvedIntent({ action: "set_calendar_view", target: "calendar", value: "year" }, "Year view"),
      calls,
    }),
    { projectId: "1", pathname: "/projects/demo/calendars/9" }
  );
  await settle();

  await submit(widget, "show the year");

  const [rollback] = calls.filter((call) => call.url.endsWith("/rollback"));
  assert.ok(rollback.url.endsWith(`/diffs/${VERSION_2}/rollback`));
  assert.ok(JSON.parse(rollback.body).session_id);
  assert.ok(messageTexts(widget).some((text) => text.endsWith("yet, so I didn't save it.")));
  // Nothing is stored any more, so there is nothing to undo.
  assert.equal(widget.undoButton.disabled, true);
});

test("when the rollback fails the user is told to undo it", async () => {
  const fetchPage = pageFetch({
    intent: approvedIntent({ action: "set_calendar_view", target: "calendar", value: "year" }, "Year view"),
  });
  const widget = createWidget(
    async (url, options) =>
      url.endsWith("/rollback") ? createResponse({ error: {} }, 500) : fetchPage(url, options),
    { projectId: "1", pathname: "/projects/demo/calendars/9" }
  );
  await settle();

  await submit(widget, "show the year");

  assert.ok(
    messageTexts(widget).includes(
      `Saved "Year view" (version 0d3c7a2e), but I can't apply that kind of change yet. Use Undo to remove it.`
    )
  );
  assert.equal(widget.undoButton.disabled, false);
});

test("a composite that switches view opens it and undo goes back", async () => {
  const boardView = { action: "composite", target: "view", value: [MY_TASKS, BOARD] };
  const widget = createWidget(
    pageFetch({ intent: compositeIntent(boardView, "My board", "Show only my work packages; Show work packages as a board") }),
    { projectId: "1", pathname: LIST_PAGE }
  );
  await settle();

  await submit(widget, "my tasks on a board");

  assert.deepEqual(widget.visits, ["/projects/demo/boards"]);

  const undone = createWidget(pageFetch({ active: chain(GANTT, boardView) }), {
    projectId: "1",
  });
  await settle();
  await clickUndo(undone);

  assert.deepEqual(undone.visits, ["/projects/demo/gantt"]);
});

// Implicit signals (T4.7 spike)

class FakeStorage {
  constructor(entries = {}) {
    this.items = new Map(Object.entries(entries));
  }

  get length() {
    return this.items.size;
  }

  key(index) {
    return [...this.items.keys()][index] ?? null;
  }

  getItem(key) {
    return this.items.has(key) ? this.items.get(key) : null;
  }

  setItem(key, value) {
    this.items.set(key, String(value));
  }

  removeItem(key) {
    this.items.delete(key);
  }
}

const SIGNED_USER = "31.4000000000.signature";
const SIGNAL_KEY = "aiw-signals:31:7";
const SIGNAL_DEFAULT_QUERY = {
  _links: {
    columns: ["id", "subject", "status", "author"].map((column) => ({
      href: `/api/v3/queries/columns/${column}`,
    })),
  },
};
const HIDE_AUTHOR = { action: "set_column_visibility", target: "author", value: false };

function tableWithColumns(columns) {
  return tableWithProps({ c: columns });
}

function tableWithProps(props) {
  return `?query_props=${encodeURIComponent(JSON.stringify(props))}`;
}

function signalFetch({ calls = [], active = chain(), accepted, component = () => proposedIntent(), added } = {}) {
  const page = pageFetch({
    calls,
    active,
    api: {
      "/api/v3/projects/7/queries/default": SIGNAL_DEFAULT_QUERY,
      "/api/v3/queries/form": QUERY_FORM,
    },
  });

  return async (url, options = {}) => {
    if (url.endsWith("/suggestions/accept")) {
      calls.push({ url, method: options.method, body: options.body });
      return accepted;
    }
    if (url.endsWith("/suggestions/events")) {
      calls.push({ url, method: options.method, body: options.body });
      return new Response(null, { status: 204 });
    }
    if (url.endsWith("/suggestions/component")) {
      calls.push({ url, method: options.method, body: options.body });
      return component();
    }
    if (url.endsWith("/components/accept")) {
      calls.push({ url, method: options.method, body: options.body });
      return added();
    }

    return page(url, options);
  };
}

function suggestionEvents(calls) {
  return calls
    .filter((call) => call.url.endsWith("/suggestions/events"))
    .map((call) => JSON.parse(call.body));
}

function outcomes(calls) {
  return suggestionEvents(calls).map((event) => event.outcome);
}

async function visitTable(
  storage,
  { columns = ["id", "subject", "status"], props, page = {}, ...options } = {}
) {
  const widget = createWidget(signalFetch(options), {
    projectId: "7",
    userAssertion: SIGNED_USER,
    pathname: "/projects/demo/work_packages",
    search: tableWithProps(props ?? { c: columns }),
    storage,
    ...page,
  });
  await settle();
  return widget;
}

function openSuggestion(widget) {
  const card = widget.root.findByClass("aiw-suggestion");
  return card && !card.removed ? card : null;
}

async function click(widget, className) {
  await widget.root.findByClass(className).listeners.click();
}

test("a column hidden by hand on three visits is offered, never applied", async () => {
  const storage = new FakeStorage();
  const calls = [];

  assert.equal(openSuggestion(await visitTable(storage, { calls })), null);
  assert.equal(openSuggestion(await visitTable(storage, { calls })), null);
  const widget = await visitTable(storage, { calls });

  const card = openSuggestion(widget);
  assert.ok(card);
  assert.equal(
    card.findByClass("aiw-suggestion-text").textContent,
    "You hid the Author column on 3 of your last 3 visits. Hide it for you?"
  );
  assert.equal(widget.launcher.dataset.suggestion, "true");
  assert.equal(widget.root.findByClass("aiw-panel").hidden, true);
  assert.ok(!widget.appliedCss().includes("author"));
  assert.ok(calls.every((call) => !/\/(intent|suggestions\/accept)$/.test(call.url)));
});

test("signals stay in the browser and hold counts per visit, not table contents", async () => {
  const storage = new FakeStorage();
  const calls = [];

  await visitTable(storage, { calls });

  const stored = JSON.parse(storage.getItem(SIGNAL_KEY));
  assert.deepEqual(Object.keys(stored), ["visits", "seen", "snoozed", "views"]);
  assert.equal(stored.visits.length, 1);
  assert.deepEqual(stored.seen, { "column_hidden:author": stored.visits });
  assert.ok(calls.every((call) => !call.url.startsWith("http") || /\/(session|diffs\/active|conversations)/.test(call.url)));
});

test("a column hidden on only some visits is not offered", async () => {
  const storage = new FakeStorage();
  const all = ["id", "subject", "status", "author"];

  await visitTable(storage);
  await visitTable(storage, { columns: all });
  await visitTable(storage, { columns: all });
  await visitTable(storage);
  const widget = await visitTable(storage, { columns: all });

  assert.equal(openSuggestion(widget), null);
});

test("visits older than 30 days are forgotten", async () => {
  const old = Date.now() - 40 * 24 * 60 * 60 * 1000;
  const visits = [old, old + 1, old + 2];
  const storage = new FakeStorage({
    [SIGNAL_KEY]: JSON.stringify({ visits, hidden: { author: visits }, snoozed: {} }),
  });

  const widget = await visitTable(storage);

  assert.equal(openSuggestion(widget), null);
  assert.equal(JSON.parse(storage.getItem(SIGNAL_KEY)).visits.length, 1);
});

test("accepting sends the signal and applies the change the service approved", async () => {
  const storage = new FakeStorage();
  const calls = [];
  const accepted = approvedIntent(HIDE_AUTHOR, "Hide the Author column");
  await visitTable(storage);
  await visitTable(storage);
  const widget = await visitTable(storage, { calls, accepted });

  await click(widget, "aiw-suggestion-accept");

  const accept = calls.find((call) => call.url.endsWith("/suggestions/accept"));
  assert.equal(accept.url, "http://localhost:8000/suggestions/accept");
  assert.deepEqual(JSON.parse(accept.body), {
    session_id: "session-123",
    signal: { type: "column_hidden", column: "author", occurrences: 3, visits: 3 },
  });
  assert.match(widget.appliedCss(), /\.wp-table--cell-td\.author/);
  assert.ok(messageTexts(widget).some((text) => text.startsWith("Done: Hide the Author column")));
  assert.equal(openSuggestion(widget), null);
  assert.equal(widget.launcher.dataset.suggestion, undefined);
  assert.equal(JSON.parse(storage.getItem(SIGNAL_KEY)).seen["column_hidden:author"], undefined);
});

test("a column the assistant already hides is not offered again", async () => {
  const storage = new FakeStorage();
  const active = chain(HIDE_AUTHOR);

  await visitTable(storage, { active });
  await visitTable(storage, { active });
  const widget = await visitTable(storage, { active });

  assert.equal(openSuggestion(widget), null);
});

test("a rejected acceptance shows the reason and stores nothing in the page", async () => {
  const storage = new FakeStorage();
  const accepted = intentResponse("rejected", {
    message: "You do not have permission to perform this action.",
  });
  await visitTable(storage);
  await visitTable(storage);
  const widget = await visitTable(storage, { accepted });

  await click(widget, "aiw-suggestion-accept");

  assert.ok(!widget.appliedCss().includes("author"));
  assert.ok(
    messageTexts(widget).includes("You do not have permission to perform this action.")
  );
  assert.ok(JSON.parse(storage.getItem(SIGNAL_KEY)).snoozed["column_hidden:author"] > Date.now());
});

test("not now closes the suggestion and does not ask again for a week", async () => {
  const storage = new FakeStorage();
  const calls = [];
  await visitTable(storage);
  await visitTable(storage);
  const widget = await visitTable(storage, { calls });

  await click(widget, "aiw-suggestion-dismiss");

  assert.equal(openSuggestion(widget), null);
  assert.ok(calls.every((call) => !call.url.endsWith("/suggestions/accept")));
  assert.ok(messageTexts(widget).includes("OK. I won't ask about the Author column for a week."));
  assert.equal(openSuggestion(await visitTable(storage)), null);
  assert.equal(openSuggestion(await visitTable(storage)), null);
  assert.equal(openSuggestion(await visitTable(storage)), null);
});

test("stop suggestions deletes what was recorded and records nothing more", async () => {
  const storage = new FakeStorage({ "aiw-signals:31:8": "{}", "aiw-signals:12:7": "{}" });
  await visitTable(storage);
  await visitTable(storage);
  const widget = await visitTable(storage);

  await click(widget, "aiw-suggestion-off");

  assert.equal(storage.getItem(SIGNAL_KEY), null);
  assert.equal(storage.getItem("aiw-signals:31:8"), null);
  assert.equal(storage.getItem("aiw-signals:12:7"), "{}");
  assert.equal(storage.getItem("aiw-signals-off:31"), "true");

  const calls = [];
  await visitTable(storage, { calls });
  assert.equal(storage.getItem(SIGNAL_KEY), null);
  assert.ok(calls.every((call) => !call.url.startsWith("/api/v3/")));
});

test("nothing is recorded without a signed user or when the page turns signals off", async () => {
  const storage = new FakeStorage();
  const page = {
    projectId: "7",
    pathname: "/projects/demo/work_packages",
    search: tableWithColumns(["id"]),
    storage,
  };

  createWidget(signalFetch(), page);
  createWidget(signalFetch(), { ...page, userAssertion: SIGNED_USER, implicitSignals: "off" });
  await settle();

  assert.equal(storage.length, 0);
});

// More implicit signals (T5.2)

const SIGNAL_COLUMNS = ["id", "subject", "status", "author"];
const ASSIGNED_TO_ME = { n: "assigneeOrGroup", o: "=", v: ["me"] };

function tableProps(extra = {}) {
  return { c: SIGNAL_COLUMNS, f: [], t: "", g: "", ...extra };
}

test("filtering to assigned to me on 3 of 5 visits is offered, never applied", async () => {
  const storage = new FakeStorage();
  const calls = [];
  const mine = { props: tableProps({ f: [ASSIGNED_TO_ME] }), calls };
  const everyone = { props: tableProps(), calls };

  await visitTable(storage, mine);
  await visitTable(storage, everyone);
  assert.equal(openSuggestion(await visitTable(storage, mine)), null);
  await visitTable(storage, everyone);
  const widget = await visitTable(storage, mine);

  assert.equal(
    openSuggestion(widget).findByClass("aiw-suggestion-text").textContent,
    "You filtered the table to only work assigned to you on 3 of your last 5 visits. " +
      "Show only work assigned to you every time?"
  );
  assert.equal(widget.root.findByClass("aiw-suggestion-accept").textContent, "Yes, every time");
  assert.deepEqual(widget.visits, []);
  assert.ok(calls.every((call) => !/\/(intent|suggestions\/accept)$/.test(call.url)));
});

test("accepting a filter suggestion stores and applies the set_query change", async () => {
  const storage = new FakeStorage();
  const calls = [];
  const props = tableProps({ f: [ASSIGNED_TO_ME] });
  const accepted = approvedIntent(MY_TASKS, "Show only my work packages");
  await visitTable(storage, { props });
  await visitTable(storage, { props });
  const widget = await visitTable(storage, { props, calls, accepted });

  await click(widget, "aiw-suggestion-accept");

  const accept = calls.find((call) => call.url.endsWith("/suggestions/accept"));
  assert.deepEqual(JSON.parse(accept.body).signal, {
    type: "filter_applied",
    field: "assigneeOrGroup",
    operator: "=",
    values: ["me"],
    occurrences: 3,
    visits: 3,
  });
  assert.ok(messageTexts(widget).some((text) => text.startsWith("Done: Show only my work packages")));
  assert.equal(JSON.parse(storage.getItem(SIGNAL_KEY)).seen["filter:assigneeOrGroup:=:me"], undefined);
});

test("a column added by hand is offered as a show suggestion", async () => {
  const storage = new FakeStorage();
  const calls = [];
  const columns = [...SIGNAL_COLUMNS, "storyPoints"];
  const accepted = approvedIntent(
    { action: "set_column_visibility", target: "storyPoints", value: true },
    "Show the Story Points column"
  );
  await visitTable(storage, { columns });
  await visitTable(storage, { columns });
  const widget = await visitTable(storage, { columns, calls, accepted });

  assert.equal(
    openSuggestion(widget).findByClass("aiw-suggestion-text").textContent,
    "You added the Story points column on 3 of your last 3 visits. Show it for you?"
  );
  assert.equal(widget.root.findByClass("aiw-suggestion-accept").textContent, "Show it");

  await click(widget, "aiw-suggestion-accept");

  const accept = calls.find((call) => call.url.endsWith("/suggestions/accept"));
  assert.deepEqual(JSON.parse(accept.body).signal, {
    type: "column_shown",
    column: "storyPoints",
    occurrences: 3,
    visits: 3,
  });
});

test("a sort order and a grouping chosen by hand are offered", async () => {
  const sorted = new FakeStorage();
  const bySort = { props: tableProps({ t: "dueDate:asc,id:asc" }) };
  await visitTable(sorted, bySort);
  await visitTable(sorted, bySort);
  const sortWidget = await visitTable(sorted, bySort);

  assert.equal(
    openSuggestion(sortWidget).findByClass("aiw-suggestion-text").textContent,
    "You sorted the table by due date on 3 of your last 3 visits. Sort it that way every time?"
  );

  const grouped = new FakeStorage();
  const byStatus = { props: tableProps({ g: "status" }) };
  await visitTable(grouped, byStatus);
  await visitTable(grouped, byStatus);
  const groupWidget = await visitTable(grouped, byStatus);

  assert.equal(
    openSuggestion(groupWidget).findByClass("aiw-suggestion-text").textContent,
    "You grouped the table by status on 3 of your last 3 visits. Group it that way every time?"
  );
});

test("not now on a query suggestion snoozes that change only", async () => {
  const storage = new FakeStorage();
  const props = tableProps({ g: "status" });
  await visitTable(storage, { props });
  await visitTable(storage, { props });
  const widget = await visitTable(storage, { props });

  await click(widget, "aiw-suggestion-dismiss");

  assert.ok(messageTexts(widget).includes("OK. I won't ask about that grouping for a week."));
  const stored = JSON.parse(storage.getItem(SIGNAL_KEY));
  assert.ok(stored.snoozed["group:status"] > Date.now());
  assert.deepEqual(Object.keys(stored.snoozed), ["group:status"]);
});

test("query changes the assistant made are not counted as the user's", async () => {
  const storage = new FakeStorage();
  const showStoryPoints = { action: "set_column_visibility", target: "storyPoints", value: true };
  const active = chain(MY_TASKS, showStoryPoints);
  const props = tableProps({ c: [...SIGNAL_COLUMNS, "storyPoints"], f: [ASSIGNED_TO_ME] });

  await visitTable(storage, { props, active });
  await visitTable(storage, { props, active });
  const widget = await visitTable(storage, { props, active });

  assert.equal(openSuggestion(widget), null);
  assert.deepEqual(JSON.parse(storage.getItem(SIGNAL_KEY)).seen, {});
});

test("query changes no capability covers are not recorded", async () => {
  const storage = new FakeStorage();
  const props = tableProps({ f: [{ n: "type", o: "=", v: ["1"] }], t: "subject:asc", g: "category" });

  await visitTable(storage, { props });

  assert.deepEqual(JSON.parse(storage.getItem(SIGNAL_KEY)).seen, {});
});

test("columns counted by the T4.7 prototype keep counting", async () => {
  const now = Date.now() - 60000;
  const storage = new FakeStorage({
    [SIGNAL_KEY]: JSON.stringify({ visits: [now, now + 1], hidden: { author: [now, now + 1] }, snoozed: {} }),
  });

  const widget = await visitTable(storage);

  assert.equal(
    openSuggestion(widget).findByClass("aiw-suggestion-text").textContent,
    "You hid the Author column on 3 of your last 3 visits. Hide it for you?"
  );
});

// Signal settings (T5.3)

const SIGNALS_OFF_KEY = "aiw-signals-off:31";

function signalSettings(widget) {
  const settings = widget.assistantSettings.findByClass("aiw-signal-settings");
  return {
    settings,
    toggle: settings.findByClass("aiw-signal-switch"),
    clear: settings.findByClass("aiw-signal-clear"),
  };
}

async function setSuggestions(widget, on) {
  const { toggle } = signalSettings(widget);
  toggle.checked = on;
  await toggle.listeners.change();
  await settle();
}

test("suggestions can be turned off and back on from the panel", async () => {
  const storage = new FakeStorage();
  await visitTable(storage);
  const widget = await visitTable(storage);
  assert.equal(signalSettings(widget).settings.hidden, false);
  assert.equal(signalSettings(widget).toggle.checked, true);

  await setSuggestions(widget, false);

  assert.equal(storage.getItem(SIGNAL_KEY), null);
  assert.equal(storage.getItem(SIGNALS_OFF_KEY), "true");
  assert.ok(messageTexts(widget).at(-1).startsWith("Suggestions are off"));
  await visitTable(storage);
  assert.equal(storage.getItem(SIGNAL_KEY), null);

  const again = await visitTable(storage);
  assert.equal(signalSettings(again).toggle.checked, false);
  await setSuggestions(again, true);

  assert.equal(storage.getItem(SIGNALS_OFF_KEY), null);
  assert.ok(messageTexts(again).at(-1).startsWith("Suggestions are on"));
  assert.equal(JSON.parse(storage.getItem(SIGNAL_KEY)).visits.length, 1);
  await visitTable(storage);
  assert.ok(openSuggestion(await visitTable(storage)));
});

test("stop suggestions on a card also turns the panel switch off", async () => {
  const storage = new FakeStorage();
  await visitTable(storage);
  await visitTable(storage);
  const widget = await visitTable(storage);

  await click(widget, "aiw-suggestion-off");

  assert.equal(signalSettings(widget).toggle.checked, false);
  assert.ok(messageTexts(widget).at(-1).endsWith("You can turn them back on from the Assistant page."));
});

async function offeredSuggestion(calls, options = {}) {
  const storage = new FakeStorage();
  await visitTable(storage);
  await visitTable(storage);
  const widget = await visitTable(storage, { calls, ...options });
  await settle();
  return widget;
}

test("showing a suggestion records one shown event with the signal", async () => {
  const calls = [];
  await offeredSuggestion(calls);

  assert.deepEqual(suggestionEvents(calls), [
    {
      session_id: "session-123",
      signal: { type: "column_hidden", column: "author", occurrences: 3, visits: 3 },
      outcome: "shown",
    },
  ]);
});

test("no event is recorded on a visit that offers nothing", async () => {
  const calls = [];
  await visitTable(new FakeStorage(), { calls });
  await settle();

  assert.deepEqual(suggestionEvents(calls), []);
});

test("each answer to a suggestion is recorded as its outcome", async () => {
  const answers = [
    ["aiw-suggestion-accept", "accepted"],
    ["aiw-suggestion-dismiss", "not_now"],
    ["aiw-suggestion-off", "stopped"],
  ];
  for (const [button, outcome] of answers) {
    const calls = [];
    const accepted = approvedIntent(HIDE_AUTHOR, "Hide the Author column");
    const widget = await offeredSuggestion(calls, { accepted });

    await click(widget, button);
    await settle();

    assert.deepEqual(outcomes(calls), ["shown", outcome], button);
  }
});

test("turning suggestions off with a card open records stopped, otherwise nothing", async () => {
  const calls = [];
  const widget = await offeredSuggestion(calls);
  await setSuggestions(widget, false);
  await settle();
  assert.deepEqual(outcomes(calls), ["shown", "stopped"]);

  const quietCalls = [];
  const storage = new FakeStorage();
  const quiet = await visitTable(storage, { calls: quietCalls });
  await setSuggestions(quiet, false);
  await settle();
  assert.deepEqual(outcomes(quietCalls), []);
});

test("a failed event request does not disturb the suggestion", async () => {
  const storage = new FakeStorage();
  await visitTable(storage);
  await visitTable(storage);
  const failing = signalFetch();
  const widget = createWidget(
    async (url, options) => {
      if (url.endsWith("/suggestions/events")) throw new Error("offline");
      return failing(url, options);
    },
    {
      projectId: "7",
      userAssertion: SIGNED_USER,
      pathname: "/projects/demo/work_packages",
      search: tableWithColumns(["id", "subject", "status"]),
      storage,
    }
  );
  await settle();

  assert.ok(openSuggestion(widget));
  await click(widget, "aiw-suggestion-dismiss");
  await settle();
  assert.equal(openSuggestion(widget), null);
  assert.ok(messageTexts(widget).includes("OK. I won't ask about the Author column for a week."));
});

test("delete what you noted removes the counts but keeps suggestions on", async () => {
  const storage = new FakeStorage({ "aiw-signals:31:8": "{}", "aiw-signals:12:7": "{}" });
  await visitTable(storage);
  await visitTable(storage);
  const widget = await visitTable(storage);
  assert.ok(openSuggestion(widget));

  await signalSettings(widget).clear.listeners.click();

  assert.equal(storage.getItem(SIGNAL_KEY), null);
  assert.equal(storage.getItem("aiw-signals:31:8"), null);
  assert.equal(storage.getItem("aiw-signals:12:7"), "{}");
  assert.equal(storage.getItem(SIGNALS_OFF_KEY), null);
  assert.equal(signalSettings(widget).toggle.checked, true);
  assert.equal(openSuggestion(widget), null);
  assert.equal(messageTexts(widget).at(-1), "I deleted what I had noted about how you use this page.");
});

test("the welcome message says repeated changes are noticed only when they are", async () => {
  const notice = "I also notice changes you repeat on the work-package list";
  const signedIn = await visitTable(new FakeStorage());
  const signedOut = await visitTable(new FakeStorage(), { page: { userAssertion: "" } });
  const turnedOff = await visitTable(new FakeStorage(), { page: { implicitSignals: "off" } });

  assert.ok(messageTexts(signedIn)[0].includes(notice));
  assert.ok(messageTexts(signedIn)[0].endsWith("You can turn that off on the Assistant page."));
  for (const widget of [signedOut, turnedOff]) {
    assert.ok(!messageTexts(widget)[0].includes(notice));
    assert.equal(signalSettings(widget).settings.hidden, true);
  }
});

test("with suggestions off for everyone, nothing is counted and earlier counts are deleted", async () => {
  const visits = [Date.now() - 2000, Date.now() - 1000];
  const storage = new FakeStorage({
    [SIGNAL_KEY]: JSON.stringify({ visits, seen: { "column_hidden:author": visits }, snoozed: {} }),
    "aiw-signals:31:8": "{}",
  });
  const calls = [];

  const widget = await visitTable(storage, { calls, page: { implicitSignals: "off" } });

  assert.equal(storage.length, 0);
  assert.equal(openSuggestion(widget), null);
  assert.ok(calls.every((call) => !call.url.startsWith("/api/v3/")));
});

// Time chart and grouped tables (T5.1)

const CHART_GRAPH = "opce-project-timeline-graph";
const GROUP_HEADER = ".wp-table--group-header";
const GROUP_BY_WEEK = { action: "set_grouping", target: "#time-chart-panel", value: "week" };
const GROUP_BY_MONTH = { ...GROUP_BY_WEEK, value: "month" };
const NOVEMBER = {
  action: "set_date_range",
  target: "#time-chart-panel",
  value: { from: "2026-11-01", to: "2026-11-30" },
};
const COLLAPSE_ALL = { action: "collapse_all", target: "work_packages" };
const EXPAND_ALL = { action: "expand_all", target: "work_packages" };

function chartPage() {
  const graph = new FakeElement(CHART_GRAPH);
  return { graph, page: { [CHART_GRAPH]: [graph] } };
}

// Like OpenProject, every toggle rebuilds the header rows.
function groupTable(identifiers, { rendered = true } = {}) {
  const collapsed = new Map(identifiers.map((id) => [id, false]));
  const clicks = [];
  let rows = [];

  function build() {
    rows = identifiers.map(function (id) {
      const expander = {
        className: `expander icon-context ${collapsed.get(id) ? "icon-plus" : "icon-minus2"}`,
        click() {
          clicks.push(id);
          collapsed.set(id, !collapsed.get(id));
          build();
        },
      };
      return {
        dataset: { groupIdentifier: id },
        querySelector: (selector) => (selector === ".expander" ? expander : null),
      };
    });
  }

  build();
  const table = {
    clicks,
    rendered,
    collapsedGroups: () => identifiers.filter((id) => collapsed.get(id)),
    toggleByHand: (id) => rows.find((row) => row.dataset.groupIdentifier === id).querySelector(".expander").click(),
  };
  table.rows = () => (table.rendered ? rows : []);
  return table;
}

function chartAttributes(graph) {
  return {
    scale: graph.getAttribute("data-time-scale"),
    from: graph.getAttribute("data-date-from"),
    to: graph.getAttribute("data-date-to"),
  };
}

function isoDaysAgo(days) {
  const now = new Date();
  const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
  return new Date(today - days * 24 * 60 * 60 * 1000).toISOString().slice(0, 10);
}

test("grouping the time chart sets its scale without a reload", async () => {
  const { graph, page } = chartPage();
  const widget = createWidget(
    pageFetch({ intent: approvedIntent(GROUP_BY_MONTH, "Group the work-over-time chart by month") }),
    { projectId: "1", page, pageSelectors: ["#grids-widgets-project-timeline-box"] }
  );
  await settle();

  await submit(widget, "group the work chart by month");

  assert.deepEqual(chartAttributes(graph), { scale: "month", from: null, to: null });
  assert.ok(
    messageTexts(widget).includes(
      "Done: Group the work-over-time chart by month (version 0d3c7a2e)."
    )
  );
  assert.deepEqual(widget.visits, []);
});

test("a preset date range becomes dates counted from today", async () => {
  const { graph, page } = chartPage();
  const lastTwoWeeks = { ...NOVEMBER, value: "last_14_days" };
  const widget = createWidget(
    pageFetch({ intent: approvedIntent(lastTwoWeeks, "Set the work-over-time chart date range") }),
    { projectId: "1", page }
  );
  await settle();

  await submit(widget, "show the last two weeks");

  assert.deepEqual(chartAttributes(graph), {
    scale: null,
    from: isoDaysAgo(14),
    to: isoDaysAgo(0),
  });
  assert.ok(
    messageTexts(widget).includes(
      "Done: Set the work-over-time chart date range (version 0d3c7a2e). You'll see it on the project overview."
    )
  );
});

test("the chart grouping and range are replayed on load", async () => {
  const { graph, page } = chartPage();
  const widget = createWidget(pageFetch({ active: chain(GROUP_BY_WEEK, NOVEMBER) }), {
    projectId: "1",
    page,
  });
  await settle();

  assert.deepEqual(chartAttributes(graph), {
    scale: "week",
    from: "2026-11-01",
    to: "2026-11-30",
  });
  assert.deepEqual(widget.warnings, []);
  assert.equal(widget.appliedCss(), "");
});

test("undo restores the previous grouping, then the chart's default", async () => {
  const { graph, page } = chartPage();
  const calls = [];
  const history = [
    chain(GROUP_BY_WEEK, GROUP_BY_MONTH, NOVEMBER),
    chain(GROUP_BY_WEEK, GROUP_BY_MONTH),
    chain(GROUP_BY_WEEK),
    chain(),
  ];
  const rollbacks = () => calls.filter((call) => call.url.endsWith("/rollback")).length;
  const widget = createWidget(pageFetch({ active: () => history[rollbacks()], calls }), {
    projectId: "1",
    page,
  });
  await settle();
  assert.deepEqual(chartAttributes(graph), { scale: "month", from: "2026-11-01", to: "2026-11-30" });

  await clickUndo(widget);
  assert.deepEqual(chartAttributes(graph), { scale: "month", from: null, to: null });
  await clickUndo(widget);
  assert.deepEqual(chartAttributes(graph), { scale: "week", from: null, to: null });
  await clickUndo(widget);
  assert.deepEqual(chartAttributes(graph), { scale: null, from: null, to: null });
});

test("collapse all folds every group and undo expands them again", async () => {
  const table = groupTable(["1", "2", "3"]);
  const calls = [];
  const rolledBack = () => calls.some((call) => call.url.endsWith("/rollback"));
  const widget = createWidget(
    pageFetch({
      active: () => (rolledBack() ? chain() : chain(COLLAPSE_ALL)),
      intent: approvedIntent(COLLAPSE_ALL, "Collapse all work-package hierarchies"),
      calls,
    }),
    {
      projectId: "1",
      pathname: "/projects/demo/work_packages",
      page: { [GROUP_HEADER]: table.rows },
      pageSelectors: [GROUP_HEADER],
    }
  );
  await settle();
  assert.deepEqual(table.collapsedGroups(), ["1", "2", "3"]);

  await clickUndo(widget);

  assert.deepEqual(table.collapsedGroups(), []);
  assert.deepEqual(table.clicks, ["1", "2", "3", "1", "2", "3"]);
});

test("an approved collapse all says it is done", async () => {
  const table = groupTable(["1", "2"]);
  const widget = createWidget(
    pageFetch({ intent: approvedIntent(COLLAPSE_ALL, "Collapse all work-package hierarchies") }),
    {
      projectId: "1",
      pathname: "/projects/demo/work_packages",
      page: { [GROUP_HEADER]: table.rows },
      pageSelectors: [GROUP_HEADER],
    }
  );
  await settle();

  await submit(widget, "collapse all groups");

  assert.deepEqual(table.collapsedGroups(), ["1", "2"]);
  assert.ok(
    messageTexts(widget).includes(
      "Done: Collapse all work-package hierarchies (version 0d3c7a2e)."
    )
  );
});

test("groups are folded once the table renders after the page loads", async () => {
  const table = groupTable(["1", "2"], { rendered: false });
  const observers = [];
  createWidget(pageFetch({ active: chain(COLLAPSE_ALL) }), {
    projectId: "1",
    page: { [GROUP_HEADER]: table.rows },
    observers,
  });
  await settle();
  assert.deepEqual(table.collapsedGroups(), []);
  assert.equal(observers.length, 1);
  assert.equal(observers[0].connected, true);

  table.rendered = true;
  observers[0].callback();

  assert.deepEqual(table.collapsedGroups(), ["1", "2"]);
  assert.equal(observers[0].connected, false);
});

test("a group opened by hand stays open when another change is applied", async () => {
  const table = groupTable(["1", "2", "3"]);
  const widget = createWidget(
    pageFetch({ active: chain(COLLAPSE_ALL), intent: approvedIntent(HIDE_ASSIGNEE) }),
    { projectId: "1", page: { [GROUP_HEADER]: table.rows } }
  );
  await settle();

  table.toggleByHand("2");
  await submit(widget, "hide the assignee column");

  assert.deepEqual(table.collapsedGroups(), ["1", "3"]);
});

test("expand all after collapse all opens every group", async () => {
  const table = groupTable(["1", "2"]);
  const widget = createWidget(
    pageFetch({ active: chain(COLLAPSE_ALL), intent: approvedIntent(EXPAND_ALL, "Expand all work-package hierarchies") }),
    { projectId: "1", page: { [GROUP_HEADER]: table.rows } }
  );
  await settle();
  assert.deepEqual(table.collapsedGroups(), ["1", "2"]);

  await submit(widget, "expand all");

  assert.deepEqual(table.collapsedGroups(), []);
});

test("a composite can group and limit the chart in one change", async () => {
  const { graph, page } = chartPage();
  const widget = createWidget(
    pageFetch({
      active: chain({ action: "composite", target: "view", value: [GROUP_BY_WEEK, NOVEMBER] }),
    }),
    { projectId: "1", page }
  );
  await settle();

  assert.deepEqual(chartAttributes(graph), { scale: "week", from: "2026-11-01", to: "2026-11-30" });
});

test("unknown groupings, ranges and targets are not applied", async () => {
  const { graph, page } = chartPage();
  const table = groupTable(["1"]);
  const widget = createWidget(
    pageFetch({
      active: chain(
        { ...GROUP_BY_WEEK, value: "year" },
        { ...GROUP_BY_WEEK, target: "#grids-widgets-news-box" },
        { ...NOVEMBER, value: "last_century" },
        { ...NOVEMBER, value: { from: "2026-12-01", to: "2026-11-01" } },
        { ...COLLAPSE_ALL, value: true },
        { ...EXPAND_ALL, target: "#main-menu" }
      ),
      rollbackStatus: 500,
    }),
    { projectId: "1", page: { ...page, [GROUP_HEADER]: table.rows } }
  );
  await settle();

  assert.deepEqual(chartAttributes(graph), { scale: null, from: null, to: null });
  assert.deepEqual(table.clicks, []);
  assert.equal(widget.warnings.length, 1);
  assert.equal(widget.warnings[0][1].length, 6);
});

test("undo is greyed out when there is no change to revert", async () => {
  const widget = createWidget(pageFetch(), { projectId: "1" });
  await settle();

  assert.equal(widget.undoButton.disabled, true);
  assert.equal(widget.undoButton.title, "Nothing to undo");
});

test("undo becomes available after a change and greys out after undoing it", async () => {
  let active = chain();
  const widget = createWidget(
    pageFetch({
      active: () => active,
      intent: approvedIntent(HIDE_ASSIGNEE),
    }),
    { projectId: "1", pageSelectors: [".wp-table--cell-td.assignee"] }
  );
  await settle();

  await submit(widget, "hide the assignee column");
  assert.equal(widget.undoButton.disabled, false);

  active = chain(HIDE_ASSIGNEE);
  await clickUndo(widget);
  assert.equal(widget.undoButton.disabled, false);

  active = chain();
  await clickUndo(widget);
  assert.equal(widget.undoButton.disabled, true);
});

test("a chart setting on a hidden chart says how to show the chart", async () => {
  const { page } = chartPage();
  const widget = createWidget(
    pageFetch({
      active: chain(HIDE_TIME_CHART),
      intent: approvedIntent(GROUP_BY_MONTH, "Group the work-over-time chart by month"),
    }),
    { projectId: "1", page, pageSelectors: ["#grids-widgets-project-timeline-box"] }
  );
  await settle();

  await submit(widget, "group the work chart by month");

  assert.ok(
    messageTexts(widget).includes(
      "Done: Group the work-over-time chart by month (version 0d3c7a2e). " +
        'The work chart is hidden, so say "show the work over time chart" to see it.'
    )
  );
});

test("a chart setting on an empty chart says what the chart draws", async () => {
  const widget = createWidget(
    pageFetch({ intent: approvedIntent(GROUP_BY_MONTH, "Group the work-over-time chart by month") }),
    { projectId: "1", pageSelectors: ["#grids-widgets-project-timeline-box"] }
  );
  await settle();

  await submit(widget, "group the work chart by month");

  assert.ok(
    messageTexts(widget).includes(
      "Done: Group the work-over-time chart by month (version 0d3c7a2e). " +
        "The work chart has nothing to show yet: it draws the project's phases, milestones and sprints."
    )
  );
});

function pointer(type, x, y, extra = {}) {
  return { type, button: 0, pointerId: 1, clientX: x, clientY: y, target: {}, ...extra };
}

test("dragging the launcher moves it, keeps it on screen and remembers where", async () => {
  const storage = new FakeStorage();
  const widget = createWidget(pageFetch(), {
    projectId: "1",
    storage,
    viewport: { width: 1000, height: 800 },
  });
  const launcher = widget.launcher;
  launcher.rect = { left: 900, top: 740, width: 80, height: 40 };

  launcher.listeners.pointerdown(pointer("pointerdown", 920, 750));
  launcher.listeners.pointermove(pointer("pointermove", 300, 200));
  launcher.listeners.pointermove(pointer("pointermove", -500, 2000));
  launcher.listeners.pointerup(pointer("pointerup", -500, 2000));
  launcher.listeners.click();

  assert.deepEqual(
    [launcher.style.left, launcher.style.top, launcher.style.right, launcher.style.bottom],
    ["0px", "760px", "auto", "auto"]
  );
  assert.deepEqual(JSON.parse(storage.getItem("aiw-position:launcher")), { left: 0, top: 760 });
  assert.equal(widget.panel.hidden, true, "the click ending a drag does not open the panel");

  launcher.listeners.click();
  assert.equal(widget.panel.hidden, false);

  const again = createWidget(pageFetch(), {
    projectId: "1",
    storage,
    viewport: { width: 1000, height: 800 },
  });
  assert.deepEqual([again.launcher.style.left, again.launcher.style.top], ["0px", "760px"]);
});

test("a press that barely moves still opens the panel", async () => {
  const widget = createWidget(pageFetch(), {
    projectId: "1",
    storage: new FakeStorage(),
    viewport: { width: 1000, height: 800 },
  });
  widget.launcher.rect = { left: 900, top: 740, width: 80, height: 40 };

  widget.launcher.listeners.pointerdown(pointer("pointerdown", 920, 750));
  widget.launcher.listeners.pointermove(pointer("pointermove", 922, 751));
  widget.launcher.listeners.pointerup(pointer("pointerup", 922, 751));
  widget.launcher.listeners.click();

  assert.equal(widget.panel.hidden, false);
  assert.equal(widget.launcher.style.left, undefined);
});

test("the panel is dragged by its header but not by the header's buttons", async () => {
  const storage = new FakeStorage();
  const widget = createWidget(pageFetch(), {
    projectId: "1",
    storage,
    viewport: { width: 1000, height: 800 },
  });
  widget.panel.rect = { left: 600, top: 200, width: 360, height: 480 };

  widget.header.listeners.pointerdown(
    pointer("pointerdown", 700, 210, { target: { closest: () => ({}) } })
  );
  widget.header.listeners.pointermove(pointer("pointermove", 100, 100));
  assert.equal(widget.panel.style.left, undefined);

  widget.header.listeners.pointerdown(
    pointer("pointerdown", 700, 210, { target: { closest: () => null } })
  );
  widget.header.listeners.pointermove(pointer("pointermove", 200, 110));
  widget.header.listeners.pointerup(pointer("pointerup", 200, 110));

  assert.deepEqual([widget.panel.style.left, widget.panel.style.top], ["100px", "100px"]);
  assert.deepEqual(JSON.parse(storage.getItem("aiw-position:bar")), { left: 100, top: 100 });
});

test("without the service the conversation and the open panel survive a reload in the same tab", async () => {
  const tabStorage = new FakeStorage();
  const fetchMock = async (url) => {
    if (url.endsWith("/session")) return sessionResponse();
    if (url.includes("/conversations")) throw new Error("offline");
    return intentResponse("fallback", { message: "Please rephrase your request." });
  };
  const options = { projectId: "7", userAssertion: "5.123.sig", tabStorage };

  const first = createWidget(fetchMock, options);
  first.launcher.listeners.click();
  await submit(first, "hide something");

  const reloaded = createWidget(fetchMock, options);

  assert.deepEqual(messageTexts(reloaded).slice(1), [
    "hide something",
    "Please rephrase your request.",
  ]);
  assert.equal(reloaded.panel.hidden, false);
});

test("the passing working note is not kept for the next page", async () => {
  const tabStorage = new FakeStorage();
  let releaseIntent;
  const intentPending = new Promise((resolve) => {
    releaseIntent = resolve;
  });
  const scheduled = [];
  const fetchMock = async (url) => {
    if (url.endsWith("/session")) return sessionResponse();
    return intentPending;
  };
  const widget = createWidget(fetchMock, {
    tabStorage,
    timers: { setTimeout: (callback, delay) => scheduled.push({ callback, delay }) },
  });

  const submission = submit(widget, "focus mode");
  await new Promise((resolve) => setImmediate(resolve));
  scheduled.find((timer) => timer.delay === 1000).callback();
  releaseIntent(intentResponse("fallback", { message: "Please rephrase your request." }));
  await submission;

  const reloaded = createWidget(fetchMock, { tabStorage });
  assert.ok(!messageTexts(reloaded).includes("Working on it…"));
  assert.ok(messageTexts(reloaded).includes("Please rephrase your request."));
});

test("a conversation in one project is not shown in another", async () => {
  const tabStorage = new FakeStorage();
  const fetchMock = async (url) => {
    if (url.endsWith("/session")) return sessionResponse();
    return intentResponse("fallback", { message: "Please rephrase your request." });
  };

  await submit(createWidget(fetchMock, { projectId: "7", tabStorage }), "hide something");
  const other = createWidget(fetchMock, { projectId: "8", tabStorage });

  assert.equal(messageTexts(other).length, 1);
});

// The calendar and boards (T7.3): filters of their own, and the calendar's view.

const CALENDAR_PAGE = "/projects/demo/calendars/9";
const BOARD_PAGE = "/projects/demo/boards/3";
const CALENDAR_BUGS = {
  action: "set_query",
  target: "calendar",
  value: { filters: [{ field: "type", operator: "=", values: ["7"] }] },
};
const BOARD_MINE = {
  action: "set_query",
  target: "board",
  value: { filters: [{ field: "assignee", operator: "=", values: ["me"] }] },
};
const CALENDAR_WEEK = { action: "set_calendar_view", target: "calendar", value: "week" };
const CALENDAR_QUERY = {
  ...DEFAULT_QUERY,
  filters: [
    {
      _links: {
        filter: { href: "/api/v3/queries/filters/status" },
        operator: { href: "/api/v3/queries/operators/o" },
      },
      values: [],
    },
  ],
};
const BOARD_GRID = {
  id: 3,
  options: {
    type: "action",
    attribute: "status",
    filters: [{ type: { operator: "=", values: ["1"] } }, { assignee: { operator: "!*", values: [] } }],
  },
};

function visitedUrl(widget, pathname) {
  assert.equal(widget.visits.length, 1);
  const url = new URL(widget.visits[0], "http://openproject.local");
  assert.equal(url.pathname, pathname);
  return url;
}

test("a calendar filter is added to the calendar's query and keeps its dates", async () => {
  const urlProps = {
    c: [],
    f: [
      { n: "status", o: "o", v: [] },
      { n: "datesInterval", o: "<>d", v: ["2027-01-01", "2027-01-31"] },
    ],
    pp: 100,
  };
  const widget = createWidget(
    pageFetch({ intent: approvedIntent(CALENDAR_BUGS, "Show only Bugs in the calendar") }),
    {
      projectId: "1",
      pathname: CALENDAR_PAGE,
      search: `?query_props=${encodeURIComponent(JSON.stringify(urlProps))}&cdate=2027-01-15`,
    }
  );
  await settle();

  await submit(widget, "only bugs in the calendar");

  const url = visitedUrl(widget, CALENDAR_PAGE);
  assert.equal(url.searchParams.get("cdate"), "2027-01-15");
  assert.deepEqual(JSON.parse(url.searchParams.get("query_props")).f, [
    ...urlProps.f,
    { n: "type", o: "=", v: ["7"] },
  ]);
  assert.ok(messageTexts(widget).includes("Done: Show only Bugs in the calendar (version 0d3c7a2e)."));
});

test("a calendar filter is replayed from the saved calendar when the URL has none", async () => {
  const widget = createWidget(
    pageFetch({ active: chain(CALENDAR_BUGS), api: { "/api/v3/queries/9": CALENDAR_QUERY } }),
    { projectId: "1", pathname: CALENDAR_PAGE }
  );
  await settle();

  const props = JSON.parse(visitedUrl(widget, CALENDAR_PAGE).searchParams.get("query_props"));
  assert.deepEqual(props.f, [
    { n: "status", o: "o", v: [] },
    { n: "type", o: "=", v: ["7"] },
  ]);
});

test("the calendar's week view is set through its URL on load, keeping its date", async () => {
  const widget = createWidget(
    pageFetch({ active: chain(CALENDAR_WEEK) }),
    { projectId: "1", pathname: CALENDAR_PAGE, search: "?cdate=2027-01-15" }
  );
  await settle();

  const url = visitedUrl(widget, CALENDAR_PAGE);
  assert.equal(url.searchParams.get("cview"), "dayGridWeek");
  assert.equal(url.searchParams.get("cdate"), "2027-01-15");
  assert.equal(url.searchParams.get("query_props"), null);
});

test("undoing the calendar view removes it from the URL", async () => {
  const calls = [];
  const rolledBack = () => calls.some((call) => call.url.endsWith("/rollback"));
  const widget = createWidget(
    pageFetch({ active: () => (rolledBack() ? chain() : chain(CALENDAR_WEEK)), calls }),
    { projectId: "1", pathname: CALENDAR_PAGE, search: "?cdate=2027-01-15&cview=dayGridWeek" }
  );
  await settle();
  assert.deepEqual(widget.visits, []);

  await clickUndo(widget);

  const url = visitedUrl(widget, CALENDAR_PAGE);
  assert.equal(url.searchParams.get("cview"), null);
  assert.equal(url.searchParams.get("cdate"), "2027-01-15");
});

test("a board filter replaces the board's filter on the same field", async () => {
  const widget = createWidget(
    pageFetch({ active: chain(BOARD_MINE), api: { "/api/v3/grids/3": BOARD_GRID } }),
    { projectId: "1", pathname: BOARD_PAGE }
  );
  await settle();

  const filters = JSON.parse(visitedUrl(widget, BOARD_PAGE).searchParams.get("query_props"));
  assert.deepEqual(filters, [
    { type: { operator: "=", values: ["1"] } },
    { assignee: { operator: "=", values: ["me"] } },
  ]);
});

test("a board filter is added to the filters already in the URL", async () => {
  const urlFilters = [{ priority: { operator: "=", values: ["8"] } }];
  const widget = createWidget(
    pageFetch({ intent: approvedIntent(BOARD_MINE, "Show only my work packages on the board") }),
    {
      projectId: "1",
      pathname: BOARD_PAGE,
      search: `?query_props=${encodeURIComponent(JSON.stringify(urlFilters))}`,
    }
  );
  await settle();

  await submit(widget, "only my tasks on the board");

  const filters = JSON.parse(visitedUrl(widget, BOARD_PAGE).searchParams.get("query_props"));
  assert.deepEqual(filters, [...urlFilters, { assignee: { operator: "=", values: ["me"] } }]);
});

test("a calendar or board change made on the list says where it will show", async () => {
  const widget = createWidget(
    pageFetch({ intent: approvedIntent(BOARD_MINE, "Show only my work packages on the board") }),
    { projectId: "1", pathname: LIST_PAGE }
  );
  await settle();

  await submit(widget, "only my tasks on the board");

  assert.deepEqual(widget.visits, []);
  assert.ok(
    messageTexts(widget).includes(
      "Done: Show only my work packages on the board (version 0d3c7a2e). You'll see it on the boards."
    )
  );
});

test("a list filter does not change the calendar, and a calendar filter does not change the list", async () => {
  const listFilter = { ...CALENDAR_BUGS, target: "work_packages" };
  const onCalendar = createWidget(
    pageFetch({ active: chain(listFilter) }),
    { projectId: "1", pathname: CALENDAR_PAGE }
  );
  const onList = createWidget(
    pageFetch({ active: chain(CALENDAR_BUGS) }),
    { projectId: "1", pathname: LIST_PAGE }
  );
  await settle();

  assert.deepEqual(onCalendar.visits, []);
  assert.deepEqual(onList.visits, []);
});

test("the calendar and boards take filters only", async () => {
  for (const change of [
    { action: "set_query", target: "calendar", value: { sort_by: { field: "id", direction: "asc" } } },
    { action: "set_query", target: "board", value: { group_by: "status" } },
    { action: "set_calendar_view", target: "calendar", value: "year" },
    { action: "set_calendar_view", target: "work_packages", value: "week" },
  ]) {
    const widget = createWidget(
      pageFetch({ intent: approvedIntent(change, "Something") }),
      { projectId: "1", pathname: CALENDAR_PAGE }
    );
    await settle();

    await submit(widget, "something");

    assert.deepEqual(widget.visits, []);
    assert.ok(
      messageTexts(widget).some((text) => text.includes("yet, so I didn't save it.")),
      JSON.stringify(change)
    );
  }
});

// T7.10: the command bar.

function keydown(widget, key, extra = {}) {
  let prevented = false;
  widget.document.listeners.keydown({
    key,
    target: { tagName: "BODY" },
    preventDefault: () => {
      prevented = true;
    },
    ...extra,
  });
  return prevented;
}

test("the assistant starts collapsed as a pill", async () => {
  const widget = createWidget(pageFetch(), { projectId: "1", storage: new FakeStorage() });

  assert.equal(widget.panel.hidden, true);
  assert.equal(widget.launcher.hidden, false);
  assert.equal(widget.launcher.attributes["aria-expanded"], "false");
});

test("opening shows the bar and its replies, and hiding goes back to the pill", async () => {
  const storage = new FakeStorage();
  const widget = createWidget(pageFetch(), { projectId: "1", userAssertion: "5.1.sig", storage });

  widget.launcher.listeners.click();
  assert.equal(widget.panel.hidden, false);
  assert.equal(widget.launcher.hidden, true);
  assert.equal(widget.panel.dataset.sheet, "open");
  assert.equal(storage.getItem("aiw-bar-open:5"), "true");

  widget.closeButton.listeners.click();
  assert.equal(widget.panel.hidden, true);
  assert.equal(widget.launcher.hidden, false);
  assert.equal(storage.getItem("aiw-bar-open:5"), "false");
});

test("an open bar is remembered for the user across tabs", async () => {
  const storage = new FakeStorage();
  const first = createWidget(pageFetch(), { projectId: "1", userAssertion: "5.1.sig", storage });
  first.launcher.listeners.click();

  const otherTab = createWidget(pageFetch(), {
    projectId: "1",
    userAssertion: "5.1.sig",
    storage,
    tabStorage: new FakeStorage(),
  });
  assert.equal(otherTab.panel.hidden, false);

  const otherUser = createWidget(pageFetch(), { projectId: "1", userAssertion: "6.1.sig", storage });
  assert.equal(otherUser.panel.hidden, true);
});

test("slash opens the bar, but not while typing in a field", async () => {
  const widget = createWidget(pageFetch(), { projectId: "1", storage: new FakeStorage() });

  assert.equal(keydown(widget, "/", { target: { tagName: "TEXTAREA" } }), false);
  assert.equal(keydown(widget, "/", { target: { tagName: "DIV", isContentEditable: true } }), false);
  assert.equal(keydown(widget, "/", { ctrlKey: true }), false);
  assert.equal(widget.panel.hidden, true);

  assert.equal(keydown(widget, "/"), true);
  assert.equal(widget.panel.hidden, false);
});

test("escape on the bar collapses it", async () => {
  const widget = createWidget(pageFetch(), { projectId: "1", storage: new FakeStorage() });
  widget.launcher.listeners.click();

  keydown(widget, "Escape");
  assert.equal(widget.panel.hidden, false, "focus elsewhere on the page leaves the bar open");

  widget.panel.contains = () => true;
  widget.document.activeElement = widget.input;
  keydown(widget, "Escape");
  assert.equal(widget.panel.hidden, true);
});

test("the replies fade after a while, but not while the pointer is on the bar", async () => {
  const scheduled = [];
  const widget = createWidget(pageFetch(), {
    projectId: "1",
    storage: new FakeStorage(),
    timers: { setTimeout: (callback, delay) => scheduled.push({ callback, delay }), clearTimeout() {} },
  });
  widget.launcher.listeners.click();
  assert.equal(widget.panel.dataset.sheet, "open");

  scheduled.filter((timer) => timer.delay === 6000).at(-1).callback();
  assert.equal(widget.panel.dataset.sheet, "closed");

  widget.panel.listeners.pointerenter();
  assert.equal(widget.panel.dataset.sheet, "open");
  scheduled.filter((timer) => timer.delay === 6000).at(-1).callback();
  assert.equal(widget.panel.dataset.sheet, "open", "the pointer is on the bar");
});

const OPEN_TASKS = {
  spec_version: 1,
  id: "open-tasks",
  page: "work_packages",
  slot: "page_top",
  title: "Open tasks",
  block: "list",
  source: { name: "work_packages" },
  fields: [{ field: "subject" }],
  actions: [],
};
const ADD_OPEN_TASKS = { action: "add_component", target: "open-tasks", value: OPEN_TASKS };

const RealSlots = require("../component-slots.js");
const RealRenderer = require("../component-renderer.js");

function fakeSlots(placement = { status: "placed", page: "work_packages" }) {
  const fake = { synced: [], syncedKeys: [], options: null, stopped: 0 };
  fake.module = {
    pagesAt: RealSlots.pagesAt,
    SLOT_NAMES: { page_top: "the top of the page" },
    PAGE_NAMES: { meetings: "meetings page", work_packages: "work packages table" },
    create(options) {
      fake.options = options;
      return {
        sync: (specs) => {
          fake.synced.push(Array.from(specs, (spec) => spec.id));
          fake.syncedKeys.push(Array.from(specs, (spec) => `${spec.page}:${spec.id}`));
        },
        placement: async () => placement,
        stop: () => fake.stopped++,
      };
    },
  };
  return fake;
}

function componentGlobals(fake) {
  return { AdaptiveComponentSlots: fake.module, AdaptiveComponentRenderer: { render() {} } };
}

test("an approved component is placed in its slot", async () => {
  const fake = fakeSlots();
  const widget = createWidget(
    pageFetch({ intent: approvedIntent(ADD_OPEN_TASKS, "Open tasks list") }),
    { projectId: "1", pathname: "/projects/demo/work_packages", globals: componentGlobals(fake) }
  );
  await settle();

  await submit(widget, "show my open tasks above the table");

  assert.deepEqual(fake.synced.at(-1), ["open-tasks"]);
  assert.equal(fake.options.projectId, 1);
  assert.ok(messageTexts(widget).includes("Done: Open tasks list (version 0d3c7a2e)."));
});

test("a component whose slot cannot be found says so in the chat, once", async () => {
  const fake = fakeSlots({ status: "unplaced", page: "work_packages", reason: "missing_slot" });
  const widget = createWidget(
    pageFetch({ intent: approvedIntent(ADD_OPEN_TASKS, "Open tasks list") }),
    { projectId: "1", pathname: "/projects/demo/work_packages", globals: componentGlobals(fake) }
  );
  await settle();

  await submit(widget, "show my open tasks above the table");

  const texts = messageTexts(widget);
  assert.ok(
    texts.some((text) =>
      text.startsWith('Saved "Open tasks list" (version 0d3c7a2e). I couldn\'t place "Open tasks" on this page: the top of the page isn\'t showing right now.')
    ),
    texts.join("\n")
  );
  assert.equal(texts.filter((text) => text.includes("couldn't place")).length, 1);
});

test("a stored component that later cannot be placed is reported by the slots module", async () => {
  const fake = fakeSlots();
  const widget = createWidget(pageFetch({ active: chain(ADD_OPEN_TASKS) }), {
    projectId: "1",
    pathname: "/projects/demo/work_packages",
    globals: componentGlobals(fake),
  });
  await settle();

  fake.options.onUnplaced(OPEN_TASKS, "missing_slot");

  assert.ok(messageTexts(widget).some((text) => text.startsWith('I couldn\'t place "Open tasks"')));
});

test("a component for another page says where it will show", async () => {
  const fake = fakeSlots({ status: "elsewhere", page: "meetings" });
  const meetingsSpec = { ...OPEN_TASKS, page: "meetings" };
  const addMeetings = { action: "add_component", target: "open-tasks", value: meetingsSpec };
  const widget = createWidget(
    pageFetch({ intent: approvedIntent(addMeetings, "Open tasks list") }),
    { projectId: "1", globals: componentGlobals(fake) }
  );
  await settle();

  await submit(widget);

  assert.ok(
    messageTexts(widget).includes(
      "Done: Open tasks list (version 0d3c7a2e). You'll see it on the meetings page."
    )
  );
});

test("stored components are replayed on load and removed by remove_component", async () => {
  const fake = fakeSlots();
  const second = { ...OPEN_TASKS, id: "second" };
  createWidget(
    pageFetch({
      active: chain(
        ADD_OPEN_TASKS,
        { action: "add_component", target: "second", value: second },
        { action: "remove_component", target: "open-tasks", value: "work_packages" }
      ),
    }),
    { projectId: "1", pathname: "/projects/demo/work_packages", globals: componentGlobals(fake) }
  );
  await settle();

  assert.deepEqual(fake.synced.at(-1), ["second"]);
});

test("undo rebuilds the components without the undone one", async () => {
  const fake = fakeSlots();
  const calls = [];
  const rolledBack = () => calls.some((call) => call.url.endsWith("/rollback"));
  const widget = createWidget(
    pageFetch({ calls, active: () => (rolledBack() ? chain() : chain(ADD_OPEN_TASKS)) }),
    { projectId: "1", pathname: "/projects/demo/work_packages", globals: componentGlobals(fake) }
  );
  await settle();
  assert.deepEqual(fake.synced.at(-1), ["open-tasks"]);

  await clickUndo(widget);
  await settle();

  assert.deepEqual(fake.synced.at(-1), []);
});

test("a component change with a spec that does not match its target is ignored", async () => {
  const fake = fakeSlots();
  createWidget(
    pageFetch({
      active: chain({ action: "add_component", target: "other", value: OPEN_TASKS }),
    }),
    { projectId: "1", pathname: "/projects/demo/work_packages", globals: componentGlobals(fake) }
  );
  await settle();

  assert.deepEqual(fake.synced.at(-1), []);
});

test("without the slots module the widget still saves the component and says it can't show it", async () => {
  const widget = createWidget(
    pageFetch({ intent: approvedIntent(ADD_OPEN_TASKS, "Open tasks list") }),
    { projectId: "1" }
  );
  await settle();

  await submit(widget);

  assert.ok(
    messageTexts(widget).includes(
      'Saved "Open tasks list" (version 0d3c7a2e), but this page can\'t show components.'
    )
  );
});

test("the same component id on two pages is kept apart", async () => {
  const fake = fakeSlots();
  const onDetails = { ...OPEN_TASKS, page: "work_package", slot: "details_panel" };
  createWidget(
    pageFetch({
      active: chain(
        ADD_OPEN_TASKS,
        { action: "add_component", target: "open-tasks", value: onDetails },
        { action: "remove_component", target: "open-tasks", value: "work_packages" }
      ),
    }),
    { projectId: "1", pathname: "/projects/demo/work_packages", globals: componentGlobals(fake) }
  );
  await settle();

  assert.deepEqual(fake.syncedKeys.at(-1), ["work_package:open-tasks"]);
});

test("a component removal without its page is not applied", async () => {
  const fake = fakeSlots();
  createWidget(
    pageFetch({
      active: chain(ADD_OPEN_TASKS, { action: "remove_component", target: "open-tasks" }),
    }),
    { projectId: "1", pathname: "/projects/demo/work_packages", globals: componentGlobals(fake) }
  );
  await settle();

  assert.deepEqual(fake.syncedKeys.at(-1), ["work_packages:open-tasks"]);
});

test("My page loads and undoes its own history, outside any project", async () => {
  const fake = fakeSlots({ status: "placed", page: "my_page" });
  const calls = [];
  const onMyPage = { ...OPEN_TASKS, page: "my_page", slot: "page_top" };
  const rolledBack = () => calls.some((call) => call.url.endsWith("/rollback"));
  const widget = createWidget(
    pageFetch({
      calls,
      active: () =>
        rolledBack() ? chain() : chain({ action: "add_component", target: "open-tasks", value: onMyPage }),
    }),
    { pathname: "/my/page", globals: componentGlobals(fake) }
  );
  await settle();

  assert.equal(widget.undoButton.hidden, false);
  assert.deepEqual(fake.syncedKeys.at(-1), ["my_page:open-tasks"]);
  const active = calls.filter((call) => call.url.includes("/diffs/active"));
  assert.ok(active.length > 0);
  assert.ok(active.every((call) => call.url.endsWith("&page=my_page")), active.map((call) => call.url).join(" "));

  await clickUndo(widget);
  await settle();

  assert.deepEqual(fake.syncedKeys.at(-1), []);
  assert.ok(calls.filter((call) => call.url.includes("/diffs/active")).every((call) => call.url.endsWith("&page=my_page")));
});

test("a project page does not ask for a personal history", async () => {
  const fake = fakeSlots();
  const calls = [];
  createWidget(pageFetch({ calls }), {
    projectId: "1",
    pathname: "/projects/demo/work_packages",
    globals: componentGlobals(fake),
  });
  await settle();

  const active = calls.filter((call) => call.url.includes("/diffs/active"));
  assert.ok(active.length > 0);
  assert.ok(active.every((call) => !call.url.includes("&page=")));
});

// -- previewing a proposed component (T6.9) ----------------------------------

const PROPOSAL_1 = "proposal-1";
const PROPOSAL_2 = "proposal-2";

function proposedIntent(spec = OPEN_TASKS, proposalId = PROPOSAL_1) {
  return intentResponse("proposed", {
    capability: { name: spec.title, description: "A list for the work packages table." },
    message: `I can add "${spec.title}", a list for the work packages table.`,
    ui_change: { action: "add_component", target: spec.id, value: spec },
    version_id: null,
    proposal_id: proposalId,
  });
}

function fakeRenderer() {
  const renderer = { rendered: [], destroyed: [] };
  renderer.module = {
    render(container, spec) {
      renderer.rendered.push({ container, spec });
      return { destroy: () => renderer.destroyed.push(spec.id) };
    },
  };
  return renderer;
}

function previewWidget({ intents, accept = [], dispatched, activeAfterAccept = chain(ADD_OPEN_TASKS) }) {
  const fake = fakeSlots();
  const renderer = fakeRenderer();
  const calls = [];
  const queue = [...intents];
  const answers = [...accept];
  let accepted = false;
  const rolledBack = () => calls.some((call) => call.url.endsWith("/rollback"));
  const base = pageFetch({
    calls,
    active: () => (accepted && !rolledBack() ? activeAfterAccept : chain()),
  });
  const fetchMock = async (url, options = {}) => {
    if (url.endsWith("/intent")) {
      calls.push({ url, method: options.method, body: options.body });
      return queue.shift();
    }
    if (url.endsWith("/components/accept")) {
      calls.push({ url, method: options.method, body: options.body });
      const answer = answers.shift();
      if (answer.status === 200) accepted = true;
      return answer;
    }
    return base(url, options);
  };
  const widget = createWidget(fetchMock, {
    projectId: "1",
    pathname: "/projects/demo/work_packages",
    dispatched,
    globals: { AdaptiveComponentSlots: fake.module, AdaptiveComponentRenderer: renderer.module },
  });
  return { widget, fake, renderer, calls };
}

function previewCard(widget) {
  return widget.messages.children.find(
    (child) => child.className === "aiw-preview" && !child.removed
  );
}

function previewButton(widget, name) {
  return previewCard(widget).findByClass(`aiw-preview-${name}`);
}

function stored(calls) {
  return calls.filter(
    (call) => call.url.endsWith("/components/accept") || call.url.endsWith("/rollback")
  );
}

test("a proposed component is previewed in the chat and nothing is stored or placed", async () => {
  const { widget, fake, renderer, calls } = previewWidget({ intents: [proposedIntent()] });
  await settle();
  const syncedBefore = fake.synced.length;

  await submit(widget, "show my open tasks above the table");

  const card = previewCard(widget);
  assert.ok(card, "the preview is shown");
  assert.equal(card.getAttribute("aria-label"), "Preview of Open tasks");
  assert.equal(
    card.findByClass("aiw-preview-text").textContent,
    'I can add "Open tasks", a list for the work packages table. Here\'s a preview.'
  );
  assert.equal(renderer.rendered.length, 1);
  assert.equal(renderer.rendered[0].container, card.findByClass("aiw-preview-body"));
  assert.equal(renderer.rendered[0].spec.id, "open-tasks");
  assert.deepEqual(
    ["add", "change", "cancel"].map((name) => previewButton(widget, name).textContent),
    ["Add", "Change", "Cancel"]
  );
  assert.deepEqual(stored(calls), []);
  assert.equal(fake.synced.length, syncedBefore, "nothing is placed in a slot");
  assert.ok(widget.undoButton.disabled, "there is nothing to undo");
});

test("Add stores the component through the service and places it in its slot", async () => {
  const dispatched = [];
  const { widget, fake, renderer, calls } = previewWidget({
    intents: [proposedIntent()],
    accept: [approvedIntent(ADD_OPEN_TASKS, "Open tasks")],
    dispatched,
  });
  await settle();
  await submit(widget);

  await previewButton(widget, "add").listeners.click();

  const accept = calls.find((call) => call.url.endsWith("/components/accept"));
  assert.equal(accept.method, "POST");
  assert.deepEqual(JSON.parse(accept.body), {
    session_id: "session-123",
    proposal_id: PROPOSAL_1,
  });
  assert.deepEqual(fake.synced.at(-1), ["open-tasks"]);
  assert.ok(messageTexts(widget).includes("Done: Open tasks (version 0d3c7a2e)."));
  assert.equal(previewCard(widget), undefined, "the preview closes");
  assert.deepEqual(renderer.destroyed, ["open-tasks"]);
  assert.equal(widget.undoButton.disabled, false);
  const actions = dispatched
    .filter((event) => event.type === "aiw:component-preview")
    .map((event) => event.detail.action);
  assert.deepEqual(actions, ["shown", "added"]);
  assert.ok(dispatched.every((event) => event.bubbles));
});

test("Undo removes a component that was added from a preview", async () => {
  const { widget, fake, calls } = previewWidget({
    intents: [proposedIntent()],
    accept: [approvedIntent(ADD_OPEN_TASKS, "Open tasks")],
  });
  await settle();
  await submit(widget);
  await previewButton(widget, "add").listeners.click();
  assert.deepEqual(fake.synced.at(-1), ["open-tasks"]);

  await clickUndo(widget);
  await settle();

  assert.ok(calls.some((call) => call.url.endsWith("/rollback")));
  assert.deepEqual(fake.synced.at(-1), []);
  assert.ok(messageTexts(widget).includes("Undid the last change. Your view is back to the default."));
});

test("Add keeps the preview when another change was saved at the same time", async () => {
  const conflict = createResponse({ error: { code: "DIFF_WRITE_CONFLICT", message: "" } }, 409);
  const { widget, fake } = previewWidget({
    intents: [proposedIntent()],
    accept: [conflict, approvedIntent(ADD_OPEN_TASKS, "Open tasks")],
  });
  await settle();
  await submit(widget);

  await previewButton(widget, "add").listeners.click();

  assert.ok(previewCard(widget), "the preview stays");
  assert.equal(previewButton(widget, "add").disabled, false);
  assert.ok(messageTexts(widget).includes("Another change was saved at the same time. Press Add again."));
  assert.notDeepEqual(fake.synced.at(-1), ["open-tasks"]);

  await previewButton(widget, "add").listeners.click();

  assert.deepEqual(fake.synced.at(-1), ["open-tasks"]);
});

test("Add on an expired preview closes it and asks again", async () => {
  const gone = createResponse({ error: { code: "PROPOSAL_NOT_FOUND", message: "" } }, 404);
  const { widget, fake } = previewWidget({ intents: [proposedIntent()], accept: [gone] });
  await settle();
  await submit(widget);
  const syncedBefore = fake.synced.length;

  await previewButton(widget, "add").listeners.click();

  assert.equal(previewCard(widget), undefined);
  assert.ok(messageTexts(widget).includes("That preview has expired. Ask for the component again."));
  assert.equal(fake.synced.length, syncedBefore);
});

test("Change sends the follow-up with the proposal it changes and shows the new preview", async () => {
  const dispatched = [];
  const asList = { ...OPEN_TASKS, title: "Open tasks, newest first" };
  const { widget, renderer, calls } = previewWidget({
    intents: [proposedIntent(), proposedIntent(asList, PROPOSAL_2)],
    dispatched,
  });
  await settle();
  await submit(widget, "show my open tasks above the table");
  const first = previewCard(widget);

  previewButton(widget, "change").listeners.click();

  assert.equal(widget.input.placeholder, 'What should change in "Open tasks"?');
  assert.ok(
    messageTexts(widget).includes(
      'What should I change in "Open tasks"? For example: "show it as a chart" or "only my tasks".'
    )
  );

  await submit(widget, "newest first");

  const intents = calls.filter((call) => call.url.endsWith("/intent"));
  assert.deepEqual(JSON.parse(intents[1].body), {
    session_id: "session-123",
    raw_text: "newest first",
    revises: PROPOSAL_1,
  });
  assert.ok(first.removed, "the old preview is replaced");
  assert.deepEqual(renderer.destroyed, ["open-tasks"]);
  assert.equal(previewCard(widget).getAttribute("aria-label"), "Preview of Open tasks, newest first");
  assert.equal(widget.input.placeholder, "Ask or change this page…");
  assert.deepEqual(stored(calls), []);

  await submit(widget, "hide the assignee column");
  assert.equal(JSON.parse(calls.filter((c) => c.url.endsWith("/intent"))[2].body).revises, undefined);
  const actions = dispatched
    .filter((event) => event.type === "aiw:component-preview")
    .map((event) => event.detail.action);
  assert.deepEqual(actions.slice(0, 3), ["shown", "change", "shown"]);
});

test("a change the service cannot make keeps the preview", async () => {
  const { widget } = previewWidget({
    intents: [
      proposedIntent(),
      intentResponse("fallback", { message: "I couldn't change the component that way." }),
    ],
  });
  await settle();
  await submit(widget);
  previewButton(widget, "change").listeners.click();

  await submit(widget, "make it purple");

  assert.ok(previewCard(widget), "the preview stays for Add or another change");
  assert.ok(messageTexts(widget).includes("I couldn't change the component that way."));
  assert.equal(widget.input.placeholder, "Ask or change this page…");
});

test("a change to an expired preview closes it", async () => {
  const gone = createResponse({ error: { code: "PROPOSAL_NOT_FOUND", message: "" } }, 404);
  const { widget } = previewWidget({ intents: [proposedIntent(), gone] });
  await settle();
  await submit(widget);
  previewButton(widget, "change").listeners.click();

  await submit(widget, "as a chart");

  assert.equal(previewCard(widget), undefined);
  assert.ok(messageTexts(widget).includes("That preview has expired. Ask for the component again."));
});

test("Cancel discards the preview without storing anything", async () => {
  const dispatched = [];
  const { widget, fake, renderer, calls } = previewWidget({
    intents: [proposedIntent()],
    dispatched,
  });
  await settle();
  await submit(widget);
  const syncedBefore = fake.synced.length;
  const requestsBefore = calls.length;

  previewButton(widget, "cancel").listeners.click();

  assert.equal(previewCard(widget), undefined);
  assert.deepEqual(renderer.destroyed, ["open-tasks"]);
  assert.ok(messageTexts(widget).includes('OK, I won\'t add "Open tasks".'));
  assert.equal(calls.length, requestsBefore, "Cancel sends nothing");
  assert.equal(fake.synced.length, syncedBefore);
  assert.equal(
    dispatched.filter((event) => event.type === "aiw:component-preview").at(-1).detail.action,
    "cancelled"
  );
});

test("Cancel during a change sends the next message as a new request", async () => {
  const { widget, calls } = previewWidget({
    intents: [proposedIntent(), intentResponse("fallback", { message: "Try rephrasing." })],
  });
  await settle();
  await submit(widget);
  previewButton(widget, "change").listeners.click();

  previewButton(widget, "cancel").listeners.click();
  await submit(widget, "as a chart");

  const intents = calls.filter((call) => call.url.endsWith("/intent"));
  assert.equal(JSON.parse(intents[1].body).revises, undefined);
  assert.equal(widget.input.placeholder, "Ask or change this page…");
});

test("without the renderer a proposed component is named and not stored", async () => {
  const calls = [];
  const widget = createWidget(
    pageFetch({ calls, intent: proposedIntent() }),
    { projectId: "1", pathname: "/projects/demo/work_packages" }
  );
  await settle();

  await submit(widget);

  assert.ok(
    messageTexts(widget).includes('I worked out "Open tasks", but this page can\'t preview components.')
  );
  assert.deepEqual(stored(calls), []);
});

// -- a component for a view the user keeps setting up (T7.2) ------------------

const SUGGESTION_CASES = JSON.parse(
  fs.readFileSync(path.join(__dirname, "../../docs/evaluation/suggestion_cases.json"), "utf8")
);
const VIEW_OFFERED_KEY = "aiw-view-offered:31";
const MY_OVERDUE = {
  day: "2027-01-04",
  filters: [
    { field: "dueDate", operator: "<t-", values: ["0"] },
    { field: "assignee", operator: "=", values: ["me"] },
  ],
  sort: null,
  group_by: null,
  columns_added: [],
};

function dateOn(day, visit) {
  const now = new Date(`${day}T09:00:00`).getTime() + visit * 60000;
  return class extends Date {
    constructor(...args) {
      super(...(args.length ? args : [now]));
    }

    static now() {
      return now;
    }
  };
}

function propsOf(visit) {
  return tableProps({
    c: [...SIGNAL_COLUMNS, ...visit.columns_added],
    f: visit.filters.map(({ field, operator, values }) => ({ n: field, o: operator, v: values })),
    t: visit.sort ? `${visit.sort.field}:${visit.sort.direction}` : "",
    g: visit.group_by ?? "",
  });
}

// Each visit is a new browser session unless `tab` is given.
async function visitView(
  storage,
  visit,
  { index = 0, tab = new FakeStorage(), fetch, globals, calls = [], answers = {}, dispatched } = {}
) {
  const widget = createWidget(fetch ?? signalFetch({ calls, ...answers }), {
    projectId: "7",
    userAssertion: SIGNED_USER,
    pathname: "/projects/demo/work_packages",
    search: tableWithProps(propsOf(visit)),
    storage,
    tabStorage: tab,
    dispatched,
    globals: {
      Date: dateOn(visit.day, index),
      AdaptiveComponentSlots: fakeSlots().module,
      AdaptiveComponentRenderer: fakeRenderer().module,
      ...globals,
    },
  });
  await settle();
  return widget;
}

// The views the widget asked the service to turn into a component.
function offeredViews(calls) {
  return calls
    .filter((call) => call.url.endsWith("/suggestions/component"))
    .map((call) => JSON.parse(call.body).signal);
}

function onDays(count, visit = MY_OVERDUE) {
  return Array.from({ length: count }, (_, index) => ({ ...visit, day: `2027-01-0${index + 4}` }));
}

for (const example of SUGGESTION_CASES.cases) {
  // Whether the role may read the view is the service's to check.
  const habit = example.expected ?? (example.id === "S-11" ? example.visits[0] : null);

  test(`suggestion case ${example.id}: ${example.why}`, async () => {
    const storage = new FakeStorage(
      example.suggestions_stopped ? { "aiw-signals-off:31": "true" } : {}
    );
    const calls = [];
    for (const [index, visit] of example.visits.entries()) {
      await visitView(storage, visit, { index, calls });
    }
    const offered = offeredViews(calls);

    if (habit === null) {
      assert.deepEqual(offered, []);
      return;
    }
    const byField = (a, b) => (a.field < b.field ? -1 : 1);
    const { filters, sort, group_by: groupBy, columns_added: columns } = offered[0];
    assert.deepEqual([...filters].sort(byField), [...habit.filters].sort(byField));
    assert.deepEqual(sort, habit.sort);
    assert.equal(groupBy, habit.group_by);
    assert.deepEqual(columns, habit.fields ?? habit.columns_added);
    assert.equal(offered[0].occurrences, SUGGESTION_CASES.min_days);
  });
}

async function threeDays(storage, options = {}) {
  const [first, second, third] = onDays(3);
  await visitView(storage, first);
  await visitView(storage, second);
  return visitView(storage, third, { index: 2, ...options });
}

function previewEvents(dispatched) {
  return dispatched
    .filter((event) => event.type === "aiw:component-preview")
    .map((event) => [event.detail.action, event.detail.suggested]);
}

test("a repeated view is previewed live in the chat with why it was suggested", async () => {
  const storage = new FakeStorage();
  const calls = [];
  const renderer = fakeRenderer();
  const slots = fakeSlots();
  const tab = new FakeStorage();
  const widget = await threeDays(storage, {
    calls,
    tab,
    globals: { AdaptiveComponentRenderer: renderer.module, AdaptiveComponentSlots: slots.module },
  });

  const card = previewCard(widget);
  assert.ok(card, "the suggestion is a live preview");
  assert.equal(
    card.findByClass("aiw-preview-reason").textContent,
    "Suggested because you set up the table this way on all 3 days you opened it " +
      "(filtered by assignee, due date)."
  );
  assert.equal(card.findByClass("aiw-preview-text").textContent, 'Here\'s a preview of "Open tasks".');
  assert.equal(renderer.rendered.length, 1);
  assert.equal(renderer.rendered[0].container, card.findByClass("aiw-preview-body"));
  assert.deepEqual(
    card.findByClass("aiw-preview-actions").children.map((button) => button.textContent),
    ["Add", "Not now", "Stop suggestions"]
  );
  assert.equal(JSON.parse(calls.find((call) => call.url.endsWith("/suggestions/component")).body).project_id, 7);
  assert.deepEqual(stored(calls), []);
  assert.ok(slots.synced.every((ids) => ids.length === 0), "nothing is placed");
  assert.equal(widget.root.findByClass("aiw-launcher").dataset.suggestion, "true");
  assert.deepEqual(
    suggestionEvents(calls).map((event) => [event.signal.type, event.outcome]),
    [["view_repeated", "shown"]]
  );
  assert.equal(tab.getItem(VIEW_OFFERED_KEY), "true");

  const [, , , fourth] = onDays(4);
  await visitView(storage, fourth, { index: 3, calls, tab });
  assert.equal(offeredViews(calls).length, 1, "once per browser session");
  await visitView(storage, fourth, { index: 4, calls });
  assert.equal(offeredViews(calls).length, 2);
});

test("Add on a suggested component stores it through T6.5 and places it", async () => {
  const storage = new FakeStorage();
  const calls = [];
  const dispatched = [];
  const slots = fakeSlots();
  const widget = await threeDays(storage, {
    calls,
    dispatched,
    answers: { added: () => approvedIntent(ADD_OPEN_TASKS, "Open tasks") },
    globals: { AdaptiveComponentSlots: slots.module },
  });

  await previewButton(widget, "add").listeners.click();

  const accept = calls.find((call) => call.url.endsWith("/components/accept"));
  assert.deepEqual(JSON.parse(accept.body), { session_id: "session-123", proposal_id: PROPOSAL_1 });
  assert.equal(previewCard(widget), undefined, "the preview closes");
  assert.ok(messageTexts(widget).includes("Done: Open tasks (version 0d3c7a2e)."));
  assert.equal(widget.root.findByClass("aiw-launcher").dataset.suggestion, undefined);
  assert.deepEqual(outcomes(calls), ["shown", "accepted"]);
  assert.deepEqual(previewEvents(dispatched), [["shown", true], ["added", true]]);
  const kept = JSON.parse(storage.getItem(SIGNAL_KEY));
  assert.deepEqual(kept.views, [], "the view is not suggested again");
  assert.deepEqual(kept.snoozed, {});
});

test("Not now and Stop suggestions close a suggested component and store nothing", async () => {
  for (const [button, outcome, said] of [
    ["dismiss", "not_now", 'OK. I won\'t suggest "Open tasks" for a week.'],
    ["off", "stopped", "Suggestions are off, and what I had noted about how you use this page is deleted. " +
      "You can turn them back on from the Assistant page."],
  ]) {
    const storage = new FakeStorage();
    const calls = [];
    const dispatched = [];
    const renderer = fakeRenderer();
    const widget = await threeDays(storage, {
      calls,
      dispatched,
      globals: { AdaptiveComponentRenderer: renderer.module },
    });

    await click(widget, `aiw-suggestion-${button}`);

    assert.equal(previewCard(widget), undefined);
    assert.deepEqual(renderer.destroyed, ["open-tasks"]);
    assert.deepEqual(stored(calls), []);
    assert.deepEqual(outcomes(calls), ["shown", outcome]);
    assert.deepEqual(previewEvents(dispatched), [["shown", true], [outcome, true]]);
    assert.equal(messageTexts(widget).at(-1), said);
  }
});

test("Not now on a view keeps it quiet for a week, Stop suggestions forgets it", async () => {
  const days = onDays(6);
  for (const [button, left] of [["dismiss", 0], ["off", null]]) {
    const storage = new FakeStorage();
    const calls = [];
    await visitView(storage, days[0]);
    await visitView(storage, days[1]);
    const widget = await visitView(storage, days[2]);

    await click(widget, `aiw-suggestion-${button}`);
    const kept = storage.getItem(SIGNAL_KEY);
    assert.equal(kept === null ? null : JSON.parse(kept).views.length, left);

    for (const day of days.slice(3)) await visitView(storage, day, { calls });
    assert.deepEqual(offeredViews(calls), []);
  }
});

test("a suggested component that a gate refused is never shown", async () => {
  const storage = new FakeStorage();
  const calls = [];
  const tab = new FakeStorage();
  const widget = await threeDays(storage, {
    calls,
    tab,
    answers: { component: () => intentResponse("fallback", { message: "I can't make that component." }) },
  });

  assert.equal(previewCard(widget), undefined);
  assert.equal(openSuggestion(widget), null);
  assert.deepEqual(suggestionEvents(calls), []);
  assert.ok(!messageTexts(widget).some((text) => text.includes("can't make that component")));
  assert.equal(tab.getItem(VIEW_OFFERED_KEY), "true");
  assert.ok(Object.keys(JSON.parse(storage.getItem(SIGNAL_KEY)).snoozed).some((key) => key.startsWith("view:")));
});

test("no model is asked for a view where components can't be previewed", async () => {
  const storage = new FakeStorage();
  const calls = [];
  await threeDays(storage, { calls, globals: { AdaptiveComponentRenderer: undefined } });

  assert.deepEqual(offeredViews(calls), []);
});

test("a view with a word the user searched for is not recorded", async () => {
  const storage = new FakeStorage();
  const search = { field: "subject", operator: "~", values: ["salary"] };

  await visitView(storage, { ...MY_OVERDUE, filters: [...MY_OVERDUE.filters, search] });

  assert.ok(!storage.getItem(SIGNAL_KEY).includes("salary"));
});

test("a visit counts once, for the fullest view on the way to it", async () => {
  const storage = new FakeStorage();
  const tab = new FakeStorage();
  const intervals = [];
  const withSort = { ...MY_OVERDUE, sort: { field: "dueDate", direction: "asc" } };
  const globals = { setInterval: (callback) => intervals.push(callback), clearInterval() {} };
  Object.assign(globals, {
    location: { pathname: "/projects/demo/work_packages", assign() {}, replace() {}, search: tableWithProps(propsOf(MY_OVERDUE)) },
  });
  await visitView(storage, MY_OVERDUE, { tab, globals });

  for (const visit of [withSort, MY_OVERDUE]) {
    globals.location.search = tableWithProps(propsOf(visit));
    intervals.forEach((callback) => callback());
    await settle();
  }

  const { views } = JSON.parse(storage.getItem(SIGNAL_KEY));
  assert.equal(views.length, 1);
  assert.equal(views[0].parts, 3);
});

// -- edits through placed components (T7.7) ---------------------------------

test("placed components edit through POST /actions/run with the user's login", async () => {
  const fake = fakeSlots();
  const calls = [];
  const base = pageFetch({ calls });
  const widget = createWidget(
    async (url, options = {}) => {
      if (url.endsWith("/actions/run")) {
        calls.push({ url, options });
        return createResponse({ edit_id: "e1", action: "change_status", lock_version: 2 });
      }
      return base(url, options);
    },
    {
      projectId: "1",
      pathname: "/projects/demo/work_packages",
      globals: { AdaptiveComponentSlots: fake.module, AdaptiveComponentRenderer: RealRenderer },
    }
  );
  await settle();

  const result = await fake.options.runAction({
    component: { id: "open-tasks", page: "work_packages" },
    action: "change_status",
    workPackageId: 104,
    lockVersion: 1,
    value: { href: "/api/v3/statuses/7" },
  });

  assert.equal(result.status, "ok");
  const run = calls.find((call) => call.url.endsWith("/actions/run"));
  assert.equal(run.url, "http://localhost:8000/actions/run");
  assert.equal(run.options.method, "POST");
  assert.equal(run.options.credentials, "include");
  assert.deepEqual(JSON.parse(run.options.body), {
    session_id: "session-123",
    project_id: 1,
    page: "work_packages",
    component_id: "open-tasks",
    work_package_id: 104,
    action: { type: "change_status", value: 7, lock_version: 1 },
  });
  assert.ok(widget);
});

test("an edit retries once with a new session when the old one has expired", async () => {
  const fake = fakeSlots();
  const bodies = [];
  let sessions = 0;
  createWidget(
    async (url, options = {}) => {
      if (url.endsWith("/session")) return sessionResponse(`session-${++sessions}`);
      if (url.endsWith("/actions/run")) {
        bodies.push(JSON.parse(options.body));
        return bodies.length === 1
          ? createResponse({ error: { code: "SESSION_NOT_FOUND", message: "" } }, 401)
          : createResponse({ edit_id: "e1" });
      }
      if (url.includes("/diffs/active")) return createResponse(chain());
      throw new Error(`unexpected request ${url}`);
    },
    {
      pathname: "/my/page",
      globals: { AdaptiveComponentSlots: fake.module, AdaptiveComponentRenderer: RealRenderer },
    }
  );
  await settle();

  const result = await fake.options.runAction({
    component: { id: "my-progress", page: "my_page" },
    action: "change_progress",
    workPackageId: 5,
    lockVersion: 3,
    value: 40,
  });

  assert.equal(result.status, "ok");
  assert.deepEqual(bodies.map((body) => body.session_id), ["session-1", "session-2"]);
  assert.ok(!("project_id" in bodies[1]), "a personal page sends no project");
});

test("the chat preview stays read-only: it gets no runAction", async () => {
  const rendered = [];
  const preview = {
    render(container, spec, options) {
      rendered.push(options);
      return { destroy() {} };
    },
    actionClient: RealRenderer.actionClient,
  };
  const widget = createWidget(
    pageFetch({ intent: proposedIntent() }),
    {
      projectId: "1",
      pathname: "/projects/demo/work_packages",
      globals: { AdaptiveComponentSlots: fakeSlots().module, AdaptiveComponentRenderer: preview },
    }
  );
  await settle();

  await submit(widget);

  assert.equal(rendered.length, 1);
  assert.equal(rendered[0].runAction, undefined);
});

// -- undo for edits, and edits for the study recorder (T7.8) -----------------

const STATUS_SUMMARY = {
  done: 'Status of "Fix broken image upload" is now On hold.',
  undone: 'Status of "Fix broken image upload" is back to In progress.',
  what: 'Status of "Fix broken image upload"',
};

function statusEdit(summary = STATUS_SUMMARY) {
  return {
    component: { id: "open-bugs", page: "work_packages" },
    action: "change_status",
    workPackageId: 104,
    lockVersion: 1,
    value: { href: "/api/v3/statuses/4" },
    summary,
  };
}

function editWidget({ run, reverse, intent, active } = {}) {
  const fake = fakeSlots();
  fake.refreshed = 0;
  const create = fake.module.create;
  fake.module.create = (options) => ({ ...create(options), refresh: () => fake.refreshed++ });
  const calls = [];
  const dispatched = [];
  const reverses = [...(reverse ?? [])];
  const base = pageFetch({ calls, intent, active });
  const widget = createWidget(
    async (url, options = {}) => {
      if (url.endsWith("/actions/run")) {
        calls.push({ url, method: options.method, body: options.body });
        return run ?? createResponse({ edit_id: "edit-1", action: "change_status", lock_version: 2 });
      }
      if (url.endsWith("/reverse")) {
        calls.push({ url, method: options.method, body: options.body, credentials: options.credentials });
        return reverses.shift() ?? createResponse({ edit_id: "edit-2", reverses_id: "edit-1" });
      }
      return base(url, options);
    },
    {
      projectId: "1",
      pathname: "/projects/demo/work_packages",
      dispatched,
      globals: { AdaptiveComponentSlots: fake.module, AdaptiveComponentRenderer: RealRenderer },
    }
  );
  const editEvents = () => dispatched.filter((event) => event.type === "aiw:component-edit").map((event) => event.detail.action);
  return { widget, fake, calls, editEvents };
}

test("an edit made through a component is undone from the chat", async () => {
  const { widget, fake, calls, editEvents } = editWidget();
  await settle();
  assert.equal(widget.undoButton.disabled, true, "nothing to undo yet");

  await fake.options.runAction(statusEdit());

  assert.ok(messageTexts(widget).includes(`${STATUS_SUMMARY.done} Undo changes it back.`));
  assert.equal(widget.undoButton.disabled, false);

  await widget.undoButton.listeners.click();

  const reverse = calls.find((call) => call.url.endsWith("/reverse"));
  assert.equal(reverse.url, "http://localhost:8000/actions/edit-1/reverse");
  assert.equal(reverse.method, "POST");
  assert.equal(reverse.credentials, "include");
  assert.deepEqual(JSON.parse(reverse.body), { session_id: "session-123" }, "an undo names only the session");
  assert.ok(!calls.some((call) => call.url.endsWith("/rollback")), "the layout history is left alone");
  assert.ok(messageTexts(widget).includes(`Undid your edit: ${STATUS_SUMMARY.undone}`));
  assert.equal(fake.refreshed, 1, "components reload to show the old value");
  assert.equal(widget.undoButton.disabled, true);
  assert.deepEqual(editEvents(), ["saved", "undone"]);
});

test("an undo that meets a later change says so in plain words and changes nothing", async () => {
  const conflict = createResponse(
    {
      error: {
        code: "EDIT_CONFLICT",
        message: "Changed since.",
        details: { field: "status", current_value: { id: 12, name: "Closed" }, lock_version: 5 },
      },
    },
    409
  );
  const { widget, fake, editEvents } = editWidget({ reverse: [conflict] });
  await settle();
  await fake.options.runAction(statusEdit());

  await widget.undoButton.listeners.click();

  assert.ok(
    messageTexts(widget).includes(
      `I couldn't undo that: someone changed ${STATUS_SUMMARY.what} after your edit, and it's now Closed. I left it as it is.`
    )
  );
  assert.equal(fake.refreshed, 1);
  assert.equal(widget.undoButton.disabled, true, "that edit can't be undone any more");
  assert.deepEqual(editEvents(), ["saved", "undo_conflict"]);
});

test("an undo that fails on the way keeps the edit, so Undo can be tried again", async () => {
  const down = createResponse({ error: { code: "EDIT_UNCONFIRMED", message: "" } }, 502);
  const { widget, fake, calls, editEvents } = editWidget({ reverse: [down] });
  await settle();
  await fake.options.runAction(statusEdit());

  await widget.undoButton.listeners.click();
  assert.equal(widget.undoButton.disabled, false);

  await widget.undoButton.listeners.click();
  assert.equal(calls.filter((call) => call.url.endsWith("/reverse")).length, 2);
  assert.ok(messageTexts(widget).includes(`Undid your edit: ${STATUS_SUMMARY.undone}`));
  assert.deepEqual(editEvents(), ["saved", "undo_failed", "undone"]);
});

test("an edit that can't be undone is refused with the service's reason", async () => {
  const gone = createResponse({ error: { code: "EDIT_NOT_REVERSIBLE", message: "It was already undone." } }, 422);
  const { widget, fake, editEvents } = editWidget({ reverse: [gone] });
  await settle();
  await fake.options.runAction(statusEdit());

  await widget.undoButton.listeners.click();

  assert.ok(messageTexts(widget).includes("I couldn't undo that edit. It was already undone."));
  assert.equal(widget.undoButton.disabled, true);
  assert.deepEqual(editEvents(), ["saved", "undo_refused"]);
});

test("a comment can't be undone, so Undo isn't offered for it", async () => {
  const { widget, fake } = editWidget();
  await settle();

  await fake.options.runAction({
    ...statusEdit({ done: 'Added your comment to "Fix broken image upload".', undone: null, what: "the comment" }),
    action: "add_comment",
    value: { comment: "Looks good" },
  });

  assert.ok(messageTexts(widget).includes('Added your comment to "Fix broken image upload".'));
  assert.equal(widget.undoButton.disabled, true);
});

test("the newest change is undone first, whether an edit or a layout change", async () => {
  let reads = 0;
  const { widget, fake, calls } = editWidget({
    intent: approvedIntent(HIDE_ASSIGNEE),
    active: () => (reads++ === 0 ? chain() : chain(HIDE_ASSIGNEE)),
  });
  await settle();
  await fake.options.runAction(statusEdit());
  await submit(widget, "hide the assignee column");

  await widget.undoButton.listeners.click();
  assert.ok(calls.some((call) => call.url.endsWith("/rollback")), "the layout change goes first");
  assert.ok(!calls.some((call) => call.url.endsWith("/reverse")));

  await widget.undoButton.listeners.click();
  assert.ok(calls.some((call) => call.url.endsWith("/reverse")), "then the edit");
});

test("edits that fail are reported to the study recorder and leave nothing to undo", async () => {
  const conflict = createResponse(
    { error: { code: "EDIT_CONFLICT", message: "", details: { field: "status", current_value: { name: "Closed" } } } },
    409
  );
  const { widget, fake, editEvents } = editWidget({ run: conflict });
  await settle();

  const result = await fake.options.runAction(statusEdit());

  assert.equal(result.status, "conflict");
  assert.equal(widget.undoButton.disabled, true);
  assert.deepEqual(editEvents(), ["conflict"]);
});

// Conversations kept by the service (T7.11)

const CONVERSATION_ID = "5d0c3a5e-7b1f-4d8e-9a61-0c7e3f2b9d10";
const NEXT_CONVERSATION_ID = "8a4f1e2b-3c5d-4e6f-8a7b-9c0d1e2f3a4b";
const MINUTE = 60 * 1000;
const NOW = Date.parse("2026-12-26T10:00:00Z");

function conversationService({
  conversations = [],
  intent = approvedIntent(HIDE_ASSIGNEE),
  calls = [],
  down = false,
  missing = [],
  created = [CONVERSATION_ID, NEXT_CONVERSATION_ID],
} = {}) {
  const page = pageFetch({ intent, calls });
  const service = async (url, options = {}) => {
    if (!url.includes("/conversations")) return page(url, options);
    calls.push({ url, method: options.method ?? "GET", body: options.body });
    if (down) throw new Error("offline");

    const path = new URL(url).pathname;
    if (path === "/conversations" && options.method === "POST") {
      return createResponse({ conversation_id: created.shift() }, 201);
    }
    if (path === "/conversations") {
      return createResponse({ conversations: conversations.map(({ messages, ...item }) => item) });
    }
    const id = path.split("/")[2];
    if (path.endsWith("/messages")) {
      return missing.includes(id)
        ? createResponse({ error: { code: "CONVERSATION_NOT_FOUND" } }, 404)
        : createResponse({ message_id: calls.length }, 201);
    }
    const conversation = conversations.find((item) => item.conversation_id === id);
    return conversation
      ? createResponse(conversation)
      : createResponse({ error: { code: "CONVERSATION_NOT_FOUND" } }, 404);
  };
  return service;
}

function storedConversation(updatedMinutesAgo, messages, projectId = 7) {
  return {
    conversation_id: CONVERSATION_ID,
    title: messages[0]?.text ?? null,
    project_id: projectId,
    page_path: "/projects/demo/work_packages",
    updated_at: new Date(NOW - updatedMinutesAgo * MINUTE).toISOString(),
    messages,
  };
}

function clockAt(time) {
  const clock = { now: time };
  class ClockDate extends Date {
    constructor(...args) {
      super(...(args.length ? args : [clock.now]));
    }

    static now() {
      return clock.now;
    }
  }
  return { clock, Date: ClockDate };
}

async function flush() {
  for (let i = 0; i < 6; i += 1) await settle();
}

function signedWidget(fetchMock, { clock = clockAt(NOW), ...options } = {}) {
  return createWidget(fetchMock, {
    projectId: "7",
    userAssertion: SIGNED_USER,
    pathname: "/projects/demo/work_packages",
    pageSelectors: [".wp-table--cell-td.assignee"],
    globals: { Date: clock.Date },
    ...options,
  });
}

function conversationWrites(calls) {
  return calls
    .filter((call) => call.method === "POST" && call.url.includes("/conversations"))
    .map((call) => ({ path: new URL(call.url).pathname, ...JSON.parse(call.body) }));
}

test("every kept message is written to the service in order, the applied change as a card", async () => {
  const calls = [];
  const widget = signedWidget(conversationService({ calls }));
  await flush();

  await submit(widget, "hide the assignee column");
  await flush();

  assert.deepEqual(conversationWrites(calls), [
    {
      path: "/conversations",
      session_id: "session-123",
      project_id: 7,
      page_path: "/projects/demo/work_packages",
    },
    {
      path: `/conversations/${CONVERSATION_ID}/messages`,
      session_id: "session-123",
      text: "hide the assignee column",
      sender: "user",
    },
    {
      path: `/conversations/${CONVERSATION_ID}/messages`,
      session_id: "session-123",
      text: "Done: Hide the Assignee column (version 0d3c7a2e).",
      sender: "assistant",
      change: { name: "Hide the Assignee column", version_id: VERSION_2 },
    },
  ]);
});

test("on load the current conversation is read from the service, not the tab", async () => {
  const tabStorage = new FakeStorage({
    "aiw-conversation:31:7": JSON.stringify([{ text: "an old tab copy", sender: "user" }]),
  });
  const conversation = storedConversation(10, [
    { message_id: 1, sender: "user", text: "hide the author column", change: null },
    { message_id: 2, sender: "assistant", text: "Done: Hide the Author column.", change: null },
  ]);
  const calls = [];
  const widget = signedWidget(conversationService({ conversations: [conversation], calls }), {
    tabStorage,
  });
  await flush();

  assert.deepEqual(messageTexts(widget).slice(1), [
    "hide the author column",
    "Done: Hide the Author column.",
  ]);
  assert.deepEqual(JSON.parse(tabStorage.getItem("aiw-conversation:31:7")), [
    { text: "hide the author column", sender: "user" },
    { text: "Done: Hide the Author column.", sender: "assistant" },
  ]);

  await submit(widget, "and the status column");
  await flush();
  assert.deepEqual(
    conversationWrites(calls).map((write) => write.path),
    [`/conversations/${CONVERSATION_ID}/messages`, `/conversations/${CONVERSATION_ID}/messages`]
  );
});

test("a conversation in another project or idle for 30 minutes is not restored", async () => {
  const messages = [{ message_id: 1, sender: "user", text: "hide the author column", change: null }];
  for (const conversation of [storedConversation(31, messages), storedConversation(5, messages, 8)]) {
    const calls = [];
    const widget = signedWidget(conversationService({ conversations: [conversation], calls }));
    await flush();

    assert.deepEqual(messageTexts(widget).slice(1), []);
    await submit(widget, "hide the assignee column");
    await flush();
    assert.equal(conversationWrites(calls)[0].path, "/conversations");
  }
});

test("after 30 minutes without a message the next one starts a new conversation", async () => {
  const time = clockAt(NOW);
  const conversation = storedConversation(29, [
    { message_id: 1, sender: "user", text: "hide the author column", change: null },
  ]);
  const calls = [];
  const widget = signedWidget(conversationService({ conversations: [conversation], calls }), {
    clock: time,
  });
  await flush();
  assert.deepEqual(messageTexts(widget).slice(1), ["hide the author column"]);

  time.clock.now = NOW + 2 * MINUTE;
  await submit(widget, "hide the assignee column");
  await flush();

  assert.deepEqual(messageTexts(widget).slice(1), [
    "hide the assignee column",
    "Done: Hide the Assignee column (version 0d3c7a2e).",
  ]);
  assert.deepEqual(
    conversationWrites(calls).map((write) => write.path),
    [
      "/conversations",
      `/conversations/${CONVERSATION_ID}/messages`,
      `/conversations/${CONVERSATION_ID}/messages`,
    ]
  );
});

test("New conversation clears the panel and the next message starts one", async () => {
  const tabStorage = new FakeStorage();
  const calls = [];
  const widget = signedWidget(conversationService({ calls }), { tabStorage });
  await flush();
  await submit(widget, "hide the assignee column");
  await flush();

  await widget.root.findByClass("aiw-new-conversation").listeners.click();
  assert.deepEqual(messageTexts(widget).slice(1), []);
  assert.deepEqual(JSON.parse(tabStorage.getItem("aiw-conversation:31:7")), []);

  await submit(widget, "hide the assignee column");
  await flush();
  const starts = conversationWrites(calls).filter((write) => write.path === "/conversations");
  assert.equal(starts.length, 2);
  assert.equal(conversationWrites(calls).at(-1).path, `/conversations/${NEXT_CONVERSATION_ID}/messages`);
});

test("a conversation deleted meanwhile is started again with the new message", async () => {
  const conversation = storedConversation(5, [
    { message_id: 1, sender: "user", text: "hide the author column", change: null },
  ]);
  const calls = [];
  const widget = signedWidget(
    conversationService({
      conversations: [conversation],
      calls,
      missing: [CONVERSATION_ID],
      created: [NEXT_CONVERSATION_ID],
    })
  );
  await flush();

  await submit(widget, "hide the assignee column");
  await flush();

  assert.deepEqual(
    conversationWrites(calls).map((write) => [write.path, write.text]),
    [
      [`/conversations/${CONVERSATION_ID}/messages`, "hide the assignee column"],
      ["/conversations", undefined],
      [`/conversations/${NEXT_CONVERSATION_ID}/messages`, "hide the assignee column"],
      [
        `/conversations/${NEXT_CONVERSATION_ID}/messages`,
        "Done: Hide the Assignee column (version 0d3c7a2e).",
      ],
    ]
  );
});

test("when the service is unreachable the tab's copy is kept and still written", async () => {
  const tabStorage = new FakeStorage({
    "aiw-conversation:31:7": JSON.stringify([{ text: "hide the author column", sender: "user" }]),
  });
  const widget = signedWidget(conversationService({ down: true }), { tabStorage });
  await flush();

  assert.deepEqual(messageTexts(widget).slice(1), ["hide the author column"]);
  await submit(widget, "hide the assignee column");
  await flush();

  assert.deepEqual(
    JSON.parse(tabStorage.getItem("aiw-conversation:31:7")).map((entry) => entry.text),
    [
      "hide the author column",
      "hide the assignee column",
      "Done: Hide the Assignee column (version 0d3c7a2e).",
    ]
  );
  assert.ok(messageTexts(widget).includes("Done: Hide the Assignee column (version 0d3c7a2e)."));
});

test("a signed-out user's conversation stays in the tab only", async () => {
  const calls = [];
  const widget = createWidget(conversationService({ calls }), {
    projectId: "7",
    pageSelectors: [".wp-table--cell-td.assignee"],
  });
  await flush();

  await submit(widget, "hide the assignee column");
  await flush();

  assert.ok(messageTexts(widget).includes("Done: Hide the Assignee column (version 0d3c7a2e)."));
  assert.deepEqual(calls.filter((call) => call.url.includes("/conversations")), []);
});

test("on the Assistant page the bar is hidden and the settings sit in the page", async () => {
  const calls = [];
  const widget = createWidget(conversationService({ calls }), {
    projectId: "7",
    userAssertion: SIGNED_USER,
    pathname: "/my/assistant",
    elements: { "aiw-assistant-page": new FakeElement("div") },
  });
  await flush();

  assert.equal(widget.root.dataset.fullView, "true");
  assert.ok(widget.assistantSettings.findByClass("aiw-signal-settings"));
  assert.equal(widget.panel.findByClass("aiw-signal-settings"), null);
  assert.deepEqual(calls.filter((call) => call.url.includes("/conversations")), []);
});
