//-- copyright
// Adaptive UI for OpenProject
// Copyright (C) 2026 the Adaptive UI Team
//
// This program is free software; you can redistribute it and/or modify it under
// the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.
//++

// Every piece of text is set with textContent; no string is ever parsed as HTML.

(function (root) {
  "use strict";

  const API_HEADERS = {
    Accept: "application/hal+json",
    "X-Requested-With": "XMLHttpRequest",
  };
  const SVG_NS = "http://www.w3.org/2000/svg";

  const BLOCKS = ["table", "list", "card", "chart", "board"];
  const MAX_ROWS = 50;
  const MAX_FIELDS = 8;
  const MAX_LIST_FIELDS = 4;
  const MAX_CARD_ROWS = 10;
  const MAX_CHART_GROUPS = 8;
  const MAX_LINE_POINTS = 12;
  const SERIES_COLOURS = 8;

  // Keep in step with DATA_SOURCES in adaptive_ui_service/app/services/data_sources.py.
  const SOURCES = {
    work_packages: {
      endpoint: "/api/v3/work_packages",
      projectEndpoint: "/api/v3/projects/{id}/work_packages",
      noun: ["work package", "work packages"],
    },
    time_entries: { endpoint: "/api/v3/time_entries", noun: ["time entry", "time entries"] },
    meetings: { endpoint: "/api/v3/meetings", noun: ["meeting", "meetings"] },
    versions: {
      endpoint: "/api/v3/versions",
      projectEndpoint: "/api/v3/projects/{id}/versions",
      noun: ["version", "versions"],
    },
    project_members: { endpoint: "/api/v3/memberships", noun: ["member", "members"] },
    news: { endpoint: "/api/v3/news", noun: ["news item", "news items"] },
    current_user: { endpoint: "/api/v3/users/me", single: true, noun: ["user", "users"] },
  };

  const DURATION_FIELDS = new Set(["hours", "estimatedTime", "remainingTime", "spentTime"]);
  const DATETIME_FIELDS = new Set(["createdAt", "updatedAt", "startTime", "endTime"]);
  const DATE_FIELDS = new Set(["startDate", "dueDate", "endDate", "spentOn"]);
  const LABELS = {
    id: "ID",
    principal: "Member",
    percentageDone: "% complete",
    spentOn: "Date",
    workPackage: "Work package",
    definingProject: "Project",
  };

  const ERROR_MESSAGES = {
    403: "You don't have permission to see this in OpenProject.",
    401: "Your OpenProject session has ended. Sign in again to see this.",
    404: "OpenProject couldn't find what this component reads. It may have been deleted, or you may no longer have access.",
    no_project: "This component reads the current project. Open it inside a project to see it.",
    network: "Couldn't reach OpenProject. Check your connection and try again.",
    bad_response: "OpenProject sent a reply this component can't read.",
    invalid_spec: "This component can't be shown: its spec isn't one this version of the widget supports.",
  };

  class ComponentError extends Error {
    constructor(kind, status) {
      super(typeof kind === "string" ? kind : `HTTP ${status}`);
      this.kind = kind;
      this.status = status;
    }
  }

  function limitOf(spec) {
    const limit = Number(spec.source?.limit);
    return Number.isInteger(limit) && limit >= 1 ? Math.min(limit, MAX_ROWS) : MAX_ROWS;
  }

  // The /api/v3 path and query for a spec. Only fixed endpoints are used, and the
  // project id must be numeric, so a spec can never point the request elsewhere.
  function buildRequest(spec, context = {}) {
    const source = SOURCES[spec?.source?.name];
    if (!source) {
      throw new ComponentError("invalid_spec");
    }
    if (source.single) {
      return source.endpoint;
    }

    const filters = (spec.source.filters ?? []).map(function (filter) {
      return { [filter.field]: { operator: filter.operator, values: [...filter.values] } };
    });
    let path = source.endpoint;

    if ((spec.source.scope ?? "current_project") === "current_project") {
      const projectId = String(context.projectId ?? "");
      if (!/^\d+$/.test(projectId)) {
        throw new ComponentError("no_project");
      }
      if (source.projectEndpoint) {
        path = source.projectEndpoint.replace("{id}", projectId);
      } else if (!filters.some((filter) => "project" in filter)) {
        filters.push({ project: { operator: "=", values: [projectId] } });
      }
    }

    const params = new URLSearchParams();
    if (filters.length) {
      params.set("filters", JSON.stringify(filters));
    }
    const sort = spec.source.sort ?? [];
    if (sort.length) {
      params.set("sortBy", JSON.stringify(sort.map((item) => [item.field, item.direction])));
    }
    params.set("pageSize", String(limitOf(spec)));
    params.set("offset", "1");
    return `${path}?${params}`;
  }

  async function loadData(spec, context, signal) {
    const url = `${context.baseUrl ?? ""}${buildRequest(spec, context)}`;
    let response;
    try {
      response = await context.fetch(url, {
        method: "GET",
        headers: API_HEADERS,
        credentials: "same-origin",
        signal,
      });
    } catch (error) {
      if (error?.name === "AbortError") {
        throw error;
      }
      throw new ComponentError("network");
    }

    if (!response.ok) {
      throw new ComponentError("http", response.status);
    }

    let body;
    try {
      body = await response.json();
    } catch (error) {
      throw new ComponentError("bad_response");
    }
    if (!body || typeof body !== "object") {
      throw new ComponentError("bad_response");
    }

    if (SOURCES[spec.source.name].single) {
      return { rows: [body], total: 1 };
    }
    const elements = body._embedded?.elements;
    if (!Array.isArray(elements)) {
      throw new ComponentError("bad_response");
    }
    const rows = elements.slice(0, limitOf(spec));
    const total = Number.isInteger(body.total) ? body.total : elements.length;
    return { rows, total: Math.max(total, rows.length) };
  }

  function rawValue(row, field) {
    if (!row || typeof row !== "object") {
      return null;
    }
    const value = Object.prototype.hasOwnProperty.call(row, field) ? row[field] : undefined;
    if (value !== undefined && value !== null && typeof value !== "object") {
      return value;
    }
    if (value && typeof value === "object" && typeof value.raw === "string") {
      return value.raw;
    }
    const link = row._links?.[field];
    if (Array.isArray(link)) {
      const titles = link.map((item) => item?.title).filter((title) => typeof title === "string");
      return titles.length ? titles.join(", ") : null;
    }
    if (link && typeof link === "object" && typeof link.title === "string") {
      return link.title;
    }
    return null;
  }

  function hoursFrom(value) {
    if (typeof value === "number") {
      return Number.isFinite(value) ? value : null;
    }
    const match = /^P(?:(\d+(?:\.\d+)?)D)?(?:T(?:(\d+(?:\.\d+)?)H)?(?:(\d+(?:\.\d+)?)M)?(?:(\d+(?:\.\d+)?)S)?)?$/.exec(
      String(value)
    );
    if (!match || value === "P" || value === "PT") {
      return null;
    }
    const [, days, hours, minutes, seconds] = match.map((part) => Number(part ?? 0));
    return days * 24 + hours + minutes / 60 + seconds / 3600;
  }

  function formatNumber(value) {
    return String(Number(value.toFixed(2)));
  }

  function formatDateTime(value, locale) {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) {
      return String(value);
    }
    try {
      return date.toLocaleString(locale || undefined, { dateStyle: "medium", timeStyle: "short" });
    } catch (error) {
      return date.toISOString().slice(0, 16).replace("T", " ");
    }
  }

  function displayValue(row, field, locale) {
    const value = rawValue(row, field);
    if (value === null || value === undefined || value === "") {
      return "";
    }
    if (DURATION_FIELDS.has(field)) {
      const hours = hoursFrom(value);
      return hours === null ? String(value) : `${formatNumber(hours)} h`;
    }
    if (DATETIME_FIELDS.has(field)) {
      return formatDateTime(value, locale);
    }
    if (typeof value === "boolean") {
      return value ? "Yes" : "No";
    }
    return String(value);
  }

  function humanize(field) {
    if (LABELS[field]) {
      return LABELS[field];
    }
    const custom = /^customField(\d+)$/.exec(field);
    if (custom) {
      return `Custom field ${custom[1]}`;
    }
    const words = String(field).replace(/([a-z0-9])([A-Z])/g, "$1 $2").toLowerCase();
    return words.charAt(0).toUpperCase() + words.slice(1);
  }

  function labelOf(item) {
    return item.label || humanize(item.field);
  }

  function aggregate(rows, groupBy, measure = "count", measureField, locale) {
    const groups = new Map();
    rows.forEach(function (row) {
      const key = displayValue(row, groupBy, locale) || "(none)";
      let amount = 1;
      if (measure === "sum") {
        amount = hoursFrom(rawValue(row, measureField)) ?? 0;
      }
      groups.set(key, (groups.get(key) ?? 0) + amount);
    });
    return [...groups].map(([label, value]) => ({ label, value }));
  }

  function errorMessage(error) {
    if (error?.kind === "http") {
      return ERROR_MESSAGES[error.status] ?? `OpenProject couldn't load this (error ${error.status}).`;
    }
    return ERROR_MESSAGES[error?.kind] ?? ERROR_MESSAGES.network;
  }

  function specProblem(spec) {
    if (!spec || typeof spec !== "object" || spec.spec_version !== 1) {
      return true;
    }
    if (!BLOCKS.includes(spec.block) || !SOURCES[spec.source?.name]) {
      return true;
    }
    if (!Array.isArray(spec.fields) || spec.fields.length === 0) {
      return true;
    }
    if (Array.isArray(spec.actions) && spec.actions.length > 0) {
      return true;
    }
    if (spec.block === "chart" && !spec.chart?.group_by) {
      return true;
    }
    if (spec.block === "board" && !spec.board?.column_field) {
      return true;
    }
    return false;
  }

  function makeBuilder(doc) {
    function el(tag, className, text) {
      const node = doc.createElement(tag);
      if (className) {
        node.className = className;
      }
      if (text !== undefined && text !== null) {
        node.textContent = String(text);
      }
      return node;
    }

    function svg(tag, attributes = {}) {
      const node = doc.createElementNS(SVG_NS, tag);
      Object.entries(attributes).forEach(function ([name, value]) {
        node.setAttribute(name, String(value));
      });
      return node;
    }

    return { el, svg };
  }

  function nounFor(spec, count) {
    const [one, many] = SOURCES[spec.source.name].noun;
    return count === 1 ? one : many;
  }

  function moreNote(b, shown, total, text) {
    if (total <= shown) {
      return null;
    }
    return b.el("p", "aiw-component__note", text ?? `Showing ${shown} of ${total}.`);
  }

  function renderTable(b, spec, data, locale) {
    const fields = spec.fields.slice(0, MAX_FIELDS);
    const scroll = b.el("div", "aiw-component__scroll");
    const table = b.el("table", "aiw-component__table");
    const head = b.el("thead");
    const headRow = b.el("tr");
    fields.forEach(function (item) {
      const cell = b.el("th", null, labelOf(item));
      cell.setAttribute("scope", "col");
      headRow.appendChild(cell);
    });
    head.appendChild(headRow);
    table.appendChild(head);

    const bodyNode = b.el("tbody");
    data.rows.forEach(function (row) {
      const tr = b.el("tr");
      fields.forEach(function (item) {
        const short = DATE_FIELDS.has(item.field) || DURATION_FIELDS.has(item.field);
        tr.appendChild(b.el("td", short ? "aiw-component__cell--nowrap" : null, displayValue(row, item.field, locale)));
      });
      bodyNode.appendChild(tr);
    });
    table.appendChild(bodyNode);
    scroll.appendChild(table);
    return [scroll, moreNote(b, data.rows.length, data.total)];
  }

  function listItem(b, row, fields, locale, className) {
    const item = b.el("li", className);
    const [first, ...rest] = fields;
    item.appendChild(
      b.el("span", "aiw-component__primary", displayValue(row, first.field, locale) || "—")
    );
    const meta = rest
      .map(function (field) {
        const value = displayValue(row, field.field, locale);
        if (!value) {
          return "";
        }
        return field.label ? `${field.label}: ${value}` : value;
      })
      .filter(Boolean);
    if (meta.length) {
      item.appendChild(b.el("span", "aiw-component__meta", meta.join(" · ")));
    }
    return item;
  }

  function renderList(b, spec, data, locale, maxRows = MAX_ROWS) {
    const fields = spec.fields.slice(0, MAX_LIST_FIELDS);
    const rows = data.rows.slice(0, maxRows);
    const list = b.el("ul", "aiw-component__list");
    rows.forEach(function (row) {
      list.appendChild(listItem(b, row, fields, locale, "aiw-component__item"));
    });
    return [list, moreNote(b, rows.length, data.total)];
  }

  function renderCard(b, spec, data, locale) {
    const mode = spec.card?.mode ?? "list";
    if (mode === "list") {
      return renderList(b, spec, data, locale, MAX_CARD_ROWS);
    }

    let figure;
    let caption;
    if (mode === "sum") {
      const field = spec.card.field;
      const total = data.rows.reduce((sum, row) => sum + (hoursFrom(rawValue(row, field)) ?? 0), 0);
      figure = DURATION_FIELDS.has(field) ? `${formatNumber(total)} h` : formatNumber(total);
      const fieldItem = spec.fields.find((item) => item.field === field);
      caption = fieldItem ? labelOf(fieldItem) : humanize(field);
    } else {
      figure = String(data.total);
      caption = nounFor(spec, data.total);
    }

    const card = b.el("div", "aiw-component__card");
    card.appendChild(b.el("span", "aiw-component__figure", figure));
    card.appendChild(b.el("span", "aiw-component__caption", caption));
    const note =
      mode === "sum"
        ? moreNote(b, data.rows.length, data.total, `Sum of the first ${data.rows.length} of ${data.total}.`)
        : null;
    return [card, note];
  }

  function chartGroups(spec, data, locale) {
    const chart = spec.chart;
    let groups = aggregate(data.rows, chart.group_by, chart.measure, chart.measure_field, locale);
    if (chart.type === "line") {
      return groups
        .sort((a, b) => (a.label < b.label ? -1 : a.label > b.label ? 1 : 0))
        .slice(0, MAX_LINE_POINTS);
    }
    groups.sort((a, b) => b.value - a.value);
    if (groups.length > MAX_CHART_GROUPS) {
      const rest = groups.slice(MAX_CHART_GROUPS - 1);
      groups = groups.slice(0, MAX_CHART_GROUPS - 1);
      groups.push({ label: "Other", value: rest.reduce((sum, group) => sum + group.value, 0) });
    }
    return groups;
  }

  function seriesClass(index) {
    return `aiw-component__series aiw-component__series--${index % SERIES_COLOURS}`;
  }

  function formatMeasure(spec, value) {
    const field = spec.chart.measure_field;
    return spec.chart.measure === "sum" && DURATION_FIELDS.has(field)
      ? `${formatNumber(value)} h`
      : formatNumber(value);
  }

  function shortLabel(label) {
    return label.length > 18 ? `${label.slice(0, 17)}…` : label;
  }

  function barChart(b, groups, spec) {
    const rowHeight = 26;
    const width = 400;
    const labelWidth = 130;
    const valueWidth = 56;
    const track = width - labelWidth - valueWidth;
    const height = groups.length * rowHeight;
    const max = Math.max(...groups.map((group) => group.value), 0) || 1;
    const chart = b.svg("svg", { viewBox: `0 0 ${width} ${height}`, class: "aiw-component__svg aiw-component__svg--bar" });
    groups.forEach(function (group, index) {
      const y = index * rowHeight;
      const barWidth = Math.max((group.value / max) * track, group.value > 0 ? 2 : 0);
      const label = b.svg("text", { x: 0, y: y + rowHeight / 2, class: "aiw-component__bar-label" });
      label.textContent = shortLabel(group.label);
      if (label.textContent !== group.label) {
        const full = b.svg("title");
        full.textContent = group.label;
        label.appendChild(full);
      }
      chart.appendChild(label);
      chart.appendChild(
        b.svg("rect", {
          x: labelWidth,
          y: y + 5,
          width: barWidth.toFixed(1),
          height: rowHeight - 10,
          rx: 3,
          class: seriesClass(index),
        })
      );
      const value = b.svg("text", {
        x: (labelWidth + barWidth + 6).toFixed(1),
        y: y + rowHeight / 2,
        class: "aiw-component__bar-value",
      });
      value.textContent = formatMeasure(spec, group.value);
      chart.appendChild(value);
    });
    return chart;
  }

  function pieChart(b, groups) {
    const size = 160;
    const radius = size / 2;
    const total = groups.reduce((sum, group) => sum + group.value, 0) || 1;
    const chart = b.svg("svg", { viewBox: `0 0 ${size} ${size}`, class: "aiw-component__svg aiw-component__svg--pie" });
    let angle = -Math.PI / 2;
    groups.forEach(function (group, index) {
      const share = group.value / total;
      if (share <= 0) {
        return;
      }
      if (share >= 0.9999) {
        chart.appendChild(b.svg("circle", { cx: radius, cy: radius, r: radius, class: seriesClass(index) }));
        return;
      }
      const end = angle + share * 2 * Math.PI;
      const point = (a) => `${(radius + radius * Math.cos(a)).toFixed(2)} ${(radius + radius * Math.sin(a)).toFixed(2)}`;
      const largeArc = share > 0.5 ? 1 : 0;
      chart.appendChild(
        b.svg("path", {
          d: `M ${radius} ${radius} L ${point(angle)} A ${radius} ${radius} 0 ${largeArc} 1 ${point(end)} Z`,
          class: seriesClass(index),
        })
      );
      angle = end;
    });
    return chart;
  }

  function lineChart(b, groups) {
    const width = 320;
    const height = 120;
    const pad = 8;
    const max = Math.max(...groups.map((group) => group.value), 0) || 1;
    const step = groups.length > 1 ? (width - pad * 2) / (groups.length - 1) : 0;
    const points = groups.map(function (group, index) {
      const x = groups.length > 1 ? pad + index * step : width / 2;
      const y = height - pad - (group.value / max) * (height - pad * 2);
      return [x.toFixed(1), y.toFixed(1)];
    });
    const chart = b.svg("svg", { viewBox: `0 0 ${width} ${height}`, class: "aiw-component__svg" });
    chart.appendChild(
      b.svg("line", {
        x1: pad,
        y1: height - pad,
        x2: width - pad,
        y2: height - pad,
        class: "aiw-component__axis",
      })
    );
    chart.appendChild(
      b.svg("polyline", {
        points: points.map((point) => point.join(",")).join(" "),
        class: "aiw-component__line",
      })
    );
    points.forEach(function ([x, y]) {
      chart.appendChild(b.svg("circle", { cx: x, cy: y, r: 3, class: "aiw-component__point" }));
    });
    return chart;
  }

  function renderChart(b, spec, data, locale) {
    const groups = chartGroups(spec, data, locale);
    const figure = b.el("figure", `aiw-component__chart aiw-component__chart--${spec.chart.type}`);
    const draw = { bar: barChart, pie: pieChart, line: lineChart }[spec.chart.type] ?? barChart;
    const chart = draw(b, groups, spec);
    chart.setAttribute("role", "img");
    chart.setAttribute(
      "aria-label",
      groups.map((group) => `${group.label}: ${formatMeasure(spec, group.value)}`).join(", ")
    );
    figure.appendChild(chart);
    const note = moreNote(b, data.rows.length, data.total, `Based on the first ${data.rows.length} of ${data.total}.`);
    if (spec.chart.type === "bar") {
      return [figure, note];
    }

    const legend = b.el("ul", "aiw-component__legend");
    groups.forEach(function (group, index) {
      const item = b.el("li", "aiw-component__legend-item");
      const swatch = b.el("span", `aiw-component__swatch ${seriesClass(spec.chart.type === "line" ? 0 : index)}`);
      swatch.setAttribute("aria-hidden", "true");
      item.appendChild(swatch);
      item.appendChild(b.el("span", "aiw-component__legend-label", group.label));
      item.appendChild(b.el("span", "aiw-component__legend-value", formatMeasure(spec, group.value)));
      legend.appendChild(item);
    });
    figure.appendChild(legend);
    return [figure, note];
  }

  function renderBoard(b, spec, data, locale) {
    const columnField = spec.board.column_field;
    const fields = spec.fields.filter((item) => item.field !== columnField).slice(0, MAX_LIST_FIELDS);
    const cardFields = fields.length ? fields : spec.fields.slice(0, 1);
    const columns = new Map();
    data.rows.forEach(function (row) {
      const key = displayValue(row, columnField, locale) || "(none)";
      if (!columns.has(key)) {
        columns.set(key, []);
      }
      columns.get(key).push(row);
    });

    const board = b.el("div", "aiw-component__board");
    columns.forEach(function (rows, name) {
      const column = b.el("section", "aiw-component__column");
      const heading = b.el("h4", "aiw-component__column-title");
      heading.appendChild(b.el("span", null, name));
      heading.appendChild(b.el("span", "aiw-component__count", rows.length));
      column.appendChild(heading);
      const list = b.el("ul", "aiw-component__column-cards");
      rows.forEach(function (row) {
        list.appendChild(listItem(b, row, cardFields, locale, "aiw-component__board-card"));
      });
      column.appendChild(list);
      board.appendChild(column);
    });
    return [board, moreNote(b, data.rows.length, data.total)];
  }

  const RENDERERS = {
    table: renderTable,
    list: renderList,
    card: renderCard,
    chart: renderChart,
    board: renderBoard,
  };

  function isEmpty(spec, data) {
    if (spec.block === "card" && spec.card?.mode !== "list") {
      return false;
    }
    return data.rows.length === 0;
  }

  function render(container, spec, options = {}) {
    const doc = container.ownerDocument ?? options.document ?? root.document;
    const b = makeBuilder(doc);
    const context = {
      projectId: options.projectId,
      baseUrl: options.baseUrl ?? "",
      fetch: options.fetch ?? root.fetch?.bind(root),
      locale: options.locale ?? doc.documentElement?.lang,
    };
    const valid = !specProblem(spec);

    const section = b.el("section", "aiw-component");
    section.setAttribute("data-block", valid ? spec.block : "invalid");
    if (valid) {
      section.setAttribute("data-component-id", String(spec.id ?? ""));
    }
    const header = b.el("header", "aiw-component__header");
    const title = b.el("h3", "aiw-component__title", valid ? spec.title : "Component");
    header.appendChild(title);
    section.appendChild(header);
    const body = b.el("div", "aiw-component__body");
    body.setAttribute("aria-live", "polite");
    section.appendChild(body);
    container.replaceChildren(section);

    let generation = 0;
    let controller = null;
    let state = "loading";

    function show(nextState, nodes) {
      state = nextState;
      section.setAttribute("data-state", nextState);
      body.setAttribute("aria-busy", nextState === "loading" ? "true" : "false");
      body.replaceChildren(...nodes.filter(Boolean));
    }

    function showError(error, retry = true) {
      const box = b.el("div", "aiw-component__state aiw-component__state--error");
      box.setAttribute("role", "alert");
      box.appendChild(b.el("p", "aiw-component__message", errorMessage(error)));
      if (retry) {
        const button = b.el("button", "aiw-component__retry", "Try again");
        button.setAttribute("type", "button");
        button.addEventListener("click", function () {
          refresh();
        });
        box.appendChild(button);
      }
      show("error", [box]);
    }

    function refresh() {
      generation += 1;
      const current = generation;
      controller?.abort();
      controller = typeof AbortController === "function" ? new AbortController() : null;

      if (!valid) {
        showError(new ComponentError("invalid_spec"), false);
        return Promise.resolve(state);
      }

      // The earlier data goes before the request does, so no later failure can
      // leave it on screen.
      const loading = b.el("p", "aiw-component__state aiw-component__state--loading", "Loading…");
      loading.setAttribute("role", "status");
      show("loading", [loading]);

      return loadData(spec, context, controller?.signal).then(
        function (data) {
          if (current !== generation) {
            return state;
          }
          if (isEmpty(spec, data)) {
            const empty = b.el(
              "p",
              "aiw-component__state aiw-component__state--empty",
              `No ${nounFor(spec, 2)} to show.`
            );
            show("empty", [empty]);
          } else {
            show("ready", RENDERERS[spec.block](b, spec, data, context.locale));
          }
          return state;
        },
        function (error) {
          if (current !== generation || error?.name === "AbortError") {
            return state;
          }
          const retry = error?.kind !== "no_project" && error?.kind !== "invalid_spec";
          showError(error instanceof ComponentError ? error : new ComponentError("network"), retry);
          return state;
        }
      );
    }

    function destroy() {
      generation += 1;
      controller?.abort();
      container.replaceChildren();
    }

    const ready = refresh();
    return {
      element: section,
      ready,
      refresh,
      destroy,
      get state() {
        return state;
      },
    };
  }

  const api = {
    render,
    buildRequest,
    displayValue,
    rawValue,
    hoursFrom,
    humanize,
    aggregate,
    errorMessage,
    ComponentError,
    BLOCKS,
    SOURCES,
  };

  root.AdaptiveComponentRenderer = api;
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
