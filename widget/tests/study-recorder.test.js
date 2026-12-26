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

const recorderSource = fs.readFileSync(
  path.join(__dirname, "../study-recorder.js"),
  "utf8"
);

class FakeElement {
  constructor(tagName, id) {
    this.tagName = tagName;
    this.id = id ?? "";
    this.dataset = {};
    this.children = [];
    this.attributes = {};
    this.listeners = {};
    this.parent = null;
    this.className = "";
    this.textContent = "";
    this.value = "";
    this.disabled = false;
  }

  append(...elements) {
    elements.forEach((element) => this.appendChild(element));
  }

  appendChild(element) {
    element.parent = this;
    this.children.push(element);
    if (element.tagName === "option" && this.value === "") this.value = element.value;
    return element;
  }

  replaceChildren() {
    this.children = [];
  }

  setAttribute(name, value) {
    this.attributes[name] = String(value);
  }

  addEventListener(name, callback) {
    this.listeners[name] = callback;
  }

  closest(selector) {
    for (let element = this; element; element = element.parent) {
      if (`#${element.id}` === selector) return element;
    }
    return null;
  }

  find(className) {
    if (this.className.split(" ").includes(className)) return this;
    for (const child of this.children) {
      const found = child.find(className);
      if (found) return found;
    }
    return null;
  }
}

class FakeStorage {
  constructor() {
    this.items = new Map();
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

function createPage({ condition = "baseline", storage = new FakeStorage(), clock } = {}) {
  const time = clock ?? { now: 1_000_000 };
  const body = new FakeElement("body");
  const studyRoot = new FakeElement("div", "aiw-study-root");
  studyRoot.dataset.condition = condition;
  const widgetRoot = new FakeElement("div", "adaptive-intent-widget-root");
  const content = new FakeElement("main", "content");
  body.append(studyRoot, widgetRoot, content);

  const listeners = {};
  const downloads = [];
  const document = {
    readyState: "complete",
    body,
    getElementById(id) {
      const search = (element) =>
        element.id === id ? element : element.children.map(search).find(Boolean);
      return search(body) ?? null;
    },
    createElement(tagName) {
      const element = new FakeElement(tagName);
      if (tagName === "a") element.click = () => downloads.push(element);
      return element;
    },
    addEventListener(name, callback) {
      (listeners[name] ??= []).push(callback);
    },
  };

  class FakeDate extends Date {
    static now() {
      return time.now;
    }
  }

  const context = {
    document,
    localStorage: storage,
    Date: FakeDate,
    Blob: class {
      constructor(parts) {
        this.text = parts.join("");
      }
    },
    URL: {
      createObjectURL: (blob) => `blob:${blob.text}`,
      revokeObjectURL() {},
    },
    confirm: () => true,
  };
  vm.runInNewContext(recorderSource, context);

  const bar = () => document.getElementById("aiw-study-bar");
  return {
    document,
    storage,
    time,
    body,
    content,
    widgetRoot,
    downloads,
    bar,
    rerun: () => vm.runInNewContext(recorderSource, context),
    dispatch(name, event = {}) {
      (listeners[name] ?? []).forEach((callback) => callback(event));
    },
    click(target) {
      (listeners.click ?? []).forEach((callback) => callback({ target }));
      target.listeners.click?.({ target });
    },
    control: (className) => bar().find(className),
    records: () => JSON.parse(storage.getItem("aiw-study") ?? "{}").records ?? [],
  };
}

function startTask(page, { participant = "P01", task = "T1" } = {}) {
  const input = page.control("aiw-study-participant");
  input.value = participant;
  input.listeners.change();
  page.control("aiw-study-task").value = task;
  page.click(page.control("aiw-study-start"));
}

test("a task records its time and the clicks made on the page", () => {
  const page = createPage();

  startTask(page);
  page.time.now += 42_500;
  page.click(page.content);
  page.click(page.content);
  page.click(page.control("aiw-study-done"));

  const [record] = page.records();
  assert.equal(record.participant, "P01");
  assert.equal(record.condition, "baseline");
  assert.equal(record.taskSet, "A");
  assert.equal(record.task, "T1");
  assert.equal(record.outcome, "completed");
  assert.equal(record.durationMs, 42_500);
  assert.equal(record.clicks, 2);
});

test("clicks on the recorder itself are not counted", () => {
  const page = createPage();

  startTask(page);
  page.click(page.control("aiw-study-status"));
  page.click(page.control("aiw-study-failed"));

  const [record] = page.records();
  assert.equal(record.outcome, "failed");
  assert.equal(record.clicks, 0);
});

test("nothing is counted outside a task", () => {
  const page = createPage();

  page.click(page.content);
  page.dispatch("submit", { target: page.widgetRoot });

  assert.deepEqual(page.records(), []);
  assert.equal(JSON.parse(page.storage.getItem("aiw-study") ?? "null"), null);
});

test("assistant clicks, messages and results are counted separately", () => {
  const page = createPage({ condition: "assistant" });

  startTask(page, { task: "T7" });
  page.click(page.widgetRoot);
  page.click(page.content);
  page.dispatch("submit", { target: page.widgetRoot });
  page.dispatch("submit", { target: page.content });
  page.dispatch("aiw:intent-result", { detail: { status: "ok" } });
  page.dispatch("aiw:intent-result", { detail: { status: "fallback" } });
  page.dispatch("aiw:intent-result", { detail: { status: "ok" } });
  page.click(page.control("aiw-study-done"));

  const [record] = page.records();
  assert.equal(record.condition, "assistant");
  assert.equal(record.clicks, 2);
  assert.equal(record.assistantClicks, 1);
  assert.equal(record.messages, 1);
  assert.deepEqual(record.results, { ok: 2, fallback: 1 });
});

test("component previews are counted by what the user did", () => {
  const page = createPage({ condition: "assistant" });

  startTask(page, { task: "T8" });
  page.dispatch("aiw:component-preview", { detail: { action: "shown" } });
  page.dispatch("aiw:component-preview", { detail: { action: "change" } });
  page.dispatch("aiw:component-preview", { detail: { action: "shown" } });
  page.dispatch("aiw:component-preview", { detail: { action: "added" } });
  page.dispatch("aiw:component-preview", { detail: { action: "cancelled" } });
  page.click(page.control("aiw-study-done"));

  const [record] = page.records();
  assert.deepEqual(record.components, { shown: 2, change: 1, added: 1, cancelled: 1 });
  assert.deepEqual(record.suggestedComponents, {});
});

test("suggested components are counted apart from requested ones", () => {
  const page = createPage({ condition: "assistant" });

  startTask(page, { task: "T10" });
  page.dispatch("aiw:component-preview", { detail: { action: "shown", suggested: true } });
  page.dispatch("aiw:component-preview", { detail: { action: "not_now", suggested: true } });
  page.dispatch("aiw:component-preview", { detail: { action: "shown", suggested: true } });
  page.dispatch("aiw:component-preview", { detail: { action: "added", suggested: true } });
  page.dispatch("aiw:component-preview", { detail: { action: "shown", suggested: false } });
  page.click(page.control("aiw-study-done"));

  const [record] = page.records();
  assert.deepEqual(record.suggestedComponents, { shown: 2, not_now: 1, added: 1 });
  assert.deepEqual(record.components, { shown: 1 });
});

test("edits made through components and their undo are counted", () => {
  const page = createPage({ condition: "assistant" });

  startTask(page, { task: "T9" });
  page.dispatch("aiw:component-edit", { detail: { action: "saved" } });
  page.dispatch("aiw:component-edit", { detail: { action: "conflict" } });
  page.dispatch("aiw:component-edit", { detail: { action: "saved" } });
  page.dispatch("aiw:component-edit", { detail: { action: "undone" } });
  page.click(page.control("aiw-study-done"));

  const [record] = page.records();
  assert.deepEqual(record.edits, { saved: 2, conflict: 1, undone: 1 });
});

test("a task keeps running across page loads and counts them", () => {
  const storage = new FakeStorage();
  const clock = { now: 5_000 };
  const first = createPage({ storage, clock });
  startTask(first);
  first.click(first.content);

  clock.now += 10_000;
  const second = createPage({ storage, clock });
  second.click(second.content);
  second.click(second.control("aiw-study-done"));

  const [record] = second.records();
  assert.equal(record.durationMs, 10_000);
  assert.equal(record.clicks, 2);
  assert.equal(record.pageLoads, 1);
});

test("a Turbo visit mounts the recorder again and counts one page load", () => {
  const page = createPage();
  startTask(page);

  page.body.children = page.body.children.filter((child) => child.id !== "aiw-study-bar");
  page.dispatch("turbo:load");
  page.dispatch("turbo:load");
  page.rerun();
  page.click(page.control("aiw-study-done"));

  const [record] = page.records();
  assert.equal(record.pageLoads, 1);
});

test("a task needs a participant id", () => {
  const page = createPage();

  page.click(page.control("aiw-study-start"));

  assert.match(page.control("aiw-study-status").textContent, /participant id/);
  assert.equal(page.control("aiw-study-done"), null);
});

test("the next task is offered after one is recorded", () => {
  const page = createPage();

  startTask(page, { task: "P" });
  page.click(page.control("aiw-study-done"));

  assert.equal(page.control("aiw-study-task").value, "T1");
});

test("export downloads the records as JSON named after participant and condition", () => {
  const page = createPage({ condition: "assistant" });
  startTask(page, { participant: "P07" });
  page.click(page.control("aiw-study-done"));

  page.click(page.control("aiw-study-export"));

  const [link] = page.downloads;
  assert.equal(link.download, "study-P07-assistant.json");
  const exported = JSON.parse(link.href.replace(/^blob:/, ""));
  assert.equal(exported.length, 1);
  assert.equal(exported[0].participant, "P07");
});

test("records hold counts and times only, never page or chat text", () => {
  const page = createPage({ condition: "assistant" });
  startTask(page);
  page.dispatch("submit", { target: page.widgetRoot });
  page.click(page.control("aiw-study-done"));

  assert.deepEqual(Object.keys(page.records()[0]).sort(), [
    "assistantClicks",
    "clicks",
    "components",
    "condition",
    "durationMs",
    "edits",
    "messages",
    "outcome",
    "pageLoads",
    "participant",
    "results",
    "startedAt",
    "suggestedComponents",
    "task",
    "taskSet",
  ]);
});

test("clear deletes every record", () => {
  const page = createPage();
  startTask(page);
  page.click(page.control("aiw-study-done"));

  page.click(page.control("aiw-study-clear"));

  assert.equal(page.storage.getItem("aiw-study"), null);
});
