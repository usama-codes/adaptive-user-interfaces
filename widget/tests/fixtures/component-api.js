//-- copyright
// Adaptive UI for OpenProject
// Copyright (C) 2026 the Adaptive UI Team
//
// This program is free software; you can redistribute it and/or modify it under
// the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.
//++

// A small fake of OpenProject's /api/v3 for the component renderer (T6.7): the
// widget tests and widget/test-pages/components.html both use it. It answers the
// endpoints the renderer reads, with HAL bodies shaped like OpenProject's, and
// applies the few filters the example specs use so each component looks right.

(function (root) {
  "use strict";

  const DAY = 24 * 60 * 60 * 1000;

  function day(offset, now) {
    return new Date(now + offset * DAY).toISOString().slice(0, 10);
  }

  function link(title, href = `/api/v3/x/${encodeURIComponent(title)}`) {
    return title === null ? { href: null } : { href, title };
  }

  const ME = { id: 5, name: "Sam Rivera" };
  const USER_IDS = { [ME.name]: ME.id, "Ayesha Khan": 6, "Bilal Ahmed": 7 };
  const STATUSES = { New: 1, "In progress": 7, "On hold": 4, Closed: 12 };

  function userLink(name) {
    return name === null ? { href: null } : link(name, `/api/v3/users/${USER_IDS[name]}`);
  }

  function statusLink(name) {
    return link(name, `/api/v3/statuses/${STATUSES[name]}`);
  }

  // Edits made through fakeActions, and by "someone else", kept per fetch.
  function createStore() {
    return { patches: new Map(), logged: [], comments: [] };
  }

  function patched(rows, store) {
    if (!store) return rows;
    return rows.map(function (row) {
      const patch = store.patches.get(row.id);
      if (!patch) return row;
      const { _links: links = {}, ...fields } = patch;
      return { ...row, ...fields, _links: { ...row._links, ...links } };
    });
  }

  function workPackages(now, store) {
    return patched(baseWorkPackages(now), store);
  }

  function baseWorkPackages(now) {
    const rows = [
      [101, "Draft the release notes", "Task", "In progress", "Normal", ME.name, "Website relaunch", 3, false],
      [102, "Login fails when the name contains <script>alert(1)</script>", "Bug", "New", "High", "Ayesha Khan", "Website relaunch", -2, false],
      [103, "Beta launch", "Milestone", "New", "Normal", null, "Website relaunch", 12, false],
      [104, "Fix broken image upload", "Bug", "In progress", "Immediate", ME.name, "Website relaunch", -5, false],
      [105, "Write onboarding copy", "Task", "New", "Low", ME.name, "Mobile app", 8, false],
      [106, "Crash on rotate", "Bug", "On hold", "Normal", "Bilal Ahmed", "Website relaunch", 20, false],
      [107, "Public launch", "Milestone", "New", "High", null, "Website relaunch", 40, false],
      [108, "Set up CI pipeline", "Task", "Closed", "Normal", ME.name, "Website relaunch", -10, true],
      [109, "Search results are empty <b>sometimes</b>", "Bug", "New", "Normal", ME.name, "Website relaunch", 1, false],
      [110, "Design review", "Feature", "In progress", "Normal", "Ayesha Khan", "Website relaunch", 6, false],
    ];
    return rows.map(function ([id, subject, type, status, priority, assignee, project, due, closed]) {
      return {
        _type: "WorkPackage",
        id,
        subject,
        dueDate: day(due, now),
        startDate: day(due - 4, now),
        percentageDone: closed ? 100 : 30,
        lockVersion: 1,
        estimatedTime: "PT8H",
        spentTime: "PT2H30M",
        createdAt: new Date(now - 30 * DAY).toISOString(),
        _closed: closed,
        _links: {
          self: { href: `/api/v3/work_packages/${id}`, title: subject },
          type: link(type),
          status: statusLink(status),
          priority: link(priority),
          assignee: userLink(assignee),
          project: link(project),
        },
      };
    });
  }

  function timeEntries(now) {
    return [
      [1, 0, "PT2H", "Draft the release notes", "Development", "Website relaunch"],
      [2, -1, "PT1H30M", "Fix broken image upload", "Development", "Website relaunch"],
      [3, -1, "PT45M", "Design review", "Meeting", "Website relaunch"],
      [4, -2, "PT3H", "Write onboarding copy", "Documentation", "Mobile app"],
      [5, -3, "PT1H15M", "Write onboarding copy", "Documentation", "Mobile app"],
      [6, -3, "PT4H", "Set up CI pipeline", "Development", "Internal tools"],
    ].map(function ([id, offset, hours, workPackage, activity, project]) {
      return {
        _type: "TimeEntry",
        id,
        spentOn: day(offset, now),
        hours,
        comment: { format: "plain", raw: "", html: "" },
        _links: {
          user: link(ME.name),
          workPackage: link(workPackage),
          activity: link(activity),
          project: link(project),
        },
      };
    });
  }

  function meetings(now) {
    return [
      [11, "Sprint review", "Room 2.14", 1],
      [12, "Design sync", "Video call", 2],
      [13, "Planning <i>Q1</i>", "Room 1.03", 6],
    ].map(function ([id, title, location, offset]) {
      return {
        _type: "Meeting",
        id,
        title,
        location,
        startTime: new Date(now + offset * DAY + 10 * 60 * 60 * 1000).toISOString(),
        duration: 1,
        _links: { project: link("Website relaunch"), author: link(ME.name) },
      };
    });
  }

  function versions(now) {
    return [
      [21, "1.0 Beta", -20, 12, "open"],
      [22, "1.1", 13, 40, "open"],
      [23, "0.9 Alpha", -60, -21, "closed"],
    ].map(function ([id, name, start, end, status]) {
      return {
        _type: "Version",
        id,
        name,
        startDate: day(start, now),
        endDate: day(end, now),
        status,
        sharing: "none",
        _links: { definingProject: link("Website relaunch") },
      };
    });
  }

  function memberships() {
    return [
      [31, "Ayesha Khan", ["Project admin"]],
      [32, "Bilal Ahmed", ["Member", "Reviewer"]],
      [33, ME.name, ["Member"]],
      [34, "Zoe Park", ["Reader"]],
    ].map(function ([id, principal, roles]) {
      return {
        _type: "Membership",
        id,
        _links: {
          principal: link(principal),
          roles: roles.map((role) => link(role)),
          project: link("Website relaunch"),
        },
      };
    });
  }

  function news(now) {
    return [
      { _type: "News", id: 41, title: "Beta is coming", summary: "Two weeks to go.", createdAt: new Date(now - DAY).toISOString() },
    ];
  }

  function title(row, field) {
    if (field in row && typeof row[field] !== "object") {
      return row[field];
    }
    return row._links?.[field]?.title ?? null;
  }

  // The filters the example specs use; others pass every row.
  function matches(row, filter, now) {
    const [[field, { operator, values }]] = Object.entries(filter);
    const value = title(row, field);
    if (field === "status" && operator === "o") {
      return !row._closed;
    }
    if (field === "status" && operator === "c") {
      return Boolean(row._closed);
    }
    if (field === "isMilestone") {
      return (title(row, "type") === "Milestone") === (values[0] === "t");
    }
    if ((field === "assignee" || field === "user") && operator === "=" && values.includes("me")) {
      return title(row, field) === ME.name;
    }
    if (field === "dueDate" && operator === "<t-") {
      return value !== null && value <= day(-Number(values[0] ?? 0), now);
    }
    if (field === "dueDate" && operator === "<t+") {
      return value !== null && value >= day(0, now) && value <= day(Number(values[0] ?? 0), now);
    }
    if (field === "time" && operator === "upcoming") {
      return new Date(row.startTime).getTime() > now;
    }
    if (field === "project") {
      return true; // every row belongs to the fake project
    }
    if (operator === "=" && field !== "spentOn") {
      return values.includes(String(value));
    }
    return true;
  }

  const PRIORITY_ORDER = ["Low", "Normal", "High", "Immediate"];

  function sortValue(row, field) {
    const value = title(row, field);
    return field === "priority" ? PRIORITY_ORDER.indexOf(value) : value ?? "";
  }

  function collection(elements, params, now) {
    let rows = elements;
    const filters = JSON.parse(params.get("filters") ?? "[]");
    rows = rows.filter((row) => filters.every((filter) => matches(row, filter, now)));
    const sortBy = JSON.parse(params.get("sortBy") ?? "[]");
    sortBy
      .slice()
      .reverse()
      .forEach(function ([field, direction]) {
        rows = rows.slice().sort(function (a, b) {
          const left = sortValue(a, field);
          const right = sortValue(b, field);
          const order = left < right ? -1 : left > right ? 1 : 0;
          return direction === "desc" ? -order : order;
        });
      });
    const pageSize = Number(params.get("pageSize") ?? 20);
    const page = rows.slice(0, pageSize);
    return {
      _type: "Collection",
      total: rows.length,
      count: page.length,
      pageSize,
      offset: 1,
      _embedded: { elements: page.map(({ _closed, ...row }) => row) },
    };
  }

  function form(row) {
    const milestone = row._links.type.title === "Milestone";
    const schema = {
      status: {
        type: "Status",
        writable: true,
        required: true,
        _links: { allowedValues: Object.keys(STATUSES).map(statusLink) },
      },
      assignee: {
        type: "User",
        writable: true,
        required: false,
        _links: { allowedValues: { href: "/api/v3/projects/7/available_assignees" } },
      },
      percentageDone: { type: "Integer", writable: true },
    };
    if (milestone) {
      schema.date = { type: "Date", writable: true };
    } else {
      schema.startDate = { type: "Date", writable: true };
      schema.dueDate = { type: "Date", writable: true };
    }
    return { _type: "Form", _embedded: { payload: { lockVersion: row.lockVersion }, schema } };
  }

  function assignees() {
    return Object.entries(USER_IDS).map(([name, id]) => ({
      _type: "User",
      id,
      name,
      _links: { self: { href: `/api/v3/users/${id}`, title: name } },
    }));
  }

  const ROUTES = [
    [/^\/api\/v3\/(projects\/\d+\/)?work_packages$/, workPackages],
    [/^\/api\/v3\/time_entries$/, timeEntries],
    [/^\/api\/v3\/meetings$/, meetings],
    [/^\/api\/v3\/(projects\/\d+\/)?versions$/, versions],
    [/^\/api\/v3\/memberships$/, memberships],
    [/^\/api\/v3\/news$/, news],
  ];

  // { status, body } for this request.
  function respond(url, { now = Date.now(), store = null, method = "GET" } = {}) {
    const parsed = new URL(url, "http://openproject.test");
    const formPath = /^\/api\/v3\/work_packages\/(\d+)\/form$/.exec(parsed.pathname);
    if (formPath && method === "POST") {
      const row = workPackages(now, store).find((item) => item.id === Number(formPath[1]));
      return row ? { status: 200, body: form(row) } : { status: 404, body: { _type: "Error" } };
    }
    if (/^\/api\/v3\/projects\/\d+\/available_assignees$/.test(parsed.pathname)) {
      const elements = assignees();
      return { status: 200, body: { _type: "Collection", total: elements.length, count: elements.length, _embedded: { elements } } };
    }
    if (parsed.pathname === "/api/v3/work_packages" || /^\/api\/v3\/projects\/\d+\/work_packages$/.test(parsed.pathname)) {
      return { status: 200, body: collection(workPackages(now, store), parsed.searchParams, now) };
    }
    if (parsed.pathname === "/api/v3/users/me") {
      return { status: 200, body: { _type: "User", id: ME.id, name: ME.name, login: "sam", firstName: "Sam", lastName: "Rivera" } };
    }
    const route = ROUTES.find(([pattern]) => pattern.test(parsed.pathname));
    if (!route) {
      return { status: 404, body: { _type: "Error", message: "Not found" } };
    }
    return { status: 200, body: collection(route[1](now), parsed.searchParams, now) };
  }

  function response(status, body) {
    return {
      ok: status >= 200 && status < 300,
      status,
      json: () => Promise.resolve(JSON.parse(JSON.stringify(body))),
    };
  }

  // A fetch() over respond(). `status` forces every answer (e.g. 403).
  function fakeFetch({ status = null, delay = 0, now, store = createStore() } = {}) {
    const calls = [];
    const fetch = function (url, init = {}) {
      calls.push({ url, init });
      const answer =
        status === null
          ? respond(url, { now, store, method: init.method ?? "GET" })
          : { status, body: { _type: "Error", errorIdentifier: "urn:openproject-org:api:v3:errors:MissingPermission" } };
      return new Promise(function (resolve, reject) {
        const finish = () => resolve(response(answer.status, answer.body));
        if (init.signal?.aborted) {
          reject(Object.assign(new Error("Aborted"), { name: "AbortError" }));
        } else if (delay) {
          setTimeout(finish, delay);
        } else {
          finish();
        }
      });
    };
    fetch.calls = calls;
    fetch.store = store;
    return fetch;
  }

  const CELL_FIELDS = {
    change_status: "status",
    change_assignee: "assignee",
    change_start_date: "startDate",
    change_finish_date: "dueDate",
    change_progress: "percentageDone",
  };

  function patchFor(field, value) {
    if (field === "status") {
      const name = Object.keys(STATUSES).find((key) => `/api/v3/statuses/${STATUSES[key]}` === value?.href);
      return { _links: { status: statusLink(name) } };
    }
    if (field === "assignee") {
      const name = Object.keys(USER_IDS).find((key) => `/api/v3/users/${USER_IDS[key]}` === value?.href);
      return { _links: { assignee: value === null ? { href: null } : userLink(name) } };
    }
    return { [field]: value };
  }

  function apply(store, row, patch) {
    const previous = store.patches.get(row.id) ?? {};
    store.patches.set(row.id, {
      ...previous,
      ...patch,
      _links: { ...(previous._links ?? {}), ...(patch._links ?? {}) },
      lockVersion: row.lockVersion + 1,
    });
  }

  // A stand-in for the service's POST /actions/run (T7.4): it applies the edit to the
  // fetch's store, so the next read shows it. `mode` "forbidden" answers 403.
  function fakeActions(fetch, { mode = () => "ok", now = Date.now() } = {}) {
    const requests = [];
    const runAction = async function (request) {
      requests.push(request);
      if (mode() === "forbidden") {
        return { status: "forbidden" };
      }
      const row = workPackages(now, fetch.store).find((item) => item.id === request.workPackageId);
      if (!row) {
        return { status: "error" };
      }
      if (request.action === "log_time") {
        fetch.store.logged.push({ workPackageId: row.id, ...request.value });
        return { status: "ok", workPackage: null };
      }
      if (request.action === "add_comment") {
        fetch.store.comments.push({ workPackageId: row.id, ...request.value });
        return { status: "ok", workPackage: null };
      }
      const field = CELL_FIELDS[request.action];
      if (request.lockVersion !== row.lockVersion) {
        const current = field in row ? row[field] : row._links[field]?.title;
        return { status: "conflict", currentText: current == null ? "none" : String(current) };
      }
      apply(fetch.store, row, patchFor(field, request.value));
      return { status: "ok", edit: { action: request.action, work_package_id: row.id } };
    };
    runAction.requests = requests;
    return runAction;
  }

  // Another user's edit: the row changes and its lockVersion moves on.
  function changeBySomeoneElse(fetch, id, field, value, { now = Date.now() } = {}) {
    const row = workPackages(now, fetch.store).find((item) => item.id === id);
    apply(fetch.store, row, patchFor(field, value));
  }

  const api = { respond, fakeFetch, fakeActions, changeBySomeoneElse, createStore, response, ME, STATUSES, USER_IDS };
  root.AdaptiveComponentFixtures = api;
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
