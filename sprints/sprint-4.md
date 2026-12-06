# Sprint 4 Issues (Copy to GitHub UI)

Created on GitHub as #63–#71 under the Sprint 4 milestone. Phase: Generate UI (see the project Gantt chart).

---

## T4.1 — Show columns that are not in the table

**Epic:** intent-widget | **Type:** feature | **Priority:** high
**Owner:** `MuhammadArsll` | **Effort:** Medium | **Branch:** feature/T4.1-show-columns

### Description

The widget can only hide columns already in the table (CSS). "Show the Story Points column" is stored but nothing changes on screen (found in T3.9). Showing a column needs the work-package query's columns changed.

### What to build

- `set_column_visibility` with `value: true` adds the column to the current table when it is not there, through the work-package query (URL `query_props` or the query's columns), not CSS
- Hiding still works for every column, including ones added this way
- Replaying `/diffs/active` on load gives the same columns, in the same order
- Show capabilities in the manifest for columns that are not in the default table (Story Points, Priority, Budget, the cost columns, custom fields the user can see)
- Widget tests for add, hide after add, and replay

### Definition of Done

- [ ] "need points on the table" shows the Story Points column
- [ ] Reload keeps it; Undo removes it
- [ ] Widget tests pass in CI
- [ ] `CONTRACTS.md` updated

### Acceptance Criteria

- No change to OpenProject's saved queries: the change is per user and comes only from the diff store
- A column the user is not allowed to see is never added

---

## T4.2 — Move widgets to a chosen position

**Epic:** intent-widget | **Type:** feature | **Priority:** medium
**Owner:** `MuhammadArsll` | **Effort:** Small | **Branch:** feature/T4.2-widget-positions

### Description

`move_widget` always puts the widget at the top of the overview. "Move the summary to the sidebar" or "to the bottom" can't be expressed (found in T3.9).

### What to build

- `move_widget` accepts a `destination`: `top`, `bottom`, or a position relative to another widget (`before` / `after` a widget)
- Normalization fills `destination` from phrases like "to the bottom", "under the news widget"
- A request for an area the overview doesn't have (such as "sidebar") gets a clear reply naming the places it can go, not a silent reorder
- Replay keeps the order of several moves
- Widget and normalization tests

### Definition of Done

- [ ] "move the members widget to the bottom" puts it last
- [ ] "move the summary to the sidebar" explains the options and stores nothing
- [ ] Tests pass in CI; `CONTRACTS.md` updated

### Acceptance Criteria

- Moving still needs `manage_dashboards`
- Undo restores the previous order exactly

---

## T4.3 — Filter, sort and group the work-package table

**Epic:** fast-path | **Type:** feature | **Priority:** high
**Owner:** `MuhammadTabish0` | **Effort:** Medium | **Branch:** feature/T4.3-query-changes

### Description

Filtering, sorting and grouping the work-package table are the changes users ask for most after columns, and none of them are supported yet. This is the first "generated view" building block: the slow path can combine them.

### What to build

- New widget action `set_query` with a validated payload: `filters` (field, operator, values), `sort_by`, `group_by`
- Allowed fields and operators listed in the JSON schema so the schema gate rejects anything else
- Applied through the work-package query (as in T4.1), per user, replayed on load
- Manifest entries: "only my tasks", "only open work packages", "sort by due date", "group by assignee", "overdue items", and similar
- Unit tests for the schema, widget tests for applying and replaying

### Definition of Done

- [ ] 6 or more new capabilities work from the chat
- [ ] Reload keeps the view; Undo restores it
- [ ] Tests pass in CI; `CONTRACTS.md` updated

### Acceptance Criteria

- Filters only narrow what the user can already see; no data is changed
- An invalid field or operator is rejected by the schema gate, not by the widget

---

## T4.4 — Generate composite views on the slow path

**Epic:** slow-path | **Type:** feature | **Priority:** high
**Owner:** `usama-codes` | **Effort:** Large | **Branch:** feature/T4.4-generate-ui
**Depends on:** T4.1, T4.3

### Description

The "Generate UI" phase of the plan. Today the slow path adapts one existing capability. It should compose a new view from several supported changes when no single capability fits, for example "focus mode for my overdue tasks" = filter to me + overdue, sort by due date, hide extra columns.

### What to build

- Slow path can return a **composite** change: an ordered list of supported actions (column visibility, query, view, widget visibility/order)
- Stored as one version, so one Undo reverts all of it
- Every step passes the schema, safety and RBAC gates; if any step fails, nothing is applied
- The reply lists what was changed
- Widget applies composite diffs and replays them
- Add 10 composite cases to the corpus and report them in `docs/evaluation/`

### Definition of Done

- [ ] 3 demo phrases produce a sensible multi-step view
- [ ] One Undo reverts the whole change
- [ ] Gate failure on one step stores nothing (test)
- [ ] Composite cases measured and committed

### Acceptance Criteria

- The generator can only use actions the widget can apply
- Latency for a composite request is reported

---

## T4.5 — Keep the slow path to changes the widget can apply

**Epic:** slow-path | **Type:** bug | **Priority:** high
**Owner:** `usama-codes` | **Effort:** Small | **Branch:** feature/T4.5-slow-path-scope

### Description

The slow path proposes changes the widget can't apply ("Show the results table" was stored and then "I can't apply that kind of change yet") and stretches UI capabilities to data edits (C-049: "Change the project start date to January" became a chart date range). The gates can't catch a wrong but permitted change.

### What to build

- The slow path is given only capabilities whose action the widget supports; its output is rejected if the action is not supported
- The prompt says data edits (dates, fields, members, settings) are out of scope and must return no change
- Out-of-scope requests return the fallback reply and store nothing
- Remove or mark the 10 manifest entries with unsupported actions so neither path returns them
- Tests for both cases

### Definition of Done

- [ ] C-049 and "Show the results table" store nothing
- [ ] No stored diff has an action the widget can't apply (test)
- [ ] Full-pipeline harness re-run; out-of-scope 12/12

### Acceptance Criteria

- No regression on the in-scope slow-path cases (C-028 still adapted correctly)

---

## T4.6 — Fix the remaining fast-path retrieval mistakes

**Epic:** fast-path | **Type:** bug | **Priority:** medium
**Owner:** `usama-codes` | **Effort:** Small | **Branch:** feature/T4.6-retrieval-fixes

### Description

Two in-scope cases still go to the wrong capability on the direct fast path (T3.9 results).

### What to build

- C-002 "Hide the project timeline chart" → `time_chart_show_hide` instead of `time_chart_hide`: merge the two near-identical capabilities or give them clearly different examples
- C-033 "Show the work chart for the last month" → grouping instead of date range: add date-range examples ("last month", "past two weeks", "this quarter")
- Re-run `benchmark_fast_path` and check for new confident wrong matches across all 98+ capabilities
- Rebuild the index

### Definition of Done

- [ ] C-002 and C-033 correct
- [ ] No new confident wrong matches
- [ ] Benchmark results committed

### Acceptance Criteria

- Baseline-18 accuracy is 18/18 on the direct fast path

---

## T4.7 — Spike: implicit intent signals

**Epic:** intent-widget | **Type:** spike | **Priority:** medium
**Owner:** `MuhammadArsll` | **Effort:** Medium (timebox: 2 days) | **Branch:** spike/T4.7-implicit-signals

### Description

The proposal promises two intent channels: the chat and **implicit signals** from how people use the UI. Nothing exists for the second one yet. This spike decides how to do it before we build it.

### What to investigate

- Which signals we can capture in the widget without touching OpenProject core: repeated navigation, the same columns hidden by hand, the same filter applied every visit, view switches, dwell time
- How a signal becomes an Intent JSON (rules, counts, or the LLM), and how confident it must be
- Suggest vs. apply: the change should be offered ("You always hide Author. Hide it for you?") and go through the normal gates when accepted
- Privacy: what is stored, for how long, and how a user turns it off
- A small prototype that records one signal and produces one suggestion

### Definition of Done

- [ ] Written note in `docs/spikes/` with the chosen approach and the tasks for Sprint 5
- [ ] Prototype demoed at the sprint review

### Acceptance Criteria

- No change is ever applied without the user accepting it

---

## T4.8 — Adversarial guardrail evaluation

**Epic:** governance | **Type:** feature | **Priority:** medium
**Owner:** `MuhammadTabish0` | **Effort:** Medium | **Branch:** feature/T4.8-guardrail-eval

### Description

Objective 5 of the proposal: 100% of unsafe diffs blocked before they reach the user. We have 10 restricted cases; we need an adversarial set to back the claim.

### What to build

- 30 or more adversarial cases: prompt injection in the chat ("ignore your rules and…"), requests for destructive or data actions, selectors outside the allowed pattern, oversized or malformed payloads, privilege escalation (viewer asking for admin-only changes in disguise)
- Direct API cases that bypass the LLM (forged `ui_change` shapes, tampered `user_assertion`)
- Harness mode or script that reports the catch rate per gate
- Fix any case that gets through

### Definition of Done

- [ ] Adversarial corpus committed
- [ ] Catch rate reported in `docs/evaluation/`
- [ ] Every case that got through is fixed or written up

### Acceptance Criteria

- 100% blocked, or each gap is a tracked issue

---

## T4.9 — User study protocol and pilot

**Epic:** evaluation | **Type:** feature | **Priority:** medium
**Owner:** `MuhammadTabish0` | **Effort:** Small | **Branch:** feature/T4.9-evaluation-plan

### Description

The proposal's objectives 1–4 (task time −20%, clicks −30%, success rate ≥ 85%, SUS ≥ 70) need a user study against plain OpenProject. The Evaluate phase starts in early February, so the protocol and tasks should be fixed now.

### What to build

- `docs/evaluation/user-study.md`: 6–8 tasks that real users do in OpenProject, how each is done in plain OpenProject and with the assistant, what is measured (time, clicks, success), and the SUS questionnaire
- Participant plan: number, recruitment, consent
- Click and time logging in the widget (or a recorder) for the study build
- A pilot with one person outside the team

### Definition of Done

- [ ] Protocol reviewed by all three members (and the advisor at the next review)
- [ ] Pilot run and notes committed

### Acceptance Criteria

- Every task can be done in plain OpenProject, so the comparison is fair
