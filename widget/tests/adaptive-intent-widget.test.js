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
  }

  append(...elements) {
    this.children.push(...elements);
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
    headChildren = [],
  } = {}
) {
  const root = new FakeElement("div");
  root.dataset.bffBaseUrl = "http://localhost:8000";
  if (projectId !== undefined) root.dataset.projectId = projectId;
  if (userAssertion !== undefined) root.dataset.userAssertion = userAssertion;

  const head = new FakeElement("head");
  head.children.push(...headChildren);
  const visits = [];
  const warnings = [];

  const document = {
    readyState: "complete",
    head,
    getElementById(id) {
      if (id === "adaptive-intent-widget-root") return root;
      return head.children.find((child) => child.id === id) ?? null;
    },
    querySelector(selector) {
      return pageSelectors.includes(selector) ? {} : null;
    },
    createElement(tagName) {
      return new FakeElement(tagName);
    },
    addEventListener() {},
  };

  vm.runInNewContext(widgetSource, {
    document,
    fetch: fetchMock,
    location: { pathname, assign: (url) => visits.push(url) },
    Turbo: { visit: (url) => visits.push(url) },
    console: { error() {}, warn: (...args) => warnings.push(args) },
  });

  return {
    root,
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

function pageFetch({ active = chain(), intent, calls = [] } = {}) {
  return async (url, options = {}) => {
    calls.push({ url, method: options.method });

    if (url.endsWith("/session")) return sessionResponse();
    if (url.includes("/diffs/active")) {
      return createResponse(typeof active === "function" ? active() : active);
    }
    if (url.endsWith("/intent")) return intent;
    if (url.endsWith("/rollback")) {
      return createResponse({ rolled_back_version_id: VERSION_2, version_id: null });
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
  assert.match(css, /#grids-widgets-project-status-box \{ order: -1; \}/);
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
  assert.match(css, /#grids-widgets-project-status-box \{ order: -1; \}/);
  assert.match(css, /#grids-widgets-description-box \{ order: -2; \}/);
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
  assert.match(css, /#meetings-widgets-meetings-box \{ order: -1; \}/);
  assert.match(css, /#grids-widgets-members-box \{ order: -2; \}/);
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
      active: chain(HIDE_ASSIGNEE, unknown),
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
      'Saved "Teleport everything" (version 0d3c7a2e), but I can\'t apply that kind of change yet.'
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
