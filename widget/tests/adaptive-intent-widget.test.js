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

function createWidget(fetchMock) {
  const root = new FakeElement("div");
  root.dataset.bffBaseUrl = "http://localhost:8000";

  const document = {
    readyState: "complete",
    getElementById(id) {
      return id === "adaptive-intent-widget-root" ? root : null;
    },
    createElement(tagName) {
      return new FakeElement(tagName);
    },
    addEventListener() {},
  };

  vm.runInNewContext(widgetSource, {
    document,
    fetch: fetchMock,
    console: { error() {} },
  });

  return {
    root,
    form: root.findByClass("aiw-form"),
    input: root.findByClass("aiw-input"),
    sendButton: root.findByClass("aiw-send"),
    messages: root.findByClass("aiw-messages"),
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

test("ok response displays capability name and description", async () => {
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
    messageTexts(widget).some((text) =>
      text.includes("Work Over Time\nDisplays work trends over time.")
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
