//-- copyright
// Adaptive UI for OpenProject
// Copyright (C) 2026 the Adaptive UI Team
//
// This program is free software; you can redistribute it and/or modify it under
// the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.
//++

(function () {
  "use strict";

  const APPLIED_STYLE_ID = "aiw-applied-changes";
  const SAFE_NAME = /^[A-Za-z][\w-]*$/;
  const SAFE_SELECTOR = /^[#.][A-Za-z][\w-]*$/;
  const COMPONENT_ID = /^[a-z][a-z0-9_-]{0,47}$/;
  // Keep in step with PERSONAL_PAGES in adaptive_ui_service/app/models/component_spec.py.
  const PERSONAL_PAGES = ["my_page", "time_tracking"];

  function componentKey(page, id) {
    return `${page}:${id}`;
  }

  // Capability targets that differ from OpenProject's own names.
  const COLUMN_IDS = { assignedTo: "assignee" };
  const PANEL_SELECTORS = {
    "#time-chart-panel": "#grids-widgets-project-timeline-box",
  };
  const WIDGET_BOX_IDS = {
    project_summary: "grids-widgets-project-status-box",
    project_description: "grids-widgets-description-box",
    work_packages_graph: "grids-widgets-project-timeline-box",
    // Widgets from other modules are not prefixed with "grids-widgets-".
    meetings: "meetings-widgets-meetings-box",
    budget_totals: "budgets-widgets-budget-totals-box",
    budget_by_cost_type: "budgets-widgets-budget-by-cost-type-box",
    actual_costs: "costs-widgets-actual-costs-box",
  };
  const VIEW_PATHS = {
    list: "work_packages",
    gantt: "gantt",
    board: "boards",
    calendar: "calendars",
  };
  const WORK_PACKAGE_LIST_PATH = /^\/projects\/[^/]+\/work_packages\/?$/;
  // A saved calendar or board; the id is the calendar's query or the board's grid.
  const CALENDAR_PATH = /^\/projects\/[^/]+\/calendars\/(\d+)\/?$/;
  const BOARD_PATH = /^\/projects\/[^/]+\/boards\/(\d+)\/?$/;
  // The calendar and boards take filters only (T7.3).
  const QUERY_PAGES = {
    work_packages: { key: "query", page: "work packages table", selector: ".work-packages-split-view" },
    calendar: { key: "calendarQuery", page: "calendar", selector: ".op-wp-calendar" },
    board: { key: "boardQuery", page: "boards", selector: ".board--container" },
  };
  // The cview the calendar reads from its URL (op-work-packages-calendar.service.ts).
  const CALENDAR_VIEWS = { month: "dayGridMonth", week: "dayGridWeek" };
  const API_HEADERS = {
    Accept: "application/hal+json",
    "X-Requested-With": "XMLHttpRequest",
  };
  // A navigation we started is not repeated within this time, so a page that
  // drops query_props from its URL cannot send us into a reload loop.
  const QUERY_RETRY_MS = 10000;

  function lastSegment(href) {
    if (typeof href !== "string") {
      return null;
    }

    const segment = href.split("?")[0].split("/").pop();
    return segment ? decodeURIComponent(segment) : null;
  }

  function filterValues(filter) {
    const links = filter._links?.values;

    if (Array.isArray(links) && links.length > 0) {
      return links.map((link) => lastSegment(link.href)).filter((v) => v !== null);
    }

    return (Array.isArray(filter.values) ? filter.values : []).map((value) =>
      typeof value === "boolean" ? (value ? "t" : "f") : String(value)
    );
  }

  // Converts an API v3 query into the query_props the work-package list reads
  // from its URL.
  function queryProps(query) {
    const links = query?._links ?? {};
    const props = {
      c: (links.columns ?? []).map((link) => lastSegment(link.href)).filter(Boolean),
      hi: Boolean(query?.showHierarchies),
      g: lastSegment(links.groupBy?.href) ?? "",
      t: (links.sortBy ?? [])
        .map((link) => (lastSegment(link.href) ?? "").replace(/-(asc|desc)$/, ":$1"))
        .filter(Boolean)
        .join(","),
      f: (query?.filters ?? [])
        .map((filter) => ({
          n: lastSegment(filter._links?.filter?.href),
          o: lastSegment(filter._links?.operator?.href),
          v: filterValues(filter),
        }))
        .filter((filter) => filter.n && filter.o),
    };

    if (query?.sums) props.s = true;
    if (typeof query?.includeSubprojects === "boolean") {
      props.is = query.includeSubprojects;
    }

    return props;
  }

  function hasQueryChanges(state) {
    return (
      [...state.columns.values()].some((visible) => visible) ||
      state.query.filters.size > 0 ||
      state.query.sortBy !== undefined ||
      state.query.groupBy !== undefined
    );
  }

  // A composite's steps, or the change itself.
  function steps(change) {
    return change?.action === "composite" && Array.isArray(change.value)
      ? change.value
      : [change];
  }

  function changesQuery(change) {
    return steps(change).some(
      (step) =>
        step?.action === "set_query" ||
        step?.action === "set_calendar_view" ||
        (step?.action === "set_column_visibility" && step.value === true)
    );
  }

  // Filters replace any filter on the same field; a null filter removes it.
  function withFilters(props, filters) {
    const next = { ...props, f: (props.f ?? []).filter((filter) => !filters.has(filter.n)) };

    filters.forEach(function (filter, field) {
      if (filter) next.f.push({ n: field, o: filter.operator, v: filter.values });
    });

    return next;
  }

  // The same for a board's API v3 filters, [{ status: { operator, values } }].
  function withBoardFilters(filters, changes) {
    const next = filters.filter(
      (entry) => !Object.keys(entry ?? {}).some((name) => changes.has(name))
    );

    changes.forEach(function (filter, field) {
      if (filter) next.push({ [field]: { operator: filter.operator, values: filter.values } });
    });

    return next;
  }

  function withQueryChanges(props, state, allowedColumns) {
    const next = { ...props, c: [...(props.c ?? [])] };
    const unavailable = [];
    const { filters, sortBy, groupBy } = state.query;

    if (filters.size > 0) next.f = withFilters(props, filters).f;
    if (sortBy !== undefined) next.t = sortBy;
    if (groupBy !== undefined) next.g = groupBy;
    // OpenProject rejects a grouped query that also shows hierarchies.
    if (groupBy) next.hi = false;

    state.columns.forEach(function (visible, column) {
      if (!visible || next.c.includes(column)) {
        return;
      }

      if (!allowedColumns.has(column)) {
        unavailable.push(column);
        return;
      }

      next.c.push(column);
    });

    return { props: next, unavailable: unavailable };
  }

  // The overview's widgets in the order OpenProject renders them (see
  // project_overview_grid_component.html.erb). Boxes of disabled modules are
  // simply absent; other boxes, such as project attributes, come after these.
  const DEFAULT_WIDGET_ORDER = [
    "grids-widgets-description-box",
    "grids-widgets-project-status-box",
    "grids-widgets-project-timeline-box",
    "grids-widgets-subitems-box",
    "meetings-widgets-meetings-box",
    "grids-widgets-members-box",
    "grids-widgets-news-box",
    "budgets-widgets-budget-totals-box",
    "budgets-widgets-budget-by-cost-type-box",
    "costs-widgets-actual-costs-box",
  ];
  // The diff schema checks query changes in full; this only keeps values that
  // are safe to put in the URL.
  // Every operator OpenProject's work-package filters use (QUERY_OPERATORS in
  // the service's option catalogue).
  const QUERY_OPERATORS = new Set([
    "o", "c", "*", "!*", "=", "!", "&=", "~", "!~", "**", "ow", "l",
    "<t-", ">t-", "t-", "<t+", ">t+", "t+", "t", "w",
    "=d", "<>d", ">d", "<d", ">=d", ">=", "<=", "<", ">",
  ]);
  // Plain text without markup characters, e.g. a status id, a date or a word.
  const QUERY_VALUE = /^[^\u0000-\u001f<>"`\\]{0,100}$/;
  const WIDGET_POSITION = /^(top|bottom|(before|after):([a-z][a-z_]*))$/;

  // The project timeline reads these attributes (project-timeline-graph.component.ts);
  // nothing is written to the widget's settings.
  const CHART_TARGET = "#time-chart-panel";
  const CHART_GRAPH = "opce-project-timeline-graph";
  const CHART_GROUPINGS = new Set(["day", "week", "month"]);
  const ISO_DATE = /^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$/;
  const GROUP_HEADER = ".wp-table--group-header";
  const GROUP_WAIT_MS = 30000;
  // A fast-path reply arrives in well under a second; a longer wait means the
  // request went to the language model or the slow path (T5.9).
  const WORKING_DELAY_MS = 1000;
  const INPUT_PLACEHOLDER = "Ask or change this page…";
  const WORKING_MESSAGE = "Working on it…";
  const DRAG_THRESHOLD_PX = 4;
  const LAUNCHER_POSITION_KEY = "aiw-position:launcher";
  // The command bar replaced the 360×480 panel (T7.10); a place saved for the
  // old panel would put the bar somewhere odd, so it has its own key.
  const PANEL_POSITION_KEY = "aiw-position:bar";
  // The conversation is kept for the browser tab, so a change that reloads the
  // page does not lose the reply. Whether the bar is open is kept per user.
  const MAX_STORED_MESSAGES = 50;
  // A conversation idle this long is over; the next message starts a new one (T7.11).
  const CONVERSATION_IDLE_MS = 30 * 60 * 1000;
  // The replies above the bar fade this long after the last activity, unless
  // the pointer or focus is on the bar.
  const SHEET_FADE_MS = 6000;

  function isoDate(date) {
    return date.toISOString().slice(0, 10);
  }

  function addDays(date, days) {
    return new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth(), date.getUTCDate() + days));
  }

  function monthStart(date, offset = 0) {
    return new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + offset, 1));
  }

  function quarterStart(date, offset = 0) {
    const month = Math.floor(date.getUTCMonth() / 3) * 3 + offset * 3;
    return new Date(Date.UTC(date.getUTCFullYear(), month, 1));
  }

  const DATE_RANGE_PRESETS = {
    last_7_days: (today) => [addDays(today, -7), today],
    last_14_days: (today) => [addDays(today, -14), today],
    last_30_days: (today) => [addDays(today, -30), today],
    last_90_days: (today) => [addDays(today, -90), today],
    this_week: (today) => {
      const monday = addDays(today, -((today.getUTCDay() + 6) % 7));
      return [monday, addDays(monday, 6)];
    },
    this_month: (today) => [monthStart(today), addDays(monthStart(today, 1), -1)],
    last_month: (today) => [monthStart(today, -1), addDays(monthStart(today), -1)],
    this_quarter: (today) => [quarterStart(today), addDays(quarterStart(today, 1), -1)],
    last_quarter: (today) => [quarterStart(today, -1), addDays(quarterStart(today), -1)],
    this_year: (today) => [
      new Date(Date.UTC(today.getUTCFullYear(), 0, 1)),
      new Date(Date.UTC(today.getUTCFullYear(), 11, 31)),
    ],
    next_30_days: (today) => [today, addDays(today, 30)],
    next_90_days: (today) => [today, addDays(today, 90)],
  };

  // A preset name or { from, to } as dates, or null when the range is unusable.
  function chartDateRange(value, now) {
    if (typeof value === "string" && Object.hasOwn(DATE_RANGE_PRESETS, value)) {
      const today = new Date(Date.UTC(now.getFullYear(), now.getMonth(), now.getDate()));
      const [from, to] = DATE_RANGE_PRESETS[value](today);
      return { from: isoDate(from), to: isoDate(to) };
    }

    if (
      value &&
      typeof value === "object" &&
      ISO_DATE.test(value.from ?? "") &&
      ISO_DATE.test(value.to ?? "") &&
      value.from <= value.to
    ) {
      return { from: value.from, to: value.to };
    }

    return null;
  }

  function setGroupsCollapsed(state, change, collapsed) {
    if (change.target !== "work_packages" || change.value !== undefined) {
      return null;
    }

    state.groupsCollapsed = collapsed;
    return { selector: GROUP_HEADER, page: "grouped work packages table" };
  }

  function widgetBoxId(target) {
    if (WIDGET_BOX_IDS[target]) {
      return WIDGET_BOX_IDS[target];
    }

    return SAFE_NAME.test(target)
      ? `grids-widgets-${target.replace(/_/g, "-")}-box`
      : null;
  }

  // Each handler records a change in the UI state and returns where it shows,
  // or null when the change cannot be applied.
  const CHANGE_HANDLERS = {
    set_column_visibility(state, change) {
      const column = COLUMN_IDS[change.target] || change.target;

      if (!SAFE_NAME.test(column) || typeof change.value !== "boolean") {
        return null;
      }

      // Map#set keeps a column's first position, so delete first: the column
      // shown last is added to the table last.
      state.columns.delete(column);
      state.columns.set(column, change.value);
      return {
        selector: `.wp-table--cell-td.${column}`,
        page: "work packages table",
        column: column,
        query: change.value,
      };
    },

    toggle_visibility(state, change) {
      const selector = PANEL_SELECTORS[change.target] || change.target;

      if (!SAFE_SELECTOR.test(selector) || typeof change.value !== "boolean") {
        return null;
      }

      state.panels.set(selector, change.value);
      return { selector: selector, page: "project overview" };
    },

    // The value says where the widget goes: "top" (also when missing),
    // "bottom", or "before:<widget>" / "after:<widget>".
    move_widget(state, change) {
      const boxId = widgetBoxId(change.target);
      const position = WIDGET_POSITION.exec(change.value ?? "top");
      const anchorId = position?.[3] ? widgetBoxId(position[3]) : null;

      if (!boxId || !position || (position[3] && !anchorId)) {
        return null;
      }

      state.widgetMoves.push({
        boxId: boxId,
        where: position[2] ?? position[1],
        anchorId: anchorId,
      });
      return { selector: `#${boxId}`, page: "project overview" };
    },

    // Filters replace any filter on the same field; sort and grouping replace
    // the table's. `group_by: null` removes the grouping. The calendar and
    // boards keep filters of their own and take nothing else.
    set_query(state, change) {
      const query = change.value;
      const target = Object.hasOwn(QUERY_PAGES, change.target) ? QUERY_PAGES[change.target] : null;

      if (!target || !query || typeof query !== "object") {
        return null;
      }

      if (
        change.target !== "work_packages" &&
        Object.keys(query).some((key) => key !== "filters" && key !== "remove_filters")
      ) {
        return null;
      }

      const filters = Array.isArray(query.filters) ? query.filters : [];
      const removed = Array.isArray(query.remove_filters) ? query.remove_filters : [];
      const sort = query.sort_by;
      const valid =
        filters.every(
          (filter) =>
            SAFE_NAME.test(filter?.field ?? "") &&
            QUERY_OPERATORS.has(filter.operator) &&
            Array.isArray(filter.values) &&
            filter.values.every((value) => QUERY_VALUE.test(value))
        ) &&
        removed.every((field) => SAFE_NAME.test(field ?? "")) &&
        (sort === undefined ||
          (SAFE_NAME.test(sort?.field ?? "") && ["asc", "desc"].includes(sort.direction))) &&
        (query.group_by === undefined ||
          query.group_by === null ||
          SAFE_NAME.test(query.group_by));

      if (!valid) {
        return null;
      }

      const bucket = state[target.key];
      removed.forEach((field) => bucket.filters.set(field, null));
      filters.forEach(function (filter) {
        bucket.filters.delete(filter.field);
        bucket.filters.set(filter.field, {
          operator: filter.operator,
          values: filter.values,
        });
      });
      if (sort) bucket.sortBy = `${sort.field}:${sort.direction}`;
      if (query.group_by !== undefined) bucket.groupBy = query.group_by ?? "";

      return { selector: target.selector, page: target.page, query: true };
    },

    set_calendar_view(state, change) {
      if (change.target !== "calendar" || !Object.hasOwn(CALENDAR_VIEWS, change.value)) {
        return null;
      }

      state.calendarView = change.value;
      return { selector: QUERY_PAGES.calendar.selector, page: "calendar", query: true };
    },

    add_component(state, change) {
      const spec = change.value;

      if (
        !spec ||
        typeof spec !== "object" ||
        !COMPONENT_ID.test(change.target ?? "") ||
        spec.id !== change.target ||
        typeof spec.page !== "string" ||
        typeof spec.slot !== "string"
      ) {
        return null;
      }

      const key = componentKey(spec.page, spec.id);
      state.components.delete(key);
      state.components.set(key, spec);
      return { component: spec, selector: null, page: "" };
    },

    remove_component(state, change) {
      if (!COMPONENT_ID.test(change.target ?? "") || typeof change.value !== "string") {
        return null;
      }

      state.components.delete(componentKey(change.value, change.target));
      return { removedComponent: change.target, selector: null, page: "" };
    },

    // Switching view is a navigation, so it happens once and is not replayed.
    select_view(state, change) {
      if (change.target !== "work_packages" || !VIEW_PATHS[change.value]) {
        return null;
      }

      return { navigateTo: VIEW_PATHS[change.value] };
    },

    set_grouping(state, change) {
      if (change.target !== CHART_TARGET || !CHART_GROUPINGS.has(change.value)) {
        return null;
      }

      state.chart.grouping = change.value;
      return { selector: PANEL_SELECTORS[CHART_TARGET], page: "project overview" };
    },

    set_date_range(state, change) {
      if (change.target !== CHART_TARGET || !chartDateRange(change.value, new Date())) {
        return null;
      }

      state.chart.range = change.value;
      return { selector: PANEL_SELECTORS[CHART_TARGET], page: "project overview" };
    },

    expand_all(state, change) {
      return setGroupsCollapsed(state, change, false);
    },

    collapse_all(state, change) {
      return setGroupsCollapsed(state, change, true);
    },

    // Several changes stored as one version, so one undo reverts them all.
    // They are tried on a scratch state first: either every step applies or
    // none does.
    composite(state, change) {
      const changes = change.value;

      if (
        change.target !== "view" ||
        !Array.isArray(changes) ||
        changes.length === 0 ||
        !changes.every((step) => applyChanges(newUiState(), [step]).applied)
      ) {
        return null;
      }

      const results = applyChanges(state, changes).results;
      const pages = [...new Set(results.map((result) => result.page).filter(Boolean))];
      const navigation = results.filter((result) => result.navigateTo).pop();

      return {
        selector: results.find((result) => result.selector)?.selector ?? null,
        page: pages.join(" and "),
        query: results.some((result) => result.query),
        navigateTo: navigation?.navigateTo,
        component: results.filter((result) => result.component).pop()?.component,
      };
    },
  };

  function newUiState() {
    return {
      columns: new Map(),
      panels: new Map(),
      widgetMoves: [],
      query: { filters: new Map(), sortBy: undefined, groupBy: undefined },
      calendarQuery: { filters: new Map() },
      boardQuery: { filters: new Map() },
      calendarView: undefined,
      chart: { grouping: undefined, range: undefined },
      groupsCollapsed: undefined,
      components: new Map(),
    };
  }

  function applyChange(state, change) {
    const handler =
      change && typeof change.action === "string"
        ? CHANGE_HANDLERS[change.action]
        : undefined;

    return handler ? handler(state, change) : null;
  }

  function applyChanges(state, changes) {
    const results = changes.map((change) => applyChange(state, change));
    return { results: results, applied: results.every(Boolean) };
  }

  function previousView(changes) {
    const lastSwitch = changes
      .flatMap(steps)
      .filter(
        (change) =>
          change?.action === "select_view" &&
          change.target === "work_packages" &&
          VIEW_PATHS[change.value]
      )
      .pop();

    return lastSwitch ? lastSwitch.value : "list";
  }

  function canApply(change) {
    return applyChange(newUiState(), change) !== null;
  }

  function buildUiState(changes) {
    const state = newUiState();
    const unsupported = [];
    let latest = null;

    for (const change of changes) {
      latest = applyChange(state, change);

      if (!latest) {
        unsupported.push(change);
      }
    }

    return { state: state, unsupported: unsupported, latest: latest };
  }

  function widgetOrder(moves) {
    const order = [...DEFAULT_WIDGET_ORDER];

    for (const id of moves.flatMap((move) => [move.boxId, move.anchorId])) {
      if (id && !order.includes(id)) order.push(id);
    }

    for (const move of moves) {
      if (move.anchorId === move.boxId) continue;

      order.splice(order.indexOf(move.boxId), 1);

      if (move.where === "top") {
        order.unshift(move.boxId);
      } else if (move.where === "bottom") {
        order.push(move.boxId);
      } else {
        const anchor = order.indexOf(move.anchorId);
        order.splice(move.where === "before" ? anchor : anchor + 1, 0, move.boxId);
      }
    }

    return order;
  }

  function uiStateCss(state) {
    const rules = [];

    state.columns.forEach(function (visible, column) {
      if (!visible) {
        rules.push(
          `.wp-table--cell-td.${column}, th.wp-table--table-header:has(a#${column}) { display: none !important; }`
        );
      }
    });

    state.panels.forEach(function (visible, selector) {
      if (!visible) {
        rules.push(`${selector} { display: none !important; }`);
      }
    });

    if (state.widgetMoves.length > 0) {
      const order = widgetOrder(state.widgetMoves);
      // Every box gets an order, so moving one never jumps over boxes the
      // widget does not know about.
      rules.push(`section.widget-boxes > * { order: ${order.length + 1}; }`);
      order.forEach(function (boxId, index) {
        rules.push(`#${boxId} { order: ${index + 1}; }`);
      });
    }

    return rules.join("\n");
  }

  // Implicit signals (T4.7 spike, T5.2): counted in this browser only, offered
  // as a suggestion, and applied only after the user accepts it. See
  // docs/spikes/spike-T4.7-implicit-signals.md.
  const SIGNAL_WINDOW = 5;
  const SIGNAL_MIN_VISITS = 3;
  const SIGNAL_MIN_SHARE = 0.6;
  const DAY_MS = 24 * 60 * 60 * 1000;
  const SIGNAL_RETENTION_MS = 30 * DAY_MS;
  const SIGNAL_SNOOZE_MS = 7 * DAY_MS;
  const SIGNAL_POLL_MS = 2000;

  // The filters, sorts and groupings that one set_query capability applies
  // (test_suggestions.py checks this). No other query change is recorded.
  const QUERY_SIGNAL_LABELS = {
    "filter:assigneeOrGroup:=:me": "only work assigned to you",
    "filter:author:=:me": "only work you created",
    "filter:status:o:": "only open work",
    "filter:status:c:": "only closed work",
    "filter:status:*:": "work in any status",
    "filter:dueDate:w:": "work due this week",
    "filter:dueDate:<t+:7": "work due in the next 7 days",
    "filter:updatedAt:>t-:7": "work updated in the last 7 days",
    "sort:dueDate:asc": "due date",
    "sort:updatedAt:desc": "most recently updated",
    "sort:createdAt:desc": "newest first",
    "sort:priority:desc": "priority",
    "group:assignee": "assignee",
    "group:status": "status",
    "group:type": "type",
    "group:priority": "priority",
    "group:version": "version",
    "group:": "no grouping",
  };

  function filterKey(filter) {
    const values = Array.isArray(filter?.v) ? filter.v : [];
    return `filter:${filter?.n}:${filter?.o}:${values.join(",")}`;
  }

  // The signal a key stands for, without its counts, or null for a key that
  // cannot become a suggestion.
  function signalFromKey(key) {
    const [kind, ...parts] = typeof key === "string" ? key.split(":") : [];

    if (kind === "column_hidden" || kind === "column_shown") {
      return parts.length === 1 && SAFE_NAME.test(parts[0])
        ? { type: kind, column: parts[0] }
        : null;
    }

    if (!Object.hasOwn(QUERY_SIGNAL_LABELS, key)) {
      return null;
    }

    if (kind === "filter") {
      return {
        type: "filter_applied",
        field: parts[0],
        operator: parts[1],
        values: parts[2] ? parts[2].split(",") : [],
      };
    }

    return kind === "sort"
      ? { type: "sort_applied", field: parts[0], direction: parts[1] }
      : { type: "group_applied", group_by: parts[0] || null };
  }

  // A whole table view the user keeps setting up (T7.2): at least two parts, on
  // this many different days. MIN_VIEW_DAYS in the service is the same.
  const VIEW_MIN_DAYS = 3;
  const VIEW_KEY = "view:";
  const MAX_STORED_VIEWS = 100;
  const VIEW_VALUE = /^[\w-]{0,40}$/;
  // Operators whose value is a word the user searched for.
  const TEXT_OPERATORS = new Set(["~", "!~", "**"]);

  function emptySignals() {
    return { visits: [], seen: {}, snoozed: {}, views: [] };
  }

  // The view in the URL, and how many of its parts the user set by hand; null when
  // there are fewer than two, or when it holds something that is not recorded.
  function handView(saved, urlProps, applied) {
    const byHand = (key) => !applied.has(key);
    const savedFilters = new Set((saved.f ?? []).map(filterKey));
    const filters = Array.isArray(urlProps?.f) ? urlProps.f : (saved.f ?? []);
    const sort = typeof urlProps?.t === "string" ? urlProps.t.split(",")[0] : "";
    const group = typeof urlProps?.g === "string" ? urlProps.g : "";
    const changed = {
      filters: filters.filter(
        (filter) => !savedFilters.has(filterKey(filter)) && byHand(filterKey(filter))
      ),
      sort: sort !== "" && sort !== (saved.t ?? "").split(",")[0] && byHand(`sort:${sort}`),
      group: group !== "" && group !== (saved.g ?? "") && byHand(`group:${group}`),
      columns: (Array.isArray(urlProps?.c) ? urlProps.c : []).filter(
        (column) => !saved.c.includes(column) && byHand(`column_shown:${column}`)
      ),
    };
    const parts =
      changed.filters.length + changed.columns.length + Number(changed.sort) + Number(changed.group);
    const [sortField, direction] = sort.split(":");
    const recordable =
      filters.length <= 5 &&
      changed.columns.length <= 8 &&
      changed.columns.every((column) => SAFE_NAME.test(column)) &&
      filters.every(function (filter) {
        const values = filter?.v ?? [];
        return (
          SAFE_NAME.test(filter?.n ?? "") &&
          QUERY_OPERATORS.has(filter.o) &&
          !TEXT_OPERATORS.has(filter.o) &&
          Array.isArray(values) &&
          values.length <= 5 &&
          values.every((value) => VIEW_VALUE.test(String(value)))
        );
      }) &&
      (!changed.sort || (SAFE_NAME.test(sortField) && ["asc", "desc"].includes(direction))) &&
      (!changed.group || SAFE_NAME.test(group));

    if (parts < 2 || !recordable) {
      return null;
    }

    // Every filter in the URL counts, or the component would show other rows. They are
    // sorted, so the same view always has the same key.
    const view = {
      filters: filters
        .map((filter) => ({
          field: filter.n,
          operator: filter.o,
          values: (filter.v ?? []).map(String).sort(),
        }))
        .sort((a, b) => (JSON.stringify(a) < JSON.stringify(b) ? -1 : 1)),
      sort: changed.sort ? { field: sortField, direction: direction } : null,
      group_by: changed.group ? group : null,
      columns_added: [...changed.columns].sort(),
    };

    return { key: VIEW_KEY + JSON.stringify(view), parts: parts };
  }

  // One view per visit: the one with the most parts, since the others are the steps
  // on the way to it.
  function recordView(signals, visitId, view) {
    const earlier = signals.views.find((item) => item.at === visitId);

    if (!earlier) {
      signals.views.push({ at: visitId, ...view });
    } else if (view.parts >= earlier.parts) {
      Object.assign(earlier, view);
    }
  }

  function pickView(signals) {
    const day = (at) => new Date(at).toDateString();
    const days = new Map();
    let best = null;

    signals.views.forEach(function ({ at, key }) {
      if (!signals.snoozed[key]) days.set(key, (days.get(key) ?? new Set()).add(day(at)));
    });
    days.forEach(function (used, key) {
      if (used.size >= VIEW_MIN_DAYS && (!best || used.size > best.used)) {
        best = { key: key, used: used.size };
      }
    });

    if (!best) {
      return null;
    }

    const visited = new Set([...signals.visits, ...signals.views.map((item) => item.at)].map(day));
    return {
      key: best.key,
      signal: {
        type: "view_repeated",
        ...JSON.parse(best.key.slice(VIEW_KEY.length)),
        occurrences: best.used,
        visits: visited.size,
      },
    };
  }

  function isView(item) {
    return (
      Number.isFinite(item?.at) &&
      Number.isInteger(item.parts) &&
      typeof item.key === "string" &&
      item.key.startsWith(VIEW_KEY)
    );
  }

  function prunedSignals(signals, now) {
    const visits = (Array.isArray(signals?.visits) ? signals.visits : [])
      .filter((at) => Number.isFinite(at) && at >= now - SIGNAL_RETENTION_MS)
      .slice(-SIGNAL_WINDOW * 4);
    const seen = {};
    const snoozed = {};
    // The T4.7 prototype stored bare column ids for hidden columns.
    const keyOf = (key) => (key.includes(":") ? key : `column_hidden:${key}`);
    const entries = [
      ...Object.entries(signals?.hidden ?? {}),
      ...Object.entries(signals?.seen ?? {}),
    ];

    entries.forEach(function ([key, times]) {
      const kept = Array.isArray(times) ? times.filter((at) => visits.includes(at)) : [];
      if (signalFromKey(keyOf(key)) && kept.length > 0) seen[keyOf(key)] = kept;
    });
    Object.entries(signals?.snoozed ?? {}).forEach(function ([key, until]) {
      const known = key.startsWith(VIEW_KEY) || signalFromKey(keyOf(key));
      if (known && until > now) snoozed[keyOf(key)] = until;
    });

    const views = (Array.isArray(signals?.views) ? signals.views : [])
      .filter((item) => isView(item) && item.at >= now - SIGNAL_RETENTION_MS)
      .slice(-MAX_STORED_VIEWS);

    return { visits: visits, seen: seen, snoozed: snoozed, views: views };
  }

  function recordVisit(signals, visitId, keys) {
    if (!signals.visits.includes(visitId)) signals.visits.push(visitId);

    keys.forEach(function (key) {
      const times = signals.seen[key] ?? [];
      if (!times.includes(visitId)) times.push(visitId);
      signals.seen[key] = times;
    });
  }

  // The signal keys of the changes the assistant applies.
  function appliedSignalKeys(state) {
    const keys = new Set();

    state.columns.forEach(function (visible, column) {
      keys.add(`${visible ? "column_shown" : "column_hidden"}:${column}`);
    });
    state.query.filters.forEach(function (filter, field) {
      if (filter) keys.add(filterKey({ n: field, o: filter.operator, v: filter.values }));
    });
    if (state.query.sortBy !== undefined) keys.add(`sort:${state.query.sortBy}`);
    if (state.query.groupBy !== undefined) keys.add(`group:${state.query.groupBy}`);

    return keys;
  }

  // What the user changed by hand: where query_props differs from the saved
  // query and the assistant did not make the difference. Parts of query_props
  // missing from the URL say nothing.
  function handSignals(saved, urlProps, applied) {
    const keys = [];

    if (Array.isArray(urlProps?.c)) {
      saved.c.forEach(function (column) {
        if (!urlProps.c.includes(column)) keys.push(`column_hidden:${column}`);
      });
      urlProps.c.forEach(function (column) {
        if (!saved.c.includes(column)) keys.push(`column_shown:${column}`);
      });
    }

    if (Array.isArray(urlProps?.f)) {
      const savedFilters = new Set((saved.f ?? []).map(filterKey));
      urlProps.f.forEach(function (filter) {
        if (!savedFilters.has(filterKey(filter))) keys.push(filterKey(filter));
      });
    }

    if (typeof urlProps?.t === "string") {
      const sort = urlProps.t.split(",")[0];
      if (sort !== (saved.t ?? "").split(",")[0]) keys.push(`sort:${sort}`);
    }

    if (typeof urlProps?.g === "string" && urlProps.g !== (saved.g ?? "")) {
      keys.push(`group:${urlProps.g}`);
    }

    return keys.filter((key) => !applied.has(key) && signalFromKey(key));
  }

  function pickSuggestion(signals, applied) {
    const recent = signals.visits.slice(-SIGNAL_WINDOW);
    let best = null;

    Object.entries(signals.seen).forEach(function ([key, times]) {
      if (signals.snoozed[key] || applied.has(key)) {
        return;
      }

      const occurrences = times.filter((at) => recent.includes(at)).length;

      if (
        occurrences >= SIGNAL_MIN_VISITS &&
        occurrences / recent.length >= SIGNAL_MIN_SHARE &&
        (!best || occurrences > best.signal.occurrences)
      ) {
        best = {
          key: key,
          signal: { ...signalFromKey(key), occurrences: occurrences, visits: recent.length },
        };
      }
    });

    return best;
  }

  function columnLabel(column) {
    const words = column.replace(/([a-z])([A-Z])/g, "$1 $2").toLowerCase();
    return words.charAt(0).toUpperCase() + words.slice(1);
  }

  function describeView(view) {
    const names = (fields) => fields.map((field) => columnLabel(field).toLowerCase()).join(", ");
    const parts = [];

    if (view.filters.length > 0) {
      parts.push(`filtered by ${names(view.filters.map((filter) => filter.field))}`);
    }
    if (view.sort) parts.push(`sorted by ${names([view.sort.field])}`);
    if (view.group_by) parts.push(`grouped by ${names([view.group_by])}`);
    if (view.columns_added.length > 0) parts.push(`with ${names(view.columns_added)} added`);

    return parts.join("; ");
  }

  function suggestionReason(signal) {
    const days =
      signal.occurrences === signal.visits
        ? `all ${signal.visits} days`
        : `${signal.occurrences} of the ${signal.visits} days`;
    return `Suggested because you set up the table this way on ${days} you opened it (${describeView(signal)}).`;
  }

  // The card's question, its accept button and what "Not now" snoozes.
  function describeSuggestion({ key, signal }) {
    const counts = `on ${signal.occurrences} of your last ${signal.visits} visits`;
    const label = QUERY_SIGNAL_LABELS[key];

    switch (signal.type) {
      case "column_hidden":
      case "column_shown": {
        const column = `the ${columnLabel(signal.column)} column`;
        return signal.type === "column_hidden"
          ? { text: `You hid ${column} ${counts}. Hide it for you?`, accept: "Hide it", about: column }
          : { text: `You added ${column} ${counts}. Show it for you?`, accept: "Show it", about: column };
      }
      case "filter_applied":
        return {
          text: `You filtered the table to ${label} ${counts}. Show ${label} every time?`,
          accept: "Yes, every time",
          about: "that filter",
        };
      case "sort_applied":
        return {
          text: `You sorted the table by ${label} ${counts}. Sort it that way every time?`,
          accept: "Yes, every time",
          about: "that sort order",
        };
      default:
        return {
          text:
            signal.group_by === null
              ? `You removed the grouping ${counts}. Show the table ungrouped every time?`
              : `You grouped the table by ${label} ${counts}. Group it that way every time?`,
          accept: "Yes, every time",
          about: "that grouping",
        };
    }
  }

  function initializeWidget() {
    const root = document.getElementById("adaptive-intent-widget-root");

    if (!root || root.dataset.initialized === "true") {
      return;
    }

    root.dataset.initialized = "true";

    const bffBaseUrl = (root.dataset.bffBaseUrl || "").replace(/\/+$/, "");
    const projectId = Number.parseInt(root.dataset.projectId || "", 10);
    const hasProject = Number.isInteger(projectId) && projectId > 0;
    const Slots = typeof AdaptiveComponentSlots === "object" ? AdaptiveComponentSlots : null;
    // My page and time tracking keep their own history, outside any project.
    const personalPage = Slots
      ? [...Slots.pagesAt(typeof location === "undefined" ? "" : location.pathname)].find((page) =>
          PERSONAL_PAGES.includes(page)
        )
      : undefined;
    const hasHistory = hasProject || personalPage !== undefined;
    const historyQuery = personalPage ? `&page=${personalPage}` : "";
    // OpenProject's signature of the logged-in user's id; without it the
    // service cannot tell users apart.
    const userAssertion = root.dataset.userAssertion || "";
    const conversationUser = /^\d+\./.test(userAssertion)
      ? userAssertion.split(".")[0]
      : "anonymous";
    const conversationKey = `aiw-conversation:${conversationUser}:${hasProject ? projectId : "none"}`;
    // Only a signed user's conversations are kept by the service (T7.11).
    const keepsConversations = conversationUser !== "anonymous";
    const onAssistantPage = document.getElementById("aiw-assistant-page") !== null;
    if (onAssistantPage) root.dataset.fullView = "true";
    const panelOpenKey = `aiw-bar-open:${conversationUser}`;

    function readTabState(key, fallback) {
      try {
        const value = JSON.parse(sessionStorage.getItem(key) ?? "null");
        return value ?? fallback;
      } catch {
        return fallback;
      }
    }

    function writeTabState(key, value) {
      try {
        sessionStorage.setItem(key, JSON.stringify(value));
      } catch {
        // Without storage the conversation simply starts again on the next page.
      }
    }

    function postJson(path, body) {
      const options = {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
      };

      if (body !== undefined) {
        options.body = JSON.stringify(body);
      }

      return fetch(`${bffBaseUrl}${path}`, options);
    }

    function getJson(path) {
      return fetch(`${bffBaseUrl}${path}`, { method: "GET" });
    }

    async function createSession() {
      if (!bffBaseUrl) {
        throw new Error("BFF_NOT_CONFIGURED");
      }

      const body = {};
      if (hasProject) body.project_id = projectId;
      if (userAssertion) body.user_assertion = userAssertion;

      const response = await postJson(
        "/session",
        Object.keys(body).length > 0 ? body : undefined
      );

      if (!response.ok) {
        throw new Error("SESSION_INITIALIZATION_FAILED");
      }

      const data = await response.json();

      if (!data || typeof data.session_id !== "string" || !data.session_id) {
        throw new Error("INVALID_SESSION_RESPONSE");
      }

      return data.session_id;
    }

    let sessionPromise = null;

    function startSession() {
      sessionPromise = createSession();
      // Avoid an unhandled rejection if initialization fails before submission.
      sessionPromise.catch(function () {});
    }

    startSession();

    async function getSession() {
      if (!sessionPromise) {
        startSession();
      }

      try {
        return await sessionPromise;
      } catch (error) {
        sessionPromise = null;
        throw error;
      }
    }

    // Collapsed, the assistant is a small pill; opened, a command bar at the
    // bottom of the page with the replies in a sheet above it (T7.10).
    const launcher = document.createElement("button");
    launcher.type = "button";
    launcher.className = "aiw-launcher";
    launcher.setAttribute("aria-label", "Open adaptive assistant");
    launcher.setAttribute("aria-expanded", "false");
    launcher.title = "Ask the assistant (/)";

    const launcherIcon = document.createElement("span");
    launcherIcon.className = "aiw-spark";
    launcherIcon.setAttribute("aria-hidden", "true");
    launcherIcon.textContent = "✦";
    const launcherText = document.createElement("span");
    launcherText.className = "aiw-launcher-text";
    launcherText.textContent = "Ask";
    const launcherKey = document.createElement("kbd");
    launcherKey.className = "aiw-key";
    launcherKey.setAttribute("aria-hidden", "true");
    launcherKey.textContent = "/";
    launcher.append(launcherIcon, launcherText, launcherKey);

    const panel = document.createElement("section");
    panel.className = "aiw-panel";
    panel.hidden = true;
    panel.dataset.sheet = "closed";
    panel.setAttribute("aria-label", "Adaptive assistant");

    const sheet = document.createElement("div");
    sheet.className = "aiw-sheet";

    const header = document.createElement("header");
    header.className = "aiw-header";

    const heading = document.createElement("h2");
    heading.textContent = "Assistant";

    const undoButton = document.createElement("button");
    undoButton.type = "button";
    undoButton.className = "aiw-undo";
    undoButton.textContent = "↶ Undo";
    undoButton.setAttribute("aria-label", "Undo the last change");
    // Changes are stored per project, or for My page and time tracking per user.
    undoButton.hidden = !hasHistory;

    const headerActions = document.createElement("div");
    headerActions.className = "aiw-header-actions";
    const newConversationButton = document.createElement("button");
    newConversationButton.type = "button";
    newConversationButton.className = "aiw-new-conversation";
    newConversationButton.textContent = "New conversation";

    headerActions.append(newConversationButton, undoButton);

    header.append(heading, headerActions);

    const messages = document.createElement("div");
    messages.className = "aiw-messages";
    messages.setAttribute("role", "log");
    messages.setAttribute("aria-live", "polite");

    const welcomeMessage = document.createElement("p");
    welcomeMessage.className = "aiw-message aiw-assistant-message";
    welcomeMessage.textContent =
      "Hello! I'm your OpenProject assistant. Ask me to change this page.";

    messages.appendChild(welcomeMessage);

    const signalSettings = document.createElement("div");
    signalSettings.className = "aiw-signal-settings";
    signalSettings.hidden = true;

    const signalSwitchLabel = document.createElement("label");
    signalSwitchLabel.className = "aiw-signal-switch-label";
    const signalSwitch = document.createElement("input");
    signalSwitch.type = "checkbox";
    signalSwitch.className = "aiw-signal-switch";
    const signalSwitchText = document.createElement("span");
    signalSwitchText.textContent = "Suggest changes I repeat";
    signalSwitchLabel.append(signalSwitch, signalSwitchText);

    const signalClear = document.createElement("button");
    signalClear.type = "button";
    signalClear.className = "aiw-signal-clear";
    signalClear.textContent = "Delete what you noted";

    signalSettings.append(signalSwitchLabel, signalClear);
    sheet.append(header, messages);
    document.getElementById("aiw-assistant-settings")?.append(signalSettings);

    const form = document.createElement("form");
    form.className = "aiw-form";

    const formIcon = document.createElement("span");
    formIcon.className = "aiw-spark";
    formIcon.setAttribute("aria-hidden", "true");
    formIcon.textContent = "✦";

    const input = document.createElement("input");
    input.type = "text";
    input.className = "aiw-input";
    input.placeholder = INPUT_PLACEHOLDER;
    input.autocomplete = "off";
    input.setAttribute("aria-label", "Your message");
    input.required = true;

    const sendButton = document.createElement("button");
    sendButton.type = "submit";
    sendButton.className = "aiw-send";
    sendButton.textContent = "Send";

    // Hides the bar again, back to the pill.
    const closeButton = document.createElement("button");
    closeButton.type = "button";
    closeButton.className = "aiw-close";
    closeButton.textContent = "⌄";
    closeButton.title = "Hide (Esc)";
    closeButton.setAttribute("aria-label", "Hide assistant");

    form.append(formIcon, input, sendButton, closeButton);
    panel.append(sheet, form);
    root.append(launcher, panel);

    let sheetTimer = null;
    let pointerOnPanel = false;
    let suggestionWaiting = false;

    function focusInPanel() {
      const active = document.activeElement;
      return Boolean(active && typeof panel.contains === "function" && panel.contains(active));
    }

    function fadeSheet() {
      sheetTimer = null;
      if (
        pointerOnPanel ||
        focusInPanel() ||
        suggestionWaiting ||
        form.getAttribute("aria-busy") === "true"
      ) {
        return;
      }
      panel.dataset.sheet = "closed";
    }

    function scheduleSheetFade() {
      if (sheetTimer !== null) clearTimeout(sheetTimer);
      sheetTimer = setTimeout(fadeSheet, SHEET_FADE_MS);
    }

    function showSheet() {
      panel.dataset.sheet = "open";
      scheduleSheetFade();
    }

    panel.addEventListener("pointerenter", function () {
      pointerOnPanel = true;
      showSheet();
    });
    panel.addEventListener("pointerleave", function () {
      pointerOnPanel = false;
      scheduleSheetFade();
    });
    input.addEventListener("focus", showSheet);
    panel.addEventListener("focusout", scheduleSheetFade);

    function openStorage() {
      try {
        return typeof localStorage !== "undefined" && localStorage ? localStorage : null;
      } catch {
        return null;
      }
    }

    // Open or collapsed is remembered for the user in this browser; without
    // localStorage it lasts for the tab.
    function readPanelOpen() {
      try {
        const stored = openStorage()?.getItem(panelOpenKey);
        if (stored !== null && stored !== undefined) return stored === "true";
      } catch {
        // Fall back to the tab below.
      }
      return readTabState(panelOpenKey, false) === true;
    }

    function writePanelOpen(isOpen) {
      try {
        const storage = openStorage();
        if (storage) {
          storage.setItem(panelOpenKey, String(isOpen));
          return;
        }
      } catch {
        // Fall back to the tab below.
      }
      writeTabState(panelOpenKey, isOpen);
    }

    function setPanelOpen(isOpen, { focus = true } = {}) {
      panel.hidden = !isOpen;
      launcher.hidden = isOpen;
      launcher.setAttribute("aria-expanded", String(isOpen));
      writePanelOpen(isOpen);

      if (isOpen) {
        // A hidden panel has no size, so its saved place is checked on opening.
        restorePosition(panel, PANEL_POSITION_KEY);
        showSheet();
        if (focus) input.focus();
      } else if (focus) {
        launcher.focus();
      }
    }

    function viewportSize() {
      return {
        width: globalThis.innerWidth ?? 0,
        height: globalThis.innerHeight ?? 0,
      };
    }

    function placeElement(element, left, top) {
      const { width, height } = viewportSize();
      const box = element.getBoundingClientRect?.();

      if (!element.style || !box || width === 0 || height === 0) {
        return null;
      }

      const x = Math.min(Math.max(0, left), Math.max(0, width - box.width));
      const y = Math.min(Math.max(0, top), Math.max(0, height - box.height));
      element.style.left = `${Math.round(x)}px`;
      element.style.top = `${Math.round(y)}px`;
      element.style.right = "auto";
      element.style.bottom = "auto";
      return { left: Math.round(x), top: Math.round(y) };
    }

    function savedPosition(key) {
      try {
        const position = JSON.parse(signalStorage()?.getItem(key) ?? "null");
        return Number.isFinite(position?.left) && Number.isFinite(position?.top)
          ? position
          : null;
      } catch {
        return null;
      }
    }

    function restorePosition(element, key) {
      const position = savedPosition(key);
      if (position) placeElement(element, position.left, position.top);
    }

    function makeDraggable(element, handle, key) {
      let drag = null;

      handle.addEventListener("pointerdown", function (event) {
        if (event.button !== 0 || (handle !== element && event.target?.closest?.("button"))) {
          return;
        }

        const box = element.getBoundingClientRect?.();
        if (!box) return;

        delete handle.dataset.justDragged;
        drag = {
          pointerId: event.pointerId,
          startX: event.clientX,
          startY: event.clientY,
          offsetX: event.clientX - box.left,
          offsetY: event.clientY - box.top,
          moved: false,
        };
        handle.setPointerCapture?.(event.pointerId);
      });

      handle.addEventListener("pointermove", function (event) {
        if (!drag || event.pointerId !== drag.pointerId) return;

        // A press that moves less than this is still a click.
        if (
          !drag.moved &&
          Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) <
            DRAG_THRESHOLD_PX
        ) {
          return;
        }

        drag.moved = true;
        element.classList?.add("aiw-dragging");
        drag.position = placeElement(
          element,
          event.clientX - drag.offsetX,
          event.clientY - drag.offsetY
        );
      });

      function endDrag(event) {
        if (!drag || event.pointerId !== drag.pointerId) return;

        if (drag.moved) {
          element.classList?.remove("aiw-dragging");
          // The click that ends a drag of the launcher must not open the panel.
          handle.dataset.justDragged = "true";

          try {
            if (drag.position) signalStorage()?.setItem(key, JSON.stringify(drag.position));
          } catch {
            // Storage blocked: the position lasts until the page changes.
          }
        }

        drag = null;
      }

      handle.addEventListener("pointerup", endDrag);
      handle.addEventListener("pointercancel", endDrag);
      restorePosition(element, key);
    }

    makeDraggable(launcher, launcher, LAUNCHER_POSITION_KEY);
    makeDraggable(panel, header, PANEL_POSITION_KEY);

    globalThis.addEventListener?.("resize", function () {
      restorePosition(launcher, LAUNCHER_POSITION_KEY);
      if (!panel.hidden) restorePosition(panel, PANEL_POSITION_KEY);
    });

    // Undo is greyed out once there is no stored change left to revert. Until
    // the first read of the history answers, it stays available.
    let undoAvailable = true;

    let preview = null;
    let revising = null;

    // Edits and layout changes made on this page visit, newest last. Edits are undone
    // here; anything older goes to the stored layout history.
    let undoStack = [];

    function canUndo() {
      return undoAvailable || undoStack.some((entry) => entry.kind === "edit");
    }

    function setUndoAvailable(available) {
      undoAvailable = available;
      undoButton.disabled = !canUndo() || form.getAttribute("aria-busy") === "true";
      undoButton.title = canUndo() ? "Undo the last change" : "Nothing to undo";
    }

    function setBusy(isBusy) {
      input.disabled = isBusy;
      sendButton.disabled = isBusy;
      undoButton.disabled = isBusy || !canUndo();
      setPreviewDisabled(isBusy);

      if (isBusy) {
        form.setAttribute("aria-busy", "true");
        showSheet();
      } else {
        form.removeAttribute("aria-busy");
        scheduleSheetFade();
      }
    }

    // `keep: false` is for passing notes such as "Working on it…" that are
    // removed again and must not come back after a reload.
    function appendMessage(text, sender, { keep = true, change = null } = {}) {
      const message = document.createElement("p");
      message.className =
        sender === "user"
          ? "aiw-message aiw-user-message"
          : "aiw-message aiw-assistant-message";

      message.textContent = text;
      messages.appendChild(message);
      messages.scrollTop = messages.scrollHeight;
      if (!panel.hidden) showSheet();

      if (keep) {
        const entry = { text: String(text), sender: sender === "user" ? "user" : "assistant" };
        const stored = readTabState(conversationKey, []);
        const conversation = Array.isArray(stored) ? stored : [];
        conversation.push(entry);
        writeTabState(conversationKey, conversation.slice(-MAX_STORED_MESSAGES));
        keepInConversation(change ? { ...entry, change: change } : entry);
      }
      return message;
    }

    let conversationId = null;
    let lastActivity = 0;
    let conversationWrites = Promise.resolve();

    // Messages are written one after the other, so the service keeps their order.
    function keepInConversation(entry) {
      lastActivity = Date.now();
      if (!keepsConversations) return;
      conversationWrites = conversationWrites
        .then(() => writeConversationMessage(entry))
        .catch(function () {});
    }

    async function createConversation() {
      const response = await sendWithSession(function (sessionId) {
        return postJson("/conversations", {
          session_id: sessionId,
          ...(hasProject ? { project_id: projectId } : {}),
          page_path: location.pathname || "/",
        });
      });
      if (!response.ok) throw new Error("CONVERSATION_UNAVAILABLE");
      return (await response.json()).conversation_id;
    }

    async function writeConversationMessage(entry) {
      const post = () =>
        sendWithSession(function (sessionId) {
          return postJson(`/conversations/${encodeURIComponent(conversationId)}/messages`, {
            session_id: sessionId,
            ...entry,
          });
        });

      conversationId = conversationId ?? (await createConversation());
      // Deleted on the Assistant page meanwhile: the message starts a new one.
      if ((await post()).status === 404) {
        conversationId = await createConversation();
        await post();
      }
    }

    function restoreFromTab() {
      const stored = readTabState(conversationKey, []);
      if (!Array.isArray(stored)) return [];

      return stored
        .filter((entry) => typeof entry?.text === "string")
        .map((entry) => appendMessage(entry.text, entry.sender, { keep: false }));
    }

    async function readCurrentConversation() {
      const listed = await sendWithSession(function (sessionId) {
        return getJson(`/conversations?session_id=${encodeURIComponent(sessionId)}`);
      });
      if (!listed.ok) throw new Error("CONVERSATION_UNAVAILABLE");

      const here = hasProject ? projectId : null;
      const current = ((await listed.json())?.conversations ?? []).find(
        (item) =>
          (item?.project_id ?? null) === here &&
          Date.now() - Date.parse(item.updated_at) < CONVERSATION_IDLE_MS
      );
      if (!current) return null;

      const read = await sendWithSession(function (sessionId) {
        return getJson(
          `/conversations/${encodeURIComponent(current.conversation_id)}?session_id=${encodeURIComponent(sessionId)}`
        );
      });
      if (!read.ok) throw new Error("CONVERSATION_UNAVAILABLE");
      const conversation = await read.json();
      return {
        id: conversation.conversation_id,
        at: Date.parse(conversation.updated_at),
        messages: (conversation.messages ?? []).filter((item) => typeof item?.text === "string"),
      };
    }

    // The tab's copy shows at once; the service's, when it answers, replaces it. Without
    // the service the tab's copy is all there is, as before T7.11.
    async function restoreConversation() {
      const shown = restoreFromTab();
      if (!keepsConversations || onAssistantPage) return;

      const current = await readCurrentConversation();
      const later = Array.from(messages.children).filter(
        (node) => node !== welcomeMessage && !shown.includes(node)
      );
      messages.replaceChildren(welcomeMessage);
      const restored = current?.messages ?? [];
      restored.forEach((item) => appendMessage(item.text, item.sender, { keep: false }));
      messages.append(...later);
      writeTabState(
        conversationKey,
        restored.map((item) => ({ text: item.text, sender: item.sender })).slice(-MAX_STORED_MESSAGES)
      );
      conversationId = current?.id ?? null;
      lastActivity = current?.at ?? 0;
    }

    function startNewConversation() {
      closePreview();
      stopRevising();
      messages.replaceChildren(welcomeMessage);
      writeTabState(conversationKey, []);
      conversationId = null;
      lastActivity = 0;
    }

    const conversationRestored = restoreConversation().catch(function () {});
    // A message kept while the restore runs belongs to the restored conversation.
    conversationWrites = conversationRestored;
    if (readPanelOpen()) {
      setPanelOpen(true, { focus: false });
    }

    // Sends a request with the current session. If the session expired, a new
    // one is created and the request is sent once more.
    async function sendWithSession(send) {
      let response = await send(await getSession());

      if (response.status === 401) {
        let errorBody = null;

        try {
          errorBody = await response.json();
        } catch {
          // An unreadable error response is handled as a normal request failure.
        }

        if (errorBody?.error?.code !== "SESSION_NOT_FOUND") {
          throw new Error("AUTHENTICATION_FAILED");
        }

        sessionPromise = null;
        response = await send(await getSession());
      }

      if (response.status === 401) {
        throw new Error("AUTHENTICATION_FAILED");
      }

      return response;
    }

    async function submitIntent(rawText, revises) {
      const response = await sendWithSession(function (sessionId) {
        const body = { session_id: sessionId, raw_text: rawText };
        if (revises) body.revises = revises;
        return postJson("/intent", body);
      });

      if (revises && response.status === 404) {
        throw new Error("PROPOSAL_EXPIRED");
      }

      if (!response.ok) {
        throw new Error("INTENT_REQUEST_FAILED");
      }

      return response.json();
    }

    async function undoLastChange() {
      const activeResponse = await sendWithSession(function (sessionId) {
        return getJson(
          `/diffs/active?session_id=${encodeURIComponent(sessionId)}${historyQuery}`
        );
      });

      if (!activeResponse.ok) {
        throw new Error("UNDO_FAILED");
      }

      const active = await activeResponse.json();

      if (!active || !active.version_id) {
        return { status: "nothing" };
      }

      const rollbackResponse = await sendWithSession(function (sessionId) {
        return postJson(
          `/diffs/${encodeURIComponent(active.version_id)}/rollback`,
          { session_id: sessionId }
        );
      });

      if (rollbackResponse.status === 409) {
        return { status: "conflict" };
      }

      if (!rollbackResponse.ok) {
        throw new Error("UNDO_FAILED");
      }

      const changes = Array.isArray(active.diffs)
        ? active.diffs.map((diff) => diff.payload)
        : [];

      return {
        status: "undone",
        undoneChange: changes[changes.length - 1] ?? null,
        remainingChanges: changes.slice(0, -1),
        ...(await rollbackResponse.json()),
      };
    }

    let appliedChanges = [];

    function pageElements(selector) {
      return typeof document.querySelectorAll === "function"
        ? [...document.querySelectorAll(selector)]
        : [];
    }

    function renderChart(chart) {
      const range = chart.range === undefined ? null : chartDateRange(chart.range, new Date());

      for (const graph of pageElements(CHART_GRAPH)) {
        const attributes = {
          "data-time-scale": chart.grouping,
          "data-date-from": range?.from,
          "data-date-to": range?.to,
        };

        for (const [name, value] of Object.entries(attributes)) {
          if (value === undefined) {
            graph.removeAttribute(name);
          } else {
            graph.setAttribute(name, value);
          }
        }
      }
    }

    // OpenProject rebuilds a group's header row on every toggle, so each pass
    // looks the rows up again and toggles a group at most once.
    function foldGroups(collapsed) {
      const toggled = new Set();
      let found = false;
      let header;

      do {
        header = pageElements(GROUP_HEADER).find(function (row) {
          const expander = row.querySelector?.(".expander");
          const identifier = row.dataset?.groupIdentifier ?? "";
          found = found || Boolean(expander);
          return (
            expander &&
            !toggled.has(identifier) &&
            /\bicon-plus\b/.test(expander.className ?? "") !== collapsed
          );
        });

        if (header) {
          toggled.add(header.dataset?.groupIdentifier ?? "");
          header.querySelector(".expander").click();
        }
      } while (header);

      return found;
    }

    let groupWatcher = null;

    // The table renders after the page loads, so the groups are folded once
    // they appear; groups the user folds by hand afterwards are left alone.
    function renderGroups(collapsed) {
      groupWatcher?.disconnect();
      groupWatcher = null;

      if (foldGroups(collapsed) || typeof MutationObserver !== "function" || !document.body) {
        return;
      }

      const watcher = new MutationObserver(function () {
        if (foldGroups(collapsed)) watcher.disconnect();
      });
      watcher.observe(document.body, { childList: true, subtree: true });
      setTimeout(() => watcher.disconnect(), GROUP_WAIT_MS);
      groupWatcher = watcher;
    }

    // undefined until a change folds the groups; after the last such change is
    // undone they are expanded again, as OpenProject shows them by default.
    let renderedGroupsCollapsed;

    function renderGroupState(collapsed) {
      const wanted = collapsed ?? (renderedGroupsCollapsed === undefined ? undefined : false);

      if (wanted !== undefined && wanted !== renderedGroupsCollapsed) {
        renderGroups(wanted);
      }

      renderedGroupsCollapsed = collapsed;
    }

    const awaitingPlacement = new Set();

    function unplacedMessage(spec) {
      const where = Slots?.SLOT_NAMES[spec.slot] ?? "its place";
      return `I couldn't place "${spec.title}" on this page: ${where} isn't showing right now. It stays saved, so it appears once that part of the page is shown.`;
    }

    // T7.4 forwards the user's OpenProject login, so the cookie has to be sent.
    async function postToActions(path, payload, withProject) {
      const post = async function () {
        const body = { session_id: await getSession(), ...payload };
        if (withProject && hasProject) body.project_id = projectId;
        return fetch(`${bffBaseUrl}${path}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          credentials: "include",
          body: JSON.stringify(body),
        });
      };

      let response = await post();
      if (response.status === 401) {
        const error = await response.clone().json().catch(() => null);
        if (error?.error?.code === "SESSION_NOT_FOUND") {
          sessionPromise = null;
          response = await post();
        }
      }
      return response;
    }

    function postAction(payload) {
      return postToActions("/actions/run", payload, true);
    }

    function announceEdit(action) {
      if (typeof root.dispatchEvent === "function" && typeof CustomEvent === "function") {
        root.dispatchEvent(new CustomEvent("aiw:component-edit", { bubbles: true, detail: { action: action } }));
      }
    }

    const EDIT_OUTCOMES = { ok: "saved", conflict: "conflict" };

    function rememberEdit(request, edit) {
      const summary = request?.summary;
      if (typeof edit?.edit_id !== "string" || typeof summary?.done !== "string") return;
      if (typeof summary.undone !== "string") {
        appendMessage(summary.done, "assistant");
        return;
      }
      undoStack = undoStack.concat([{ kind: "edit", editId: edit.edit_id, summary: summary }]);
      setUndoAvailable(undoAvailable);
      appendMessage(`${summary.done} Undo changes it back.`, "assistant");
    }

    const actionClient =
      typeof AdaptiveComponentRenderer === "object" &&
      typeof AdaptiveComponentRenderer.actionClient === "function"
        ? AdaptiveComponentRenderer.actionClient(postAction)
        : undefined;

    const runComponentAction = actionClient
      ? async function (request) {
          let result;
          try {
            result = await actionClient(request);
          } catch (error) {
            announceEdit("failed");
            throw error;
          }
          announceEdit(EDIT_OUTCOMES[result?.status] ?? "refused");
          if (result?.status === "ok") rememberEdit(request, result.edit);
          return result;
        }
      : undefined;

    function currentText(value) {
      if (value === null) return "none";
      if (typeof value === "string" || typeof value === "number") return String(value);
      return typeof value?.name === "string" ? value.name : null;
    }

    function dropUndo(entry) {
      undoStack = undoStack.filter((item) => item !== entry);
      setUndoAvailable(undoAvailable);
    }

    async function undoEdit(entry) {
      const response = await postToActions(
        `/actions/${encodeURIComponent(entry.editId)}/reverse`,
        {},
        false
      );
      const body = await response.json().catch(() => null);

      if (response.ok) {
        dropUndo(entry);
        announceEdit("undone");
        componentSlots?.refresh?.();
        appendMessage(`Undid your edit: ${entry.summary.undone}`, "assistant");
        return;
      }
      if (response.status === 409) {
        dropUndo(entry);
        announceEdit("undo_conflict");
        componentSlots?.refresh?.();
        const now = currentText(body?.error?.details?.current_value);
        appendMessage(
          `I couldn't undo that: someone changed ${entry.summary.what} after your edit${now ? `, and it's now ${now}` : ""}. I left it as it is.`,
          "assistant"
        );
        return;
      }
      if ([403, 404, 422].includes(response.status)) {
        dropUndo(entry);
        announceEdit("undo_refused");
        const reason = typeof body?.error?.message === "string" ? ` ${body.error.message}` : "";
        appendMessage(`I couldn't undo that edit.${reason}`, "assistant");
        return;
      }
      announceEdit("undo_failed");
      throw new Error("UNDO_FAILED");
    }

    // Turbo runs this again on every visit, so the previous page's slots stop first.
    document.aiwComponentSlots?.stop();
    const componentSlots =
      Slots && typeof AdaptiveComponentRenderer === "object"
        ? Slots.create({
            document,
            projectId: hasProject ? projectId : undefined,
            runAction: runComponentAction,
            onUnplaced(spec) {
              if (!awaitingPlacement.has(componentKey(spec.page, spec.id))) {
                appendMessage(unplacedMessage(spec), "assistant");
              }
            },
          })
        : null;
    document.aiwComponentSlots = componentSlots;

    async function componentReply(spec, description, version) {
      if (!componentSlots) {
        return `Saved "${description}"${version}, but this page can't show components.`;
      }

      const key = componentKey(spec.page, spec.id);
      awaitingPlacement.add(key);
      const placement = await componentSlots.placement(spec).finally(function () {
        awaitingPlacement.delete(key);
      });

      if (placement.status === "placed") {
        return `Done: ${description}${version}.`;
      }
      if (placement.status === "elsewhere") {
        return `Done: ${description}${version}. You'll see it on the ${Slots.PAGE_NAMES[spec.page] ?? "page it was made for"}.`;
      }
      return `Saved "${description}"${version}. ${unplacedMessage(spec)}`;
    }

    function renderUiState(changes) {
      const result = buildUiState(changes);
      componentSlots?.sync([...result.state.components.values()]);
      renderChart(result.state.chart);
      renderGroupState(result.state.groupsCollapsed);

      if (document.head) {
        let style = document.getElementById(APPLIED_STYLE_ID);

        if (!style) {
          style = document.createElement("style");
          style.id = APPLIED_STYLE_ID;
          document.head.appendChild(style);
        }

        style.textContent = uiStateCss(result.state);
      }

      if (result.unsupported.length > 0) {
        console.warn("Adaptive assistant ignored unsupported changes", result.unsupported);
      }

      return result;
    }

    function urlParam(name) {
      return new URLSearchParams(location.search ?? "").get(name);
    }

    function urlQueryProps() {
      try {
        const raw = urlParam("query_props");
        return raw ? JSON.parse(raw) : null;
      } catch {
        return null;
      }
    }

    async function fetchApi(path, body) {
      const response = await fetch(path, {
        method: body === undefined ? "GET" : "POST",
        credentials: "same-origin",
        headers:
          body === undefined
            ? API_HEADERS
            : { ...API_HEADERS, "Content-Type": "application/json" },
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      });

      if (!response.ok) {
        throw new Error("QUERY_UNAVAILABLE");
      }

      return response.json();
    }

    async function savedQueryProps() {
      const queryId = urlParam("query_id");
      const path = /^\d+$/.test(queryId ?? "")
        ? `/api/v3/queries/${queryId}`
        : `/api/v3/projects/${projectId}/queries/default`;

      return queryProps(await fetchApi(path));
    }

    // Only the query form lists the allowed columns; the plain query schema
    // leaves them out.
    async function allowedColumns() {
      const form = await fetchApi("/api/v3/queries/form", {
        _links: { project: { href: `/api/v3/projects/${projectId}` } },
      });
      const allowed = form?._embedded?.schema?.columns?._links?.allowedValues;

      if (!Array.isArray(allowed)) {
        throw new Error("QUERY_UNAVAILABLE");
      }

      return new Set(allowed.map((link) => lastSegment(link.href)));
    }

    function recentlyVisited(url) {
      try {
        const last = JSON.parse(sessionStorage.getItem("aiw-query-visit") ?? "null");
        return last?.url === url && Date.now() - last.at < QUERY_RETRY_MS;
      } catch {
        return false;
      }
    }

    function visitReplacing(url) {
      try {
        sessionStorage.setItem("aiw-query-visit", JSON.stringify({ url, at: Date.now() }));
      } catch {
        // Without storage the loop guard is off; the visit still happens.
      }

      if (typeof Turbo !== "undefined" && typeof Turbo.visit === "function") {
        Turbo.visit(url, { action: "replace" });
      } else {
        location.replace(url);
      }
    }

    // Columns that are not in the table are added through the query in the
    // URL, which the work-package list reloads from. `mode` is "load" (keep a
    // query already in the URL), "change" (add to it) or "undo" (rebuild it
    // from the saved query).
    async function syncWorkPackageQuery(mode) {
      const pathname = typeof location !== "undefined" ? location.pathname : "";

      if (!hasProject || !WORK_PACKAGE_LIST_PATH.test(pathname ?? "")) {
        return { status: "elsewhere", unavailable: [] };
      }

      const { state } = buildUiState(appliedChanges);
      const fromUrl = urlQueryProps();

      if (mode === "load" && (fromUrl || !hasQueryChanges(state))) {
        return { status: "unchanged", unavailable: [] };
      }

      const base = mode === "change" && fromUrl ? fromUrl : await savedQueryProps();
      const { props, unavailable } = withQueryChanges(base, state, await allowedColumns());
      const target = JSON.stringify(props);
      const unchanged = target === JSON.stringify(base);

      if (target === JSON.stringify(fromUrl) || (unchanged && !(mode === "undo" && fromUrl))) {
        return { status: "unchanged", unavailable: unavailable };
      }

      const params = new URLSearchParams();
      const queryId = urlParam("query_id");
      if (queryId) params.set("query_id", queryId);
      if (!unchanged) params.set("query_props", target);
      const search = params.toString();
      const url = search ? `${pathname}?${search}` : pathname;

      if (mode === "load" && recentlyVisited(url)) {
        return { status: "unchanged", unavailable: unavailable };
      }

      visitReplacing(url);
      return { status: "applied", unavailable: unavailable };
    }

    function visitIfChanged(pathname, params, mode) {
      const search = params.toString();

      if (search === new URLSearchParams(location.search ?? "").toString()) {
        return { status: "unchanged", unavailable: [] };
      }

      const url = search ? `${pathname}?${search}` : pathname;

      if (mode === "load" && recentlyVisited(url)) {
        return { status: "unchanged", unavailable: [] };
      }

      visitReplacing(url);
      return { status: "applied", unavailable: [] };
    }

    // The calendar reads the same query_props as the work-package list, plus
    // its month or week view from cview. The dates it adds to query_props are
    // kept, so a change never moves the calendar to another month.
    async function syncCalendarQuery(mode, pathname, calendarId) {
      const { state } = buildUiState(appliedChanges);
      const filters = state.calendarQuery.filters;
      const view = state.calendarView ? CALENDAR_VIEWS[state.calendarView] : null;
      const fromUrl = urlQueryProps();

      if (
        mode === "load" &&
        (fromUrl || filters.size === 0) &&
        (!view || urlParam("cview") === view)
      ) {
        return { status: "unchanged", unavailable: [] };
      }

      const params = new URLSearchParams(location.search ?? "");

      if (filters.size > 0 && !(mode === "load" && fromUrl)) {
        const base =
          mode === "change" && fromUrl
            ? fromUrl
            : queryProps(await fetchApi(`/api/v3/queries/${calendarId}`));
        params.set("query_props", JSON.stringify(withFilters(base, filters)));
      } else if (filters.size === 0 && mode === "undo") {
        params.delete("query_props");
      }

      if (view) {
        params.set("cview", view);
      } else if (mode === "undo") {
        params.delete("cview");
      }

      return visitIfChanged(pathname, params, mode);
    }

    // A board reads its filters from query_props as API v3 filters, and from
    // the board itself when the URL has none.
    async function syncBoardQuery(mode, pathname, boardId) {
      const { state } = buildUiState(appliedChanges);
      const filters = state.boardQuery.filters;
      const fromUrl = urlQueryProps();

      if (mode === "load" && (fromUrl || filters.size === 0)) {
        return { status: "unchanged", unavailable: [] };
      }

      const params = new URLSearchParams(location.search ?? "");

      if (filters.size > 0) {
        const base =
          mode === "change" && Array.isArray(fromUrl)
            ? fromUrl
            : (await fetchApi(`/api/v3/grids/${boardId}`))?.options?.filters ?? [];
        params.set("query_props", JSON.stringify(withBoardFilters(base, filters)));
      } else if (mode === "undo") {
        params.delete("query_props");
      } else {
        return { status: "unchanged", unavailable: [] };
      }

      return visitIfChanged(pathname, params, mode);
    }

    // Brings the page the user is on in line with the stored query changes.
    // `page` is where the latest change shows; when that is another page the
    // result says so.
    async function syncPageQuery(mode, page) {
      const pathname = typeof location !== "undefined" ? location.pathname ?? "" : "";
      const calendar = hasProject && CALENDAR_PATH.exec(pathname);
      const board = hasProject && BOARD_PATH.exec(pathname);
      const current = calendar
        ? QUERY_PAGES.calendar.page
        : board
          ? QUERY_PAGES.board.page
          : QUERY_PAGES.work_packages.page;

      if (page && !page.split(" and ").includes(current)) {
        return { status: "elsewhere", unavailable: [] };
      }

      if (calendar) return syncCalendarQuery(mode, pathname, calendar[1]);
      if (board) return syncBoardQuery(mode, pathname, board[1]);
      return syncWorkPackageQuery(mode);
    }

    async function restoreActiveChanges(mode = "load") {
      const response = await sendWithSession(function (sessionId) {
        return getJson(
          `/diffs/active?session_id=${encodeURIComponent(sessionId)}${historyQuery}`
        );
      });

      if (!response.ok) {
        throw new Error("RESTORE_FAILED");
      }

      const active = await response.json();
      setUndoAvailable(Boolean(active?.version_id));
      let diffs = Array.isArray(active?.diffs) ? active.diffs : [];

      // A newest change this widget cannot draw was stored but never shown:
      // its reply was lost, or rolling it back failed. Roll it back now. Older
      // ones stay, since removing them would undo the changes made after them.
      while (diffs.length > 0 && !canApply(diffs[diffs.length - 1].payload)) {
        if (!(await discardVersion(diffs[diffs.length - 1].version_id))) break;
        diffs = diffs.slice(0, -1);
      }

      appliedChanges = diffs.map((diff) => diff.payload);
      renderUiState(appliedChanges);
      await syncPageQuery(mode).catch(function (error) {
        console.warn("Adaptive assistant could not update the page's query", error);
      });
    }

    function isOnPage(selector) {
      return (
        typeof document.querySelector !== "function" ||
        document.querySelector(selector) !== null
      );
    }

    function navigateToView(path) {
      const match =
        typeof location !== "undefined" &&
        location.pathname.match(/^\/projects\/([^/]+)/);

      if (!match) {
        return false;
      }

      const url = `/projects/${match[1]}/${path}`;

      if (typeof Turbo !== "undefined" && typeof Turbo.visit === "function") {
        Turbo.visit(url);
      } else {
        location.assign(url);
      }

      return true;
    }

    // A chart setting changes nothing visible while the chart itself is
    // hidden or has nothing to draw, so the reply says why.
    function chartNote(change, state, elsewhere) {
      const chartSetting = steps(change).some(
        (step) => step?.action === "set_grouping" || step?.action === "set_date_range"
      );

      if (!chartSetting) {
        return "";
      }

      if (state.panels.get(PANEL_SELECTORS[CHART_TARGET]) === false) {
        return ' The work chart is hidden, so say "show the work over time chart" to see it.';
      }

      if (!elsewhere && pageElements(CHART_GRAPH).length === 0) {
        return " The work chart has nothing to show yet: it draws the project's phases, milestones and sprints.";
      }

      return "";
    }

    // Roll back a version the service just stored. True once it is gone.
    async function discardVersion(versionId) {
      try {
        const response = await sendWithSession(function (sessionId) {
          return postJson(
            `/diffs/${encodeURIComponent(versionId)}/rollback`,
            { session_id: sessionId }
          );
        });

        if (!response.ok) return false;

        const result = await response.json();
        setUndoAvailable(Boolean(result.version_id));
        return true;
      } catch {
        return false;
      }
    }

    // A reply for a change that is not on screen. The study counts it apart
    // from a change that was made.
    function notApplied(text) {
      return { text: text, applied: false };
    }

    async function applyApprovedChange(change, versionId, description) {
      appliedChanges = appliedChanges.concat([change]);
      if (versionId) {
        undoStack = undoStack.concat([{ kind: "layout" }]);
        setUndoAvailable(true);
      }
      const { latest, state } = renderUiState(appliedChanges);
      const version = versionId ? ` (version ${versionId.slice(0, 8)})` : "";

      // The service accepted a change this widget cannot draw. Keeping it
      // would leave a stored version that is not on screen, so undo it.
      if (!latest) {
        appliedChanges = appliedChanges.slice(0, -1);
        renderUiState(appliedChanges);

        if (versionId && (await discardVersion(versionId))) {
          return notApplied(`I can't apply "${description}" yet, so I didn't save it.`);
        }

        return notApplied(
          versionId
            ? `Saved "${description}"${version}, but I can't apply that kind of change yet. Use Undo to remove it.`
            : `I can't apply "${description}" yet.`
        );
      }

      if (latest.component && !latest.query && !latest.navigateTo) {
        return componentReply(latest.component, description, version);
      }

      if (latest.removedComponent) {
        return `Done: ${description}${version}.`;
      }

      // A composite that also switches view: the work packages table picks up
      // its query when the list loads.
      if (latest.navigateTo && latest.query) {
        return navigateToView(latest.navigateTo)
          ? `Done: ${description}${version}.`
          : `Saved "${description}"${version}. Open a project to switch its view.`;
      }

      if (latest.query) {
        let result;

        try {
          result = await syncPageQuery("change", latest.page);
        } catch {
          return `Saved "${description}"${version}, but I couldn't update the ${latest.page}. Reload the page to see it.`;
        }

        // The diff belongs to this project, so the column would never show.
        if (latest.column && result.unavailable.includes(latest.column)) {
          appliedChanges = appliedChanges.slice(0, -1);
          renderUiState(appliedChanges);

          if (versionId && (await discardVersion(versionId))) {
            return notApplied(
              `That column isn't available in this project, so I didn't save "${description}".`
            );
          }

          return notApplied(
            `Saved "${description}"${version}, but that column isn't available in this project. Use Undo to remove it.`
          );
        }

        if (result.status === "elsewhere") {
          return `Done: ${description}${version}. You'll see it on the ${latest.page}.`;
        }

        return `Done: ${description}${version}.`;
      }

      if (latest.navigateTo) {
        return navigateToView(latest.navigateTo)
          ? `Done: ${description}${version}.`
          : `Saved "${description}"${version}. Open a project to switch its view.`;
      }

      const where = isOnPage(latest.selector)
        ? ""
        : ` You'll see it on the ${latest.page}.`;
      return `Done: ${description}${version}.${where}${chartNote(change, state, where)}`;
    }

    // The user id OpenProject signed, so two people sharing a browser never
    // see each other's signals. Without it nothing is recorded.
    const signalUser = /^\d+\./.test(userAssertion) ? userAssertion.split(".")[0] : null;
    const signalKey = `aiw-signals:${signalUser}:${projectId}`;
    const signalsOffKey = `aiw-signals-off:${signalUser}`;
    // One component suggestion per browser session, whatever the answer (T7.2).
    const viewOfferedKey = `aiw-view-offered:${signalUser}`;

    function signalStorage() {
      try {
        return typeof localStorage !== "undefined" ? localStorage : null;
      } catch {
        return null;
      }
    }

    // An administrator turns suggestions off for everyone with
    // data-implicit-signals="off" (the plugin setting); the user can turn
    // them off and on for themselves.
    function signalsAvailable() {
      return (
        signalUser !== null &&
        root.dataset.implicitSignals !== "off" &&
        signalStorage() !== null
      );
    }

    function signalsEnabled() {
      try {
        return (
          hasProject &&
          signalsAvailable() &&
          signalStorage().getItem(signalsOffKey) !== "true"
        );
      } catch {
        return false;
      }
    }

    function loadSignals() {
      try {
        return prunedSignals(
          JSON.parse(signalStorage().getItem(signalKey) ?? "null") ?? emptySignals(),
          Date.now()
        );
      } catch {
        return emptySignals();
      }
    }

    function saveSignals(signals) {
      try {
        signalStorage().setItem(signalKey, JSON.stringify(signals));
      } catch {
        // Storage full or blocked: the signal is simply not remembered.
      }
    }

    // The user's counts for every project in this browser.
    function deleteSignals() {
      try {
        const storage = signalStorage();

        for (let index = storage.length - 1; index >= 0; index -= 1) {
          const key = storage.key(index);
          if (key?.startsWith(`aiw-signals:${signalUser}:`)) storage.removeItem(key);
        }
      } catch {
        // Nothing stored that could be removed.
      }
    }

    function turnSignalsOff() {
      try {
        signalStorage().setItem(signalsOffKey, "true");
      } catch {
        // Without storage nothing is recorded anyway.
      }
      deleteSignals();
    }

    function turnSignalsOn() {
      try {
        signalStorage().removeItem(signalsOffKey);
      } catch {
        // Without storage nothing can be recorded.
      }
    }

    let visitId = null;
    let savedProps = null;
    let suggestionCard = null;
    let shownSuggestion = null;

    async function observeSignals() {
      const pathname = typeof location !== "undefined" ? location.pathname : "";

      if (!signalsEnabled() || !WORK_PACKAGE_LIST_PATH.test(pathname ?? "")) {
        return;
      }

      const urlProps = urlQueryProps();

      if (!urlProps) {
        return;
      }

      savedProps = savedProps ?? (await savedQueryProps());
      const applied = appliedSignalKeys(buildUiState(appliedChanges).state);
      const signals = loadSignals();
      // One page load is one visit, however often the table changes during it.
      visitId = visitId ?? Math.max(Date.now(), (signals.visits.at(-1) ?? 0) + 1);
      recordVisit(signals, visitId, handSignals(savedProps, urlProps, applied));
      const view = handView(savedProps, urlProps, applied);
      if (view) recordView(signals, visitId, view);
      saveSignals(signals);

      // A whole view first: it holds the single changes the user repeats.
      const repeated = viewOffered() ? null : pickView(signals);
      if (repeated) {
        await suggestView(repeated);
        return;
      }
      const suggestion = pickSuggestion(signals, applied);
      if (suggestion) offerSuggestion(suggestion);
    }

    let viewRequested = false;

    // The service proposes a component for the view; nothing is stored until Add.
    // A proposal any gate refused is dropped without a word (T7.2).
    async function suggestView(suggestion) {
      if (
        viewRequested ||
        suggestionCard ||
        preview ||
        typeof AdaptiveComponentRenderer !== "object"
      ) {
        return;
      }
      viewRequested = true;

      const response = await sendWithSession(function (sessionId) {
        return postJson("/suggestions/component", {
          session_id: sessionId,
          project_id: projectId,
          signal: suggestion.signal,
        });
      });
      if (!response.ok) {
        return;
      }

      const result = await response.json();
      rememberViewOffered();
      if (result?.status !== "proposed") {
        forgetSignal(suggestion.key, true);
        return;
      }
      if (!signalsEnabled() || suggestionCard || preview) {
        return;
      }

      showPreview(result, { suggestion: suggestion });
    }

    function viewOffered() {
      try {
        return sessionStorage.getItem(viewOfferedKey) === "true";
      } catch {
        return true;
      }
    }

    function rememberViewOffered() {
      try {
        sessionStorage.setItem(viewOfferedKey, "true");
      } catch {
        // viewOffered() is true without storage.
      }
    }

    function closeSuggestion() {
      if (preview?.suggestion) closePreview();
      suggestionCard?.remove();
      suggestionCard = null;
      shownSuggestion = null;
      suggestionWaiting = false;
      delete launcher.dataset.suggestion;
      launcher.setAttribute("aria-label", "Open adaptive assistant");
    }

    function forgetSignal(key, snooze) {
      const signals = loadSignals();
      delete signals.seen[key];
      signals.views = signals.views.filter((item) => item.key !== key);
      if (snooze) signals.snoozed[key] = Date.now() + SIGNAL_SNOOZE_MS;
      saveSignals(signals);
    }

    // Only counts per signal type and capability are kept (T5.5); the service
    // reads the signal to find its capability and discards the rest.
    function recordSuggestionEvent(suggestion, outcome) {
      sendWithSession(function (sessionId) {
        return postJson("/suggestions/events", {
          session_id: sessionId,
          signal: suggestion.signal,
          outcome: outcome,
        });
      }).catch(function () {});
    }

    async function acceptSuggestion(suggestion) {
      const response = await sendWithSession(function (sessionId) {
        return postJson("/suggestions/accept", {
          session_id: sessionId,
          signal: suggestion.signal,
        });
      });

      if (!response.ok) {
        throw new Error("INTENT_REQUEST_FAILED");
      }

      return response.json();
    }

    function suggestionButton(className, label, onClick) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = `aiw-suggestion-button ${className}`;
      button.textContent = label;
      button.addEventListener("click", onClick);
      return button;
    }

    function offerSuggestion(suggestion) {
      if (suggestionCard) {
        return;
      }

      const described = describeSuggestion(suggestion);
      const card = document.createElement("div");
      card.className = "aiw-suggestion";
      card.setAttribute("role", "group");
      card.setAttribute("aria-label", "Suggestion");

      const text = document.createElement("p");
      text.className = "aiw-suggestion-text";
      text.textContent = described.text;

      const accept = suggestionButton("aiw-suggestion-accept", described.accept, async function () {
        if (accept.disabled) return;
        accept.disabled = true;
        setBusy(true);
        recordSuggestionEvent(suggestion, "accepted");

        try {
          const result = await acceptSuggestion(suggestion);
          closeSuggestion();
          forgetSignal(suggestion.key, result?.status !== "ok");
          await displayIntentResult(result);
        } catch (error) {
          accept.disabled = false;
          appendMessage(getUserFriendlyError(error), "assistant");
        } finally {
          setBusy(false);
        }
      });

      const dismiss = suggestionButton("aiw-suggestion-dismiss", "Not now", function () {
        recordSuggestionEvent(suggestion, "not_now");
        closeSuggestion();
        forgetSignal(suggestion.key, true);
        appendMessage(`OK. I won't ask about ${described.about} for a week.`, "assistant");
      });

      const turnOff = suggestionButton("aiw-suggestion-off", "Stop suggestions", stopSuggestions);

      const actions = document.createElement("div");
      actions.className = "aiw-suggestion-actions";
      actions.append(accept, dismiss, turnOff);
      card.append(text, actions);

      messages.appendChild(card);
      markSuggestionShown(suggestion, card);
    }

    function markSuggestionShown(suggestion, card) {
      suggestionCard = card;
      shownSuggestion = suggestion;
      suggestionWaiting = true;
      if (!panel.hidden) showSheet();
      recordSuggestionEvent(suggestion, "shown");
      launcher.dataset.suggestion = "true";
      launcher.setAttribute("aria-label", "Open adaptive assistant (1 suggestion)");
    }

    function stopSuggestions() {
      if (shownSuggestion) recordSuggestionEvent(shownSuggestion, "stopped");
      closeSuggestion();
      turnSignalsOff();
      renderSignalSettings();
      appendMessage(
        "Suggestions are off, and what I had noted about how you use this page is deleted. " +
          "You can turn them back on from the Assistant page.",
        "assistant"
      );
    }

    function renderSignalSettings() {
      signalSettings.hidden = !signalsAvailable();

      try {
        signalSwitch.checked = signalStorage()?.getItem(signalsOffKey) !== "true";
      } catch {
        signalSwitch.checked = false;
      }
    }

    function reportSignalError(error) {
      console.warn("Adaptive assistant could not read how the table is used", error);
    }

    let signalTimer = null;

    function startSignalTimer() {
      if (signalTimer !== null || typeof setInterval !== "function" || !signalsEnabled()) {
        return;
      }

      let lastSearch = location.search;
      signalTimer = setInterval(function () {
        if (root.isConnected === false) {
          clearInterval(signalTimer);
          return;
        }

        if (location.search !== lastSearch) {
          lastSearch = location.search;
          observeSignals().catch(function () {});
        }
      }, SIGNAL_POLL_MS);
    }

    function watchSignals() {
      observeSignals().catch(reportSignalError);
      startSignalTimer();
    }

    signalSwitch.addEventListener("change", function () {
      if (!signalSwitch.checked) {
        stopSuggestions();
        return;
      }

      turnSignalsOn();
      renderSignalSettings();
      appendMessage(
        "Suggestions are on. I'll offer to keep a change once you've made it by hand on " +
          "3 of your last 5 visits.",
        "assistant"
      );
      if (hasProject) watchSignals();
    });

    signalClear.addEventListener("click", function () {
      closeSuggestion();
      deleteSignals();
      appendMessage("I deleted what I had noted about how you use this page.", "assistant");
    });

    if (signalsAvailable()) {
      welcomeMessage.textContent +=
        " I also notice changes you repeat on the work-package list and may suggest " +
        "keeping them. You can turn that off on the Assistant page.";
    } else if (signalUser !== null && root.dataset.implicitSignals === "off") {
      // Suggestions are off for everyone: keep nothing noted before.
      deleteSignals();
    }
    renderSignalSettings();

    if (hasHistory) {
      restoreActiveChanges()
        .catch(function (error) {
          console.warn("Adaptive assistant could not restore your changes", error);
        })
        .then(function () {
          if (hasProject) watchSignals();
        });
    } else {
      // Turbo keeps <head> between visits, so drop a previous project's changes.
      document.getElementById(APPLIED_STYLE_ID)?.remove();
    }

    function announceStateChange(versionId) {
      if (
        typeof root.dispatchEvent === "function" &&
        typeof CustomEvent === "function"
      ) {
        root.dispatchEvent(
          new CustomEvent("aiw:state-changed", {
            detail: { versionId: versionId },
          })
        );
      }
    }

    // Counted by widget/study-recorder.js in the study build.
    function announceIntentResult(status) {
      if (
        typeof root.dispatchEvent === "function" &&
        typeof CustomEvent === "function"
      ) {
        root.dispatchEvent(
          new CustomEvent("aiw:intent-result", {
            bubbles: true,
            detail: { status: status },
          })
        );
      }
    }

    function displayUndoResult(result) {
      if (result.status === "nothing") {
        setUndoAvailable(false);
        appendMessage("There's nothing to undo.", "assistant");
        return;
      }

      if (result.status === "conflict") {
        appendMessage(
          "Another change was saved at the same time. Please try undo again.",
          "assistant"
        );
        return;
      }

      announceStateChange(result.version_id);
      appendMessage(
        result.version_id
          ? "Undid the last change."
          : "Undid the last change. Your view is back to the default.",
        "assistant"
      );
    }


    function announcePreview(action, suggested = false) {
      if (
        typeof root.dispatchEvent === "function" &&
        typeof CustomEvent === "function"
      ) {
        root.dispatchEvent(
          new CustomEvent("aiw:component-preview", {
            bubbles: true,
            detail: { action: action, suggested: suggested },
          })
        );
      }
    }

    function stopRevising() {
      revising = null;
      input.placeholder = INPUT_PLACEHOLDER;
    }

    function closePreview() {
      const closing = preview;
      if (!closing) return;
      preview = null;
      closing.rendered?.destroy?.();
      closing.card.remove();
      if (revising?.proposalId === closing.proposalId) stopRevising();
      if (closing.suggestion) closeSuggestion();
    }

    function setPreviewDisabled(disabled) {
      for (const button of preview?.buttons ?? []) button.disabled = disabled;
    }

    async function acceptProposal(proposalId) {
      const response = await sendWithSession(function (sessionId) {
        return postJson("/components/accept", {
          session_id: sessionId,
          proposal_id: proposalId,
        });
      });

      if (response.ok) {
        return { result: await response.json() };
      }
      return { status: response.status };
    }

    // Nothing is stored or placed until Add: the preview draws the spec here only.
    function showPreview(data, { suggestion = null } = {}) {
      const spec = data.ui_change?.value;
      const proposalId = data.proposal_id;
      const named = data.capability?.name;
      const title =
        typeof named === "string" && named.trim()
          ? named
          : typeof spec?.title === "string"
            ? spec.title
            : "this component";

      if (
        !spec ||
        typeof spec !== "object" ||
        typeof proposalId !== "string" ||
        typeof AdaptiveComponentRenderer !== "object"
      ) {
        appendMessage(`I worked out "${title}", but this page can't preview components.`, "assistant");
        return;
      }

      closePreview();

      const card = document.createElement("div");
      card.className = "aiw-preview";
      card.setAttribute("role", "group");
      card.setAttribute("aria-label", `Preview of ${title}`);

      const text = document.createElement("p");
      text.className = "aiw-preview-text";
      text.textContent =
        !suggestion && typeof data.message === "string" && data.message.trim()
          ? `${data.message} Here's a preview.`
          : `Here's a preview of "${title}".`;
      const intro = [text];
      if (suggestion) {
        const reason = document.createElement("p");
        reason.className = "aiw-preview-reason";
        reason.textContent = suggestionReason(suggestion.signal);
        intro.unshift(reason);
      }
      const announce = (action) => announcePreview(action, Boolean(suggestion));

      const body = document.createElement("div");
      body.className = "aiw-preview-body";

      const add = suggestionButton("aiw-suggestion-accept aiw-preview-add", "Add", async function () {
        if (add.disabled) return;
        setPreviewDisabled(true);
        setBusy(true);
        if (suggestion) recordSuggestionEvent(suggestion, "accepted");

        try {
          const answer = await acceptProposal(proposalId);

          if (answer.result) {
            closePreview();
            const added = answer.result.status === "ok";
            if (suggestion) forgetSignal(suggestion.key, !added);
            const shown = await displayIntentResult(answer.result);
            announce(added && !shown ? "added" : "not_added");
            return;
          }

          if (answer.status === 409) {
            setPreviewDisabled(false);
            appendMessage("Another change was saved at the same time. Press Add again.", "assistant");
            return;
          }

          closePreview();
          if (suggestion) forgetSignal(suggestion.key, true);
          announce("not_added");
          appendMessage(
            answer.status === 404
              ? "That preview has expired. Ask for the component again."
              : answer.status === 422
                ? "This component needs a project. Open one, then ask for it again."
                : "I couldn't add the component. Please ask for it again.",
            "assistant"
          );
        } catch (error) {
          setPreviewDisabled(false);
          appendMessage(getUserFriendlyError(error), "assistant");
        } finally {
          setBusy(false);
        }
      });

      const notNow = suggestionButton("aiw-suggestion-dismiss", "Not now", function () {
        recordSuggestionEvent(suggestion, "not_now");
        closePreview();
        forgetSignal(suggestion.key, true);
        announce("not_now");
        appendMessage(`OK. I won't suggest "${title}" for a week.`, "assistant");
      });

      const stop = suggestionButton("aiw-suggestion-off", "Stop suggestions", function () {
        announce("stopped");
        stopSuggestions();
      });

      const change = suggestionButton("aiw-preview-change", "Change", function () {
        revising = { proposalId: proposalId, title: title };
        input.placeholder = `What should change in "${title}"?`;
        appendMessage(
          `What should I change in "${title}"? For example: "show it as a chart" or "only my tasks".`,
          "assistant",
          { keep: false }
        );
        announcePreview("change");
        input.focus();
      });

      const cancel = suggestionButton("aiw-preview-cancel", "Cancel", function () {
        closePreview();
        announcePreview("cancelled");
        appendMessage(`OK, I won't add "${title}".`, "assistant");
      });

      const actions = document.createElement("div");
      actions.className = "aiw-suggestion-actions aiw-preview-actions";
      const buttons = suggestion ? [add, notNow, stop] : [add, change, cancel];
      actions.append(...buttons);
      card.append(...intro, body, actions);
      messages.appendChild(card);

      let rendered = null;
      try {
        rendered = AdaptiveComponentRenderer.render(body, spec, {
          projectId: hasProject ? projectId : undefined,
        });
      } catch {
        body.textContent = "The preview couldn't be drawn.";
      }

      preview = { card, proposalId, rendered, buttons, suggestion };
      messages.scrollTop = messages.scrollHeight;
      if (suggestion) {
        markSuggestionShown(suggestion, card);
      } else if (!panel.hidden) {
        showSheet();
      }
      announce("shown");
    }

    async function displayIntentResult(data) {
      if (!data || typeof data.status !== "string") {
        appendMessage(
          "I couldn't interpret the assistant's response. Please try again.",
          "assistant"
        );
        return;
      }

      if (data.status === "ok") {
        const capability = data.capability;

        if (
          !capability ||
          typeof capability.name !== "string" ||
          typeof capability.description !== "string"
        ) {
          appendMessage(
            "I couldn't retrieve the details for that request. Please try again.",
            "assistant"
          );
          return;
        }

        // A composite's description lists its steps, so the reply says what changed.
        const description =
          data.ui_change?.action === "composite"
            ? `${capability.name} (${capability.description})`
            : capability.name;

        if (!data.ui_change || typeof data.ui_change !== "object") {
          appendMessage(`${capability.name}: ${capability.description}`, "assistant");
          return;
        }

        const reply = await applyApprovedChange(data.ui_change, data.version_id, description);

        if (typeof reply === "string") {
          appendMessage(reply, "assistant", {
            change: { name: capability.name.slice(0, 200), version_id: data.version_id ?? null },
          });
          return;
        }

        appendMessage(reply.text, "assistant");
        return "not_applied";
      }

      if (data.status === "proposed") {
        showPreview(data);
        return;
      }

      if (data.status === "fallback" || data.status === "rejected") {
        const message =
          typeof data.message === "string" && data.message.trim()
            ? data.message
            : data.status === "fallback"
              ? "I couldn't understand that request. Try rephrasing."
              : "You do not have permission to perform this action.";

        appendMessage(message, "assistant");
        return;
      }

      appendMessage(
        "I couldn't process that request. Please try again.",
        "assistant"
      );
    }

    function getUserFriendlyError(error) {
      if (error && error.message === "BFF_NOT_CONFIGURED") {
        return "The assistant is not configured yet. Please contact your administrator.";
      }

      if (
        error &&
        (error.message === "SESSION_INITIALIZATION_FAILED" ||
          error.message === "INVALID_SESSION_RESPONSE")
      ) {
        return "I couldn't start an assistant session. Please try again.";
      }

      if (error && error.message === "PROPOSAL_EXPIRED") {
        return "That preview has expired. Ask for the component again.";
      }

      if (error && error.message === "UNDO_FAILED") {
        return "I couldn't undo the last change. Please try again.";
      }

      if (error && error.message === "AUTHENTICATION_FAILED") {
        return "Your assistant session could not be authenticated. Please refresh the page and try again.";
      }

      return "I couldn't reach the assistant or process your request. Please check your connection and try again.";
    }

    launcher.addEventListener("click", function () {
      if (launcher.dataset.justDragged) {
        delete launcher.dataset.justDragged;
        return;
      }

      setPanelOpen(true);
    });

    closeButton.addEventListener("click", function () {
      setPanelOpen(false);
    });

    function typingInField(target) {
      return Boolean(
        target?.isContentEditable ||
          /^(INPUT|TEXTAREA|SELECT)$/.test(target?.tagName ?? "")
      );
    }

    // "/" opens the bar from anywhere on the page except a text field; Esc on
    // the bar collapses it. Turbo runs this again on every visit, so the
    // previous page's handler is removed first.
    function onKeydown(event) {
      if (root.isConnected === false) return;

      if (
        event.key === "/" &&
        panel.hidden &&
        !event.ctrlKey &&
        !event.metaKey &&
        !event.altKey &&
        !typingInField(event.target)
      ) {
        event.preventDefault?.();
        setPanelOpen(true);
      } else if (event.key === "Escape" && !panel.hidden && focusInPanel()) {
        setPanelOpen(false);
      }
    }

    if (document.aiwKeydown) {
      document.removeEventListener?.("keydown", document.aiwKeydown);
    }
    document.aiwKeydown = onKeydown;
    document.addEventListener?.("keydown", onKeydown);

    newConversationButton.addEventListener("click", function () {
      startNewConversation();
      input.focus();
    });

    form.addEventListener("submit", async function (event) {
      event.preventDefault();

      const message = input.value.trim();

      if (!message || sendButton.disabled) {
        return;
      }

      await conversationRestored;
      if (lastActivity && Date.now() - lastActivity > CONVERSATION_IDLE_MS) {
        startNewConversation();
      }
      appendMessage(message, "user");
      input.value = "";
      setBusy(true);
      sendButton.textContent = "Sending…";
      let working = null;
      const workingTimer = setTimeout(function () {
        working = appendMessage(WORKING_MESSAGE, "assistant", { keep: false });
        working.className += " aiw-working";
      }, WORKING_DELAY_MS);

      const revises = revising?.proposalId;

      try {
        const result = await submitIntent(message, revises);
        if (revises) stopRevising();
        const shown = await displayIntentResult(result);
        announceIntentResult(
          shown ?? (typeof result?.status === "string" ? result.status : "invalid")
        );
      } catch (error) {
        announceIntentResult("error");
        if (error?.message === "PROPOSAL_EXPIRED") closePreview();
        appendMessage(getUserFriendlyError(error), "assistant");
        input.value = message;
      } finally {
        clearTimeout(workingTimer);
        working?.remove();
        setBusy(false);
        sendButton.textContent = "Send";
        input.focus();
      }
    });

    undoButton.addEventListener("click", async function () {
      if (undoButton.disabled) {
        return;
      }

      setBusy(true);

      try {
        const latest = undoStack[undoStack.length - 1];
        if (latest?.kind === "edit") {
          await undoEdit(latest);
          return;
        }
        if (latest) undoStack = undoStack.slice(0, -1);

        const result = await undoLastChange();
        let refreshFailed = false;

        if (result.status === "undone") {
          const mode = changesQuery(result.undoneChange) ? "undo" : "load";
          await restoreActiveChanges(mode).catch(function () {
            refreshFailed = true;
          });
        }

        displayUndoResult(result);

        if (refreshFailed) {
          appendMessage("Refresh the page to see the change.", "assistant");
        }

        if (steps(result.undoneChange).some((step) => step?.action === "select_view")) {
          navigateToView(VIEW_PATHS[previousView(result.remainingChanges)]);
        }
      } catch (error) {
        appendMessage(getUserFriendlyError(error), "assistant");
      } finally {
        setBusy(false);
      }
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initializeWidget);
  } else {
    initializeWidget();
  }
})();
