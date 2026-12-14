# Sprint 5 Issues (Copy to GitHub UI)

Created on GitHub as #85–#93 under the Sprint 5 milestone. Sprint 5: 2026-12-09 → 2026-12-23. Phase: end of Generate UI, start of Guardrails (see the project Gantt chart).

Sprint 4 closed with all 9 tasks done, so nothing carries over. Inputs for this plan:
- The "Tasks for Sprint 5" in `docs/spikes/spike-T4.7-implicit-signals.md` (S5-a to S5-e)
- The 12 manifest capabilities whose action the widget can't apply yet (`not_applicable` since T4.5)
- The open items in `docs/evaluation/README.md`: C-024, C-019, C-029, Gemini 429/503 failures, and composite latency (p50 4.7 s)
- The T4.9 pilot, which hasn't been run yet

The adversarial guardrail evaluation (T4.8) already blocks 47/47, so the Guardrails phase starts ahead of plan. Sprint 6 covers guardrails for the new actions and the implicit-signal channel.

Dependencies: T5.7 needs T5.1. T5.5 is easier to do after T5.2 but doesn't need it.

---

## T5.1 — Widget applies time-chart grouping, date range and expand/collapse

**Epic:** intent-widget | **Type:** feature | **Priority:** high
**Owner:** `MuhammadArsll` | **Effort:** Medium | **Branch:** feature/T5.1-chart-and-group-actions

### Description

Since T4.5, both paths answer "I recognized it, but I can't make that kind of change yet" for 12 manifest capabilities, because the widget has no handler for their action. The time-chart ones ("group the work chart by week", "show the last month") and expand/collapse are among the most common requests in the corpus (C-004, C-024, C-033).

### What to build

- Widget handlers for `set_grouping` and `set_date_range` on the work-over-time chart, and `expand_all` / `collapse_all` for grouped work-package tables
- Each change is per user, comes only from the diff store, and is replayed from `/diffs/active` on load
- Undo restores the previous grouping, range or expansion state
- The JSON schema lists the allowed values (grouping: day/week/month; date range: preset periods or from/to dates) so the schema gate rejects anything else
- Widget tests for apply, replay and undo

### Definition of Done

- [ ] "group the work chart by month", "show the last two weeks" and "collapse all groups" change the page
- [ ] Reload keeps the change; Undo reverts it
- [ ] Widget tests pass in CI; `CONTRACTS.md` updated

### Acceptance Criteria

- No change to OpenProject's saved queries or widget settings
- An unknown grouping or range is rejected by the schema gate, not by the widget

---

## T5.2 — Implicit signals: filter, sort, group and added columns

**Epic:** intent-widget | **Type:** feature | **Priority:** high
**Owner:** `MuhammadArsll` | **Effort:** Medium | **Branch:** feature/T5.2-more-signals

### Description

The T4.7 prototype detects one signal, a column the user removes by hand on each visit. The spike (S5-a, S5-b) found three more strong signals in `query_props`, and they map straight to existing capabilities.

### What to build

- Count `query_props.f` (filters), `t` (sort) and `g` (group by) against the saved query, the same way the prototype counts columns, and map them to the T4.3 `set_query` capabilities
- Column-added signal: a column added by hand on each visit → `column_show_*` / `column_toggle_*`
- One signal model per type in `implicit_signals.py`; `POST /suggestions/accept` accepts them all
- Changes made by the assistant are never counted as the user's (as in the prototype)
- Widget and service tests for each signal type

### Definition of Done

- [ ] Filtering to "assigned to me" on 3 of 5 visits brings up the suggestion, and accepting it stores a `set_query` change
- [ ] Adding the Story Points column by hand brings up the "show" suggestion
- [ ] Tests pass in CI; spike note and `CONTRACTS.md` updated

### Acceptance Criteria

- No change is applied without the user accepting it
- Accepted suggestions go through the same governance, RBAC and widget-support checks as the chat

---

## T5.3 — Implicit signals: settings, transparency and a live E2E check

**Epic:** intent-widget | **Type:** feature | **Priority:** medium
**Owner:** `MuhammadArsll` | **Effort:** Small | **Branch:** feature/T5.3-signal-settings

### Description

Once a user presses "Stop suggestions" they can't turn suggestions back on, and nothing tells them the assistant notices repeated changes (spike S5-c, S5-e).

### What to build

- A toggle in the chat panel to turn suggestions on and off, and a button that deletes the stored counts
- One line in the welcome message saying the assistant notices repeated changes and how to turn that off
- A plugin setting that renders `data-implicit-signals="off"` so an administrator can disable suggestions for everyone
- A Playwright run (or a scripted manual run) of the spike's demo script in OpenProject, including Undo, Not now and Stop suggestions

### Definition of Done

- [ ] Suggestions can be turned off and back on from the panel
- [ ] Admin setting disables them for every user
- [ ] E2E run committed with its result

### Acceptance Criteria

- With the setting off, the widget records no counts at all

---

## T5.4 — Second LLM provider and retry on rate limits

**Epic:** normalization | **Type:** bug | **Priority:** high
**Owner:** `MuhammadTabish0` | **Effort:** Medium | **Branch:** feature/T5.4-llm-resilience

### Description

With Gemini as the only provider, bursts get 429s and the occasional 503, and the request fails with 502 (C-050, K-04; 0–7 failures per full run). The slow path makes several model calls per request, so it's hit hardest. This has to be fixed before the user study and the demo.

### What to build

- Retry with exponential backoff and jitter on 429/503 for every model call, within a total time budget
- A second provider in `LLM_PROVIDERS`, used when the first one fails after retries; document the setup in the service README
- When every provider fails, a clear reply ("the assistant is busy, try again") and nothing stored, not a 502
- Log which provider answered each request and how many retries it took
- Unit tests with mocked providers: 429 then success, fallback to the second provider, all providers down

### Definition of Done

- [ ] Full-pipeline harness with no delay between cases: 0 requests fail with 502
- [ ] Tests pass in CI; `CONTRACTS.md` and README updated

### Acceptance Criteria

- No API key committed
- Normalization accuracy on the baseline 18 is unchanged with the second provider

---

## T5.5 — Measure implicit-signal suggestions

**Epic:** evaluation | **Type:** feature | **Priority:** medium
**Owner:** `MuhammadTabish0` | **Effort:** Small | **Branch:** feature/T5.5-signal-metrics

### Description

We can't tell whether suggestions are useful or annoying without numbers (spike S5-d). The 3-of-5 threshold was a guess.

### What to build

- `POST /suggestions/events` that records shown / accepted / not now / stop, as counts per capability and signal type only (no request text, no URLs)
- A script that reports the acceptance rate per signal type
- Add the metric to `docs/evaluation/` and to the user-study analysis plan
- Tests for the endpoint and the script

### Definition of Done

- [ ] Events recorded from the widget for every suggestion outcome
- [ ] Acceptance rate reported in `docs/evaluation/`
- [ ] Tests pass in CI; `CONTRACTS.md` updated

### Acceptance Criteria

- Nothing that identifies a page or a work package is stored

---

## T5.6 — Run the user-study pilot and freeze the study build

**Epic:** evaluation | **Type:** feature | **Priority:** high
**Owner:** `MuhammadTabish0` | **Effort:** Small | **Branch:** feature/T5.6-pilot

### Description

The protocol from T4.9 is written, but `docs/evaluation/pilot-notes.md` still says "not run yet". The Evaluate phase starts in early February, and the pilot has to show every plain-OpenProject path works on the study build before then.

### What to build

- Run the pilot with one person outside the team, following `user-study.md`
- Fill in `pilot-notes.md` and make the protocol changes the pilot leads to (agreed by all three members)
- Check the click and time recorder output from the pilot is complete
- Start recruiting participants and fix the session schedule for February

### Definition of Done

- [ ] Pilot run; notes and protocol changes committed
- [ ] Recruitment list started (ids only in the repo)

### Acceptance Criteria

- Every study task can be done in plain OpenProject on the study build

---

## T5.7 — Use the new widget actions on both paths

**Epic:** slow-path | **Type:** feature | **Priority:** high
**Owner:** `usama-codes` | **Effort:** Medium | **Branch:** feature/T5.7-new-actions-pipeline
**Depends on:** T5.1 (#85)

### Description

When T5.1 lands, the widget can apply grouping, date-range and expand/collapse changes. The pipeline still treats them as `not_applicable`, and the slow path and composites can't use them.

### What to build

- Add the new actions to `WIDGET_ACTIONS` and check the manifest entries' `ui_change` matches the T5.1 schema
- Normalization and the slow path fill grouping and date-range values from phrases like "weekly", "last month", "this quarter"
- Composites can use them ("focus on the last two weeks, grouped by week")
- Rebuild the index; re-run the fast-path benchmark, the full pipeline and the composite runs
- Move the now-applicable corpus cases from `not_applicable` to their expected capability

### Definition of Done

- [ ] C-004, C-024 and C-033 change the chart end to end
- [ ] 2 new composite cases with the new actions
- [ ] Benchmarks re-run and committed in `docs/evaluation/`

### Acceptance Criteria

- No regression on the baseline 18 or the composite set
- `test_no_stored_change_has_an_action_the_widget_cannot_apply` still passes

---

## T5.8 — Slow-path fallback names the closest capability; corpus fixes

**Epic:** slow-path | **Type:** bug | **Priority:** medium
**Owner:** `usama-codes` | **Effort:** Small | **Branch:** feature/T5.8-fallback-and-corpus

### Description

Two misses are left from the T4.5 run. C-024 "weekly work graph please": the slow path proposed a made-up panel, the target check refused it, and the user got the generic fallback rather than a reply naming the capability. C-019 expects a move to the sidebar, which T4.2 now correctly refuses with an explanation.

### What to build

- When the slow path's proposal is refused by the target or support check, reply with the closest retrieved capability ("Did you mean …?") and store nothing
- Update C-019's expected outcome to the T4.2 reply; review C-029 ("put the summary somewhere else") for a clarification question instead of a fallback
- Tests for the refused-proposal reply

### Definition of Done

- [ ] C-024 reply names the time-chart capability
- [ ] Full pipeline 60/60 or each miss written up

### Acceptance Criteria

- A refused proposal never stores anything

---

## T5.9 — Cut slow-path and composite latency

**Epic:** slow-path | **Type:** feature | **Priority:** medium
**Owner:** `usama-codes` | **Effort:** Medium | **Branch:** feature/T5.9-slow-path-latency

### Description

Composite requests take p50 4.7 s and p95 9.3 s: 2.8 s on average goes to normalization and 3.3 s to the slow path. That's long for a chat reply and will show up in the study's task times.

### What to build

- Profile one request per stage and remove repeated work (reuse the normalized intent and retrieval results in the slow path; one model call to compose when the request names several changes)
- Run independent gate checks together
- The widget shows progress ("Working on it…") once a request goes to the slow path
- Per-stage latency in the harness output, before and after

### Definition of Done

- [ ] Composite p50 ≤ 3 s and p95 ≤ 6 s, or the remaining cost written up
- [ ] Before/after numbers committed in `docs/evaluation/`

### Acceptance Criteria

- Composite accuracy stays at 9/10 or better
- Every step still passes the schema, safety and RBAC gates
