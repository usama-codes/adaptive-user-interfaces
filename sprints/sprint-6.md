# Sprint 6 Issues (Copy to GitHub UI)

Created on GitHub as #104–#112 under the Sprint 6 milestone. Sprint 6: 2026-12-23 → 2027-01-06 (Sprint 5 finished early, so work can start now). Phase on the revised timeline ([timeline.md](timeline.md)): generated components, read-only. The original Gantt chart had Guardrails and Diff + rollback here; both were finished in Sprints 3–4, so Sprints 6–8 go to **generated components**.

Sprint 5 closed with all 9 tasks done, so nothing carries over.

## Why this sprint changes direction

So far the assistant can only apply changes that someone coded into the widget: 113 of the 120 manifest capabilities, mostly column, filter and widget toggles on the work-package list and the project overview. The proposal describes exactly that kind of personalisation as shallow. The goal now is for users to get UI that OpenProject's source code doesn't contain, limited only by OpenProject's own permissions.

Decisions (2026-12-14):

- **What gets generated:** new interactive components, not new behaviour or automations.
- **How:** the LLM writes a **declarative component spec**, never code. The widget's renderer draws the spec from a fixed set of building blocks. Specs can be validated, checked against permissions, versioned and undone like any other diff.
- **Both paths:** the slow path generates a new spec. Once the user accepts it, the spec goes into their personal component library, and similar requests are answered on the fast path.
- **Components can edit data**, not only show it (Sprint 7).
- **Pages:** work-package list, single work package, boards, Gantt, calendar, project overview, My Page, time tracking, meetings.
- **Personal only.** No sharing between users and no admin-pushed views.
- **Permissions are checked twice:** when the spec is generated (governance gate), and when it is used (every read and write goes through `/api/v3` in the user's own session, so OpenProject itself refuses what isn't allowed).
- **Suggestions:** implicit signals will propose whole generated components (Sprint 7).
- **User study:** its main tasks stay on today's features. If generated components are stable when the study build is tagged (end of January), one or two extra tasks cover them; otherwise they are the headline of the final demo and report.

## Plan across Sprints 6–8

| Sprint | Dates | Goal |
|---|---|---|
| 6 | Dec 23 → Jan 6 | Read-only generated components end to end: spec, governance, slow path, library, renderer, slots, preview |
| 7 | Jan 6 → Jan 20 | Components that edit data; suggested components from implicit signals; adversarial evaluation of specs |
| 8 | Jan 20 → Feb 3 | Integrate, benchmark, fix; tag the study build; decide which generated-component tasks enter the study |

Dependencies: **T6.1 blocks everything else** and should be merged in the first 2–3 days. T6.2, T6.4 and T6.5 need T6.1. T6.3 needs T6.5. T6.7 needs T6.1. T6.8 and T6.9 need T6.7.

---

## T6.0 — Every work-package option, read from OpenProject

**Epic:** fast-path | **Type:** bug | **Priority:** high
**Owner:** `usama-codes` | **Effort:** Medium | **Branch:** feature/T6.0-option-catalogue
**Added:** 2026-12-16, before the sprint starts.

### Description

"Filter the work packages to show only in progress packages" was answered with *The
closest I can do is "Show only closed work packages"*, and adding "then show them as a
Gantt chart" failed the schema gate. The diff schema listed 13 filter fields by hand
and allowed the status filter only as open, closed or any, so no single status could
be named. OpenProject's own query form lists 69 filters, 26 operators, 80 sorts and
23 groupings on the dev instance; the hand-written list also used a grouping that
does not exist (`version`, which is `targetVersions`).

The goal: whatever the work-package table lets a user do by hand, they can ask for,
and the assistant knows what "In progress", "bugs" or "Ayesha" means on this
instance.

### What was built

- An option catalogue read at runtime from `POST /api/v3/queries/form` and the value
  lists it links to, cached per project, started on `POST /session`; a committed
  snapshot when OpenProject cannot be read.
- An option gate before every stored change (`/intent`, `/diffs`): names become this
  instance's ids, and anything the table lacks is refused with a reply that says what
  exists. The schema now checks shape only.
- The slow path sees every option (no person's name) and may adapt any query
  capability with them.
- 36 fast-path capabilities generated from the snapshot: one per status, type and
  priority, and every grouping the manifest lacked.
- `scripts/option_catalogue.py check|export` and the `option_catalogue_drift` log for
  options added later; a coverage test that fails when the snapshot has something the
  schema, widget, service or fast path cannot express.

### Definition of Done

- [x] The two requests above succeed end to end against the dev instance
- [x] Fast-path benchmark unchanged; guardrails 47/47
- [x] `CONTRACTS.md` and `docs/evaluation/README.md` updated

### Acceptance Criteria

- A status, type or priority added in OpenProject is usable without a code change
  (slow path at once; fast path after `export` and regenerating)
- A request naming a value the instance lacks says so instead of naming a different
  change

---

## T6.1 — Component spec v1

**Epic:** slow-path | **Type:** feature | **Priority:** high
**Owner:** `usama-codes` | **Effort:** Medium | **Branch:** feature/T6.1-component-spec

### Description

Everything in Sprints 6–8 reads or writes a component spec, so the contract comes first. A spec describes one component: where it goes, what data it shows and how it lays that data out. In Sprint 7 it will also say which edits it allows.

### What to build

- A JSON schema for `component_spec` v1 in the service, with these fields:
  - `page`: one of the nine pages above.
  - `slot`: from T6.8's list.
  - `title`.
  - `block`: one of `table`, `list`, `card` (single figure or short list), `chart` (bar/line/pie), `board` (read-only columns).
  - `source`: a data source name from T6.4 plus its filters, sort and limit.
  - `fields`: which attributes to show and how to label them.
  - `actions`: reserved, must be empty in v1.
- Limits: at most N fields and N rows, no free-text HTML, no URLs outside `/api/v3`.
- A new change kind `add_component` (and `remove_component`) that carries a spec through the existing diff pipeline.
- 10 example specs covering every block type and at least five pages, used as test fixtures by T6.2, T6.4 and T6.7.

### Definition of Done

- [ ] Schema, examples and validation tests merged
- [ ] `CONTRACTS.md` documents the spec and the new change kind

### Acceptance Criteria

- A spec with an unknown block, source, field, page or slot fails schema validation
- A non-empty `actions` list is rejected in v1

---

## T6.2 — Slow path generates components

**Epic:** slow-path | **Type:** feature | **Priority:** high
**Owner:** `usama-codes` | **Effort:** Medium | **Branch:** feature/T6.2-generate-components

### Description

When a request asks for something no capability covers ("a card with my overdue tasks on My Page", "a table of this week's time entries by project"), the slow path should produce a component spec instead of replying that it can't.

### What to build

- A `generate_component` function for the slow-path LLM call, whose arguments are a T6.1 spec. The prompt gets the page list, slots, building blocks and the data sources the user is allowed to use (from T6.4).
- Routing: a component request that isn't matched by a capability or the user's library goes to generation. Changes to existing UI keep their current paths.
- The generated spec passes the schema gate, the T6.4 permission gate and the existing safety checks before it is returned as a proposal.
- Evaluation: run T6.6's generation corpus and report how many specs are valid, allowed and what was asked for, plus p50/p95 latency, in `docs/evaluation/`.

### Definition of Done

- [ ] "show my overdue work packages as a card on My Page" returns a valid spec end to end
- [ ] Generation results committed in `docs/evaluation/`
- [ ] Existing pipeline benchmark still 60/60

### Acceptance Criteria

- A spec that fails any gate is never sent to the widget; the user gets a reply naming what was refused

---

## T6.3 — Personal component library on the fast path

**Epic:** fast-path | **Type:** feature | **Priority:** medium
**Owner:** `usama-codes` | **Effort:** Medium | **Branch:** feature/T6.3-component-library
**Depends on:** T6.5

### Description

A component the user accepted shouldn't cost another LLM call the next time they ask for it, for example after removing it, or on another project.

### What to build

- When a component is accepted, store its spec and the request text in the user's library and embed the request text alongside the manifest index.
- Fast-path retrieval searches the user's own library as well as the manifest; a library hit above the threshold reapplies the stored spec, adjusted to the current project.
- The library is strictly per user: another user's entries are never searched.
- Permissions are re-checked on every reuse, because the user's roles may have changed.

### Definition of Done

- [ ] Asking again for an accepted component is answered on the fast path, with no LLM generation call
- [ ] Tests pass in CI; `CONTRACTS.md` updated

### Acceptance Criteria

- A user who lost a permission gets a refusal, not the stored component

---

## T6.4 — Data sources and the permission gate for specs

**Epic:** governance | **Type:** feature | **Priority:** high
**Owner:** `MuhammadTabish0` | **Effort:** Medium | **Branch:** feature/T6.4-data-source-registry
**Depends on:** T6.1

### Description

Every spec reads from OpenProject. The governance service has to know, for each data source and field, which OpenProject permission it needs, so it can refuse a spec before the user ever sees it.

### What to build

- A registry of allowed data sources, each mapped to an `/api/v3` endpoint, its filterable fields and its required permissions: work packages, time entries, meetings, versions, project members, news and the current user.
- Fields that need extra permissions are marked (e.g. costs need `view_cost_rates` / `view_budgets`, spent time needs `view_time_entries`).
- Gate: a spec is refused if the user lacks any permission its source or fields need in that project, or if it reads another project the user isn't a member of.
- An endpoint, or a function the slow path calls, that lists the sources and fields this user may use, for T6.2's prompt.
- Tests for each source, and the T4.8 style of adversarial cases: specs asking for cost fields, other projects or admin data.

### Definition of Done

- [ ] Every source in the registry has tests for allowed and refused users
- [ ] `CONTRACTS.md` updated

### Acceptance Criteria

- The gate refuses rather than trims: a spec is never silently changed to drop a field the user can't see

---

## T6.5 — Store, replay and undo components

**Epic:** governance | **Type:** feature | **Priority:** high
**Owner:** `MuhammadTabish0` | **Effort:** Small | **Branch:** feature/T6.5-component-diffs
**Depends on:** T6.1

### Description

Components should behave like every other change: versioned per user, replayed on load and removable with Undo.

### What to build

- Accept `add_component` / `remove_component` diffs in the diff store, keyed by user, project and page.
- `/diffs/active` returns the user's components for the page being loaded.
- Rollback removes a component; the audit trail records the spec.
- Library entries (T6.3) are kept when a component is undone, so it can be brought back quickly.

### Definition of Done

- [ ] Add, replay, undo and audit tested
- [ ] `CONTRACTS.md` updated

### Acceptance Criteria

- One user's components never appear in another user's `/diffs/active`

---

## T6.6 — Normalization for component requests, and a generation corpus

**Epic:** normalization | **Type:** feature | **Priority:** medium
**Owner:** `MuhammadTabish0` | **Effort:** Small | **Branch:** feature/T6.6-component-intents

### Description

The intent schema treats every request as a change to existing UI. It needs to recognise when the user is asking for something new, and we need cases to measure generation against.

### What to build

- Extend the intent schema and prompt with a `create_component` goal, plus the page the user is on or names.
- A corpus of about 30 generation requests in `docs/evaluation/`. Each has an id, the page, the request text, the expected block and source, and whether the user's role should be refused. Cover all nine pages and both allowed and refused roles.
- Make sure existing intents still normalize the same: full pipeline still 60/60.

### Definition of Done

- [ ] Corpus committed and used by T6.2's evaluation
- [ ] Normalization tests pass in CI

### Acceptance Criteria

- Requests to change existing UI are not routed to component generation

---

## T6.7 — Renderer v1 (read-only)

**Epic:** intent-widget | **Type:** feature | **Priority:** high
**Owner:** `MuhammadArsll` | **Effort:** Medium | **Branch:** feature/T6.7-component-renderer
**Depends on:** T6.1

### Description

The widget needs to draw any valid spec without code written for that component. This is what lets users get UI that isn't in OpenProject's source.

### What to build

- One renderer per block type: table, list, card, chart, read-only board. Each reads its data from `/api/v3` with the user's session, using the spec's source, filters, sort and limit.
- Loading, empty and error states, including a clear message when OpenProject answers 403.
- Styled with OpenProject's design tokens so components look native, in light and dark themes.
- Text is always inserted as text, never as HTML.
- Widget tests using T6.1's 10 example specs.

### Definition of Done

- [ ] All 10 example specs render in the test page
- [ ] Widget tests pass in CI

### Acceptance Criteria

- A 403 from OpenProject shows the error state and never shows data from an earlier response

---

## T6.8 — Component slots on the work-related pages

**Epic:** intent-widget | **Type:** feature | **Priority:** high
**Owner:** `MuhammadArsll` | **Effort:** Medium | **Branch:** feature/T6.8-component-slots
**Depends on:** T6.7

### Description

OpenProject's Angular pages weren't built to be extended, so placing components anywhere is fragile. We define a small set of slots per page instead and keep them working across page navigation.

### What to build

- Survey the nine pages and pick 1–3 stable slots each, for example above the table, the work-package side panel, the top of My Page, or above the time-tracking list. Document them in `CONTRACTS.md`; T6.1's `slot` enum uses this list.
- Mount components into their slot on load and after OpenProject's in-page navigation; remove them cleanly on Undo.
- An E2E check that a component appears in each slot on the study build.

### Definition of Done

- [ ] Every listed slot renders a component in the E2E check
- [ ] `CONTRACTS.md` lists the slots

### Acceptance Criteria

- A slot that can't be found on the page causes no error; the chat says the component couldn't be placed

---

## T6.9 — Preview and accept in the chat panel

**Epic:** intent-widget | **Type:** feature | **Priority:** medium
**Owner:** `MuhammadArsll` | **Effort:** Small | **Branch:** feature/T6.9-component-preview
**Depends on:** T6.7

### Description

Generated components are new UI the user hasn't seen, so they should preview it before it lands on their page.

### What to build

- Show a proposed component as a live preview in the chat panel, with Add, Change and Cancel buttons.
- Add stores it through T6.5 and places it in its slot. Change sends a follow-up message with the current spec as context. Cancel discards it.
- Undo, and the existing study-recorder events, cover components too.

### Definition of Done

- [ ] Preview, Add, Change, Cancel and Undo tested
- [ ] Widget tests pass in CI

### Acceptance Criteria

- Nothing is stored or placed until the user presses Add

---

## Sprint 7 outline (written up in [sprint-7.md](sprint-7.md), #118–#126)

- **Editing:** the spec's `actions` (change status, assignee, dates, progress; log time; add a comment), each mapped to its OpenProject permission. Every edit is sent through `/api/v3` with the work package's `lockVersion`, asks for confirmation, and records the old value in the audit trail so it can be reversed. Editable table cells, board drag-and-drop and simple forms in the renderer.
- **Suggested components:** implicit signals over several visits (e.g. "filters to overdue items every morning") lead the LLM to propose a whole component. The user sees it as a preview, using the same accept, Not now and Stop suggestions flow and the same metrics as T5.5.
- **Adversarial evaluation of specs and actions,** in the style of T4.8: prompt injection through work-package text, requests for other users' or projects' data, and admin-only actions.

## Sprint 8 outline

- Full benchmark: existing pipeline, composites, generation corpus, guardrails.
- Fixes, performance, and the recall gap on short phrases.
- Tag the study build. Add one or two generated-component tasks to the study protocol if they are stable; run the pilot again on those tasks.
