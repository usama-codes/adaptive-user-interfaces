//-- copyright
// Adaptive UI for OpenProject
// Copyright (C) 2026 the Adaptive UI Team
//
// This program is free software; you can redistribute it and/or modify it under
// the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.
//++

(function (root) {
  "use strict";

  const PARTITIONED_CONTENT = ".work-packages-partitioned-page--content-container";
  const DETAILS = "(?:/details/\\d+(?:/[^/]*)?)?/?$";

  // Keep in step with PAGE_SLOTS in adaptive_ui_service/app/models/component_spec.py.
  const SLOTS = {
    work_packages: { page_top: [{ selector: PARTITIONED_CONTENT, where: "before", capped: true }] },
    gantt: { page_top: [{ selector: PARTITIONED_CONTENT, where: "before", capped: true }] },
    boards: { page_top: [{ selector: PARTITIONED_CONTENT, where: "before", capped: true }] },
    calendar: { page_top: [{ selector: PARTITIONED_CONTENT, where: "before", capped: true }] },
    work_package: {
      page_top: [{ selector: ".work-packages-full-view--split-container", where: "before" }],
      page_bottom: [{ selector: ".work-packages-full-view--split-left wp-single-view", where: "after" }],
      details_panel: [
        { selector: ".op-work-package-split-view .work-packages--details-content", where: "prepend" },
        { selector: ".work-packages-full-view--split-right > .work-packages--panel-inner", where: "prepend" },
      ],
    },
    project_overview: {
      page_top: [{ selector: "#content-body > .op-grid-page", where: "before" }],
      page_bottom: [{ selector: "#content-body > .op-grid-page", where: "after" }],
    },
    my_page: {
      page_top: [{ selector: "#content-body > opce-my-page", where: "before" }],
      page_bottom: [{ selector: "#content-body > opce-my-page", where: "after" }],
    },
    time_tracking: {
      page_top: [{ selector: "#my-work-view sub-header", where: "after" }],
      page_bottom: [{ selector: "turbo-frame#my-work-view", where: "append" }],
    },
    meetings: {
      page_top: [{ selector: "turbo-frame#meetings-index-results", where: "before" }],
      page_bottom: [{ selector: "turbo-frame#meetings-index-results", where: "after" }],
    },
  };

  const PAGE_PATHS = {
    work_package: /\/work_packages\/\d+(?:\/|$)|\/details\/\d+(?:\/|$)/,
    work_packages: new RegExp(`^/projects/[^/]+/work_packages${DETAILS}`),
    gantt: new RegExp(`^/projects/[^/]+/gantt${DETAILS}`),
    boards: new RegExp(`^/projects/[^/]+/boards/\\d+${DETAILS}`),
    calendar: new RegExp(`^/projects/[^/]+/calendars/(?:\\d+|new)${DETAILS}`),
    project_overview: /^\/projects\/[^/]+\/?$/,
    my_page: /^\/my\/page\/?$/,
    time_tracking: /^\/my\/(?:work|time-tracking)(?:\/|$)/,
    meetings: /^(?:\/projects\/[^/]+)?\/meetings\/?$/,
  };

  const PAGE_NAMES = {
    work_packages: "work packages table",
    work_package: "work package",
    boards: "board",
    gantt: "Gantt chart",
    calendar: "calendar",
    project_overview: "project overview",
    my_page: "My page",
    time_tracking: "time tracking page",
    meetings: "meetings page",
  };

  const SLOT_NAMES = {
    page_top: "the top of the page",
    page_bottom: "the bottom of the page",
    details_panel: "the details panel",
  };

  const UNPLACED_AFTER_MS = 15000;
  const RECHECK_MS = 50;

  function pagesAt(pathname) {
    return new Set(
      Object.keys(PAGE_PATHS).filter((page) => PAGE_PATHS[page].test(pathname ?? ""))
    );
  }

  function keyOf(spec) {
    return `${spec.page}:${spec.id}`;
  }

  function knownSlot(spec) {
    return Boolean(SLOTS[spec?.page]?.[spec?.slot]);
  }

  function findAnchor(document, spec) {
    for (const rule of SLOTS[spec.page][spec.slot]) {
      const element = document.querySelector(rule.selector);
      if (element) {
        return { element, rule };
      }
    }
    return null;
  }

  function placedInOrder(hosts, anchor) {
    const { element, rule } = anchor;
    const chained = hosts.every((host, index) => index === 0 || hosts[index - 1].nextSibling === host);
    const first = hosts[0];
    const last = hosts[hosts.length - 1];
    if (!chained) return false;
    switch (rule.where) {
      case "before":
        return last.nextSibling === element;
      case "after":
        return element.nextSibling === first;
      case "prepend":
        return element.firstChild === first;
      default:
        return first.parentNode === element && last.nextSibling === null;
    }
  }

  function insertAll(hosts, anchor) {
    const { element, rule } = anchor;
    hosts.forEach((host) => host.parentNode?.removeChild(host));
    const parent = rule.where === "before" || rule.where === "after" ? element.parentNode : element;
    const reference = {
      before: element,
      after: element.nextSibling,
      prepend: element.firstChild,
      append: null,
    }[rule.where];
    hosts.forEach((host) => parent.insertBefore(host, reference));
  }

  function create(options = {}) {
    const document = options.document ?? root.document;
    const renderer = options.renderer ?? root.AdaptiveComponentRenderer;
    const currentPath = options.pathname ?? (() => root.location?.pathname ?? "");
    const now = options.now ?? (() => Date.now());
    const schedule = options.setTimeout ?? root.setTimeout?.bind(root);
    const unschedule = options.clearTimeout ?? root.clearTimeout?.bind(root);
    const unplacedAfter = options.unplacedAfterMs ?? UNPLACED_AFTER_MS;
    const onUnplaced = options.onUnplaced ?? function () {};

    let wanted = [];
    let visitPath = null;
    let timer = null;
    let observer = null;
    let stopped = false;
    const mounted = new Map();
    const missingSince = new Map();
    const reported = new Set();
    const waiters = new Map();

    function settle(key, result) {
      (waiters.get(key) ?? []).forEach((resolve) => resolve(result));
      waiters.delete(key);
    }

    function unmount(key) {
      const entry = mounted.get(key);
      if (!entry) return;
      entry.handle?.destroy();
      entry.host.parentNode?.removeChild(entry.host);
      mounted.delete(key);
    }

    function hostFor(spec) {
      const json = JSON.stringify(spec);
      const existing = mounted.get(keyOf(spec));
      if (existing && existing.json === json) {
        return existing.host;
      }
      unmount(keyOf(spec));

      const host = document.createElement("div");
      const capped = SLOTS[spec.page][spec.slot].some((rule) => rule.capped);
      host.className = `aiw-slot aiw-slot--${spec.slot}${capped ? " aiw-slot--capped" : ""}`;
      host.setAttribute("data-aiw-component", spec.id);
      host.setAttribute("data-aiw-page", spec.page);
      host.setAttribute("data-aiw-slot", spec.slot);
      const mount = document.createElement("div");
      host.appendChild(mount);
      const handle = renderer.render(mount, spec, {
        projectId: options.projectId,
        document,
        runAction: options.runAction,
      });
      mounted.set(keyOf(spec), { host, handle, json });
      return host;
    }

    function startVisit(pathname) {
      visitPath = pathname;
      missingSince.clear();
      reported.clear();
    }

    function reconcile() {
      if (stopped) return;
      timer = null;
      const pathname = currentPath();
      if (pathname !== visitPath) {
        startVisit(pathname);
      }

      const pages = pagesAt(pathname);
      const here = wanted.filter((spec) => pages.has(spec.page) && knownSlot(spec));
      const hereKeys = new Set(here.map(keyOf));
      [...mounted.keys()].filter((key) => !hereKeys.has(key)).forEach(unmount);

      wanted
        .filter((spec) => !pages.has(spec.page))
        .forEach((spec) => settle(keyOf(spec), { status: "elsewhere", page: spec.page }));
      wanted
        .filter((spec) => pages.has(spec.page) && !knownSlot(spec))
        .forEach((spec) => report(spec, "unknown_slot"));

      const bySlot = new Map();
      here.forEach(function (spec) {
        const key = `${spec.page}:${spec.slot}`;
        bySlot.set(key, [...(bySlot.get(key) ?? []), spec]);
      });

      let waiting = Infinity;
      bySlot.forEach(function (specs) {
        const anchor = findAnchor(document, specs[0]);
        if (!anchor) {
          specs.forEach(function (spec) {
            if (!missingSince.has(keyOf(spec))) missingSince.set(keyOf(spec), now());
            const left = missingSince.get(keyOf(spec)) + unplacedAfter - now();
            if (left <= 0) {
              report(spec, "missing_slot");
            } else {
              waiting = Math.min(waiting, left);
            }
          });
          return;
        }

        const hosts = specs.map(hostFor);
        if (!placedInOrder(hosts, anchor)) {
          insertAll(hosts, anchor);
        }
        specs.forEach(function (spec) {
          missingSince.delete(keyOf(spec));
          settle(keyOf(spec), { status: "placed", page: spec.page });
        });
      });

      if (waiting !== Infinity && schedule) {
        timer = schedule(reconcile, waiting);
      }
    }

    function report(spec, reason) {
      settle(keyOf(spec), { status: "unplaced", page: spec.page, reason });
      if (reported.has(keyOf(spec))) return;
      reported.add(keyOf(spec));
      try {
        onUnplaced(spec, reason);
      } catch (error) {
        root.console?.warn?.("Adaptive assistant could not report a component", error);
      }
    }

    function requestCheck() {
      if (stopped || !schedule) return;
      if (timer !== null) unschedule?.(timer);
      timer = schedule(reconcile, RECHECK_MS);
    }

    function sync(specs) {
      wanted = (Array.isArray(specs) ? specs : []).filter(
        (spec) => spec && typeof spec.id === "string" && typeof spec.page === "string"
      );
      const keys = new Set(wanted.map(keyOf));
      [...mounted.keys()].filter((key) => !keys.has(key)).forEach(unmount);
      reconcile();
    }

    function placement(spec) {
      const key = keyOf(spec);
      return new Promise(function (resolve) {
        waiters.set(key, [...(waiters.get(key) ?? []), resolve]);
        reconcile();
      });
    }

    function stop() {
      stopped = true;
      observer?.disconnect();
      if (timer !== null) unschedule?.(timer);
      [...mounted.keys()].forEach(unmount);
      waiters.forEach((list, key) => settle(key, { status: "stopped" }));
    }

    if (options.observe !== false && typeof root.MutationObserver === "function" && document.body) {
      observer = new root.MutationObserver(requestCheck);
      observer.observe(document.body, { childList: true, subtree: true });
    }

    return {
      sync,
      placement,
      check: reconcile,
      refresh: () => mounted.forEach((entry) => entry.handle?.refresh?.()),
      stop,
      mountedIds: () => [...mounted.keys()],
    };
  }

  const api = { create, pagesAt, SLOTS, PAGE_PATHS, PAGE_NAMES, SLOT_NAMES, UNPLACED_AFTER_MS };
  root.AdaptiveComponentSlots = api;
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
