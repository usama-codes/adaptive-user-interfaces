//-- copyright
// Adaptive UI for OpenProject
// Copyright (C) 2026 the Adaptive UI Team
//
// This program is free software; you can redistribute it and/or modify it under
// the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.
//++

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const AssistantPage = require("../assistant-page.js");
const Slots = require("../component-slots.js");

class El {
  constructor(tag) {
    this.tagName = tag.toUpperCase();
    this.className = "";
    this.id = "";
    this.children = [];
    this.parent = null;
    this.textContent = "";
    this.attributes = {};
    this.listeners = {};
    this.dataset = {};
    this.value = "";
    this.hidden = false;
    this.disabled = false;
  }

  append(...nodes) {
    for (const node of nodes) {
      node.parent?.removeChild(node);
      node.parent = this;
      this.children.push(node);
    }
  }

  replaceChildren(...nodes) {
    this.children.forEach((child) => {
      child.parent = null;
    });
    this.children = [];
    this.append(...nodes);
  }

  replaceWith(node) {
    const parent = this.parent;
    node.parent?.removeChild(node);
    parent.children[parent.children.indexOf(this)] = node;
    node.parent = parent;
    this.parent = null;
  }

  removeChild(node) {
    this.children = this.children.filter((child) => child !== node);
    node.parent = null;
  }

  setAttribute(name, value) {
    this.attributes[name] = String(value);
  }

  getAttribute(name) {
    return this.attributes[name] ?? null;
  }

  addEventListener(name, callback) {
    this.listeners[name] = callback;
  }

  focus() {}

  matches(selector) {
    if (selector.startsWith("#")) return this.id === selector.slice(1);
    return this.className.split(" ").includes(selector.slice(1));
  }

  querySelectorAll(selector) {
    return this.children.flatMap((child) => [
      ...(child.matches(selector) ? [child] : []),
      ...child.querySelectorAll(selector),
    ]);
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  }

  get text() {
    return [this.textContent, ...this.children.map((child) => child.text)].filter(Boolean).join(" ");
  }
}

const document = { createElement: (tag) => new El(tag) };

const NOW = Date.parse("2026-12-26T12:00:00Z");
const HOUR = 60 * 60 * 1000;
const DAY = 24 * HOUR;
const C1 = "11111111-1111-4111-8111-111111111111";
const C2 = "22222222-2222-4222-8222-222222222222";
const C3 = "33333333-3333-4333-8333-333333333333";
const VERSION = "0d3c7a2e-0000-4000-8000-000000000000";

function conversation(id, { ago, title, projectId = 7, pagePath = "/projects/demo/work_packages", messages = [] }) {
  return {
    conversation_id: id,
    title,
    project_id: projectId,
    page_path: pagePath,
    created_at: new Date(NOW - ago).toISOString(),
    updated_at: new Date(NOW - ago).toISOString(),
    messages,
  };
}

function standardConversations() {
  return [
    conversation(C1, {
      ago: HOUR,
      title: "Hide the author column",
      messages: [
        { message_id: 1, sender: "user", text: "Hide the author column", change: null },
        {
          message_id: 2,
          sender: "assistant",
          text: "Done: Hide the Author column (version 0d3c7a2e).",
          change: { name: "Hide the Author column", version_id: VERSION },
        },
      ],
    }),
    conversation(C2, { ago: 3 * DAY, title: "Sort by due date" }),
    conversation(C3, { ago: 30 * DAY, title: "Show my overdue items", projectId: null, pagePath: "/my/page" }),
  ];
}

function service({
  conversations = standardConversations(),
  intent = {
    status: "ok",
    capability: { name: "Hide the Status column", description: "Hides it." },
    ui_change: { action: "set_column_visibility", target: "status", value: false },
    version_id: VERSION,
  },
  active = {
    version_id: VERSION,
    diffs: [
      { payload: { action: "set_column_visibility", target: "author", value: false } },
      {
        payload: {
          action: "composite",
          value: [{ action: "set_sort", target: "due_date", value: "asc" }],
        },
      },
    ],
    components: [{ id: "open-bugs", title: "Open bugs" }],
  },
  calls = [],
  state = { down: false, expireOnce: false },
} = {}) {
  let sessions = 0;
  const fetch = async (url, options = {}) => {
    const method = options.method ?? "GET";
    const body = options.body ? JSON.parse(options.body) : undefined;
    calls.push({ url, method, body });

    if (url.startsWith("/api/v3/projects/")) {
      return Response.json({ name: "Demo project" });
    }
    if (state.down) throw new Error("offline");

    const { pathname, searchParams } = new URL(url);
    if (pathname === "/session") {
      sessions += 1;
      return Response.json({ session_id: `session-${sessions}` });
    }
    if (state.expireOnce && pathname === "/conversations" && method === "GET") {
      state.expireOnce = false;
      return Response.json({ error: { code: "SESSION_NOT_FOUND" } }, { status: 401 });
    }
    if (pathname === "/intent") return Response.json(intent);
    if (pathname === "/diffs/active") return Response.json(active);
    if (pathname === "/conversations" && method === "GET") {
      return Response.json({ conversations: conversations.map(({ messages, ...item }) => item) });
    }
    if (pathname === "/conversations" && method === "DELETE") {
      conversations.splice(0);
      return new Response(null, { status: 204 });
    }

    const id = pathname.split("/")[2];
    const found = conversations.find((item) => item.conversation_id === id);
    if (!found) return Response.json({ error: { code: "CONVERSATION_NOT_FOUND" } }, { status: 404 });
    if (pathname.endsWith("/messages")) {
      found.messages.push({ message_id: found.messages.length + 1, change: null, ...body });
      return Response.json({ message_id: found.messages.length }, { status: 201 });
    }
    if (method === "PATCH") {
      found.title = body.title;
      return Response.json(found);
    }
    if (method === "DELETE") {
      conversations.splice(conversations.indexOf(found), 1);
      return new Response(null, { status: 204 });
    }
    assert.equal(searchParams.has("session_id"), true);
    return Response.json(found);
  };
  return fetch;
}

function shell() {
  const page = new El("div");
  page.id = "aiw-assistant-page";
  page.dataset.bffBaseUrl = "http://localhost:8000/";
  page.dataset.userAssertion = "31.4000000000.signature";
  const parts = {};
  for (const [tag, className, inner] of [
    ["nav", "aiw-assistant__list", "aiw-assistant__list-body"],
    ["section", "aiw-assistant__conversation"],
    ["section", "aiw-assistant__active", "aiw-assistant__active-body"],
  ]) {
    const part = new El(tag);
    part.className = className;
    if (inner) {
      const body = new El("div");
      body.className = inner;
      part.append(body);
    }
    page.append(part);
    parts[className] = part;
  }
  return page;
}

async function settle() {
  for (let i = 0; i < 30; i += 1) await new Promise((resolve) => setImmediate(resolve));
}

async function mountPage({ fetch = service(), confirm, search, assertion } = {}) {
  const page = shell();
  if (assertion !== undefined) page.dataset.userAssertion = assertion;
  const mounted = AssistantPage.mount(page, {
    document,
    fetch,
    now: () => NOW,
    confirm,
    slots: Slots,
    search,
  });
  await mounted.ready;
  await settle();
  return { page, ...mounted };
}

function texts(page, selector) {
  return page.querySelectorAll(selector).map((node) => node.text);
}

async function click(page, selector, index = 0) {
  await page.querySelectorAll(selector)[index].listeners.click();
  await settle();
}

async function send(page, text) {
  page.querySelector(".aiw-assistant__input").value = text;
  await page.querySelector(".aiw-assistant__composer").listeners.submit({ preventDefault() {} });
  await settle();
}

function requests(calls, pattern) {
  return calls.filter((call) => pattern.test(new URL(call.url, "http://localhost").pathname));
}

test("conversations are grouped by Today, This week and Older with their project and page", async () => {
  const { page } = await mountPage();

  assert.deepEqual(texts(page, ".aiw-assistant__group"), ["Today", "This week", "Older"]);
  assert.deepEqual(texts(page, ".aiw-assistant__open"), [
    "Hide the author column",
    "Sort by due date",
    "Show my overdue items",
  ]);
  assert.deepEqual(texts(page.querySelector(".aiw-assistant__list-body"), ".aiw-assistant__place"), [
    "Demo project · Work packages table",
    "Demo project · Work packages table",
    "No project · My page",
  ]);
});

test("the newest conversation opens with its messages and applied changes as cards", async () => {
  const { page } = await mountPage();

  assert.equal(page.querySelector(".aiw-assistant__title").text, "Hide the author column");
  assert.deepEqual(texts(page, ".aiw-assistant__text"), [
    "Hide the author column",
    "Done: Hide the Author column (version 0d3c7a2e).",
  ]);
  assert.deepEqual(texts(page, ".aiw-assistant__change"), [
    "Applied Hide the Author column version 0d3c7a2e",
  ]);
  assert.equal(page.querySelector(".aiw-assistant__go").href, "/projects/demo/work_packages");
  assert.equal(page.querySelector(".aiw-assistant__open").getAttribute("aria-current"), "true");
});

test("the side column lists the changes active on the conversation's page", async () => {
  const calls = [];
  const { page } = await mountPage({ fetch: service({ calls }) });

  assert.deepEqual(
    page.querySelector(".aiw-assistant__active-list").children.map((item) => item.text),
    ["Hide the author column", "Set sort: due date", "Component: Open bugs"]
  );
  const [read] = requests(calls, /^\/diffs\/active$/);
  assert.equal(new URL(read.url).searchParams.get("project_id"), "7");
});

test("a personal page's changes are read for the user, not for a project", async () => {
  const calls = [];
  const { page } = await mountPage({ fetch: service({ calls }), search: `?conversation=${C3}` });

  assert.equal(page.querySelector(".aiw-assistant__title").text, "Show my overdue items");
  const read = new URL(requests(calls, /^\/diffs\/active$/).at(-1).url);
  assert.equal(read.searchParams.get("page"), "my_page");
  assert.equal(read.searchParams.has("project_id"), false);
});

test("continuing a conversation asks for its project and page and keeps both messages", async () => {
  const calls = [];
  const conversations = standardConversations();
  const { page } = await mountPage({ fetch: service({ calls, conversations }) });

  await send(page, "hide the status column");

  const sessions = requests(calls, /^\/session$/).map((call) => call.body);
  assert.deepEqual(sessions, [
    { user_assertion: "31.4000000000.signature" },
    { user_assertion: "31.4000000000.signature", project_id: 7 },
  ]);
  assert.deepEqual(requests(calls, /^\/intent$/).map((call) => call.body), [
    { session_id: "session-2", raw_text: "hide the status column", page: "work_packages" },
  ]);
  assert.deepEqual(conversations[0].messages.slice(2).map(({ sender, text, change }) => ({ sender, text, change })), [
    { sender: "user", text: "hide the status column", change: null },
    {
      sender: "assistant",
      text: "Done: Hide the Status column. It shows on the work packages table when you open it.",
      change: { name: "Hide the Status column", version_id: VERSION },
    },
  ]);
  assert.equal(
    texts(page, ".aiw-assistant__text").at(-1),
    "Done: Hide the Status column. It shows on the work packages table when you open it."
  );
});

test("a new component from the full view is not stored or placed", async () => {
  const calls = [];
  const conversations = standardConversations();
  const fetch = service({ calls, conversations, intent: { status: "proposed", proposal_id: "p1", spec: {} } });
  const { page } = await mountPage({ fetch });

  await send(page, "a chart of work over time");

  assert.deepEqual(requests(calls, /^\/components/), []);
  assert.equal(conversations[0].messages.at(-1).change, null);
  assert.match(texts(page, ".aiw-assistant__text").at(-1), /Open the page to preview it and add it there/);
});

test("when the assistant can't be reached the reply says so", async () => {
  const state = { down: false };
  const { page } = await mountPage({ fetch: service({ state }) });
  state.down = true;

  await send(page, "hide the status column");

  assert.equal(
    texts(page, ".aiw-assistant__text").at(-1),
    "I couldn't reach the assistant service. Please try again."
  );
  assert.equal(page.querySelector(".aiw-assistant__send").disabled, false);
});

test("rename saves the new title", async () => {
  const calls = [];
  const { page } = await mountPage({ fetch: service({ calls }) });

  await click(page, ".aiw-assistant__rename");
  page.querySelector(".aiw-assistant__rename-input").value = "Table setup";
  await page.querySelector(".aiw-assistant__rename-form").listeners.submit({ preventDefault() {} });
  await settle();

  assert.deepEqual(requests(calls, /^\/conversations\/1/).filter((call) => call.method === "PATCH").map((call) => call.body), [
    { session_id: "session-1", title: "Table setup" },
  ]);
  assert.equal(page.querySelector(".aiw-assistant__title").text, "Table setup");
  assert.equal(texts(page, ".aiw-assistant__open")[0], "Table setup");
});

test("delete asks first and removes the conversation", async () => {
  const calls = [];
  const answers = [false, true];
  const asked = [];
  const confirm = (question) => {
    asked.push(question);
    return answers.shift();
  };
  const { page } = await mountPage({ fetch: service({ calls }), confirm });

  await click(page, ".aiw-assistant__delete");
  assert.deepEqual(requests(calls, /^\/conversations\//).filter((call) => call.method === "DELETE"), []);

  await click(page, ".aiw-assistant__delete");

  assert.equal(asked[0], 'Delete "Hide the author column"? Its messages are deleted too.');
  assert.deepEqual(
    requests(calls, /^\/conversations\//).filter((call) => call.method === "DELETE").map((call) => new URL(call.url).pathname),
    [`/conversations/${C1}`]
  );
  assert.deepEqual(texts(page, ".aiw-assistant__open"), ["Sort by due date", "Show my overdue items"]);
  assert.equal(page.querySelector(".aiw-assistant__conversation").text, "Choose a conversation to read it.");
});

test("delete all removes every conversation after asking", async () => {
  const calls = [];
  const { page } = await mountPage({ fetch: service({ calls }), confirm: () => true });

  await click(page, ".aiw-assistant__delete-all");

  assert.deepEqual(
    calls.filter((call) => call.method === "DELETE").map((call) => new URL(call.url).pathname),
    ["/conversations"]
  );
  assert.deepEqual(texts(page, ".aiw-assistant__open"), []);
  assert.match(page.querySelector(".aiw-assistant__list-body").text, /No conversations yet/);
});

test("when the service is unreachable the page says so and can try again", async () => {
  const state = { down: true };
  const { page } = await mountPage({ fetch: service({ state }) });

  assert.match(page.querySelector(".aiw-assistant__error").text, /couldn't be loaded/);
  state.down = false;
  await click(page, ".aiw-assistant__retry");

  assert.equal(texts(page, ".aiw-assistant__open").length, 3);
});

test("an expired session is replaced once", async () => {
  const calls = [];
  const { page } = await mountPage({ fetch: service({ calls, state: { expireOnce: true } }) });

  assert.equal(requests(calls, /^\/session$/).length, 2);
  assert.equal(texts(page, ".aiw-assistant__open").length, 3);
});

test("without a signed user no conversations are asked for", async () => {
  const calls = [];
  const { page } = await mountPage({ fetch: service({ calls }), assertion: "" });

  assert.deepEqual(calls, []);
  assert.match(page.querySelector(".aiw-assistant__list-body").text, /no conversations are kept/);
});

test("text from the service is shown as text, never as HTML", async () => {
  const conversations = [conversation(C1, { ago: HOUR, title: "<img src=x onerror=alert(1)>" })];
  const { page } = await mountPage({ fetch: service({ conversations }) });

  assert.equal(page.querySelector(".aiw-assistant__title").textContent, "<img src=x onerror=alert(1)>");
  const source = fs.readFileSync(path.join(__dirname, "..", "assistant-page.js"), "utf8");
  assert.doesNotMatch(source, /innerHTML|outerHTML|insertAdjacentHTML|document\.write/);
});
