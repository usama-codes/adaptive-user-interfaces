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
  const MAX_HOURS = 24;
  const MAX_COMMENT = 2000;

  // Keep in step with ACTIONS in adaptive_ui_service/app/models/component_spec.py.
  const CELL_ACTIONS = {
    change_status: { field: "status", input: "select" },
    change_assignee: { field: "assignee", input: "select", optional: true },
    change_start_date: { field: "startDate", input: "date" },
    change_finish_date: { field: "dueDate", input: "date" },
    change_progress: { field: "percentageDone", input: "percent" },
  };
  const FORM_ACTIONS = {
    log_time: { button: "Log time" },
    add_comment: { button: "Comment" },
  };
  // A board's card move is T7.8; until then a board with these actions is read-only.
  const BOARD_ACTIONS = new Set(["change_status", "change_assignee"]);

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
    edit_forbidden: "OpenProject didn't allow this change. You may not have permission to edit this work package.",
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

  function actionFits(spec, type) {
    const cell = CELL_ACTIONS[type];
    if (spec.block === "board") {
      return BOARD_ACTIONS.has(type) && spec.board?.column_field === cell.field;
    }
    if (cell) {
      return (
        (spec.block === "table" || spec.block === "list") &&
        spec.fields.some((item) => item?.field === cell.field)
      );
    }
    return Boolean(FORM_ACTIONS[type]) && spec.block === "card" && (spec.card?.mode ?? "list") === "list";
  }

  function actionProblem(spec) {
    const actions = spec.actions ?? [];
    if (!Array.isArray(actions)) {
      return true;
    }
    if (spec.spec_version === 1) {
      return actions.length > 0;
    }
    const types = actions.map((action) => action?.type);
    return (
      types.length === 0 ||
      spec.source.name !== "work_packages" ||
      new Set(types).size !== types.length ||
      !types.every((type) => actionFits(spec, type))
    );
  }

  function specProblem(spec) {
    if (!spec || typeof spec !== "object" || ![1, 2].includes(spec.spec_version)) {
      return true;
    }
    if (!BLOCKS.includes(spec.block) || !SOURCES[spec.source?.name]) {
      return true;
    }
    if (!Array.isArray(spec.fields) || spec.fields.length === 0) {
      return true;
    }
    if (actionProblem(spec)) {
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

  function renderTable(b, spec, data, locale, editor) {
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
        const text = displayValue(row, item.field, locale);
        const editable = editor?.cell(row, item.field, text);
        const td = b.el("td", short ? "aiw-component__cell--nowrap" : null, editable ? null : text);
        if (editable) {
          td.appendChild(editable);
        }
        tr.appendChild(td);
      });
      bodyNode.appendChild(tr);
    });
    table.appendChild(bodyNode);
    scroll.appendChild(table);
    return [scroll, moreNote(b, data.rows.length, data.total)];
  }

  function listItem(b, row, fields, locale, className, editor) {
    const item = b.el("li", className);
    const [first, ...rest] = fields;
    const firstText = displayValue(row, first.field, locale);
    const firstEdit = editor?.cell(row, first.field, firstText);
    const primary = b.el("span", "aiw-component__primary", firstEdit ? null : firstText || "—");
    if (firstEdit) {
      primary.appendChild(firstEdit);
    }
    item.appendChild(primary);

    if (editor && rest.some((field) => editor.edits(field.field))) {
      const meta = b.el("span", "aiw-component__meta");
      rest.forEach(function (field) {
        const value = displayValue(row, field.field, locale);
        const edit = editor.cell(row, field.field, value);
        if (!value && !edit) {
          return;
        }
        if (meta.childNodes.length) {
          meta.appendChild(b.el("span", null, " · "));
        }
        meta.appendChild(b.el("span", null, `${field.label ?? humanize(field.field)}: `));
        meta.appendChild(edit ?? b.el("span", null, value));
      });
      item.appendChild(meta);
      return item;
    }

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

  function renderList(b, spec, data, locale, maxRows = MAX_ROWS, editor = null) {
    const fields = spec.fields.slice(0, MAX_LIST_FIELDS);
    const rows = data.rows.slice(0, maxRows);
    const list = b.el("ul", "aiw-component__list");
    rows.forEach(function (row) {
      const item = listItem(b, row, fields, locale, "aiw-component__item", editor);
      const forms = spec.block === "card" ? editor?.forms(row) : null;
      if (forms) {
        item.appendChild(forms);
      }
      list.appendChild(item);
    });
    return [list, moreNote(b, rows.length, data.total)];
  }

  function renderCard(b, spec, data, locale, editor) {
    const mode = spec.card?.mode ?? "list";
    if (mode === "list") {
      return renderList(b, spec, data, locale, MAX_CARD_ROWS, editor);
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

  function columnValue(rows, field) {
    const link = rows[0]?._links?.[field];
    if (link === undefined) return undefined;
    if (!link || typeof link.href !== "string") return null;
    return { href: link.href, title: link.title };
  }

  function renderBoard(b, spec, data, locale, editor) {
    const columnField = spec.board.column_field;
    const mover = editor?.mover() ?? null;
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
      column.setAttribute("data-column", name);
      const heading = b.el("h4", "aiw-component__column-title");
      heading.appendChild(b.el("span", null, name));
      const count = b.el("span", "aiw-component__count", rows.length);
      heading.appendChild(count);
      column.appendChild(heading);
      const list = b.el("ul", "aiw-component__column-cards");
      const entry = { name, node: column, list, count, value: columnValue(rows, columnField) };
      rows.forEach(function (row) {
        const card = listItem(b, row, cardFields, locale, "aiw-component__board-card");
        mover?.card(row, card, entry);
        list.appendChild(card);
      });
      mover?.column(entry);
      column.appendChild(list);
      board.appendChild(column);
    });
    return [board, moreNote(b, data.rows.length, data.total)];
  }

  const RENDERERS = {
    table: renderTable,
    list: (b, spec, data, locale, editor) => renderList(b, spec, data, locale, MAX_ROWS, editor),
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

  // ---- Editing (T7.7). Edits go through the caller's runAction, never straight to OpenProject.

  function workPackageId(row) {
    return Number.isInteger(row?.id) && row.id > 0 ? row.id : null;
  }

  function localDate(date) {
    const pad = (value) => String(value).padStart(2, "0");
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  }

  async function readJson(context, url, init) {
    let response;
    try {
      response = await context.fetch(`${context.baseUrl}${url}`, {
        credentials: "same-origin",
        ...init,
        headers: { ...API_HEADERS, ...(init?.headers ?? {}) },
      });
    } catch (error) {
      throw new ComponentError("network");
    }
    if (!response.ok) {
      throw new ComponentError("http", response.status);
    }
    try {
      return await response.json();
    } catch (error) {
      throw new ComponentError("bad_response");
    }
  }

  function optionFrom(item) {
    const href = item?._links?.self?.href ?? item?.href;
    const title = item?.name ?? item?._links?.self?.title ?? item?.title;
    return typeof href === "string" && typeof title === "string" ? { href, title } : null;
  }

  // The work package's form says whether the field can change and to what.
  async function loadChoices(context, row, type) {
    const action = CELL_ACTIONS[type];
    const form = await readJson(context, `/api/v3/work_packages/${workPackageId(row)}/form`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ lockVersion: row.lockVersion }),
    });
    const schema = form?._embedded?.schema?.[action.field];
    if (!schema || schema.writable === false) {
      return { writable: false };
    }
    if (action.input !== "select") {
      return { writable: true };
    }

    let items = schema._embedded?.allowedValues;
    const links = schema._links?.allowedValues;
    if (!Array.isArray(items) && Array.isArray(links)) {
      items = links;
    } else if (!Array.isArray(items) && typeof links?.href === "string" && links.href.startsWith("/api/v3/")) {
      const joiner = links.href.includes("?") ? "&" : "?";
      const collection = await readJson(context, `${links.href}${joiner}pageSize=100`, { method: "GET" });
      items = collection?._embedded?.elements;
    }
    if (!Array.isArray(items)) {
      throw new ComponentError("bad_response");
    }
    const options = items.map(optionFrom).filter(Boolean);
    if (action.optional && schema.required !== true) {
      options.unshift({ href: null, title: "Unassigned" });
    }
    return { writable: true, options };
  }

  function makeEditor(b, spec, context, hooks) {
    const types = new Set(spec.actions.map((action) => action.type));
    const cellTypes = new Map();
    Object.entries(CELL_ACTIONS).forEach(function ([type, action]) {
      if (types.has(type)) {
        cellTypes.set(action.field, type);
      }
    });
    const formTypes = Object.keys(FORM_ACTIONS).filter((type) => types.has(type));
    let closeOpen = null;
    let saving = false;

    function button(className, label, onClick) {
      const node = b.el("button", className, label);
      node.setAttribute("type", "button");
      node.addEventListener("click", onClick);
      return node;
    }

    function subjectOf(row) {
      return displayValue(row, "subject") || `#${workPackageId(row)}`;
    }

    function open(close) {
      closeOpen?.();
      closeOpen = close;
      hooks.setNotice("");
    }

    function onEscape(node, cancel) {
      node.addEventListener("keydown", function (event) {
        if (event.key === "Escape") {
          event.preventDefault?.();
          cancel();
        }
      });
    }

    function confirmation(question, onConfirm, onBack, detail, backLabel = "Back") {
      const box = b.el("div", "aiw-edit__confirm");
      box.setAttribute("role", "group");
      box.setAttribute("aria-label", "Confirm the change");
      box.appendChild(b.el("p", "aiw-edit__question", question));
      if (detail) {
        box.appendChild(b.el("p", "aiw-edit__quote", detail));
      }
      const yes = button("aiw-edit__button aiw-edit__button--primary aiw-edit__confirm-yes", "Confirm", onConfirm);
      const back = button("aiw-edit__button aiw-edit__back", backLabel, onBack);
      box.append(yes, back);
      onEscape(box, onBack);
      return { box, yes, back };
    }

    async function send(request, describe) {
      saving = true;
      let result;
      try {
        result = await context.runAction({
          component: { id: spec.id, page: spec.page },
          ...request,
        });
      } catch (error) {
        result = { status: "error" };
      }
      saving = false;
      closeOpen = null;

      if (!hooks.isCurrent()) {
        return;
      }
      if (result?.status !== "ok") {
        describe.restore?.();
      }
      if (result?.status === "ok") {
        hooks.setNotice(describe.saved, "success");
        hooks.refresh();
      } else if (result?.status === "conflict") {
        hooks.setNotice(describe.conflict(result.currentText), "warning");
        hooks.refresh();
      } else if (result?.status === "forbidden") {
        if (describe.forbidden) {
          describe.forbidden(result.message);
        } else {
          hooks.forbidden(result.message);
        }
      } else {
        const reason = typeof result?.message === "string" && result.message.trim() ? ` ${result.message.trim()}.` : "";
        hooks.setNotice(
          `Couldn't save the change.${reason.replace(/\.\.$/, ".")} The component now shows what OpenProject has.`,
          "danger"
        );
        hooks.refresh();
      }
    }

    function cell(row, field, text) {
      const type = cellTypes.get(field);
      if (!type || workPackageId(row) === null || !Number.isInteger(row.lockVersion)) {
        return null;
      }
      const action = CELL_ACTIONS[type];
      const label = humanize(field);
      const subject = subjectOf(row);
      const shown = (value) => (action.input === "percent" && value !== "" ? `${value}%` : value || "none");
      const holder = b.el("span", "aiw-edit");

      function showValue(focus) {
        const start = button("aiw-edit__value", text || "—", edit);
        start.setAttribute("aria-label", `Change ${label} of "${subject}", now ${shown(text)}`);
        holder.replaceChildren(start);
        if (focus) {
          start.focus?.();
        }
      }

      function cancel() {
        closeOpen = null;
        showValue(true);
      }

      async function edit() {
        if (saving) {
          return;
        }
        open(() => showValue(false));
        const mine = closeOpen;
        const loading = b.el("span", "aiw-edit__status", "Loading…");
        loading.setAttribute("role", "status");
        holder.replaceChildren(loading);

        let choices;
        try {
          choices = await loadChoices(context, row, type);
        } catch (error) {
          if (closeOpen !== mine) return;
          closeOpen = null;
          showValue(true);
          hooks.setNotice(`Couldn't load the choices for ${label}: ${errorMessage(error)}`, "danger");
          return;
        }
        if (closeOpen !== mine) return;
        if (!choices.writable) {
          closeOpen = null;
          showValue(true);
          hooks.setNotice(`OpenProject doesn't let you change ${label} on "${subject}" here.`, "info");
          return;
        }
        showEditor(choices);
      }

      function showEditor(choices) {
        const form = b.el("span", "aiw-edit__editor");
        let input;
        if (action.input === "select") {
          input = b.el("select", "aiw-edit__input");
          const current = row._links?.[field]?.href ?? null;
          choices.options.forEach(function (option) {
            const node = b.el("option", null, option.title);
            node.setAttribute("value", option.href ?? "");
            if ((option.href ?? null) === current) {
              node.setAttribute("selected", "");
            }
            input.appendChild(node);
          });
          input.value = current ?? "";
        } else {
          input = b.el("input", "aiw-edit__input");
          if (action.input === "date") {
            input.setAttribute("type", "date");
            input.value = rawValue(row, field) ?? "";
          } else {
            input.setAttribute("type", "number");
            input.setAttribute("min", "0");
            input.setAttribute("max", "100");
            input.setAttribute("step", "1");
            input.value = String(rawValue(row, field) ?? 0);
          }
        }
        input.setAttribute("aria-label", `New ${label} for "${subject}"`);
        const error = b.el("span", "aiw-edit__error");
        error.setAttribute("role", "alert");

        function next() {
          const value = valueFrom(input.value, choices);
          if (value === undefined) {
            error.textContent = action.input === "percent" ? "Enter a whole number from 0 to 100." : "Pick a value.";
            return;
          }
          if (value.text === shown(text)) {
            error.textContent = `${label} is already ${value.text}.`;
            return;
          }
          confirm(value, choices);
        }

        const ok = button("aiw-edit__button aiw-edit__button--primary aiw-edit__next", "Next", next);
        const back = button("aiw-edit__button aiw-edit__cancel", "Cancel", cancel);
        onEscape(form, cancel);
        input.addEventListener("keydown", function (event) {
          if (event.key === "Enter") {
            event.preventDefault?.();
            next();
          }
        });
        form.append(input, ok, back, error);
        holder.replaceChildren(form);
        input.focus?.();
      }

      function valueFrom(raw, choices) {
        if (action.input === "select") {
          const option = choices.options.find((item) => (item.href ?? "") === raw);
          return option ? { payload: option.href ? { href: option.href } : null, text: option.title } : undefined;
        }
        if (action.input === "date") {
          if (raw === "") return { payload: null, text: "none" };
          return /^\d{4}-\d{2}-\d{2}$/.test(raw) ? { payload: raw, text: raw } : undefined;
        }
        const number = Number(raw);
        return raw !== "" && Number.isInteger(number) && number >= 0 && number <= 100
          ? { payload: number, text: `${number}%` }
          : undefined;
      }

      function confirm(value, choices) {
        const question = `Change ${label} of "${subject}" from ${shown(text)} to ${value.text}?`;
        const step = confirmation(
          question,
          function () {
            step.yes.disabled = true;
            step.back.disabled = true;
            const status = b.el("span", "aiw-edit__status", "Saving…");
            status.setAttribute("role", "status");
            step.box.appendChild(status);
            send(
              {
                action: type,
                workPackageId: workPackageId(row),
                lockVersion: row.lockVersion,
                value: value.payload,
                summary: {
                  done: `${label} of "${subject}" is now ${value.text}.`,
                  undone: `${label} of "${subject}" is back to ${shown(text)}.`,
                  what: `${label} of "${subject}"`,
                },
              },
              {
                saved: `Saved: ${label} of "${subject}" is now ${value.text}.`,
                conflict(currentText) {
                  const now = typeof currentText === "string" ? `: ${label} is now ${currentText}` : "";
                  return `Someone else changed "${subject}" since it loaded${now}. The component now shows the latest data. Try again.`;
                },
              }
            );
          },
          () => showEditor(choices)
        );
        holder.replaceChildren(step.box);
        step.yes.focus?.();
      }

      showValue(false);
      return holder;
    }

    function forms(row) {
      if (!formTypes.length || workPackageId(row) === null) {
        return null;
      }
      const subject = subjectOf(row);
      const area = b.el("div", "aiw-edit__forms");

      function showButtons(focusType) {
        const bar = b.el("div", "aiw-edit__bar");
        formTypes.forEach(function (type) {
          const start = button(`aiw-edit__button aiw-edit__open aiw-edit__open--${type}`, FORM_ACTIONS[type].button, () =>
            openForm(type)
          );
          start.setAttribute("aria-label", `${FORM_ACTIONS[type].button} on "${subject}"`);
          bar.appendChild(start);
          if (type === focusType) {
            start.focus?.();
          }
        });
        area.replaceChildren(bar);
      }

      function field(labelText, input) {
        const label = b.el("label", "aiw-edit__field");
        label.appendChild(b.el("span", "aiw-edit__label", labelText));
        label.appendChild(input);
        return label;
      }

      function openForm(type) {
        if (saving) {
          return;
        }
        open(() => showButtons());
        const cancel = () => {
          closeOpen = null;
          showButtons(type);
        };
        const form = b.el("div", `aiw-edit__form aiw-edit__form--${type}`);
        form.setAttribute("role", "group");
        form.setAttribute("aria-label", `${FORM_ACTIONS[type].button} on "${subject}"`);
        const error = b.el("p", "aiw-edit__error");
        error.setAttribute("role", "alert");
        let read;
        let first;

        if (type === "log_time") {
          const hours = b.el("input", "aiw-edit__input aiw-edit__hours");
          hours.setAttribute("type", "number");
          hours.setAttribute("min", "0.25");
          hours.setAttribute("max", String(MAX_HOURS));
          hours.setAttribute("step", "0.25");
          hours.value = "";
          const date = b.el("input", "aiw-edit__input aiw-edit__date");
          date.setAttribute("type", "date");
          date.value = localDate(context.now());
          const note = b.el("input", "aiw-edit__input aiw-edit__note");
          note.setAttribute("type", "text");
          note.setAttribute("maxlength", "255");
          note.value = "";
          form.append(field("Hours", hours), field("Date", date), field("Comment (optional)", note));
          read = function () {
            const amount = Number(hours.value);
            if (!(hours.value !== "" && amount > 0 && amount <= MAX_HOURS)) {
              return { problem: `Enter hours between 0 and ${MAX_HOURS}.` };
            }
            if (!/^\d{4}-\d{2}-\d{2}$/.test(date.value)) {
              return { problem: "Pick a date." };
            }
            const comment = note.value.trim();
            return {
              value: { hours: amount, spent_on: date.value, comment },
              question: `Log ${formatNumber(amount)} h on ${date.value} to "${subject}"?`,
              detail: comment,
              saved: `Logged ${formatNumber(amount)} h on "${subject}".`,
              summary: {
                done: `Logged ${formatNumber(amount)} h on ${date.value} to "${subject}".`,
                undone: `Removed the ${formatNumber(amount)} h logged on ${date.value} to "${subject}".`,
                what: `the time logged to "${subject}"`,
              },
            };
          };
          first = hours;
        } else {
          const comment = b.el("textarea", "aiw-edit__input aiw-edit__comment");
          comment.setAttribute("rows", "3");
          comment.setAttribute("maxlength", String(MAX_COMMENT));
          comment.value = "";
          form.append(field("Comment", comment));
          read = function () {
            const textValue = comment.value.trim();
            if (!textValue) {
              return { problem: "Write a comment first." };
            }
            return {
              value: { comment: textValue },
              question: `Add this comment to "${subject}"?`,
              detail: textValue,
              saved: `Added your comment to "${subject}".`,
              summary: { done: `Added your comment to "${subject}".`, undone: null, what: `the comment on "${subject}"` },
            };
          };
          first = comment;
        }

        const next = button("aiw-edit__button aiw-edit__button--primary aiw-edit__next", "Next", function () {
          const entry = read();
          if (entry.problem) {
            error.textContent = entry.problem;
            return;
          }
          const step = confirmation(
            entry.question,
            function () {
              step.yes.disabled = true;
              step.back.disabled = true;
              send(
                {
                  action: type,
                  workPackageId: workPackageId(row),
                  lockVersion: row.lockVersion ?? null,
                  value: entry.value,
                  summary: entry.summary,
                },
                {
                  saved: entry.saved,
                  conflict: () => `Someone else changed "${subject}" since it loaded. The component now shows the latest data. Try again.`,
                }
              );
            },
            function () {
              area.replaceChildren(form);
            },
            entry.detail
          );
          area.replaceChildren(step.box);
          step.yes.focus?.();
        });
        const back = button("aiw-edit__button aiw-edit__cancel", "Cancel", cancel);
        onEscape(form, cancel);
        form.append(error, next, back);
        area.replaceChildren(form);
        first.focus?.();
      }

      showButtons();
      return area;
    }

    const boardType =
      spec.block === "board"
        ? [...types].find(
            (type) => BOARD_ACTIONS.has(type) && CELL_ACTIONS[type]?.field === spec.board?.column_field
          ) ?? null
        : null;

    function mover() {
      if (!boardType) {
        return null;
      }
      const label = humanize(CELL_ACTIONS[boardType].field);
      const columns = [];
      let dragging = null;

      function recount() {
        columns.forEach((entry) => {
          entry.count.textContent = String(entry.list.children.length);
        });
      }

      function targets(item) {
        return columns.filter((entry) => entry !== item.column && entry.value !== undefined);
      }

      function showStart(item, focus) {
        const start = button("aiw-edit__button aiw-edit__move-open", "Move", () => choose(item));
        start.setAttribute("aria-label", `Move "${item.subject}" to another ${label.toLowerCase()}`);
        item.area.replaceChildren(start);
        if (focus) {
          start.focus?.();
        }
      }

      function choose(item) {
        if (saving) {
          return;
        }
        const options = targets(item);
        open(() => showStart(item, false));
        const cancel = () => {
          closeOpen = null;
          showStart(item, true);
        };
        const form = b.el("div", "aiw-edit__editor aiw-edit__move-form");
        const select = b.el("select", "aiw-edit__input");
        select.setAttribute("aria-label", `New ${label} for "${item.subject}"`);
        options.forEach(function (entry, index) {
          const node = b.el("option", null, entry.name);
          node.setAttribute("value", String(index));
          select.appendChild(node);
        });
        select.value = options.length ? "0" : "";
        const error = b.el("span", "aiw-edit__error");
        error.setAttribute("role", "alert");
        const next = () => {
          const target = options[Number(select.value)];
          if (!target) {
            error.textContent = `There is no other ${label.toLowerCase()} on this board to move it to.`;
            return;
          }
          move(item, target);
        };
        select.addEventListener("keydown", function (event) {
          if (event.key === "Enter") {
            event.preventDefault?.();
            next();
          }
        });
        onEscape(form, cancel);
        form.append(
          select,
          button("aiw-edit__button aiw-edit__button--primary aiw-edit__next", "Next", next),
          button("aiw-edit__button aiw-edit__cancel", "Cancel", cancel),
          error
        );
        item.area.replaceChildren(form);
        select.focus?.();
      }

      async function move(item, to) {
        if (saving || to === item.column || to.value === undefined) {
          return;
        }
        const from = item.column;
        const fromCards = [...from.list.children];
        const toCards = [...to.list.children];
        const putBack = () => {
          from.list.replaceChildren(...fromCards);
          to.list.replaceChildren(...toCards);
          recount();
          showStart(item, false);
        };
        open(putBack);
        const mine = closeOpen;
        from.list.replaceChildren(...fromCards.filter((node) => node !== item.node));
        to.list.appendChild(item.node);
        recount();
        const checking = b.el("span", "aiw-edit__status", "Checking…");
        checking.setAttribute("role", "status");
        item.area.replaceChildren(checking);

        let choices;
        try {
          choices = await loadChoices(context, item.row, boardType);
        } catch (error) {
          if (closeOpen !== mine) return;
          closeOpen = null;
          putBack();
          hooks.setNotice(`Couldn't check whether "${item.subject}" can move: ${errorMessage(error)}`, "danger");
          return;
        }
        if (closeOpen !== mine) return;
        const target = to.value === null ? null : to.value.href;
        if (!choices.writable || !choices.options.some((option) => (option.href ?? null) === target)) {
          closeOpen = null;
          putBack();
          hooks.setNotice(
            choices.writable
              ? `OpenProject doesn't allow moving "${item.subject}" to ${to.name}.`
              : `OpenProject doesn't let you change ${label} on "${item.subject}" here.`,
            "info"
          );
          return;
        }

        const cancel = () => {
          closeOpen = null;
          putBack();
          item.area.children[0]?.focus?.();
        };
        const step = confirmation(
          `Move "${item.subject}" from ${from.name} to ${to.name}?`,
          function () {
            step.yes.disabled = true;
            step.back.disabled = true;
            const status = b.el("span", "aiw-edit__status", "Saving…");
            status.setAttribute("role", "status");
            step.box.appendChild(status);
            send(
              {
                action: boardType,
                workPackageId: workPackageId(item.row),
                lockVersion: item.row.lockVersion,
                value: target === null ? null : { href: target },
                summary: {
                  done: `${label} of "${item.subject}" is now ${to.name}.`,
                  undone: `${label} of "${item.subject}" is back to ${from.name}.`,
                  what: `${label} of "${item.subject}"`,
                },
              },
              {
                saved: `Moved "${item.subject}" to ${to.name}.`,
                conflict(currentText) {
                  const now = typeof currentText === "string" ? `: ${label} is now ${currentText}` : "";
                  return `Someone else changed "${item.subject}" since it loaded${now}. The board now shows the latest data. Try again.`;
                },
                restore: putBack,
                forbidden(message) {
                  const reason = typeof message === "string" && message.trim() ? message.trim() : "OpenProject didn't allow this move.";
                  hooks.setNotice(`${reason} "${item.subject}" is back in ${from.name}.`, "danger");
                },
              }
            );
          },
          cancel,
          null,
          "Cancel"
        );
        item.area.replaceChildren(step.box);
        step.yes.focus?.();
      }

      function card(row, node, column) {
        if (workPackageId(row) === null || !Number.isInteger(row.lockVersion)) {
          return;
        }
        const item = { row, node, column, subject: subjectOf(row), area: b.el("div", "aiw-edit__move") };
        node.setAttribute("draggable", "true");
        node.setAttribute("data-work-package-id", String(workPackageId(row)));
        node.addEventListener("dragstart", function (event) {
          if (saving || closeOpen) {
            event.preventDefault?.();
            return;
          }
          dragging = item;
          event.dataTransfer?.setData?.("text/plain", String(workPackageId(row)));
          if (event.dataTransfer) {
            event.dataTransfer.effectAllowed = "move";
          }
        });
        node.addEventListener("dragend", function () {
          dragging = null;
          columns.forEach((entry) => entry.node.setAttribute("data-drop-target", "false"));
        });
        showStart(item, false);
        node.appendChild(item.area);
      }

      function column(entry) {
        columns.push(entry);
        const accepts = () => dragging !== null && dragging.column !== entry && entry.value !== undefined;
        entry.node.addEventListener("dragover", function (event) {
          if (accepts()) {
            event.preventDefault?.();
            entry.node.setAttribute("data-drop-target", "true");
          }
        });
        entry.node.addEventListener("dragleave", function () {
          entry.node.setAttribute("data-drop-target", "false");
        });
        entry.node.addEventListener("drop", function (event) {
          event.preventDefault?.();
          entry.node.setAttribute("data-drop-target", "false");
          const item = accepts() ? dragging : null;
          dragging = null;
          if (item) {
            move(item, entry);
          }
        });
      }

      return { card, column };
    }

    return {
      cell,
      forms,
      mover,
      edits: (field) => cellTypes.has(field),
    };
  }

  function idFromHref(href) {
    const match = /\/(\d+)$/.exec(typeof href === "string" ? href : "");
    return match ? Number(match[1]) : null;
  }

  // The `action` of POST /actions/run (T7.4): status and assignee go as ids.
  function editBody(request) {
    if (request.action === "log_time") {
      return { type: "log_time", ...request.value };
    }
    if (request.action === "add_comment") {
      return { type: "add_comment", comment: request.value.comment };
    }
    const select = CELL_ACTIONS[request.action]?.input === "select";
    return {
      type: request.action,
      value: select ? (request.value === null ? null : idFromHref(request.value.href)) : request.value,
      lock_version: request.lockVersion,
    };
  }

  function valueText(value) {
    if (value === null) return "none";
    if (typeof value === "string" || typeof value === "number") return String(value);
    if (typeof value?.name === "string") return value.name;
    return undefined;
  }

  // A runAction for POST /actions/run. `send(body)` adds the session, posts the body and
  // returns the fetch Response.
  function actionClient(send) {
    return async function runAction(request) {
      const response = await send({
        page: request.component.page,
        component_id: request.component.id,
        work_package_id: request.workPackageId,
        action: editBody(request),
      });
      let body = null;
      try {
        body = await response.json();
      } catch (error) {
        body = null;
      }
      if (response.ok) {
        return { status: "ok", edit: body };
      }
      const message = typeof body?.error?.message === "string" ? body.error.message : undefined;
      if (response.status === 409) {
        const details = body?.error?.details;
        return {
          status: "conflict",
          currentText: details && "current_value" in details ? valueText(details.current_value) : undefined,
        };
      }
      if (response.status === 403) {
        return { status: "forbidden", message };
      }
      return { status: "error", message };
    };
  }

  function render(container, spec, options = {}) {
    const doc = container.ownerDocument ?? options.document ?? root.document;
    const b = makeBuilder(doc);
    const context = {
      projectId: options.projectId,
      baseUrl: options.baseUrl ?? "",
      fetch: options.fetch ?? root.fetch?.bind(root),
      locale: options.locale ?? doc.documentElement?.lang,
      runAction: typeof options.runAction === "function" ? options.runAction : null,
      now: typeof options.now === "function" ? options.now : () => new Date(),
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
    const notice = b.el("p", "aiw-component__notice");
    notice.setAttribute("role", "status");

    function setNotice(message, tone = "info") {
      notice.textContent = message;
      notice.className = `aiw-component__notice aiw-component__notice--${tone}`;
      section.replaceChildren(...(message ? [header, notice, body] : [header, body]));
    }

    let generation = 0;
    let destroyed = false;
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

    let editor = null;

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
            show("ready", RENDERERS[spec.block](b, spec, data, context.locale, editor));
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
      destroyed = true;
      generation += 1;
      controller?.abort();
      container.replaceChildren();
    }

    const editable = valid && spec.spec_version === 2 && context.runAction;
    if (editable) {
      editor = makeEditor(b, spec, context, {
        refresh: () => refresh(),
        setNotice,
        isCurrent: () => !destroyed,
        forbidden(message) {
          setNotice(typeof message === "string" ? message : "", "danger");
          showError(new ComponentError("edit_forbidden"));
        },
      });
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
    actionClient,
    BLOCKS,
    SOURCES,
    CELL_ACTIONS,
    FORM_ACTIONS,
  };

  root.AdaptiveComponentRenderer = api;
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
