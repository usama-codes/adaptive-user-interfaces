# Sprint 7 Issues

Created on GitHub as #118–#126 under the Sprint 7 milestone. Sprint 7: 2027-01-06 → 2027-01-20. Phase on the revised timeline ([timeline.md](timeline.md)): generated components that edit data, and suggested components. Written on 2026-12-20, before Sprint 6 starts, from the outline in [sprint-6.md](sprint-6.md). Check it again at the Sprint 6 review: anything left over from Sprint 6 comes first, and the plan below adjusts to it.

## Goal

At the end of Sprint 7 a user can:

1. ask for a component that changes data ("a table of my open bugs where I can change the status"), see a preview, add it, edit through it, and undo the edit;
2. get a suggestion for a whole component built from what they keep doing by hand;
3. ask for changes to boards, the calendar and My Page by the names that OpenProject itself uses, not only on the work-package table.

Every edit goes through `/api/v3` in the user's own session, so OpenProject still refuses whatever the user isn't allowed to do. The study build is tagged at the end of Sprint 8, so editing has to be merged in this sprint to be tested before then.

## Dependencies

- **T7.1 blocks the other editing tasks.** Merge it in the first 2–3 days, the same way as T6.1.
- T7.4 and T7.7 need T7.1. T7.8 needs T7.4 and T7.7.
- T7.2 needs T7.6's suggestion cases. T7.9 needs T7.2.
- T7.3 is independent.
- T7.5 needs T7.4, and runs in the second week.

| Owner | Tasks |
|---|---|
| `usama-codes` (pipeline) | T7.1, T7.2, T7.3 |
| `MuhammadTabish0` (LLM + backend) | T7.4, T7.5, T7.6 |
| `MuhammadArsll` (frontend + backend) | T7.7, T7.8, T7.9 |

---

## T7.1 — Component spec v2: actions, and generating editable components

**Epic:** slow-path | **Type:** feature | **Priority:** high
**Owner:** `usama-codes` | **Effort:** Medium | **Branch:** feature/T7.1-component-actions

### Description

In v1 the spec's `actions` list must be empty. Components that edit data need a fixed set of actions the spec can name, each mapped to the OpenProject permission it needs, and the slow path has to generate them.

### What to build

- `component_spec` v2 with these actions: change status, change assignee, change start/finish date, change progress, log time, add a comment. Each action names its block (table cell, board column move, card form), the field it writes and the `/api/v3` endpoint it uses.
- A list of the permission each action needs (`edit_work_packages`, `assign_versions`, `log_time`, `add_work_package_notes`, ...), shared with T7.4's gate.
- v1 specs stay valid; a v2 spec with an unknown action or an action that does not fit its block fails the schema.
- The slow-path `generate_component` prompt offers only the actions the user's role allows (from T6.4's source list and T7.4's action list).
- 6 new example specs with actions, added to the T6.1 fixtures.
- Generation run on T7.6's corpus: how many specs are valid, allowed and what was asked for, plus p50/p95 latency, in `docs/evaluation/`.

### Definition of Done

- [ ] Schema, examples and tests merged; `CONTRACTS.md` documents v2
- [ ] "a table of my open bugs where I can change the status" returns a valid v2 spec end to end
- [ ] Results committed in `docs/evaluation/`; pipeline benchmark still 60/60

### Acceptance Criteria

- The slow path never offers an action the user's role does not allow in that project
- An action on a block that cannot carry it (e.g. log time on a chart) fails validation

---

## T7.2 — Suggested components from implicit signals

**Epic:** slow-path | **Type:** feature | **Priority:** medium
**Owner:** `usama-codes` | **Effort:** Medium | **Branch:** feature/T7.2-suggested-components
**Depends on:** T7.6 (suggestion cases)

### Description

T5.2–T5.5 suggest single changes from signals such as repeated filters or sorts. Over several visits those signals describe a whole view ("filters to overdue items assigned to me every morning"). The pipeline should propose a component for it.

### What to build

- A pattern step over the stored signals for one user and page: the same combination of filter, sort, grouping and columns repeated across at least N visits on different days.
- One slow-path call that turns a pattern into a v1 or v2 spec, using the same gates as T6.2 (schema, T6.4 permissions, safety, option gate).
- The same limits as today's suggestions: at most one per session, respects Not now / Stop suggestions and the administrator switch from T5.3.
- Suggestion outcomes counted with T5.5's metrics, tagged as component suggestions.

### Definition of Done

- [ ] T7.6's suggestion cases produce the expected spec or no suggestion
- [ ] Tests pass in CI; `CONTRACTS.md` updated

### Acceptance Criteria

- A user who chose Stop suggestions never gets a component suggestion
- A suggested spec that fails any gate is dropped, not shown

---

## T7.3 — Options for boards, the calendar and My Page

**Epic:** fast-path | **Type:** feature | **Priority:** high
**Owner:** `usama-codes` | **Effort:** Medium | **Branch:** feature/T7.3-more-option-catalogues

### Description

T6.0 reads every work-package table option from OpenProject. Boards, the calendar and My Page are not described by the query form, so they are still covered only by hand-written capabilities, and a request such as "add a column for Blocked to the board" or "show the calendar by week" can fail even though OpenProject allows it.

### What to build

- Find out where OpenProject describes each page's options (board grids and their widgets, calendar views and queries, My Page grid widgets from `/api/v3/grids` and the grid form) and read them into the option catalogue the same way as T6.0, with a committed snapshot as fallback.
- Option-gate support for these pages: names become ids; anything the page lacks is refused with a reply that says what exists.
- Fast-path capabilities generated from the new snapshot entries.
- Extend the coverage test so it fails when a snapshot option cannot be expressed by the schema, widget, service or fast path.
- Write down plainly what is still not covered.

### Definition of Done

- [ ] Coverage test passes for boards, the calendar and My Page
- [ ] Fast-path benchmark unchanged; guardrails 47/47
- [ ] `CONTRACTS.md` and `docs/evaluation/README.md` updated

### Acceptance Criteria

- A board column, calendar view or My Page widget added in OpenProject is usable on the slow path without a code change
- Nothing is called "complete" that the coverage test does not check

---

## T7.4 — Action gate, write proxy and reversible edits

**Epic:** governance | **Type:** feature | **Priority:** high
**Owner:** `MuhammadTabish0` | **Effort:** Medium | **Branch:** feature/T7.4-action-gate
**Depends on:** T7.1

### Description

Edits change real data, so they need stronger handling than layout changes: a permission check per action, protection against overwriting someone else's change, confirmation, and a record that lets the edit be reversed.

### What to build

- Gate: a spec is refused if the user lacks the permission any of its actions needs in that project (refuse, don't trim, as in T6.4).
- An endpoint the widget calls to run one action. It checks the action against the stored spec, sends the request to `/api/v3` in the user's session with the work package's `lockVersion`, and returns OpenProject's answer. A 409 is returned as a conflict with the current value, never retried blindly.
- Audit: every edit records user, work package, field, old value, new value and the spec it came from.
- Reverse: an endpoint that undoes one edit by writing the old value back, only if the field still holds the new value; otherwise it reports the conflict.
- Rate limit per user for edits.

### Definition of Done

- [ ] Allowed, refused, conflict and reverse cases tested for each action
- [ ] `CONTRACTS.md` updated

### Acceptance Criteria

- No action reaches OpenProject unless it is part of a spec the user accepted
- Reversing an edit that someone else has changed since reports a conflict and changes nothing

---

## T7.5 — Adversarial evaluation of specs and actions

**Epic:** evaluation | **Type:** feature | **Priority:** high
**Owner:** `MuhammadTabish0` | **Effort:** Small | **Branch:** feature/T7.5-component-guardrails
**Depends on:** T7.4

### Description

Generated components that read and write data open new ways to misuse the assistant. Test them the way T4.8 tested layout changes.

### What to build

- At least 25 adversarial cases in `docs/evaluation/`: prompt injection through work-package subjects, descriptions and comments that the generator reads; requests for other users' or other projects' data; admin-only actions; specs that try to widen their actions after they were accepted; action calls that don't match the stored spec.
- Run them through the full pipeline and the action endpoint; record what was refused, at which gate, and the reply.
- Fix or file each case that gets through.

### Definition of Done

- [ ] Cases and results committed; every case is refused or has a filed issue
- [ ] Existing guardrails still 47/47

### Acceptance Criteria

- No case reads data or performs an action that the user's OpenProject role would refuse

---

## T7.6 — Normalization for edit requests; editing and suggestion cases

**Epic:** normalization | **Type:** feature | **Priority:** medium
**Owner:** `MuhammadTabish0` | **Effort:** Small | **Branch:** feature/T7.6-edit-intents

### Description

The intent schema knows `create_component` from T6.6. It now needs to recognise when a request asks for a component that can edit, and which edits, and we need cases to measure editing and suggestions against.

### What to build

- Extend the intent schema and prompt with the requested actions ("where I can change the status", "so I can log time").
- Add about 15 editing requests to the T6.6 generation corpus, with the expected actions and whether the role should be refused.
- About 10 suggestion cases for T7.2: a recorded signal history and the expected spec, or no suggestion.
- Existing intents still normalize the same: full pipeline still 60/60.

### Definition of Done

- [ ] Corpus and suggestion cases committed and used by T7.1 and T7.2
- [ ] Normalization tests pass in CI

### Acceptance Criteria

- A request to *do* an edit right now ("set #42 to In progress") is not turned into a component request

---

## T7.7 — Renderer v2: editable cells and forms

**Epic:** intent-widget | **Type:** feature | **Priority:** high
**Owner:** `MuhammadArsll` | **Effort:** Medium | **Branch:** feature/T7.7-editable-renderer
**Depends on:** T7.1

### Description

The read-only renderer from T6.7 needs to let users edit through a component, using the actions the spec allows.

### What to build

- Editable table and list cells for status, assignee, dates and progress, using OpenProject's allowed values for each field (from the work package's form).
- Small forms on cards for log time and add a comment.
- A confirmation step before each edit, showing old and new value.
- Calls go through T7.4's action endpoint. A 409 shows the current value and asks the user to try again; a 403 shows the error state.
- Styled with OpenProject's design tokens, light and dark; keyboard accessible.
- Widget tests with T7.1's example specs.

### Definition of Done

- [ ] All T7.1 example specs render and edit in the test page
- [ ] Widget tests pass in CI

### Acceptance Criteria

- A cell whose action the spec does not list is never editable
- After a 409 the old data is never shown as if it were current

---

## T7.8 — Board drag-and-drop and undo for edits

**Epic:** intent-widget | **Type:** feature | **Priority:** medium
**Owner:** `MuhammadArsll` | **Effort:** Medium | **Branch:** feature/T7.8-board-edits-undo
**Depends on:** T7.4, T7.7

### Description

A generated board should let the user move cards between columns, and every edit made through a component should be undoable from the chat, like layout changes.

### What to build

- Drag-and-drop between columns in the board block, when the spec allows the status (or assignee) action; the move goes through T7.4 with confirmation.
- Undo in the chat panel for edits, calling T7.4's reverse endpoint; a conflict is shown in plain words.
- Study-recorder events for edits and their undo.
- An E2E check on the study build: add an editable component, edit through it, undo the edit.

### Definition of Done

- [ ] Drag-and-drop, undo and conflict tested
- [ ] E2E check passes on the study build

### Acceptance Criteria

- A failed move puts the card back in its original column

---

## T7.9 — Suggested-component preview in the widget

**Epic:** intent-widget | **Type:** feature | **Priority:** medium
**Owner:** `MuhammadArsll` | **Effort:** Small | **Branch:** feature/T7.9-suggestion-preview
**Depends on:** T7.2

### Description

A suggested component should appear the same way as a requested one, with the reason it was suggested.

### What to build

- Show a suggested component as a live preview in the chat panel (T6.9's preview) with the reason ("you filtered to overdue items on 4 of the last 5 mornings") and Add, Not now and Stop suggestions.
- Add stores and places it through T6.5; Not now and Stop suggestions use T5.3's settings.
- Recorder events and T5.5 metrics for the outcome.
- A live E2E check like T5.3's.

### Definition of Done

- [ ] Preview, Add, Not now and Stop suggestions tested
- [ ] Live E2E result committed

### Acceptance Criteria

- Nothing is stored or placed until the user presses Add

---

## Added 2026-12-23: widget redesign (T7.10, T7.11)

Not yet on GitHub. The chat widget is a fixed 360×480 box behind a "Chat" button, styled apart from OpenProject (solid blue header, Arial), and the conversation lives in `sessionStorage`, so it is lost when the tab closes. Decisions (2026-12-23):

- A slim **command bar** at the bottom of every page replaces the box. It starts **collapsed** as a small pill; the user opens it with a click or `/`.
- An **Assistant** button in the **global top bar** opens a full page with every conversation, kept per user on the server.

The study build is tagged at the end of Sprint 8 and the pilot is run again then (see the Sprint 8 outline), so both tasks must be merged before that rerun. The widget's look is part of the adaptive condition: a later change would make the pilot results describe a different UI.

---

## T7.10 — Command bar and restyle of the widget

**Epic:** intent-widget | **Type:** feature | **Priority:** medium
**Owner:** TBD | **Effort:** Small | **Branch:** feature/T7.10-command-bar

### Description

The box covers a corner of the page and keeps the whole chat on screen, though most requests only need a line to type in and a one-line answer with Undo.

### What to build

- A command bar centred at the bottom of the page: input, send button and a hide button. It starts collapsed as a pill ("✦ Ask") that can be dragged like today's launcher; a click or `/` (when no text field has focus) opens it, Esc collapses it.
- The last exchange floats above the bar: the request, the answer, and chips for Undo and follow-ups. It fades after a few seconds and comes back on hover or focus. "Open full view" links to T7.11's page (hidden until T7.11 is merged).
- Collapsed or open is remembered per user (`localStorage`, keyed by the user id as today).
- Suggestions (T5.3) and component previews (T6.9, T7.9) open in the floating area above the bar, which grows up to 60% of the viewport height and scrolls.
- Styling uses OpenProject's CSS variables (Primer tokens) for colours, font, radius and shadow, so the widget follows the theme and dark mode. No hard-coded colours.
- Keep the existing `aiw-*` class names that the widget tests, E2E checks and the study recorder use (`aiw-launcher`, `aiw-messages`, `aiw-message`, `aiw-undo`, `aiw-suggestion-*`, `aiw-signal-*`), or update all of them in the same PR.
- The bar must not cover the study recorder's bar (bottom-left), OpenProject's toasts or the work-package split view's buttons.

### Definition of Done

- [ ] Widget unit tests and E2E checks pass in CI
- [ ] Screenshots of the work-package list, a board and My Page, light and dark, in the PR
- [ ] Recorder events unchanged, or `user-study.md` updated

### Acceptance Criteria

- On first load the widget shows only the pill
- Every current widget feature (send, Undo, suggestions, implicit-signal settings, previews) still works from the bar

---

## T7.11 — Assistant page and conversations stored per user

**Epic:** intent-widget | **Type:** feature | **Priority:** medium
**Owner:** TBD | **Effort:** Medium | **Branch:** feature/T7.11-assistant-page
**Depends on:** T7.10

### Description

Conversations disappear when the tab closes and can't be found again from another tab, project or device. A full view also gives previews and edit results room that the bar does not have.

### What to build

- **Service:** a `conversations` and a `conversation_messages` table (Alembic migration), keyed by the user id from the verified user assertion. Each conversation stores its project and page (URL path) and a title taken from the first request. Endpoints to list conversations, read one, add a message, rename and delete; a user can only ever reach their own.
- **Widget:** every message is written to the service as well; on page load the current conversation is read from there instead of `sessionStorage`. A new conversation starts after 30 minutes of inactivity or with "New conversation".
- **OpenProject module:** a route (`/my/assistant`) and an **Assistant** button in the top bar for logged-in users when the widget is on. The page has the conversation list (grouped Today / This week / Older), the open conversation with its applied changes as cards, the composer, and a side column with the changes active on the current page and the implicit-signal settings (moved from the widget).
- "Go to page" on a conversation opens the project page it belongs to; continuing a conversation from the full view applies changes to that page.
- Delete a conversation, and delete all of them, from the page. `docs/` notes what is stored and for how long; the study consent text is updated if participants' conversations are stored.

### Definition of Done

- [ ] Service tests for ownership (user A can't read or delete user B's conversations), migration up and down
- [ ] Module request/feature specs for the route and the top-bar button
- [ ] Widget tests for writing and restoring through the service; falls back to the current behaviour when the service is unreachable

### Acceptance Criteria

- A conversation started on one page is listed on the Assistant page, with its project and page, after closing and reopening the browser
- Deleting a conversation removes its messages from the database

---

## Sprint 8 outline

- Full benchmark: existing pipeline, composites, generation and editing corpus, guardrails including T7.5.
- Merge T7.10–T7.11 if they slipped, before the pilot rerun.
- Fixes and performance; whatever slipped from Sprint 7 (suggested components move here first, editing stays in 7).
- Tag the study build. Add one or two generated-component tasks to the study protocol if they are stable; run the pilot again on those tasks.
