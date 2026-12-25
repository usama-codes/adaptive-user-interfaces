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

const Slots = require("../component-slots.js");

class Node {
  constructor(tag, selectors = []) {
    this.tagName = tag.toUpperCase();
    this.selectors = selectors;
    this.childNodes = [];
    this.parentNode = null;
    this.attributes = {};
    this.className = "";
  }

  get firstChild() {
    return this.childNodes[0] ?? null;
  }

  get nextSibling() {
    const siblings = this.parentNode?.childNodes ?? [];
    return siblings[siblings.indexOf(this) + 1] ?? null;
  }

  insertBefore(node, reference) {
    node.parentNode?.removeChild(node);
    const index = reference ? this.childNodes.indexOf(reference) : this.childNodes.length;
    this.childNodes.splice(index, 0, node);
    node.parentNode = this;
    return node;
  }

  appendChild(node) {
    return this.insertBefore(node, null);
  }

  removeChild(node) {
    this.childNodes.splice(this.childNodes.indexOf(node), 1);
    node.parentNode = null;
    return node;
  }

  setAttribute(name, value) {
    this.attributes[name] = String(value);
  }

  find(selector) {
    if (this.selectors.includes(selector)) return this;
    for (const child of this.childNodes) {
      const found = child.find(selector);
      if (found) return found;
    }
    return null;
  }
}

function page(pathname, build) {
  const body = new Node("body");
  build?.(body);
  const state = { pathname };
  const document = {
    body,
    querySelector: (selector) => body.find(selector),
    createElement: (tag) => new Node(tag),
  };
  return { body, document, state };
}

function fakeRenderer() {
  const rendered = [];
  return {
    rendered,
    render(container, spec, options) {
      const handle = { spec, options, destroyed: false, destroy() { this.destroyed = true; } };
      rendered.push(handle);
      return handle;
    },
  };
}

function manualClock() {
  const clock = {
    now: 0,
    timers: [],
    setTimeout(callback, delay) {
      clock.timers.push({ callback, at: clock.now + delay });
      return clock.timers.length;
    },
    clearTimeout() {},
    advance(ms) {
      clock.now += ms;
      const due = clock.timers.filter((timer) => timer.at <= clock.now);
      clock.timers = clock.timers.filter((timer) => timer.at > clock.now);
      due.forEach((timer) => timer.callback());
    },
  };
  return clock;
}

function slots(fixture, options = {}) {
  const renderer = options.renderer ?? fakeRenderer();
  const clock = options.clock ?? manualClock();
  const unplaced = [];
  const instance = Slots.create({
    document: fixture.document,
    renderer,
    pathname: () => fixture.state.pathname,
    now: () => clock.now,
    setTimeout: clock.setTimeout,
    clearTimeout: clock.clearTimeout,
    observe: false,
    runAction: options.runAction,
    onUnplaced: (spec, reason) => unplaced.push({ id: spec.id, reason }),
  });
  return { instance, renderer, clock, unplaced };
}

function spec(id, page, slot, extra = {}) {
  return { id, page, slot, title: id, ...extra };
}

function workPackagesPage(pathname = "/projects/demo/work_packages") {
  return page(pathname, (body) => {
    const space = body.appendChild(new Node("div"));
    space.appendChild(new Node("div", [".toolbar"]));
    space.appendChild(new Node("div", [".work-packages-partitioned-page--content-container"]));
  });
}

function hosts(fixture) {
  const out = [];
  const walk = (node) => {
    if (node.attributes["data-aiw-component"]) out.push(node.attributes["data-aiw-component"]);
    node.childNodes.forEach(walk);
  };
  walk(fixture.body);
  return out;
}

const examplesDir = path.join(__dirname, "../../adaptive_ui_service/schemas/component_examples");
const examples = fs.existsSync(examplesDir)
  ? fs.readdirSync(examplesDir).filter((name) => name.endsWith(".json")).map((name) =>
      JSON.parse(fs.readFileSync(path.join(examplesDir, name), "utf8"))
    )
  : [];

test("every page has a path pattern, a name and at least one slot", () => {
  for (const pageName of Object.keys(Slots.SLOTS)) {
    assert.ok(Slots.PAGE_PATHS[pageName], pageName);
    assert.ok(Slots.PAGE_NAMES[pageName], pageName);
    const slotNames = Object.keys(Slots.SLOTS[pageName]);
    assert.ok(slotNames.length >= 1 && slotNames.length <= 3, pageName);
    slotNames.forEach((slot) => assert.ok(Slots.SLOT_NAMES[slot], slot));
  }
});

test("the slot list matches the spec schema's slot enum per page", () => {
  const schema = JSON.parse(
    fs.readFileSync(path.join(__dirname, "../../adaptive_ui_service/schemas/component_spec.json"), "utf8")
  );
  const schemaSlots = Object.fromEntries(
    schema.allOf
      .filter((rule) => rule.if?.properties?.page?.const && rule.then?.properties?.slot)
      .map((rule) => [rule.if.properties.page.const, rule.then.properties.slot.enum])
  );
  const widgetSlots = Object.fromEntries(
    Object.entries(Slots.SLOTS).map(([pageName, table]) => [pageName, Object.keys(table)])
  );

  assert.deepEqual(widgetSlots, schemaSlots);
});

test("paths map to the page they show", () => {
  const cases = {
    "/projects/demo/work_packages": ["work_packages"],
    "/projects/demo/work_packages/details/12/overview": ["work_packages", "work_package"],
    "/projects/demo/work_packages/12/activity": ["work_package"],
    "/work_packages/12": ["work_package"],
    "/projects/demo/gantt": ["gantt"],
    "/projects/demo/boards/3": ["boards"],
    "/projects/demo/calendars/4": ["calendar"],
    "/projects/demo": ["project_overview"],
    "/my/page": ["my_page"],
    "/my/work/workweek-list/2026-12-23": ["time_tracking"],
    "/projects/demo/meetings": ["meetings"],
    "/projects/demo/settings": [],
  };
  for (const [pathname, pages] of Object.entries(cases)) {
    assert.deepEqual([...Slots.pagesAt(pathname)].sort(), pages.sort(), pathname);
  }
});

test("a component mounts above the work packages table", () => {
  const fixture = workPackagesPage();
  const { instance, renderer } = slots(fixture);

  instance.sync([spec("open-tasks", "work_packages", "page_top")]);

  const space = fixture.body.firstChild;
  const content = fixture.body.find(".work-packages-partitioned-page--content-container");
  const host = content.parentNode.childNodes[content.parentNode.childNodes.indexOf(content) - 1];
  assert.equal(host.attributes["data-aiw-component"], "open-tasks");
  assert.equal(host.parentNode, space);
  assert.equal(renderer.rendered.length, 1);
});

test("a placed component gets the widget's runAction, so it can edit", () => {
  const fixture = workPackagesPage();
  const runAction = async () => ({ status: "ok" });
  const { instance, renderer } = slots(fixture, { runAction });

  instance.sync([spec("open-tasks", "work_packages", "page_top")]);

  assert.equal(renderer.rendered[0].options.runAction, runAction);
});

test("several components in one slot keep their order", () => {
  const fixture = workPackagesPage();
  const { instance } = slots(fixture);

  instance.sync([
    spec("first", "work_packages", "page_top"),
    spec("second", "work_packages", "page_top"),
  ]);

  assert.deepEqual(hosts(fixture), ["first", "second"]);
});

test("components for another page are not mounted and report where they go", async () => {
  const fixture = workPackagesPage();
  const { instance, unplaced } = slots(fixture);

  instance.sync([spec("standup", "meetings", "page_top")]);

  assert.deepEqual(hosts(fixture), []);
  assert.deepEqual(await instance.placement({ id: "standup", page: "meetings" }), { status: "elsewhere", page: "meetings" });
  assert.deepEqual(unplaced, []);
});

test("removing a component from the state unmounts it and destroys its renderer", () => {
  const fixture = workPackagesPage();
  const { instance, renderer } = slots(fixture);

  instance.sync([spec("a", "work_packages", "page_top"), spec("b", "work_packages", "page_top")]);
  instance.sync([spec("b", "work_packages", "page_top")]);

  assert.deepEqual(hosts(fixture), ["b"]);
  assert.equal(renderer.rendered[0].destroyed, true);
  assert.equal(renderer.rendered[1].destroyed, false);
});

test("re-syncing the same spec does not render it again", () => {
  const fixture = workPackagesPage();
  const { instance, renderer } = slots(fixture);
  const component = spec("a", "work_packages", "page_top");

  instance.sync([component]);
  instance.sync([{ ...component }]);

  assert.equal(renderer.rendered.length, 1);
});

test("a changed spec with the same id replaces the mounted component", () => {
  const fixture = workPackagesPage();
  const { instance, renderer } = slots(fixture);

  instance.sync([spec("a", "work_packages", "page_top")]);
  instance.sync([spec("a", "work_packages", "page_top", { title: "Renamed" })]);

  assert.deepEqual(hosts(fixture), ["a"]);
  assert.equal(renderer.rendered.length, 2);
  assert.equal(renderer.rendered[0].destroyed, true);
});

test("a slot that appears late gets its component", () => {
  const fixture = page("/projects/demo/work_packages");
  const { instance, unplaced } = slots(fixture);

  instance.sync([spec("late", "work_packages", "page_top")]);
  assert.deepEqual(hosts(fixture), []);

  const space = fixture.body.appendChild(new Node("div"));
  space.appendChild(new Node("div", [".work-packages-partitioned-page--content-container"]));
  instance.check();

  assert.deepEqual(hosts(fixture), ["late"]);
  assert.deepEqual(unplaced, []);
});

test("a component comes back after Angular redraws the page", () => {
  const fixture = workPackagesPage();
  const { instance } = slots(fixture);
  instance.sync([spec("a", "work_packages", "page_top")]);

  fixture.body.removeChild(fixture.body.firstChild);
  const redrawn = fixture.body.appendChild(new Node("div"));
  redrawn.appendChild(new Node("div", [".work-packages-partitioned-page--content-container"]));
  instance.check();

  assert.equal(redrawn.firstChild.attributes["data-aiw-component"], "a");
});

test("in-page navigation unmounts the old page's components and mounts the new page's", () => {
  const fixture = workPackagesPage("/projects/demo/work_packages");
  const { instance } = slots(fixture);
  instance.sync([
    spec("table-top", "work_packages", "page_top"),
    spec("gantt-top", "gantt", "page_top"),
  ]);
  assert.deepEqual(hosts(fixture), ["table-top"]);

  fixture.state.pathname = "/projects/demo/gantt";
  instance.check();

  assert.deepEqual(hosts(fixture), ["gantt-top"]);
});

test("a slot that never appears reports once, without throwing", async () => {
  const fixture = page("/projects/demo/work_packages");
  const { instance, clock, unplaced } = slots(fixture);

  assert.doesNotThrow(() => instance.sync([spec("lost", "work_packages", "page_top")]));
  const placement = instance.placement({ id: "lost", page: "work_packages" });
  clock.advance(Slots.UNPLACED_AFTER_MS - 1);
  assert.deepEqual(unplaced, []);

  clock.advance(1);
  instance.check();

  assert.deepEqual(unplaced, [{ id: "lost", reason: "missing_slot" }]);
  assert.equal((await placement).status, "unplaced");
});

test("a slot the page does not have reports as unknown", async () => {
  const fixture = workPackagesPage();
  const { instance, unplaced } = slots(fixture);

  instance.sync([spec("bottom", "work_packages", "page_bottom")]);

  assert.deepEqual(unplaced, [{ id: "bottom", reason: "unknown_slot" }]);
  assert.equal((await instance.placement({ id: "bottom", page: "work_packages" })).status, "unplaced");
});

test("a throwing onUnplaced callback does not break placement", () => {
  const fixture = page("/projects/demo/work_packages");
  const clock = manualClock();
  const instance = Slots.create({
    document: fixture.document,
    renderer: fakeRenderer(),
    pathname: () => fixture.state.pathname,
    now: () => clock.now,
    setTimeout: clock.setTimeout,
    clearTimeout: clock.clearTimeout,
    observe: false,
    unplacedAfterMs: 0,
    onUnplaced() {
      throw new Error("chat is gone");
    },
  });

  assert.doesNotThrow(() => instance.sync([spec("x", "work_packages", "page_top")]));
});

test("stop removes every mounted component", () => {
  const fixture = workPackagesPage();
  const { instance, renderer } = slots(fixture);
  instance.sync([spec("a", "work_packages", "page_top")]);

  instance.stop();

  assert.deepEqual(hosts(fixture), []);
  assert.equal(renderer.rendered[0].destroyed, true);
});

test("the details panel prefers the split view and falls back to the full view", () => {
  const split = page("/projects/demo/work_packages/details/1/overview", (body) => {
    body.appendChild(new Node("div", [".op-work-package-split-view .work-packages--details-content"]));
  });
  const full = page("/projects/demo/work_packages/1/activity", (body) => {
    body.appendChild(new Node("div", [".work-packages-full-view--split-right > .work-packages--panel-inner"]));
  });

  for (const fixture of [split, full]) {
    const { instance } = slots(fixture);
    instance.sync([spec("panel", "work_package", "details_panel")]);
    assert.deepEqual(hosts(fixture), ["panel"]);
    assert.equal(fixture.body.firstChild.firstChild.attributes["data-aiw-slot"], "details_panel");
  }
});

test("every T6.1 example spec names a page and slot the slots module knows", () => {
  for (const example of examples) {
    assert.ok(Slots.SLOTS[example.page]?.[example.slot], `${example.id}: ${example.page}/${example.slot}`);
  }
});
