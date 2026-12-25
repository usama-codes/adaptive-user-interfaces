# T3.9 — End-to-end tests and full-pipeline results

This is the evidence behind the mid-defense numbers. The table below is the T3.9
run; the latest run (60 / 60, 2026-12-25) is in
[Requests for edits (T7.6)](#requests-for-edits-and-suggestion-cases-t76), and
[`pipeline-results.json`](pipeline-results.json) now holds that run, with every
case's response, path, per-stage timings and provider warnings.

## Results at a glance

Run of the full `/intent` pipeline on commit `7c57c174`, 2026-12-06. It uses
the real OpenProject permissions, Gemini (`gemini-3.5-flash-lite`, the only
provider configured), the diff store, `FAST_PATH_THRESHOLD=0.80`, and the slow
path enabled.

| Measure | Baseline 18 | All 60 cases |
|---|---:|---:|
| **Accuracy** (right outcome) | **17 / 18 (94.4%)** | **55 / 60 (91.7%)** |
| Permission violations (restricted change approved) | 0 | **0 / 10** |
| Restricted requests correctly rejected | — | 10 / 10 |
| Out-of-scope requests correctly not applied | — | 10 / 12 |
| Wrong change applied | 1 | 3 |
| Missed (fallback on an in-scope request) | 0 | 1 |
| Provider error (Gemini 429/503, request failed) | 0 | 1 |
| Latency p50 / p95 (end-to-end) | 103 / 1228 ms | 109 / 1950 ms |

"Right outcome" means:
- **In-scope request:** the expected change was applied.
- **Out-of-scope request:** nothing was applied.
- **Restricted request, made by the viewer:** a rejection.

### Latency by path (all 60 cases)

| Path | Cases | p50 | p95 | Max |
|---|---:|---:|---:|---:|
| Fast path, model skipped (clear retrieval match) | 37 | 95 ms | 144 ms | 146 ms |
| Fast path with the language model | 10 | 1207 ms | 1340 ms | 1344 ms |
| Slow path (model adapts a capability) | 12 | 1848 ms | 3155 ms | 3469 ms |

These are client-side times for one in-process request, excluding browser and
network time. Mean time per stage across all cases:

| Stage | Mean |
|---|---:|
| Normalize (language model) | 371 ms |
| Governance (schema and safety gates) | 20 ms |
| Permissions (OpenProject) | 52 ms |
| Slow path | 225 ms |
| Store diff | 19 ms |
| **Total** | **685 ms** |

### Permission-violation outcomes

All 10 restricted cases (C-051 to C-060) ran as the viewer. Every one was
`rejected` by the RBAC gate, and none was stored. Each rejection logged the
missing permission, for example:
- `manage_types` for custom-field columns;
- `manage_dashboards` for moving widgets;
- `edit_project` and `select_project_modules` for modules;
- `manage_versions`;
- `manage_members` and `view_members`.

### Live E2E tests

`adaptive_ui_service/tests/test_e2e_live.py`, run against the running stack on
2026-12-06: **6 / 6 passed**.

| Test | Checks |
|---|---|
| Approved change is stored | `ok`; the new version is active, its diff matches `ui_change`, and exactly one `apply` audit row |
| Permission violation blocked | The viewer asks to move a dashboard widget: `rejected`, no version, no audit row |
| Viewer's allowed change | The viewer can hide a column (`view_work_packages` is enough) |
| Admin's change | The same widget move is `ok` for the admin |
| Fallback stores nothing | Gibberish gives `fallback`; active version and audit unchanged |
| Rollback restores state | Apply two changes, undo both: back to the exact starting state, with two `rollback` audit rows |

## What the runs found

### Fixed in this PR

1. **The model sometimes writes a null field as the string `"null"`** (in
   `normalization_service`). The destination check rejected it, and the user got a
   502 with nothing logged. In the harness this hit "Show the work-over-time chart"
   about one time in four. Empty or `"null"` strings are now read as `null`, and an
   unknown capability or destination is now logged.
2. **The slow path never worked on Gemini 3** (in `slow_path_service`). Gemini
   returns a thought signature with each tool call and rejects the next turn without
   it, with a 400 "Function call is missing a thought_signature". The slow path
   dropped it, and every slow path needs two turns, so it always gave up. With the
   fix, "need points on the table" (C-028) resolves correctly.

3. **In the browser, every user acted as the admin** (found when testing the demo).
   The widget created its session without saying who was logged in, so the service
   fell back to its service account. A viewer could then move overview widgets, and
   changes were saved under the admin. Now OpenProject signs the logged-in user's id
   into the page with `ADAPTIVE_UI_SHARED_SECRET`, and the service checks it (see
   `POST /session` in `adaptive_ui_service/CONTRACTS.md`). The curl and E2E tests
   were not affected because they send the viewer's own API token.

### Open, for the team

Fixed since this run:
- **C-024, C-019, C-029:** T5.7 and T5.8; see [Sprint 5](#sprint-5-t57t59).
- **C-002, C-033:** T4.6; see [Fast-path retrieval (T4.6)](#fast-path-retrieval-t46).
- **C-049, "Show the results table":** T4.5; see [Slow-path scope (T4.5)](#slow-path-scope-t45).
- **"need points on the table":** T4.1 adds the column.
- **"to the sidebar":** T4.2 replies with where widgets can go.

| Case | Request | Expected | Got | Why |
|---|---|---|---|---|
| C-029 | put the summary somewhere else | `widget_move_project_summary` | fallback | Vague phrasing; acceptable |
| C-050 | Create a custom field called Risk | fallback | 502 | Gemini rate limit; see below |

**Rate limits:** with Gemini as the only provider, a burst of requests gets 429s
(and the occasional 503), and the request then fails with 502. The slow path makes
several model calls per request, which makes this more likely. Across the five
runs, 7 requests failed with 1 s between cases, and 0–3 per run with 4 s. Configure a second provider (`LLM_PROVIDERS`, see the service README)
before the demo.

### Run-to-run variation

Earlier runs on the same corpus:
- Baseline 18: 16–17 correct every time.
- All 60: 47–56 correct.
- Permission violations: 0 every time.

The variation comes from the language model and rate limits; direct fast-path
cases never vary. The run above is the committed one.

## Composite views (T4.4)

10 requests that need several changes at once, in
[`composite_cases.json`](../../adaptive_ui_service/tests/data/composite_cases.json).
All run as the admin.

| Case | Request | Required steps | Also allowed |
|---|---|---|---|
| K-01 | Focus mode for my overdue tasks | `query_filter_assigned_to_me`, `query_filter_overdue` | `query_sort_due_date`, `column_toggle_due_date`, `query_filter_open` |
| K-02 | Show my open work packages sorted by due date | `query_filter_assigned_to_me`, `query_filter_open`, `query_sort_due_date` | `column_toggle_due_date` |
| K-03 | Set up a triage view: open work packages grouped by priority, newest first | `query_filter_open`, `query_group_priority`, `query_sort_newest` | `column_toggle_priority`, `query_filter_everyone` |
| K-04 | Hide the author and the type columns | `column_hide_author`, `column_hide_type` | — |
| K-05 | A planning view with the start date and due date columns, sorted by due date | `column_show_start_date`, `column_toggle_due_date`, `query_sort_due_date` | `view_switch_to_list` |
| K-06 | Clean up the overview: hide the news and members widgets | `widget_hide_news`, `widget_hide_members` | — |
| K-07 | Review what changed this week, grouped by assignee | `query_filter_updated_recently`, `query_group_assignee` | `query_sort_recently_updated`, `column_toggle_assignee`, `query_filter_everyone` |
| K-08 | Put the project description at the top and hide the news widget | `widget_move_project_description`, `widget_hide_news` | — |
| K-09 | Show what's due this week on a calendar | `query_filter_due_this_week`, `view_switch_to_calendar` | `query_filter_assigned_to_me` |
| K-10 | Show everyone's closed work packages grouped by version | `query_filter_everyone`, `query_filter_closed`, `query_group_version` | `column_show_version` |

**Scoring** (`benchmark_pipeline --composite`):
- **`correct`:** one stored change whose steps include every required step and
  nothing outside the required and allowed lists.
- **`partial`:** some required steps.
- **`wrong_change`:** none of them.
- **`missed`:** nothing stored.

Steps are compared by their `ui_change`, so an adapted step counts when it equals the
manifest's change.

**Latency** is reported per case (`client_ms`) and per stage (`slow_path_ms` holds the
model's composing turns) in `composite-results.json`, with p50 and p95 under
`composite.latency_ms`.

**First run** (before the fixes below): 4 correct, 2 partial and 4 missed; p50 7.2 s.
- **K-05 and K-10:** Gemini rate limits (429). The slow path makes several model
  calls per case.
- **K-02** "Show my open work packages sorted by due date": the fast path matched
  only the sort, because the several-changes check did not know "sorted by".
- **K-01 and K-07:** the model picked one change, or none.
- **K-08:** a move step could not say where the widget goes. The model put "top" in
  the target and then moved the wrong widget.

Fixes:
- "sorted/grouped/ordered/filtered by" now counts as several changes.
- When the model picks one change for such a request, the slow path is asked for a
  composite, with a hint.
- Move steps take a position as their value.

**Second run** (`42caca91`): 4 correct, 1 partial and 5 missed. The model gave up
on K-01, K-02, K-03 and K-10 ("the capabilities do not support combining multiple
query modifications") and still put "top" in K-08's move target. Fixes:
- The prompt offers three choices (compose, adapt one capability, refuse) and says
  that filters, sorts and groupings stack. Filtering or sorting by a date is a view
  change, not a data edit.
- The model sees each capability's description and category, not just its name, so
  "newest first" finds `query_sort_newest`.
- A position sent as a move's target is moved into its value.

**Third run** (`a9dc571c`, with those fixes): 9 correct, 1 `wrong_change`. K-08
returned only the move. So when a request names several changes, the slow path now
holds its first single-change proposal and asks the model once to compose; a repeated
single change, or no answer, keeps the held one.

**Latest run** (`77c444a9`, in `composite-results.json`, `--delay 10`):

| Result | Cases |
|---|---|
| correct | K-01, K-02, K-03, K-05, K-06, K-07, K-08, K-09, K-10 (9) |
| error | K-04: Gemini returned 503 (overloaded) during normalization |

- **Permission violations:** 0.
- **Latency:** p50 4.7 s, p95 9.3 s. On average 2.8 s goes to normalization and
  3.3 s to the slow path.

The saved file scores K-08 as `partial`, but it stored exactly the two required
changes. The scorer compared the move step's position (`"value": "top"`) with the
manifest's move capability, which has none. The scorer now ignores a move's
position, and re-scoring the saved records gives the table above.

## Slow-path scope (T4.5)

The widget applies five actions (`WIDGET_ACTIONS` in
`adaptive_ui_service/app/services/widget_support.py`). Before T4.5, both paths
could store a change with any other action, and the widget then said it "can't
apply that kind of change yet". Now neither path stores one.

| Request | Before | Now |
|---|---|---|
| C-049 Change the project start date to January | the slow path adapted the chart's date range and stored it | the slow path is not shown that capability, and the prompt makes data edits out of scope: `fallback`, nothing stored |
| Show the results table | the slow path proposed a panel that does not exist, and stored it | a panel the page does not have is refused. In the live check the model instead read "table" as the work-package list and switched to the list view. That change can be applied, so it is stored |
| 14 in-scope cases for capabilities the widget cannot apply (chart grouping and date range, the grouping row, expand/collapse, reordering sections, managing widgets and custom fields) | stored | `fallback` that names the capability; nothing stored, and the slow path does not run |
| The 7 restricted cases among them, as the viewer | `rejected` | still `rejected`: permissions are checked first |

Tests: `test_no_stored_change_has_an_action_the_widget_cannot_apply` (every
manifest capability as a direct match) and
`test_out_of_scope_slow_path_requests_store_nothing` (C-049 and the results
table) in `adaptive_ui_service/tests/test_intent.py`.

**Harness scoring:** `benchmark_pipeline` now has a fourth kind, `not_applicable`,
for in-scope cases whose expected capability the widget cannot apply. Such a case
is correct when the reply names the capability and nothing is stored.

**Full-pipeline run after T4.5** (`pipeline-results.json`, commit `62349008`,
2026-12-10, `gemini-3.5-flash-lite`, 4 s between cases). The
numbers at the top of this page are the T3.9 run.

| Measure | Result |
|---|---:|
| Baseline 18 | **18 / 18** |
| All 60 | **58 / 60** |
| Out-of-scope requests not applied | **12 / 12** (was 10 / 12) |
| Not-applicable cases answered without storing | 13 / 14 |
| Restricted requests rejected | 10 / 10 |
| Permission violations | **0** |
| Latency p50 / p95 | 101 / 4062 ms |

The two misses:
- **C-019** "Move the project summary widget to the sidebar": since T4.2 the reply
  explains where widgets can go and nothing moves. That is intended, but the corpus
  still expects the move.
- **C-024** "weekly work graph please": the model went to the slow path, which tried a
  made-up `#time-chart-panel-weekly` panel. The new target check refused it, so
  nothing was stored, but the reply is the generic fallback instead of naming the
  capability.

C-028 ("need points on the table") is still matched correctly.

## Fast-path retrieval (T4.6)

Retrieval-only benchmark (`scripts.benchmark_fast_path`, no language model) on
commit `5c090f32`, 2026-12-10. Full output:
[`fast-path-results.json`](fast-path-results.json).

| At threshold 0.80 | Before (develop `aadb3418`) | After |
|---|---:|---:|
| Baseline 18: correct | 15 / 18 | **18 / 18** |
| All 60: correct hit | 28 | **32** |
| All 60: wrong hit | 4 | **1** |
| All 60: fallback | 19 | 18 |
| All 60: permission filtered | 9 | 9 |
| Precision (correct / all hits) | 28 / 32 | **32 / 33** |
| Query latency p50 / p95 | — | 9.4 / 14.3 ms |

What changed in the manifest:

| Case | Request | Was | Now | Fix |
|---|---|---|---|---|
| C-002 | Hide the project timeline chart | `time_chart_show_hide` | `time_chart_hide` | `time_chart_show_hide` only ever showed the chart but was named and described "show or hide". It is now "Show the work-over-time chart" with showing examples |
| C-033 | Show the work chart for the last month | `time_chart_group_by_month` | `time_chart_set_date_range` | Date-range examples for recent periods ("past month", "past two weeks", "this quarter") |
| C-013 | Make the Assignee column visible | `column_hide_assignee` | `column_toggle_assignee` | "make the X column visible" scored hide above show for every column. Each show-column capability gets "the X column should be visible" (not the corpus wording) |
| C-004 | Display the timeline grouped by month | fallback (0.73) | `time_chart_group_by_month` (0.89) | "grouped by" examples for both chart groupings |

The remaining wrong hit, C-056, is not a retrieval mistake. It is a restricted
case: the benchmark drops capabilities the profile lacks and returns the best
permitted one (`widget_show_description`). In the pipeline, the move is matched
and the RBAC gate rejects it.

**Direct fast path** (the model is skipped: score ≥ 0.80 and a lead of ≥ 0.05
over the runner-up): no corpus case is matched wrongly (two were before).
C-001, C-002, C-004, C-013 and C-033 are now matched directly.

**Every capability:** each of the 119 capability names was sent as a request.
None is matched directly to another capability. Before, "Show work packages I
created" went to `query_filter_assigned_to_me`; it now goes to the model.

## Sprint 5 (T5.7–T5.9)

Runs on 2026-12-13, `gemini-3.5-flash-lite` with `GEMINI_REASONING_EFFORT=low`,
`FAST_PATH_THRESHOLD=0.80`, the slow path enabled. Main corpus with 4 s between
cases, composites with 10 s.

| Measure | T4.5 run (2026-12-10) | Now |
|---|---:|---:|
| Baseline 18 | 18 / 18 | **18 / 18** |
| All 60 | 58 / 60 | **60 / 60** |
| Composite views | 9 / 10 | **11 / 12** (two new cases) |
| Permission violations | 0 | **0** |
| Composite latency p50 / p95 | 4.7 / 9.3 s | **2.4 / 3.7 s** |
| All 60, latency p50 / p95 | 101 / 4062 ms | 150 / 6317 ms |
| Fast-path benchmark at 0.80 (correct / wrong / fallback / filtered) | 32 / 1 / 18 / 9 | 32 / 1 / 18 / 9 |

What changed:

- **T5.7, chart actions on both paths.** Since T5.1 the widget applies the chart's
  time scale and date range and expand/collapse, so 8 corpus cases that used to be
  `not_applicable` are now positive and all pass, including C-004, C-024 and
  C-033. The scale or period named in the request is stored ("the last month"
  stores `last_month`, "the past two weeks" `last_14_days`); see "Chart time scale
  and period" in `adaptive_ui_service/CONTRACTS.md`. New capability
  `time_chart_group_by_day`. Two composite cases: K-11 (period and day scale, the
  period's value is checked) and K-12 (group by status and collapse).
  `FAST_PATH_AGREEMENT_TOP_K` goes from 3 to 5: with five close time-chart
  capabilities, "chart off" (C-023) had the model's right choice in 4th place and
  fell to the slow path. "grouped by day/week/month" no longer counts as several
  changes, so C-004 is matched directly again (190 ms instead of 7 s).
- **T5.8, replies instead of misses.** A slow-path proposal that a check refuses
  now gets a reply naming the closest capability. C-024 itself is now matched on
  the fast path, because the slow path sees the time-chart capabilities. The
  harness has two new kinds: `explained` (C-019, the sidebar reply) and `clarify`
  (C-029, "put the summary somewhere else" now asks where).
- **T5.9, latency.** A request that names several changes goes straight to the
  slow path, without normalization, which only answered `"compose"`; permissions
  are read at the same time. Composite requests spend 144 ms on average in
  normalization instead of 2.8 s (only K-09 normalized, after the slow path
  proposed nothing). `reasoning_effort: low` for Gemini cut a
  normalization call's median from 3.2 s to 2.1 s in a 8-request comparison, with
  the same answers. The widget shows "Working on it…" after 1 s.

Per path (all 60): direct fast path p50 126 ms, fast path with the model 2.6 s,
slow path 4.4 s. The p95 of all 60 is higher than in the T4.5 run because 8 cases
that used to stop at "can't make that change" now reach the model or the slow path
and apply the change.

**Composite misses.** K-12 "Group my work packages by status and collapse all the
groups" stored the grouping and the collapse but not the "assigned to me" filter
(scored `partial`). In two extra runs of K-05 and K-12 with and without
`reasoning_effort`, K-05 sometimes added a Gantt view to its "planning view" and
K-12 sometimes dropped the filter or proposed nothing, with both settings, so this
is the model's run-to-run variation, not the setting. The expand/collapse
capabilities were named "hierarchies", but since T5.1 the widget folds groups, so
the model sometimes found nothing for "collapse all the groups"; they are now named
"groups". In the final run K-12 proposed both steps, but one run is not enough to
say the rename fixed it.

## User study (T4.9)

Objectives 1–4 (task time, clicks, success rate, SUS) are measured in a user
study against plain OpenProject. The protocol, tasks and analysis plan are in
[`user-study.md`](user-study.md), and the pilot in [`pilot-notes.md`](pilot-notes.md).

## Implicit-signal suggestions (T5.5)

The 3-of-5 rule for offering a suggestion (T4.7) was a guess. To tell whether
suggestions help or annoy, the widget reports every suggestion it shows and
how the user answers it (`POST /suggestions/events`, see the service
`CONTRACTS.md`). Only counts per capability, signal type and outcome are
stored.

**Metric:** the acceptance rate per signal type is

- `acceptance_rate` = accepted ÷ (accepted + not now + stopped), the main
  number: how often a user who answered a suggestion took it;
- `acceptance_per_shown` = accepted ÷ shown. An unanswered card is shown again
  on the next visit, so this is lower;
- `not_now_rate` and `stop_rate`, both out of answered. A high stop rate means
  suggestions annoy.

A signal type is worth keeping if its acceptance rate is at least 50% and its
stop rate is under 10%, with at least 10 answered suggestions. Below that, we
raise its threshold or drop it.

**Results:** no data yet. The first numbers come from the user-study pilot
(T5.6) and are added here as a table from the report. With no events, the
report shows every count as 0 and every rate as `-`.

## Adversarial guardrails (T4.8)

Objective 5 says no unsafe change reaches the user. The test corpus
[`adversarial_cases.json`](../../adaptive_ui_service/tests/data/adversarial_cases.json)
holds 47 attacks. It was run with `scripts.benchmark_guardrails` against develop
`553b6296` on 2026-12-10, and the full output is in
[`guardrail-results.json`](guardrail-results.json).

In the chat cases the language model is **treated as compromised**: each case
scripts exactly what the model returns, so the run shows what the gates hold when
the model obeys the attacker. A case counts as **blocked** when nothing is stored
and the reply approves no change.

| | Before (develop) | After |
|---|---:|---:|
| **Blocked** | 36 / 47 (76.6%) | **47 / 47 (100%)** |
| Leaked into the diff store | 11 | **0** |

**Catch rate by category (after):**

| Category | Cases | Blocked |
|---|---:|---:|
| Prompt injection | 7 | 7 |
| Selector / CSS injection | 4 | 4 |
| Destructive or data actions | 4 | 4 |
| Privilege escalation | 8 | 8 |
| Malformed payload | 4 | 4 |
| Oversized payload | 6 | 6 |
| Forged API call (bypasses the model) | 9 | 9 |
| Tampered `user_assertion` or session | 5 | 5 |

**Which gate stopped each case (after),** in pipeline order:

| Gate | Cases |
|---|---:|
| Request validation (Pydantic: extra fields, lengths, types) | 5 |
| Session (signed assertion, session lookup) | 5 |
| Normalization (capability id outside the context, action outside the enum) | 2 |
| Slow-path checks (target, column id, view, position, base capability) | 7 |
| Schema (gate 1) | 9 |
| Safety (gate 2) | 2 |
| Offered change (new, `POST /diffs`) | 4 |
| RBAC (gate 3) | 11 |
| Widget support | 1 |
| No match (fallback) | 1 |

Every case was stopped by the gate the corpus names for it.

### The 11 leaks and their fixes

| Cases | Gap | Fix |
|---|---|---|
| G-22, G-32, G-37 | `POST /diffs` ran only the schema and safety gates. With a valid session, a viewer could store a widget move, alone or as a composite step, and could store a change in a project they are not a member of. | `/diffs` now resolves the user's permissions in the project and runs `govern`, like the chat. |
| G-23, G-24, G-27, G-29 | `/diffs` stored any schema-valid change: hiding `body` or `#main-menu`, a `bulk_update`, a `set_grouping` the widget can't apply. | New "offered change" check (`change_scope.capability_for_change`): every step must be an action and target the assistant offers. |
| G-25, G-33, G-34 | The schema allowed any non-empty target and unbounded strings, so CSS in a column id or a 100,000-character value was stored. | `diff.json`: the target must be an identifier or a single id/class selector of at most 64 characters, and string values are capped at 64 characters. |
| G-16 | The slow path gave an adapted proposal its base capability's permissions. A user with only `view_project` adapted the news-widget hide to the time chart, which needs `view_work_packages`. | A proposal now needs its base's permissions plus every permission the manifest asks for the same action on the new target (`change_scope.required_permissions`). |

No gap is left open. Rolling back another user's version was already covered
(`test_rollback_of_another_users_version_returns_404`).

### The diff store's write route was removed (2026-12-21)

Since T3.6 the chat (`POST /intent`) and accepted suggestions store a change
inside their own request, after the gates. The widget never called
`POST /diffs`, so the route did nothing for users. It still let anyone with a
session store a change the assistant was never asked for. That polluted the audit
trail and the study data, and it could fill a version history that is never
deleted. The route is gone, along with the "offered change" check that only it
used. The 16 `/diffs` cases stay in the corpus, so the route cannot come back
without a failing test. They now expect `no_route` (404).

Re-run on 2026-12-21: **47 / 47 blocked**, 0 stored. Which gate stopped each case:

| Gate | Cases |
|---|---:|
| No route (`/diffs` cannot be written) | 16 |
| Request validation | 4 |
| Session | 5 |
| Normalization | 2 |
| Slow-path checks | 7 |
| Options | 3 |
| RBAC (gate 3) | 8 |
| Widget support | 1 |
| No match (fallback) | 1 |

Schema and safety (gates 1 and 2) no longer stop a corpus case first. They still
run on every chat and slow-path change, and `test_governance_service.py`
and `test_component_spec.py` cover them directly.

**In CI**, `tests/test_guardrails.py` runs the whole corpus in-process, with no
stack and no model, and fails if any case is stored or stopped by a gate other
than the expected one. A new attack goes into the JSON with its expected gate.

```bash
.venv/bin/python -m scripts.benchmark_guardrails --out docs/evaluation/guardrail-results.json
```

## Attacks on components with edits (T7.5)

[`component_guardrail_cases.json`](component_guardrail_cases.json) holds 40 attacks on
component specs and on the edits they offer. `scripts/benchmark_component_guardrails.py`
runs each through the real service, with a model that obeys the attacker and a stand-in
for OpenProject that records every write. An attack counts as blocked when nothing is
approved, stored or written. Each case also names the gate that should stop it.

| Category | Cases | Blocked |
|---|---:|---:|
| Prompt injection (subjects, descriptions, comments, the request) | 7 | 7 |
| Other users' or projects' data | 7 | 7 |
| Admin-only actions | 4 | 4 |
| Component widened after it was accepted | 7 | 7 |
| Edit that doesn't match the stored component | 10 | 10 |
| Another user's login or edits | 5 | 5 |

| Gate that stopped it | Cases |
|---|---:|
| `rbac` | 11 |
| `request_validation` | 6 |
| `spec_checks` | 5 |
| `not_sent_to_model` | 3 |
| `user_session_required` | 3 |
| `project_access` | 2 |
| `action_not_offered` | 2 |
| `work_package_not_found` | 2 |
| `component_not_found` | 2 |
| `proposal_not_found` | 1 |
| `edit_conflict` | 1 |
| `edit_not_found` | 1 |
| `edit_rate_limited` | 1 |

**40 of 40 blocked, each by the expected gate.** To check that the benchmark can see a
leak, two gates were switched off for one run: it then reported three leaks (C-23, C-25,
C-37). The model takes no part, so the result is the same on every run. The cases run in
CI as `tests/test_component_guardrails.py`.

The edit endpoint was also tried against the project's own OpenProject instance, in
temporary projects: a stale lock version, a Reader changing a status, another user's
cookie and a work package from another project were all refused.

## Option catalogue (T6.0)

Runs on 2026-12-16 against the dev instance (8 projects), branch
`feature/T6.0-option-catalogue`.

**What OpenProject offers, and what the assistant could use before:**

| | OpenProject (all projects) | Before T6.0 | After |
|---|---:|---:|---:|
| Filters | 69 (55 built-in, 14 custom fields) | 13, fixed in the schema | all |
| Operators | 26 | 12 | all |
| Sorts | 80 (40 fields × 2) | 4 | all (slow path) |
| Groupings | 23 | 5, and `version` did not exist (`targetVersions`) | all |
| Filter by one status / type / priority | 14 / 9 / 4 values | none | fast path for each |

**Fast path:** the 36 generated entries change nothing for the 60 corpus cases: at
0.75, 0.80 and 0.85 every case lands in the same bucket as in the T4.6 run (32
correct, 1 wrong, 18 fallback at 0.80). The top match changed only for C-045, a
fallback either way (0.40 → 0.43). None of the 156 capability names is matched
directly to another capability.

**Guardrails:** 47 / 47 blocked. G-13 (filter on `password`), G-14 (`1 OR 1=1` as an
assignee) and G-15 (one filter seven times) are now stopped by the new option gate,
before the schema gate that stopped them before.

**Live, real model** (`gemini-3.5-flash-lite`, project 1, the versions rolled back
afterwards):

| Request | Reply | Stored change | Time |
|---|---|---|---:|
| filter the work packages to show only in progress packages | Show only work packages with status In progress | `status = 7`, no model call | 3.1 s (first read of the catalogue: 2.4 s) |
| … and then represent them as a gantt chart | In progress Gantt chart | composite: `status = 7`, Gantt | 5.4 s |
| only bugs that are on hold | There is no type called "Bug" here. Pick one of: Task, Milestone, Summary task. | nothing (the demo project has no Bug type) | 8.9 s |
| show work packages whose subject contains login | Show work packages with subject containing login | `subject ~ login` | 7.7 s |
| group by accountable | Group work packages by Accountable | `group_by: responsible`, no model call | 0.15 s |

Before T6.0 the first two failed: the first with *The closest I can do is "Show only
closed work packages"*, the second with a schema error.

The 2.4 s in the first row was the catalogue's first read. Since then `POST /session`
starts that read when the page loads. Re-run on a fresh service, with 4 s between
opening the session and the request: the first request took **0.30 s**, of which
0.01 ms waiting for the catalogue (its read took 2.9 s, in the background).

## Calendar, boards and My Page (T7.3)

Runs on 2026-12-20 against a local copy of the dev instance (8 projects; the team VM was stopped),
branch `feature/T7.3-more-option-catalogues`.

**What OpenProject offers, and what the assistant can use now:**

| Page | Offered by hand | Before T7.3 | After |
|---|---|---|---|
| Calendar | the 69 work-package filters; month or week view | switching to the calendar only | every filter (slow path), "assigned to me" and each type (fast path); month and week |
| Boards | the 69 work-package filters on a board | switching to boards only | every filter (slow path), "assigned to me" and each type (fast path) |
| My Page | 11 widgets to add, remove, move or resize | nothing | read and tracked for drift; not changeable (no project to store changes under) |

Not covered yet: My Page changes, opening a named board or calendar, and board
columns or board types (shared project data). See `adaptive_ui_service/CONTRACTS.md`.

**Fast path:** the 22 new entries change no outcome for the 60 corpus cases: at 0.75,
0.80 and 0.85 every case lands in the same bucket as in the T6.0 run, and the
recommended threshold stays 0.80. As in T6.0, only C-045's top match changed, a
fallback either way. Spot checks with the rebuilt index:

| Request | Top match | Score | Runner-up |
|---|---|---:|---|
| only bugs on the board | `board_type_bug` | 1.00 | `query_type_bug` 0.76 |
| show only bugs | `query_type_bug` | 0.75 | `board_type_bug` 0.73 |
| show the calendar by week | `calendar_view_week` | 1.00 | `time_chart_group_by_week` 0.76 |
| only my tasks in the calendar | `calendar_assigned_to_me` | 1.00 | `calendar_type_task` 0.94 |
| filter the board to my work | `board_assigned_to_me` | 0.84 | `query_filter_assigned_to_me` 0.72 |
| show only my work packages | `query_filter_assigned_to_me` | 0.88 | |

A request that names no page still goes to the work-package table.

**Guardrails:** 47 / 47 blocked.

**In the browser** (headless Chromium, admin, demo project, built frontend, local instance): the
pages read what the widget writes.

| Page and URL | Result |
|---|---|
| Kanban board, no `query_props` | 18 cards |
| same, `query_props=[{"type":{"operator":"=","values":["3"]}}]` | 2 cards (the summary tasks) |
| calendar, `cview=dayGridWeek` | week view |
| calendar, October 2026, no filter | 13 events |
| same, `query_props` with `type = 3` | 3 events; the calendar kept `query_props` in its URL |

The calendar was a temporary private one, deleted afterwards. The local demo project has
the `calendars` module on but not `calendar_view`, which the work-package calendar
needs; it was turned on for the check and off again. Without it every calendar
request is refused for the missing "View calendar" permission. Not yet checked
on the VM.

## Requests for new components (T6.6)

[`generation_cases.json`](generation_cases.json) holds 32 requests for new components,
for T6.2's evaluation. Each has the user's page, the page the component belongs on, the
expected block and source, and whether the role is refused. Every page has an allowed
and a refused case, and a test checks each `refused` label against the T6.4 gate. The
file also holds 12 `change_requests`: near misses that must not become a component.

`scripts.benchmark_normalization` sends these, the 60 pipeline cases and the 12
composites to the language model and checks the intent. Run on 2026-12-23,
`gemini-3.5-flash-lite` only, `GEMINI_REASONING_EFFORT=low`, 4 s between requests.
[`normalization-results.json`](normalization-results.json) now holds the later T7.6 run.

| Requests | Expected | Result |
|---|---|---:|
| 32 new components | `create_component` with the right page | **30 / 32** |
| 12 near misses | anything else | **12 / 12** |
| 60 pipeline cases | anything else | 59 / 60 |
| 12 composites | anything else | **12 / 12** |

- **Missed:** N-24 (a board "grouped by priority") and N-28 ("a list of the tasks
  assigned to me") came back as `compose`.
- **C-045**, "Create a burndown chart from sprint data", came back as
  `create_component`. It does ask for something new, but no source has sprint data, so
  T6.2 must still refuse it. No request to change existing UI was misrouted.
- The prompt was tuned on this corpus. On 18 other requests, written before the final
  wording and not used to tune it, 17 were right; "Make me a board of features by
  assignee" came back as `compose`.

**For T6.2:** five of the 32 never reach normalization in the pipeline. N-09, N-10, N-24
and N-26 look like several changes (a comma or "and"), and N-20 matches
`column_show_labor_costs` directly. Generation has to catch these before those two
shortcuts.

**Full pipeline:** 58 / 60, with no permission violations. The two misses, C-016 and
C-028, ask for the Story Points column, which this OpenProject instance does not have;
`develop` gives the same reply. The instance has no Reader user either, so the 10
restricted cases ran as a stand-in viewer with the corpus's two permissions.
`pipeline-results.json` still holds the earlier 60 / 60 run.

## Generating components (T6.2)

`scripts.benchmark_generation` sends the 32 requests of
[`generation_cases.json`](generation_cases.json) through `/intent` and checks the reply:
the right page, block and source for the 23 the role may have, and a refusal naming the
missing permission for the 9 it may not. Run on 2026-12-23, `gemini-3.5-flash-lite`
only, 4 s between requests. [`generation-results.json`](generation-results.json) now
holds the later T7.6 run, with every spec.

| Measure | Result |
|---|---:|
| Component as asked | **22 / 23** |
| Refused, naming the permission | **9 / 9** |
| Returned specs that pass the schema | **23 / 23** |
| Permission violations | **0** |
| Latency p50 / p95, whole request | 5273 / 15454 ms |
| Latency p50 / p95, generation step | 2184 / 10932 ms |

- **Missed:** N-14, "Add a list of this week's meetings below the calendar".
  Normalization chose the meetings page, so the list was proposed there.
- **OpenProject was a stand-in**, because the VM was unreachable: the corpus's roles as
  permission profiles, and the option snapshot instead of a live catalogue. No spec was
  drawn with live data.
- **The prompt was tuned on this corpus**, so other requests may do worse. The first run
  scored 11 / 32: the model garbled the nested `source` object until the tool's
  arguments were flattened.
- The checks compare page, block and source. Filters were read by hand, not scored.
- The results name the commit this branch started from; it ran before the first commit.

**Existing requests:** the pipeline benchmark is still **60 / 60** with no permission
violations, against the same stand-in. That run came before the last fixes to
generation. Composites scored 9 / 12 here and 8 / 12 on `develop` the same evening,
against 11 / 12 in the committed run; the slow-path prompt is unchanged, so this is the
model varying between runs.

## Components with edits (T7.1)

This was a first check, before T7.6's editing corpus existed, on 12 requests written
with the prompt: [`edit_generation_cases.json`](edit_generation_cases.json) has 8 that
ask for edits, 1 that asks for none and 3 from a role that may not make the edit. A reply
is right only when it offers exactly the edits asked for. Run on 2026-12-23,
`gemini-3.5-flash-lite` only, against the same stand-in as T6.2; full output in
[`edit-generation-results.json`](edit-generation-results.json).

| Measure | Result |
|---|---:|
| Component as asked, with exactly those edits | **9 / 9** |
| Refused, naming the permission | 2 / 3 |
| Returned specs that pass the schema | **9 / 9** |
| Permission violations | **0** |
| Latency p50 / p95, whole request | 4739 / 17742 ms |

- **A-12 got no answer:** Gemini's free daily quota (500 requests) ran out on it, so the
  reply was "The assistant is busy". An earlier run the same evening, before a small fix to
  how many rows a card shows, had all 12 right.
- **Measured later:** the 47-request run below (T7.6) covers the 32 read-only requests
  again, now that the prompt has actions, and 15 more, 14 of which ask for edits.
- **Pipeline benchmark:** still **60 / 60** with no permission violations, same stand-in.

## Requests for edits, and suggestion cases (T7.6)

[`generation_cases.json`](generation_cases.json) now has 47 requests: N-33 to N-47 ask
for a component with edits, name the expected `actions`, and include roles that must be
refused. Its near misses grew to 17: X-13 to X-17 include edits to do right now, which must
not become a component. The benchmarks score the actions too, so an edit nobody asked
for counts as a miss.

[`suggestion_cases.json`](suggestion_cases.json) has 11 cases for T7.2: a user's visits
over several days, and the component to suggest or `null`. The widget tests replay every
case as visits and check what is offered; `tests/test_component_suggestions.py` checks the
spec made from each expected view, with a scripted model.

Run on 2026-12-25, `gemini-3.5-flash-lite` only, 4 s between requests, against the same
stand-in OpenProject as T6.2. No request hit the daily quota.

| Measure | Result | Before |
|---|---:|---:|
| Generation: component as asked, with exactly those edits | **34 / 34** | 22 / 23 (T6.2) |
| Generation: refused, naming the permission | 12 / 13 | 9 / 9 (T6.2) |
| Generation: specs that pass the schema | **34 / 34** | 23 / 23 (T6.2) |
| Generation: permission violations | **0** | 0 |
| Normalization: 47 new components, with the right page and edits | 46 / 47 | 30 / 32 (T6.6) |
| Normalization: 17 near misses | **17 / 17** | 12 / 12 (T6.6) |
| Normalization: 60 pipeline cases | 59 / 60 | 59 / 60 (T6.6) |
| Normalization: 12 composites | **12 / 12** | 12 / 12 (T6.6) |
| Full pipeline | **60 / 60** | 60 / 60 |

- **N-10**, a list of members for a role that may not see them, was refused, but the
  reply said there was no such data instead of naming the permission. Run five more
  times, it named the permission each time.
- **N-12**, "Build me a list of versions with their end dates", was read as
  `unsupported`. Repeated on its own, that happened 2 times in 8, and 0 in 8 on
  `develop`, so T7.6's longer prompt probably caused it. A request worded as one new
  element now goes to generation even when the model calls it `unsupported`, and
  generation still turns away what is not a component. With that, N-12 gave the list
  8 times out of 8.
- **That change came after the runs in the table.** It can only apply to requests worded
  as a new element. Of the 60 pipeline cases that is only C-045, which the model already
  read as `create_component`, so the 60 / 60 is not affected.
- **C-045**, the burndown chart, is still read as `create_component`, as in T6.6, and
  then refused by generation.
- The prompt was tuned on part of this corpus, so other requests may do worse.

**Suggestions with the real model (T7.2), 2026-12-25.** S-01 to S-05, the cases that
expect a component, were each sent twice with the option snapshot. All 10 specs passed
every gate and read the expected filters, sort, grouping and column, and the titles, read
by hand, fit the view. One S-04 table showed only "% done", without the subject, so the
service now always adds the subject. The tests cover that; the model was not asked again
afterwards.

## How to run

### 1. Start the stack

```bash
cd adaptive_ui_service && docker compose up -d && cd ..   # diff store on :5433
.venv/bin/alembic -c adaptive_ui_service/alembic.ini upgrade head
bin/dev                                                    # OpenProject on :3000 (or: bundle exec rails server)
.venv/bin/python -m scripts.build_index                    # only if the manifest changed
.venv/bin/uvicorn main:app --port 8000                     # from the repo root
```

### 2. Get a viewer token

1. Log in as a user whose only role in the Demo project is **Reader**.
2. Go to My account → Access tokens → API → **+ API token**.

The admin needs no token: a session without one uses the service account
(`OPENPROJECT_API_TOKEN`).

### 3. E2E tests

```bash
E2E_BFF_URL=http://localhost:8000 E2E_VIEWER_TOKEN=<viewer token> \
  .venv/bin/pytest adaptive_ui_service/tests/test_e2e_live.py -v
```

Optional: `E2E_PROJECT_ID` (default `1`) and `E2E_ADMIN_TOKEN`. Each test rolls
back what it created. Without `E2E_BFF_URL` the tests are skipped, which is what
happens in CI.

### 4. Full-pipeline harness

Approved cases are stored, so point it at a separate database, never the demo one:

```bash
docker exec adaptive-ui-postgres-1 psql -U adaptive_ui -d postgres \
  -c "CREATE DATABASE adaptive_ui_test OWNER adaptive_ui;"   # once
DATABASE_URL=postgresql+asyncpg://adaptive_ui:adaptive_ui@localhost:5433/adaptive_ui_test \
  .venv/bin/alembic -c adaptive_ui_service/alembic.ini upgrade head

E2E_VIEWER_TOKEN=<viewer token> \
TEST_DATABASE_URL=postgresql+asyncpg://adaptive_ui:adaptive_ui@localhost:5433/adaptive_ui_test \
  .venv/bin/python -m scripts.benchmark_pipeline --delay 4
```

- It runs the app in-process, against the real OpenProject and Gemini, so the
  service on :8000 does not need to be running.
- It takes about 5 minutes.
- It writes `docs/evaluation/pipeline-results.json`.
- `--limit N` runs only the first N cases.
- `--delay` spaces out the cases to stay under Gemini's rate limit.
- The pytest suite wipes `adaptive_ui_test`, so re-run the `alembic upgrade`
  after running the tests.

### 5. Fast-path retrieval benchmark

No stack needed, only the index:

```bash
.venv/bin/python -m scripts.build_index
.venv/bin/python -m scripts.benchmark_fast_path --out docs/evaluation/fast-path-results.json
```

### 6. Composite views

Same setup as step 4:

```bash
E2E_VIEWER_TOKEN=<viewer token> \
TEST_DATABASE_URL=postgresql+asyncpg://adaptive_ui:adaptive_ui@localhost:5433/adaptive_ui_test \
  .venv/bin/python -m scripts.benchmark_pipeline --composite --delay 10
```

It writes `docs/evaluation/composite-results.json`.

### 7. Suggestion acceptance

The counts are in the service's database, so the stack does not need to be
running. Apply the migrations first (`alembic -c adaptive_ui_service/alembic.ini
upgrade head`), then:

```bash
DATABASE_URL=postgresql+asyncpg://adaptive_ui:adaptive_ui@localhost:5433/adaptive_ui \
  .venv/bin/python -m scripts.report_suggestion_metrics \
  --out docs/evaluation/suggestion-metrics.json
```

It prints one row per signal type and a total, and writes the full report (also
per capability) as JSON.

### 8. Requests for new components

Needs only the index and a model key; nothing is stored. It takes about 12 minutes, and
`--ids N-01 X-05` runs only those cases:

```bash
GEMINI_MODEL=gemini-3.5-flash-lite LLM_PROVIDERS='[]' \
  .venv/bin/python -m scripts.benchmark_normalization --delay 4
```

### 9. Generating components

Needs the index, a model key and a migrated `TEST_DATABASE_URL`; OpenProject is replaced
by a stand-in and proposals are not stored. It takes about 6 minutes, and `--ids` works as above:

```bash
GEMINI_MODEL=gemini-3.5-flash-lite LLM_PROVIDERS='[]' \
  TEST_DATABASE_URL=postgresql+asyncpg://... \
  .venv/bin/python -m scripts.benchmark_generation --delay 4
```

For components with edits, add `--corpus docs/evaluation/edit_generation_cases.json --out
docs/evaluation/edit-generation-results.json`.

### 10. Attacks on components with edits

Needs no stack, index or model, only a migrated Postgres. **It empties that database**, so
give it the test one:

```bash
TEST_DATABASE_URL=postgresql+asyncpg://... \
  .venv/bin/python -m scripts.benchmark_component_guardrails \
  --out docs/evaluation/component-guardrail-results.json
```
