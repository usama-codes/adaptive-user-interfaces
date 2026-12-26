//-- copyright
// Adaptive UI for OpenProject
// Copyright (C) 2026 the Adaptive UI Team
//
// This program is free software; you can redistribute it and/or modify it under
// the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.
//++

// Study build only (ADAPTIVE_UI_STUDY=baseline|assistant, see
// docs/evaluation/user-study.md). Records time, clicks and page loads per task
// in both conditions, so plain OpenProject is measured the same way as the
// assistant. Only counts and timestamps are kept: no page content, no chat text.
(function () {
  "use strict";

  const STORAGE_KEY = "aiw-study";
  const BAR_ID = "aiw-study-bar";
  const WIDGET_ROOT = "#adaptive-intent-widget-root";
  const TASKS = ["P", "T1", "T2", "T3", "T4", "T5", "T6", "T7", "T8"];
  const TASK_SETS = ["A", "B"];

  if (document.aiwStudyRecorder) {
    return;
  }
  document.aiwStudyRecorder = true;

  function emptyState() {
    return { participant: "", taskSet: "A", records: [], current: null };
  }

  function loadState() {
    try {
      return { ...emptyState(), ...JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "{}") };
    } catch (_error) {
      return emptyState();
    }
  }

  function saveState(state) {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
  }

  function condition() {
    return document.getElementById("aiw-study-root")?.dataset.condition ?? "unknown";
  }

  function update(change) {
    const state = loadState();
    change(state);
    saveState(state);
    render();
  }

  function startTask(task) {
    update(function (state) {
      state.current = {
        task: task,
        startedAt: Date.now(),
        clicks: 0,
        assistantClicks: 0,
        messages: 0,
        pageLoads: 0,
        results: {},
        components: {},
        suggestedComponents: {},
        edits: {},
      };
    });
  }

  function finishTask(outcome) {
    update(function (state) {
      const current = state.current;
      if (!current) return;

      state.records.push({
        participant: state.participant,
        condition: condition(),
        taskSet: state.taskSet,
        task: current.task,
        outcome: outcome,
        startedAt: new Date(current.startedAt).toISOString(),
        durationMs: Date.now() - current.startedAt,
        clicks: current.clicks,
        assistantClicks: current.assistantClicks,
        messages: current.messages,
        pageLoads: current.pageLoads,
        results: current.results,
        components: current.components ?? {},
        suggestedComponents: current.suggestedComponents ?? {},
        edits: current.edits ?? {},
      });
      state.current = null;
    });
  }

  function countDuringTask(count) {
    const state = loadState();
    if (!state.current) return;
    count(state.current);
    saveState(state);
  }

  function within(target, selector) {
    return typeof target?.closest === "function" && target.closest(selector) !== null;
  }

  function exportRecords() {
    const state = loadState();
    const file = new Blob([JSON.stringify(state.records, null, 2) + "\n"], {
      type: "application/json",
    });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(file);
    link.download = `study-${state.participant || "unknown"}-${condition()}.json`;
    link.click();
    URL.revokeObjectURL(link.href);
  }

  function clearRecords() {
    if (confirm("Delete every recorded task in this browser?")) {
      localStorage.removeItem(STORAGE_KEY);
      render();
    }
  }

  function button(label, className, onClick) {
    const element = document.createElement("button");
    element.type = "button";
    element.className = `aiw-study-button ${className}`;
    element.textContent = label;
    element.addEventListener("click", onClick);
    return element;
  }

  function select(className, options, value, onChange) {
    const element = document.createElement("select");
    element.className = className;
    options.forEach(function (option) {
      const item = document.createElement("option");
      item.value = option;
      item.textContent = option;
      element.appendChild(item);
    });
    element.value = value;
    element.addEventListener("change", function () {
      onChange(element.value);
    });
    return element;
  }

  function render() {
    const bar = document.getElementById(BAR_ID);
    if (!bar) return;

    const state = loadState();
    bar.replaceChildren();

    const participant = document.createElement("input");
    participant.className = "aiw-study-participant";
    participant.placeholder = "P01";
    participant.value = state.participant;
    participant.disabled = state.current !== null;
    participant.setAttribute("aria-label", "Participant");
    participant.addEventListener("change", function () {
      update(function (next) {
        next.participant = participant.value.trim();
      });
    });

    const taskSet = select("aiw-study-set", TASK_SETS, state.taskSet, function (value) {
      update(function (next) {
        next.taskSet = value;
      });
    });
    taskSet.disabled = state.current !== null;
    taskSet.setAttribute("aria-label", "Task set");

    const status = document.createElement("span");
    status.className = "aiw-study-status";

    if (state.current) {
      status.textContent = `${condition()} · ${state.current.task} running`;
      bar.append(
        status,
        button("Done", "aiw-study-done", function () {
          finishTask("completed");
        }),
        button("Failed", "aiw-study-failed", function () {
          finishTask("failed");
        })
      );
      return;
    }

    const task = select("aiw-study-task", TASKS, nextTask(state), function () {});
    task.setAttribute("aria-label", "Task");
    status.textContent = `${condition()} · ${state.records.length} recorded`;

    bar.append(
      participant,
      taskSet,
      task,
      button("Start", "aiw-study-start", function () {
        if (!loadState().participant) {
          status.textContent = "Enter the participant id first.";
          return;
        }
        startTask(task.value);
      }),
      status,
      button("Export", "aiw-study-export", exportRecords),
      button("Clear", "aiw-study-clear", clearRecords)
    );
  }

  function nextTask(state) {
    const done = state.records
      .filter((record) => record.condition === condition())
      .map((record) => record.task);
    return TASKS.find((task) => !done.includes(task)) ?? TASKS[TASKS.length - 1];
  }

  function mount() {
    if (document.getElementById(BAR_ID) || !document.body) return;

    countDuringTask(function (current) {
      current.pageLoads += 1;
    });

    const bar = document.createElement("div");
    bar.id = BAR_ID;
    bar.setAttribute("role", "toolbar");
    bar.setAttribute("aria-label", "Study recorder");
    document.body.appendChild(bar);
    render();
  }

  document.addEventListener(
    "click",
    function (event) {
      if (within(event.target, `#${BAR_ID}`)) return;
      countDuringTask(function (current) {
        current.clicks += 1;
        if (within(event.target, WIDGET_ROOT)) current.assistantClicks += 1;
      });
    },
    true
  );

  document.addEventListener(
    "submit",
    function (event) {
      if (!within(event.target, WIDGET_ROOT)) return;
      countDuringTask(function (current) {
        current.messages += 1;
      });
    },
    true
  );

  document.addEventListener("aiw:intent-result", function (event) {
    const result = event.detail?.status ?? "unknown";
    countDuringTask(function (current) {
      current.results[result] = (current.results[result] ?? 0) + 1;
    });
  });

  document.addEventListener("aiw:component-preview", function (event) {
    const action = event.detail?.action ?? "unknown";
    const kind = event.detail?.suggested === true ? "suggestedComponents" : "components";
    countDuringTask(function (current) {
      current[kind] = current[kind] ?? {};
      current[kind][action] = (current[kind][action] ?? 0) + 1;
    });
  });

  document.addEventListener("aiw:component-edit", function (event) {
    const action = event.detail?.action ?? "unknown";
    countDuringTask(function (current) {
      current.edits = current.edits ?? {};
      current.edits[action] = (current.edits[action] ?? 0) + 1;
    });
  });

  document.addEventListener("turbo:load", mount);

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mount);
  } else {
    mount();
  }
})();
