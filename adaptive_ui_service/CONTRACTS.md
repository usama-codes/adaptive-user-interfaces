# Adaptive UI Service Contracts

## Capability Manifest Entry

**File:** `data/capability_manifest.json`

| Field | Type | Required | Description |
|---|---|---|---|
| `capability_id` | `string` | Yes | Unique snake_case identifier |
| `name` | `string` | Yes | Short display name |
| `description` | `string` | Yes | Natural-language description used for embedding in T2.4 |
| `category` | `string` | Yes | One of `time_charts`, `view_toggles`, `column_visibility`, or `widget_placement` |
| `required_permissions` | `list[string]` | Yes | OpenProject permission names returned by `/api/v3/roles/:id`; an empty list means visible to all project members |
| `ui_change` | `object` | Yes | Opaque diff payload applied by the widget; the schema is defined in `schemas/diff.json` in T3.1 |
| `examples` | `list[string]` | No | Extra phrasings; each is embedded separately so short requests still match |

### What the manifest covers

The fast path covers every change the widget can apply. The ids come from OpenProject's
own markup:

- **Columns** (`set_column_visibility`): every built-in work-package column, plus
  Story Points, Budget and the cost columns, by their API id (`type`, `startDate`,
  `percentageDone`, …). Hiding works on any column; showing a column that is not in
  the table adds it (see "Adding columns" below).
- **Overview widgets** (`toggle_visibility`, `move_widget`): hide, show again, or move
  to the top, to the bottom, or above or below another widget. The targets are the widget boxes `#<wrapper key>-box` (for example
  `#grids-widgets-news-box`, `#meetings-widgets-meetings-box`). Moving needs
  `manage_dashboards`.
- **Views** (`select_view`): list, Gantt, board and calendar.
- **Work-package queries** (`set_query`): filter to my work packages, ones I created,
  open, closed or every status, overdue, due this week or in the next 7 days,
  updated in the last 7 days; sort by due date, last update, creation date or
  priority; group by assignee, status, type, priority or version, or ungroup.
  Since T6.0 also, generated from the option catalogue (see "Option catalogue"
  below): only one status, one type or one priority (one entry per value OpenProject
  has), and every other grouping the table offers. Other filters, sorts and
  groupings reach the slow path, which may use any option the catalogue lists.
- **Project timeline** (`set_grouping`, `set_date_range`, T5.1): group the
  work-over-time chart by week or month, or limit it to the last 30 days.
- **Grouped tables** (`expand_all`, `collapse_all`, T5.1): expand or collapse every
  group of a grouped work-package table.

The 36 generated entries have ids starting `query_status_`, `query_type_`,
`query_priority_` and `query_group_by_`, and name values rather than ids
(`"values": ["In progress"]`). `scripts/generate_query_capabilities.py` rewrites
them from the snapshot; it never touches hand-written entries.

The other 7 entries (the grouping row, reordering overview sections, managing
widgets, modules, custom fields and versions) use actions the widget cannot apply
yet (T4.5). They stay
in the manifest so retrieval still recognizes them, but neither path stores them: the
reply names the capability and says the assistant can't make that kind of change yet
(see "Changes the widget can apply" below). Anything outside the manifest goes to the
slow path.

## Fast-path result (T2.5)

`FastPathResult` contains `status`, `capability`, and `score`. A `hit` identifies
the highest-ranked permitted capability whose score meets the threshold. A
`low_confidence` result means there is no confident permitted match; it may
include the highest-ranked permitted candidate and its score for diagnostics. A
`permission_filtered` result means a confident candidate existed, but filtering
prevented a hit. It never includes the forbidden capability or score.

**Only `hit` is executable.**

Examples:

```json
{
  "status": "hit",
  "capability": {
    "capability_id": "column_hide_assignee",
    "name": "Hide the Assignee column",
    "description": "Hide the Assignee column in the work-package list.",
    "category": "column_visibility",
    "required_permissions": ["view_work_packages"],
    "ui_change": {"action": "set_column_visibility", "target": "assignedTo"}
  },
  "score": 0.91
}
```

```json
{
  "status": "low_confidence",
  "capability": null,
  "score": null
}
```

```json
{
  "status": "permission_filtered",
  "capability": null,
  "score": null
}
```

`FAST_PATH_THRESHOLD` defaults to `0.85`, must be in `[0.0, 1.0]`, and uses
`score >= threshold` for a hit. Scores are cosine similarities, not
probabilities. `FAST_PATH_CANDIDATE_K` defaults to `10` and must be at least
`1`; a value smaller than the capability manifest only checks that many
highest-ranked candidates and can miss a permitted candidate below that rank.

Candidate retrieval and permission filtering are separate operations.
`retrieve_candidates` retrieves and ranks candidates without checking permissions;
`decide_candidates` applies the `PermissionSet` and the fast-path threshold.
This separation allows governance validation to run before any permission lookup.

Embedding is CPU-bound, so call retrieval and decision operations from a
synchronous endpoint or wrap them in `run_in_threadpool` from an asynchronous
endpoint. On `permission_filtered`, the pipeline must not route to the LLM
fallback as if it were a plain miss; any fallback proposal must pass the same
permission check.

## Session Creation (`POST /session`) (T2.6)

Identifies the user, creates an in-memory session, and returns HTTP `201`. The user
is, in order of precedence:

1. `Authorization: Bearer <token>`: the owner of that OpenProject API token, from
   `GET /api/v3/users/me`.
2. `user_assertion` in the body: the user OpenProject signed into the widget's page
   (see below).
3. Neither: the service account's own user (`OPENPROJECT_API_TOKEN`). This is only
   for local tools such as curl, the E2E tests and the harness.

Request body (optional):

```json
{
  "project_id": 10,
  "user_assertion": "31.1765432100.9f2c…"
}
```

`user_assertion` is `<user_id>.<expires_at>.<signature>`:
- `expires_at` is a Unix time;
- `signature` is the hex HMAC-SHA256 of `<user_id>.<expires_at>`, keyed with
  `ADAPTIVE_UI_SHARED_SECRET`;
- OpenProject renders it as `data-user-assertion` on the widget's root element, and
  it is valid for 12 hours.

A bad signature, an expired assertion, or no secret configured fails with `401`
`INVALID_USER_ASSERTION`, and no session is created.

Response (`201 Created`):

```json
{
  "session_id": "2c8d1b5c-44c0-4a8e-9b7a-7d1c6a0d3f12",
  "user_id": 42
}
```

## Intent Pipeline (`POST /intent`) (T2.6)

Runs: `session lookup -> normalize -> candidate retrieval -> schema gate -> safety gate -> permissions -> fast-path decision -> RBAC gate -> store diff (approved only) -> response`.

### Governance gates (T3.1)

Every retrieved candidate's `ui_change` payload must pass both gates, in this
fixed order, before OpenProject permissions are requested:

1. **Gate 1 — Schema validation:** `validate_diff` validates the payload against
   [`schemas/diff.json`](schemas/diff.json), using JSON Schema Draft 2020-12.
   The object requires a non-empty `action` string and a `target` that is an
   identifier or a single id/class selector (`^[#.]?[A-Za-z][A-Za-z0-9_-]{0,63}$`,
   so no selector lists or CSS). It permits an optional `value` (strings at most
   64 characters) and a positive `project_id`, and rejects additional properties.
   A composite (T4.4) is `{"action": "composite", "target": "view", "value": [...]}`
   with 2 to 8 steps; each step must be a valid single change, and a step cannot be
   a composite. Some actions have their own rules (T5.1):

   | `action` | `target` | `value` |
   |---|---|---|
   | `set_grouping` | `#time-chart-panel` | required: `day`, `week` or `month` |
   | `set_date_range` | `#time-chart-panel` | required: a preset (`last_7_days`, `last_14_days`, `last_30_days`, `last_90_days`, `this_week`, `this_month`, `last_month`, `this_quarter`, `last_quarter`, `this_year`, `next_30_days`, `next_90_days`) or `{"from": "YYYY-MM-DD", "to": "YYYY-MM-DD"}` |
   | `expand_all`, `collapse_all` | `work_packages` | none |

   Only `set_query` and `set_date_range` take an object `value`. Any other grouping
   or range is rejected here, not by the widget. For `set_query` the schema checks
   shape only (T6.0): field, sort and grouping names are identifiers, operators are
   ones OpenProject uses, values are plain text of at most 100 characters, and at
   most 5 filters. Whether the table has them is the option gate's check (see
   "Option catalogue").
2. **Gate 2 — Safety classification:** `classify_safety` rejects destructive
   actions (`delete`, `delete_all`, `destroy`, `remove`, `bulk_delete`), unknown
   action types, and `bulk_update` actions without a project scope or targeting
   a project outside the user's scope. A composite fails if any step fails.

Gate 2 is skipped if Gate 1 fails. Each gate returns a `GateResult` containing
`passed` and a user-readable `reason`. A candidate rejected by either gate is
excluded from permission checking and routing. If candidates are found but none
pass governance, the endpoint returns `rejected` with the applicable rejection
reason. If no candidates are retrieved, normal fallback behavior applies.

The governance contract is implemented by
`app/services/governance_service.py`; its public orchestration function is
`run_governance_gates(diff, project_scope=None)`, which returns the schema
result followed by the safety result.

### RBAC gate and governance decision (T3.2)

3. **Gate 3 — Permissions:** `check_permissions(required_permissions,
   permission_set)` requires the user to hold every permission the capability
   declares. It repeats the fast-path filter so governance is the authority.

`govern(proposal, permission_set) -> GovernanceDecision` takes a `Capability`
proposal and runs gates 1, 2 and 3 in that order, stopping at the first failure.
The bulk-update project scope is `permission_set.project_id` (no scope when it
is `0`).

| Field | Type | Description |
|---|---|---|
| `status` | `"approved"` or `"rejected"` | Approved only if all three gates pass |
| `reasons` | `tuple[str, ...]` | The three pass reasons, or the single failing reason |
| `message` | `string` | User-facing text |

A permission rejection uses the message `"You do not have permission to perform
this action."`; the missing permission names appear only in `reasons` and logs.
Schema and safety rejections use `"Proposed action rejected: <reason>"`. Every
rejection logs a `governance_rejected` warning with `user_id`, `project_id`,
`capability_id` and `reason`, and has no other side effect.

Request body:

```json
{
  "session_id": "2c8d1b5c-44c0-4a8e-9b7a-7d1c6a0d3f12",
  "raw_text": "Hide the assignee column",
  "project_id": 10,
  "page": "work_packages"
}
```

`project_id` is optional; when omitted, the endpoint falls back to the session's
`project_id` or the user's first OpenProject project membership.

`page` is optional: the page the user is on, one of the nine pages of the component spec.
Only requests for new components use it (see "Requests for new components").

`revises` is optional: the `proposal_id` of a proposed component the user is changing
(see "Changing a proposal").

Permissions are read with the service account token (`OPENPROJECT_API_TOKEN`),
filtered to the session's `user_id`. A Bearer token given to `POST /session` is
only used there, to identify the user: non-admin users cannot read their own
memberships, so their token would always yield an empty permission set.

Response (`200 OK`):

```json
{
  "status": "ok",
  "intent": {
    "action": "hide",
    "target_capability_id": "column_hide_assignee",
    "destination": null,
    "confidence": 0.95,
    "clarification_question": null
  },
  "capability": {
    "capability_id": "column_hide_assignee",
    "name": "Hide the Assignee column",
    "description": "Hide the Assignee column in the work-package list.",
    "category": "column_visibility",
    "required_permissions": ["view_work_packages"],
    "ui_change": {"action": "set_column_visibility", "target": "assignedTo", "value": false}
  },
  "message": "Hide the Assignee column",
  "version_id": "0d3c7a2e-6a51-4b7e-9a39-2f0b6f3f1c55",
  "ui_change": {"action": "set_column_visibility", "target": "assignedTo", "value": false}
}
```

### Storing approved changes (T3.6)

When the decision is `ok`, the capability's `ui_change` is stored with
`diff_store_service.write_diff` (one transaction: a new active version, its diff
and an `apply` audit row; see "Storing a version" under the diff store), scoped to the session's
`user_id` and the project whose permissions were checked. The response then
carries:

| Field | Type | Description |
|---|---|---|
| `version_id` | UUID or `null` | The new active version; `null` unless `status` is `ok` |
| `ui_change` | object or `null` | The diff the widget applies; `null` unless `status` is `ok` or `proposed` |

`proposed`, `fallback` and `rejected` responses store nothing. If storing fails, the request
fails with a standard error body (see below) and nothing is stored, so an `ok`
response always means the change was saved.

Status values:

- `ok`: a match approved by all three gates and stored; `capability`,
  `version_id` and `ui_change` are populated. Matching works like this:
  1. Retrieval runs on `raw_text` first. Each capability is scored by its closest
     text: its description or one of its manifest `examples`.
  2. If the top match reaches `FAST_PATH_THRESHOLD` (0.85) and leads the runner-up
     by `FAST_PATH_SKIP_LLM_MIN_MARGIN` (0.05), the model is not called and
     `intent` is built from the match (`confidence` is the retrieval score).
     `FAST_PATH_SKIP_LLM=false` turns this off. A request that names several
     changes (it has "and", "then", "plus", "also", a comma, `;`, `&` or `+`, the
     words "mode", "set up" or "layout", or "sorted/grouped/ordered/filtered by"
     other than "grouped by day/week/month", the chart's time scale) is never matched
     directly, so one confident match cannot take only part of it (T4.4). Since T5.9
     the slow path composes such a request at once, without normalization (which
     would only answer `"compose"`), while the user's permissions are read; its
     `intent` is `{"action": "compose", "target_capability_id": null, ...}` with
     the best retrieval score as `confidence`, then the proposal's own intent. If
     it proposes nothing, the request goes on to step 3 and the slow path is not
     run again. If no provider answers it, a confident direct match (step 2) is
     still used, or else the assistant is busy.
  3. Otherwise the model normalizes the request. Its `target_capability_id` is
     used when it is among the top `FAST_PATH_AGREEMENT_TOP_K` (5, was 3 before
     T5.7 added more close time-chart capabilities) candidates
     with a score of at least `FAST_PATH_AGREEMENT_MIN_SCORE` (0.5); if not, a
     top match at or above the threshold is used.
  4. If that finds nothing, the slow path runs (see below), unless the model asked a
     clarifying question. The model answers `"compose"` (with no
     `target_capability_id`) when the request needs several changes; the slow path
     then builds a composite view.
- `fallback`: nothing matched and the slow path found nothing either, so `message`
  is `"I couldn't understand that request. Try rephrasing."`, or the model asked a
  clarifying question, which is the `message`, or the request matched a capability
  the widget cannot apply (see "Changes the widget can apply" below). With `SLOW_PATH_ENABLED=false`, a
  fast-path miss returns `"slow path not available yet"`. `capability` is `null`.
  When no language-model provider answers, even after retries and fallback
  providers (T5.4), the response is `fallback` with `message`
  `"The assistant is busy right now. Try again in a moment."` and `intent`
  `{"action": "unsupported", "target_capability_id": null, "destination": null,
  "confidence": 0.0, "clarification_question": null}`. Nothing is stored. If a
  request names several changes and only the slow path is busy, a confident direct
  match is kept (T5.9).
- `rejected`: governance rejected the proposal (every candidate failed gate 1 or 2,
  or the confident match or a slow-path proposal failed a gate); `capability` is
  `null`, the forbidden capability is never exposed, and nothing is stored.

### Changes the widget can apply (T4.5)

The widget applies nine actions: `set_column_visibility`, `toggle_visibility`,
`move_widget`, `set_query`, `select_view` and, since T5.1, `set_grouping`,
`set_date_range`, `expand_all` and `collapse_all` (`WIDGET_ACTIONS` in
`app/services/widget_support.py`; a test keeps it in step with the widget's
handlers). A change with any other action is never stored:

- **Fast path:** a match with another action still goes through governance first, so
  a user without the permission gets `rejected`. Otherwise the response is
  `fallback`, and `message` names the capability and lists what the assistant can
  do: *I recognized "Show or hide the work-package grouping row", but I can't make
  that kind of change yet. I can show or hide columns and overview widgets, …* The slow
  path does not run, because the request was understood.
- **Slow path:** see below. A proposal with another action is `fallback` too.

### Composite views (T4.4)

When the request needs several changes ("focus mode for my overdue tasks"), the slow
path's `compose_view(name, steps)` tool builds one change from 2 to 8 manifest
capabilities. Each step is `{capability_id, target?, value?}`; a step with a target or
value is adapted under the same rules as `synthesize_component`. A widget move step
takes its position as `value` (`top`, `bottom`, `before:<widget>`, `after:<widget>`); a
position sent as the target is moved into `value`. The model sees each capability's id,
name, description and category. Duplicate steps are dropped, and a composite left with one step is stored as that step.

The proposal is an ordinary capability:

| Field | Value |
|---|---|
| `capability_id` | `composite_<name as a slug>` |
| `name` | the model's name for the view, e.g. "Focus on my overdue work" |
| `description` | the steps' names, joined with `; ` (the widget's reply lists them) |
| `category` | `composite` |
| `required_permissions` | every permission any step needs |
| `ui_change` | `{"action": "composite", "target": "view", "value": [<step ui_change>, …]}` |

It goes through the three gates like any proposal, so one step that fails the schema,
safety or RBAC gate rejects the whole change and nothing is stored. An approved
composite is stored as **one** version, so one Undo reverts all of it. The response's
`intent.action` is `"compose"`.

### Requests for new components (T6.6)

When the user asks for something new that shows data ("a card with my overdue tasks on
My Page"), the normalized intent is:

```json
{
  "action": "create_component",
  "target_capability_id": null,
  "destination": null,
  "confidence": 0.95,
  "clarification_question": null,
  "page": "my_page"
}
```

- `page` is the page the request names, or else the request body's `page`. When neither
  is known the key is left out. No other intent has it.
- A page the model inferred from the data ("the meetings I'm invited to") is ignored: it
  counts only when the request also mentions a place, such as "page", "overview" or "under
  the calendar" (`normalization_service.names_a_place`).
- `actions` (T7.6) lists the edits the user wants to make in the component ("where I can
  change the status" gives `["change_status"]`), from the seven types in "Actions (v2,
  T7.1)". It is left out when there are none, and when the request has no words about
  making an edit (`normalization_service.names_an_edit`), since the model reads "a column
  for each status" as a status change.
- Changes to existing UI, and creating project data, are never `create_component`. Nor is
  an edit to do right now ("set #42 to In progress"): it is `unsupported`.
- The request then goes to generation, below.

### Generating components (T6.2)

`component_generation_service.generate` turns a request for a new component into a
component spec. It needs `SLOW_PATH_ENABLED`.

**Routing.** A confident direct match and a request that names several changes skip
normalization. `router.asks_for_component` keeps requests such as "add a list of who is
on this project and their roles" from both shortcuts; the model still decides what they
are. Generation runs when the intent is `create_component`, or when it is `compose` or
`unsupported` and the request asks for one new element. If generation answers that the request is about
existing UI or project data, the request continues on its usual path.

**What the model gets.** The page (or, when none is known, every page), its slots,
today's date, and from `available_sources` the sources this user may read, each with its
fields, filters, sort fields and known values. What the user may not read is listed by
name only, so the model can say so. It answers with one of two tools:

- `generate_component`: a flat form of the spec (`source`, `scope`, `filters`, `sort` and
  `limit` are separate arguments, because models lose a nested `source`). The service
  adds `spec_version`, `actions` and an `id` made from the title. Two components with the
  same title on one page therefore share an id, and the later one replaces the earlier.
- `cannot_build(reason, source?, fields?)`: `not_permitted`, `no_data` or
  `not_a_component`. The missing permissions are looked up, never taken from the model.

**What the service sets itself.** The page the request named; a slot that page has; 50
rows for charts, boards and sums, which are worked out from the rows read; and a "status:
any" filter on work packages without filters, since OpenProject otherwise returns only
open ones.

**Checks, in order.** The spec schema, the permission gate, the option gate
(`component_options.resolve_spec`, which turns names such as "Bug" into ids for every
source) and then all of `govern` again. A schema or option error is sent back to the
model, up to `SLOW_PATH_MAX_RETRIES` times. A permission error ends it at once.

| Result | `status` | `message` |
|---|---|---|
| A spec that passed every check | `proposed` | *I can add "My overdue tasks", a card for My Page.* |
| The user may not read the data | `rejected` | names the missing permissions |
| A status, field, … this instance lacks | `fallback` | the option gate's message |
| No source has the data | `fallback` | says which data components can show |

**A second look (T7.6).** The model sometimes says no source has the data when one does,
as with "a list of versions with their end dates". Its first `no_data` is answered once
with a request to look through the sources again; a second one ends it.

**Edits (T7.1).** The edits found by normalization are sent as `requested_actions`. The
prompt also lists the actions this user may offer in this scope
(`available_actions`); the others are listed by name only, and a request for one is
`rejected`. The model adds an action only when the request asks for it. The service sets
`spec_version` and adds the edited field to a table or list that lacks it.

**`proposed`** carries `capability` and `ui_change` (an `add_component` change) like `ok`,
but `version_id` is `null`: nothing is stored or placed until the user accepts it. The
widget shows it as a preview (see "Previewing a component"). `proposal_id` names the
proposal for `POST /components/accept` and for `revises`; it is `null` in every other
reply.

### Changing a proposal (T6.9)

A `POST /intent` with `revises` set is a change to that proposal: `raw_text` says what to
change ("show it as a chart"). The service reads the spec it kept, so a client can't send
its own, and asks the model for a new spec with it as `current_spec`. The page stays the
proposal's unless the request moves it.

- No library lookup, normalization, or capability slow path: the request goes straight
  to component generation.
- A new spec is `proposed` with a new `proposal_id`; the old proposal is still kept. Its
  library entry later uses the original request's words.
- When the model can't make the change, the reply is `fallback` and nothing is kept.
- `404 PROPOSAL_NOT_FOUND`: the same cases as for `POST /components/accept`.

### `POST /components/accept` (T6.3)

Adds a proposed component. The body is `{"session_id": "...", "proposal_id": "..."}`; the
spec is the one the service kept, so a client can't send its own.

- The permission gate runs again, then the component is stored like any other change
  (T6.5) and goes into the user's library.
- The response has the same shape as `POST /intent`: `ok` with the `version_id`, or
  `rejected` with the missing permissions and nothing stored.
- `404 PROPOSAL_NOT_FOUND`: another session's proposal, one already accepted, or one no
  longer kept. A session keeps its newest 20 in memory, so they end with the session or
  a restart.
- `409 DIFF_WRITE_CONFLICT`: the proposal is kept, so the same call can be sent again.
- `422 PROJECT_REQUIRED`: a component for the project overview without a project.

### Component library (T6.3)

`library_components` holds, per user, each accepted spec with its request text, the page
the user was on and the text's embedding (same model as the manifest index). Accepting
the same request from the same page again replaces the entry. Undo keeps it.

`POST /intent` searches the user's own entries, the newest 200, before any language-model
call. **No query reads another user's entries.** An entry is a hit when:

1. **The words that matter are the same** (`component_library_service.meaning`): filler,
   plurals and word order are ignored; numbers, "my", "all" and "not" are not. The
   threshold can't do this alone: "the 5 newest bugs" and "the 10 newest bugs" score
   0.96, and "assigned to me" and "not assigned to me" 0.91.
2. **The text is identical, or scores at least `FAST_PATH_THRESHOLD`.**
3. **It still means the same here and now.** Not when it was placed on the page the user
   was on and they are now on another; not when it needs a project and there is none; and
   a spec with fixed dates ("before Friday") only on the day it was accepted.

A direct match with a higher score wins. A hit is checked again:

| Check on reuse | Result |
|---|---|
| Passes | `ok`: stored at once, since the user accepted it before |
| The user may no longer read the data | `rejected`, naming the missing permissions |
| This project lacks a value it uses | generated again |

A `current_project` spec reads the project the user is in now. A database error is logged
as `library_unavailable` and counts as no hit. `library_hit` and `library_ms` are in the
`intent_pipeline_completed` log.

### Slow path (T3.8)

When the fast path misses, a small agent loop tries to adapt an existing capability.
The model gets the request, the capability ids and names, and the closest retrieval
matches, and two tools:

- `get_manifest_entry(capability_id)` returns a manifest entry.
- `synthesize_component(base_capability_id, name, description, target, value?)`
  proposes a capability. The base must have been read with `get_manifest_entry` first.
  Only `target` (an identifier such as `type`, or `#some-id`) and `value` (of the
  base's value type) can differ from the base: `action`, `category` and
  `required_permissions` are copied from it. The id is
  `synthesized_<base_id>_<target>`.

What it may propose (T4.5):

- **Capabilities:** the model is only shown capabilities the widget can apply, and a
  base with another action is refused.
- **Targets:** a column change may target any column id (`type`, `customField3`); the
  widget only adds columns the project offers. Every other action may only target
  what already exists:
  - `toggle_visibility`, `set_query` and `select_view`: a target some manifest
    capability with that action already uses;
  - `move_widget`: a widget the overview has.

  So it cannot invent an element such as a "results table". `select_view` values must
  be `list`, `gantt`, `board` or `calendar`; `set_grouping` values `day`, `week` or
  `month`; `set_date_range` values one of the presets (T5.7).
- **Data edits:** the prompt says changing project data (dates, names, fields,
  members, roles, settings, modules, creating or deleting anything) is out of scope,
  and the model must call no tool rather than stretch a capability to approximate it.

An out-of-scope request gets the standard `fallback` and nothing is stored.

When the model did propose a change but a check refused it (for example a made-up
`#time-chart-panel-weekly`), and it then gives up, the `fallback` names the closest
retrieved capability the widget can apply instead (T5.8): *I couldn't make that
exact change. The closest I can do is "Group the work-over-time chart by week"; ask
for it if that is what you meant.* The model's own `target_capability_id` is
preferred when retrieval found it. Only candidates scoring at least 0.6 are named;
otherwise the reply is the standard fallback. Nothing is stored either way.

Since T6.0 the model also gets `query_options`, the option catalogue's summary: each
filter with its operators and the value each takes (and the values of lists such as
statuses and types, but never people's names), every sort field, grouping and
column. It may adapt any `set_query` capability with an object value naming any of
them, by name or id; the option gate turns names into ids. When the gate refuses a
proposal (no status "Doing" here) and the model gives up, the reply is the gate's
message, not the closest capability: *There is no status called "Doing" here. Pick
one of: New, In progress, …*

An invalid tool call is sent back to the model with the reason. The loop ends after
`SLOW_PATH_MAX_RETRIES` (default `3`) retries, `SLOW_PATH_MAX_TURNS` (default `6`)
model calls, or a reply without a tool call; then the response is the standard
`fallback`. When no provider answers, the loop returns the proposal it holds, if
any, or else the response says the assistant is busy, as above. A proposal goes through all three governance gates like a
fast-path match, so it can be `rejected`, and the response has the same structure as a
fast-path response. The model calls use the retries and provider fallback described under
normalization in the root `CONTRACTS.md`.

Stage errors flow through the global error handler: `SESSION_NOT_FOUND` (`401`),
`OPENPROJECT_AUTH_ERROR` (`401`), `VALIDATION_ERROR` / `INTENT_VALIDATION_ERROR` (`422`),
`PROJECT_REQUIRED` (`422`, an approved change but no project to store it in),
`OPENPROJECT_API_ERROR` / `NORMALIZATION_ERROR` (`502`; normalization only raises it
when no provider is configured), `DIFF_WRITE_CONFLICT`
(`409`, another change for the same project was stored at the same time; retry),
and `INTERNAL_ERROR` (`500`).
Per-stage latencies (`session_ms`, `normalize_ms`, `governance_ms`,
`permissions_ms`, `route_ms`, `slow_path_ms`, `generation_ms`, `library_ms`, `catalogue_ms`, `store_ms`,
`total_ms`), the stored
`version_id`, the providers that answered (`llm_providers`, one per model call) and
the retries they took (`llm_retries`) are logged via `loguru` in
`intent_pipeline_completed`, or in `intent_assistant_busy` when no provider answered.

## Component spec (T6.1, T7.1)

A generated component is described by a **component spec**: JSON that says where the
component goes, what it reads from OpenProject and which building block lays it out.
The LLM writes specs (T6.2); the widget's renderer draws them from fixed blocks
(T6.7). A spec never carries HTML, code or a URL.

- Source of truth: `app/models/component_spec.py`. It generates
  [`schemas/component_spec.json`](schemas/component_spec.json); after a change run
  `.venv/bin/python -m adaptive_ui_service.app.models.component_spec` (a test fails
  when the committed file is out of date).
- `upcoming` and `past` are operators of the meetings `time` filter only.
- Examples: 16 specs in [`schemas/component_examples/`](schemas/component_examples/): 10
  read-only ones covering every block and seven pages, and 6 with actions covering every
  action. T6.2, T6.4, T6.7 and T7.7 use them as fixtures.
- Validation: `validate_component_spec(spec)` in `governance_service.py` checks a spec
  on its own; inside a diff it is checked by the schema gate.

### Fields

| Field | Required | Value |
|---|---|---|
| `spec_version` | yes | `1`, or `2` for a component with actions |
| `id` | yes | `^[a-z][a-z0-9_-]{0,47}$`, unique per user and page; the diff's `target` |
| `page` | yes | `work_packages`, `work_package`, `boards`, `gantt`, `calendar`, `project_overview`, `my_page`, `time_tracking`, `meetings` |
| `slot` | yes | one of the page's slots in [Page slots (T6.8)](#page-slots-t68) |
| `title` | yes | plain text, 1–80 characters |
| `block` | yes | `table`, `list`, `card`, `chart`, `board` |
| `source` | yes | `{name, scope?, filters?, sort?, limit?}`, below |
| `fields` | yes | 1–8 `{field, label?}` (a `list` shows at most 4); labels are plain text, 1–40 characters |
| `chart` | `chart` only | `{type: bar\|line\|pie, group_by, measure: count\|sum, measure_field?}`; `measure_field` is required for `sum` and not allowed for `count` |
| `card` | `card` only | `{mode: count\|sum\|list, field?}`; `field` is required for `sum`; a `list` card shows at most 10 rows |
| `board` | `board` only | `{column_field}`; cards move only with an action below |
| `actions` | yes | `[]` in v1; in v2 one or more different `{type}`, below |

Plain text means no control characters and none of `<`, `>`, `"`, `` ` `` or `\`.
No other property is allowed anywhere in the spec.

### Sources

`source.name` is one of the sources below; `scope` is `current_project` (default) or
`all_projects` (every project the user can see; OpenProject applies its own
visibility). `filters` (at most 5) use the same `{field, operator, values}` shape and
operators as work-package query filters; `sort` (at most 3) is `{field, direction:
asc|desc}`; `limit` is 1–50 rows. Field, filter and sort names are `/api/v3` names, and
each must belong to the source:

| Source | Fields | Filters | Sort |
|---|---|---|---|
| `work_packages` | id, subject, type, status, priority, assignee, responsible, author, project, version, category, startDate, dueDate, percentageDone, estimatedTime, remainingTime, spentTime, laborCosts, materialCosts, overallCosts, createdAt, updatedAt, `customFieldN` | the standard query-form filters (assignee, status, type, dueDate, …), `customFieldN` | the standard query-form sorts, `customFieldN` |
| `time_entries` | id, spentOn, hours, user, workPackage, activity, project, comment, createdAt, updatedAt | activity, createdAt, ongoing, project, spentOn, updatedAt, user | id, hours, spentOn, createdAt, updatedAt |
| `meetings` | id, title, location, startTime, endTime, duration, state, author, project, createdAt, updatedAt | attendedUser, author, datesInterval, invitedUser, project, state, time (`upcoming` or `past`, without values), title, type | id, startTime |
| `versions` | id, name, description, startDate, endDate, status, sharing, definingProject, createdAt, updatedAt | name, sharing, status | id, name |
| `project_members` | id, principal, roles, project, createdAt, updatedAt | createdAt, group, name, principal, project, role, status, updatedAt | id, name, status, createdAt, updatedAt |
| `news` | id, title, summary, author, project, createdAt, updatedAt | project | id, createdAt, updatedAt |
| `current_user` | id, name, login, firstName, lastName | none | none; only `card` and `list` blocks |

A chart's `group_by` and a board's `column_field` must be a reference, enum or date
field of the source; a summed field (`measure_field`, `card.field`) must be a number
or duration. The exact list per source is in `SOURCES` in `component_spec.py`.
The three cost fields arrive formatted (`"10.00 €"`), so they can be shown but not
summed. Permissions per source and field are described below; filter values
(status names, "Bug", "me") are resolved by the option gate before a spec is proposed.

### Actions (v2, T7.1)

A v2 spec names the edits it offers, for example `"actions": [{"type": "change_status"}]`.
The type decides everything else, so a spec can't point an edit at another field or
address. Types, blocks and fields are in `ACTIONS` (`component_spec.py`); requests and
permissions are in `ACTION_RULES` (`services/data_sources.py`), which T7.4 shares.

| Type | Blocks | Writes | Request | Needs |
|---|---|---|---|---|
| `change_status` | `table`, `list` (cell); `board` (card move) | `status` | `PATCH /api/v3/work_packages/{id}` | `edit_work_packages` or `change_work_package_status` |
| `change_assignee` | `table`, `list` (cell); `board` (card move) | `assignee` | same | `edit_work_packages` |
| `change_start_date` | `table`, `list` (cell) | `startDate` | same | `edit_work_packages` |
| `change_finish_date` | `table`, `list` (cell) | `dueDate` | same | `edit_work_packages` |
| `change_progress` | `table`, `list` (cell) | `percentageDone` | same | `edit_work_packages` |
| `log_time` | `card` (form) | a time entry | `POST /api/v3/time_entries` | `log_time` or `log_own_time` |
| `add_comment` | `card` (form) | a comment | `POST /api/v3/work_packages/{id}/activities` | `add_work_package_comments` |

A v2 spec fails the schema when:

- it has no action, an unknown or repeated one, or one its block can't carry (a chart
  carries none);
- its source is not `work_packages`;
- a table or list doesn't show the field it edits;
- a board's `column_field` isn't the field its action changes;
- a card with a form isn't in `list` mode, since the form belongs to a row.

v1 specs are unchanged and stay valid. The permission gate below refuses a spec with an
action the user may not use, and never drops the action.

For T7.4 and T7.7:

- `add_comment` needs exactly `add_work_package_comments`: this endpoint doesn't accept
  `edit_work_packages` instead.
- The gate checks the project, not each row. Whether one work package can be changed is
  in its form: milestones have one `date` instead of two, and progress is read-only when
  OpenProject derives it from the status.
- In an `all_projects` spec, one project where the user may do it is enough. OpenProject
  refuses the edit in the others.
- `component-renderer.js` draws v2 specs and offers their edits (see "Editing in a
  component").

### Running an edit (T7.4)

`POST /actions/run` makes one edit that a component on the user's page offers, and
`POST /actions/{edit_id}/reverse` undoes it.

```json
{"session_id": "…", "project_id": 1, "page": "my_page", "component_id": "my-open-tasks",
 "work_package_id": 42, "action": {"type": "change_status", "value": 7, "lock_version": 3}}
```

`project_id` is optional and picks the history the component is stored in, as for diffs.
`action` takes, by type:

| Type | Fields |
|---|---|
| `change_status` | `value` (status id), `lock_version` |
| `change_assignee` | `value` (user id or `null`), `lock_version` |
| `change_start_date`, `change_finish_date` | `value` (`YYYY-MM-DD` or `null`), `lock_version` |
| `change_progress` | `value` (0–100), `lock_version` |
| `log_time` | `hours` (over 0, up to 24), `spent_on`, optional `activity_id` and `comment` |
| `add_comment` | `comment` |

`lock_version` is the row's `lockVersion` as the user saw it. The reply is the same for
both endpoints; `reverses_id` is set on an undo, and `lock_version` is the row's new one:

```json
{"edit_id": "…", "reverses_id": null, "action": "change_status", "work_package_id": 42,
 "field": "status", "old_value": {"id": 1, "name": "New"},
 "new_value": {"id": 7, "name": "In progress"}, "lock_version": 4}
```

**Whose login.** The edit is sent as the user, never as the service account. A session
with an API token uses that token; a browser session has none, so the service forwards
the request's OpenProject cookie (`OPENPROJECT_SESSION_COOKIE`, default
`_open_project_session`). The widget must therefore call with `credentials: "include"`.
The request's `Origin` must be `OPENPROJECT_ORIGIN`, and `/users/me` must be the
session's user. The browser sends the cookie only if the service shares OpenProject's
host name.

**Checks, in order.** The component is stored for this user and page; it offers this
action; the permission gate still accepts its spec; the user can see the work package
(for `current_project`, in that project or its subprojects); the user holds the action's
permission in the work package's own project; `lock_version` is current. OpenProject
then applies its own rules.

**Audit.** Every edit that passes the checks has a row in `component_edits` (migration
`0004`): who, which component version, work package, action, old and new value, and
`status`. The row is committed as `pending` before OpenProject is called and becomes
`done`, `refused`, `conflict` or `unconfirmed`. A comment's text is not stored. A write
is sent once and never retried.

**Undo.** Only the user's own `done` edit, once, and only while OpenProject still holds
the value it wrote. Undoing `log_time` deletes the time entry; a comment can't be undone.

| Code | Status | When |
|---|---|---|
| `USER_SESSION_REQUIRED` | 401 | no usable login, or another user's |
| `ACTION_FORBIDDEN` | 403 | a permission is missing; the message names it |
| `COMPONENT_NOT_FOUND`, `WORK_PACKAGE_NOT_FOUND`, `EDIT_NOT_FOUND` | 404 | not there, or not visible to the user |
| `EDIT_CONFLICT` | 409 | changed since; `details` has `field`, `current_value` and `lock_version` |
| `ACTION_NOT_OFFERED` | 422 | the component doesn't offer it |
| `EDIT_REFUSED` | 422 | OpenProject said no; the message is its reason |
| `EDIT_NOT_REVERSIBLE` | 422 | a comment, an undo, or already undone |
| `EDIT_RATE_LIMITED` | 429 | over `EDIT_RATE_LIMIT` (30) a minute; `details.retry_after_seconds` |
| `EDIT_UNCONFIRMED` | 502 | no clear answer: it may have been made, so reload before trying again |

The rate limit is counted per process.

### Data sources and permissions (T6.4)

`DATA_SOURCES` in `app/services/data_sources.py` maps every source to where it is read
and what the user needs. The rules copy OpenProject's own visibility checks:

| Source | Endpoint | One project | Needs |
|---|---|---|---|
| `work_packages` | `/api/v3/work_packages` | `/api/v3/projects/:id/work_packages` | `view_work_packages` |
| `time_entries` | `/api/v3/time_entries` | `project` filter | `view_time_entries` or `view_own_time_entries` |
| `meetings` | `/api/v3/meetings` | `project` filter | `view_meetings` |
| `versions` | `/api/v3/versions` | `/api/v3/projects/:id/versions` | `view_work_packages` or `manage_versions` |
| `project_members` | `/api/v3/memberships` | `project` filter | `view_members` or `manage_members` |
| `news` | `/api/v3/news` | `project` filter | `view_news` (OpenProject puts it on every role) |
| `current_user` | `/api/v3/users/me` | – | nothing |

These work-package names need more than the source does:

| Name | Also needs |
|---|---|
| `spentTime` | `view_time_entries` or `view_own_time_entries` |
| `laborCosts` | as `spentTime`, and `view_hourly_rates` or `view_own_hourly_rate` |
| `materialCosts` | `view_cost_entries` or `view_own_cost_entries`, and `view_cost_rates` |
| `overallCosts` | what `laborCosts` needs, or what `materialCosts` needs |
| `watcher` filter | `view_work_package_watchers`, unless its only value is the user (`me`) |

No field needs `view_budgets`: v1 has no budget field.

**The gate.** `govern(proposal, permission_set, project_access)` checks every
`add_component`, also inside a composite; without `project_access` it refuses.
`check_component_permissions(spec, access)` runs the check alone, for re-checking a
stored spec (T6.3). `permissions_service.resolve_project_access` reads the access.

- Every name the spec reads counts: `fields`, filters, sort, `chart.group_by`,
  `chart.measure_field`, `card.field` and `board.column_field`.
- `current_project`: the user must hold everything in the current project.
- `all_projects`: the user must hold everything in at least one and the same project.
  OpenProject leaves out what they may not see in the others.
- A `project` or `subprojectId` filter may only name projects the user is a member of,
  by id; names are refused, because two projects can share one. With `=`, the user must
  also hold everything in each named project.
- The gate refuses, it never trims: the spec is not changed. The reply names the missing
  permissions, or says that only the user's own projects can be shown, without saying
  whether the named project exists.

**For the prompt (T6.2).** `available_sources(access, scope)` returns the sources this
user may read, each with its allowed `fields`, `filters`, `sorts` and `blocks`,
`custom_fields`, and `own_user_filters` (filters that may only take `me`).
`access.project_names` maps the ids a project filter may use to their names. Everything
offered passes the gate.

### Change kinds

A spec reaches the diff pipeline as one of two new actions in `schemas/diff.json`:

```json
{"action": "add_component", "target": "my-open-tasks", "value": { …spec… }}
{"action": "remove_component", "target": "my-open-tasks", "value": "my_page"}
```

`add_component` must carry a valid spec as `value`, and `target` must equal the spec's
`id`. `remove_component` takes the id and, as `value`, the page, because ids are unique
per page. Both pass the safety gate and may be steps of a composite. Both are in
`WIDGET_ACTIONS`: the widget places components on the page (T6.8).

### Storing components (T6.5)

A component is a change like any other: one version, replayed on load and undone with
`POST /diffs/{version_id}/rollback`. It is identified by user, project, page and id;
adding an id the page already has replaces that component in place, and Undo brings the
earlier one back. Rolling back never deletes the stored spec, so the library (T6.3) can
offer it again.

**Pages without a project.** My Page and time tracking belong to the user. Their
components are stored with `project_id` 0, wherever the user asked for them, and form
their own history with its own Undo. `diff_store_service.write_diff` does this itself. It
refuses a composite that mixes these pages with a project's (`DIFF_REJECTED`), because one
version belongs to one history. Specs for these pages should read `all_projects`: there
is no current project when they load.

`components` in `GET /diffs/active` holds what the history leaves on `page`. The widget
replays `add_component` and `remove_component` from `diffs` with the same rule (page and
id), so a component it has just added shows at once, and it mounts only the current
page's. On My page and time tracking it reads and undoes with `?page=`, so it loads
their own history.

### Renderer (T6.7)

`widget/component-renderer.js` draws any valid spec in the browser; nothing in it is
written for one component. The OpenProject module loads it (with
`component-renderer.css`) before the widget, as `window.AdaptiveComponentRenderer`:

```js
const handle = AdaptiveComponentRenderer.render(container, spec, { projectId });
handle.refresh();  // reload; handle.state is loading | ready | empty | error
handle.destroy();  // stop a pending read and empty the container
```

- **Reads.** One `GET` per render, same origin, in the user's session
  (`credentials: "same-origin"`, `X-Requested-With: XMLHttpRequest`), to the source's
  fixed endpoint from the T6.4 table. The spec's `filters` and `sort` become
  OpenProject's `filters` and `sortBy`; `limit` becomes `pageSize`. A
  `current_project` source uses the project endpoint (`work_packages`, `versions`)
  or adds a `project` filter; the project id must be numeric, and outside a project
  the component says so and reads nothing. `all_projects` adds no project filter.
- **Blocks.** `table` (one column per field), `list` (first field, then up to three
  more as a muted line; a field's `label` prefixes its value), `card` (`count` shows
  the collection's `total`, `sum` adds `card.field`, `list` shows at most 10 rows),
  `chart` (SVG bar, line or pie over the rows read; at most 8 groups, the rest
  become "Other"; pie and line list the exact numbers) and `board` (read-only
  columns by `board.column_field`). Durations show as hours (`PT1H30M` is `1.5 h`);
  links show their title. When OpenProject has more rows than were read, a note says
  so.
- **States.** Loading, empty ("No work packages to show."; a count card shows 0
  instead) and error. A 403 says the user doesn't have permission in OpenProject; 401,
  404, other statuses, network failures and replies that are not a collection each
  have their own message, with Try again. A spec with an unknown block or source, or
  non-empty `actions`, is refused without reading.
- **No stale data.** `refresh()` removes the previous rows before it sends the
  request, and a response that arrives after a newer request (or after `destroy`) is
  dropped, so an error never sits beside data from an earlier response.
- **Text only.** Every value, label and title is set with `textContent`; the
  renderer never uses `innerHTML` or any other HTML sink (a test checks the source).
- **Theme.** Colours, font and radius come from OpenProject's Primer tokens
  (`--fgColor-default`, `--bgColor-muted`, `--data-blue-color-emphasis`, …), so the
  component follows the light and dark themes.
- **Tests.** `widget/tests/component-renderer.test.js` renders all 10 example specs
  against a fake `/api/v3` (`widget/tests/fixtures/component-api.js`) and covers the
  states above. CI runs every widget test (`node --test "widget/tests/*.test.js"`).
- **Test page.** `widget/test-pages/components.html` shows the 10 examples with the
  same fake API, with switches for the dark theme, a 403 from OpenProject and a slow
  network. Serve the repository root (`python3 -m http.server 8765`) and open
  `http://localhost:8765/widget/test-pages/components.html`.

### Editing in a component (T7.7)

The renderer draws v2 specs. It offers an edit only when the caller passes `runAction`,
and only for the actions the spec lists:

- **Cells.** In a table or list, the field a listed action writes is a button. Pressing
  it posts the row's form (`POST /api/v3/work_packages/{id}/form` with its `lockVersion`)
  to learn whether the field can change and to what: status from the form's allowed
  values, assignee from its `allowedValues` link plus "Unassigned", dates as `YYYY-MM-DD`,
  progress 0–100. A field the form doesn't list or marks read-only (a milestone's dates)
  says so and is not edited.
- **Forms.** A card in `list` mode with `log_time` or `add_comment` has a button per row
  that opens a small form: hours, date and an optional comment, or a comment.
- **Confirmation.** Every edit shows its old and new value, or what will be added, and
  nothing is sent before Confirm. Escape or Cancel closes it; Back returns to the choice.
- **Results.** An edit goes to `POST /actions/run` (T7.4) with `credentials: "include"`.
  On success the component reloads and says what changed. On `409` it reloads at once,
  so the earlier rows are never left on screen, and says what the field holds now
  (`details.current_value`). On `403` it shows the error state with T7.4's message. Any
  other error shows the service's message and reloads.

Placed components get the widget's `runAction`; the chat preview (T6.9) gets none, so a
proposed component is read-only until it is added.

`widget/test-pages/components.html` shows all 16 example specs. Its edits change a fake
store, with switches for a `403` and for someone else changing a work package first.

### Moving board cards and undoing edits (T7.8)

**Moving cards.** A board whose spec lists the action for its `column_field`
(`change_status` for `status`, `change_assignee` for `assignee`) lets a card be dragged
to another column, or moved with its **Move** button and a list of the other columns from
the keyboard. The card waits in the new column while the work package's form is checked
(a status the workflow doesn't allow is refused before anything is asked) and the move
is confirmed with its old and new column. It is then sent through `POST /actions/run`
like any other edit. If the move fails for any reason, the card goes back to the column
it came from: a `403` keeps the board and says why, a `409` or another error reloads it.

**Undo.** Every request the renderer passes to `runAction` carries a `summary` in words
(`done`, `undone`, `what`); `actionClient` doesn't send it to the service. After a saved
edit the widget says what changed in the chat and keeps the edit for Undo. The chat's
Undo button takes the newest change first, whether an edit or a layout change from this
page visit; an edit is undone with `POST /actions/{edit_id}/reverse` (body: only
`session_id`), and older layout changes still go to `/diffs/{version_id}/rollback`.

| Reverse answers | What the chat says | Kept for another Undo |
|---|---|---|
| 200 | "Undid your edit: Status of "…" is back to New." Components reload. | no |
| 409 | "I couldn't undo that: someone changed Status of "…" after your edit, and it's now Closed. I left it as it is." | no |
| 403, 404, 422 | "I couldn't undo that edit." and the service's message | no |
| anything else | the usual error message | yes |

A comment can't be undone, so the chat only says it was added. Edits are kept for the
page visit; after a reload Undo goes back to the layout history.

**Study recorder.** The widget dispatches `aiw:component-edit` with `action` one of
`saved`, `conflict`, `refused`, `failed`, `undone`, `undo_conflict`, `undo_refused` and
`undo_failed`; each task's record counts them in `edits`.

`widget/e2e/component-edits.e2e.js` checks the whole path on a live OpenProject: add an
editable component through the chat, change a status through it, undo the change, then
undo the component. The last result is in `docs/evaluation/component-edits-e2e.md`.

### Previewing a component (T6.9)

A `proposed` reply is drawn in the chat panel with the renderer, in a card with Add,
Change and Cancel. The preview reads its data from `/api/v3` like a placed component,
but nothing is stored or placed in a slot until Add.

- **Add** sends `POST /components/accept`. An `ok` reply is applied like any approved
  change: the component goes into its slot and Undo removes it. On `409` the preview
  stays and Add can be pressed again; on `404` or `422` it closes with a message.
- **Change** asks what to change; the next message is sent with `revises`, and the new
  proposal replaces the preview. A `fallback` keeps the preview.
- **Cancel** closes the preview and sends nothing.
- The widget dispatches `aiw:component-preview` with `detail.action` (`shown`, `change`,
  `added`, `not_added`, `cancelled`). The study recorder counts them per task in
  `components`, beside the `results` of `aiw:intent-result`.

### Previewing a suggested component (T7.9)

A view the user keeps setting up (T7.2) is shown the same way as a requested component:
a live preview in the chat panel, with the reason above it and **Add**, **Not now** and
**Stop suggestions** instead of Add, Change and Cancel.

- **When:** as soon as the widget picks the view, it calls `POST /suggestions/component`,
  once per page load and once per browser session. Only a `proposed` answer is shown.
  Any other answer (a gate refused it) is dropped without a word, and the view is snoozed
  for 7 days. Nothing is asked where the renderer isn't loaded, or while another preview or
  suggestion is open.
- **Reason:** *Suggested because you set up the table this way on 3 of the 4 days you
  opened it (filtered by assignee, due date).*, from the signal's `occurrences` and
  `visits` and the parts of the view.
- **Add:** `POST /components/accept` with the proposal id, as in T6.9: an `ok` reply goes
  into its slot through T6.5 and Undo removes it. The noted view is forgotten; when the
  component isn't added, the view is snoozed for 7 days.
- **Not now:** closes the preview, snoozes the view for 7 days and says so. **Stop
  suggestions:** closes it and turns suggestions off, as on any suggestion card (T5.3).
- **Nothing is stored or placed until Add.** The preview reads `/api/v3` like a placed
  component.
- **Metrics:** `POST /suggestions/events` gets `shown`, `accepted` (when Add is pressed),
  `not_now` or `stopped` with the `view_repeated` signal (T5.5).
- **Recorder:** the `aiw:component-preview` events carry `detail.suggested: true`
  (`shown`, `added`, `not_added`, `not_now`, `stopped`), and the study recorder counts
  them per task in `suggestedComponents`, apart from `components`.
- **E2E:** `widget/e2e/suggested-component.e2e.js`, with its result in
  `docs/evaluation/suggested-component-e2e.md`.

### Page slots (T6.8)

A component goes into one named slot on one page. `widget/component-slots.js`
holds the list below, and `PAGE_SLOTS` in `app/models/component_spec.py` (the spec's
`slot` enum) must match it; a widget test checks they agree.

| Page | Path | Slot | Where it goes |
|---|---|---|---|
| `work_packages` | `/projects/:id/work_packages` | `page_top` | Under the toolbar and filters, above the table |
| `work_package` | `/projects/:id/work_packages/:wp/…`, or the split view `…/details/:wp/…` | `page_top` | Full view: under the subject header, above both columns |
| | | `page_bottom` | Full view: under the attributes, in the left column |
| | | `details_panel` | Top of the right-hand panel: the split view's details pane, or the full view's tab panel |
| `boards` | `/projects/:id/boards/:board` | `page_top` | Under the toolbar, above the board columns |
| `gantt` | `/projects/:id/gantt` | `page_top` | Under the toolbar, above the table and chart |
| `calendar` | `/projects/:id/calendars/:calendar` | `page_top` | Under the toolbar, above the calendar |
| `project_overview` | `/projects/:id` | `page_top`, `page_bottom` | Above and below the overview's widget grid |
| `my_page` | `/my/page` | `page_top`, `page_bottom` | Above and below My page's widget grid |
| `time_tracking` | `/my/work` (every view) | `page_top` | Under the view switcher, above the list or calendar |
| | | `page_bottom` | After the time entries |
| `meetings` | `/projects/:id/meetings`, `/meetings` | `page_top`, `page_bottom` | Above and below the meetings list |

The four Angular list pages (work packages, boards, Gantt, calendar) fill the window
with their own scroll area, so they have no `page_bottom`: below it a component would
sit off screen. Their slot is capped at 40% of the window height and scrolls inside.
On the split view both `work_packages` and `work_package` components show.

Each slot is a CSS anchor plus a position (before, after, prepend or append), chosen
from containers that OpenProject keeps across its own redraws, not generated ids.
`details_panel` has two anchors, tried in order.

**Mounting.** The widget keeps one `AdaptiveComponentSlots` instance per page visit
and passes it the components of the current UI state, rebuilt from `/diffs/active`.
Components whose `page` matches the current path are mounted; the rest wait for their
page. A `MutationObserver` on `body` checks again (debounced to 50 ms) when the
Angular pages navigate in place (Gantt, split view, boards) or redraw the anchor, so
a component is mounted once its slot appears and mounted again if Angular replaces
it. A Turbo visit stops the previous page's instance first.

**Undo.** Undo and `remove_component` rebuild the state without the component; the
instance unmounts it and destroys its renderer handle. Nothing else is left on the page.

**A slot that isn't there.** A component whose slot doesn't appear within 15 seconds
of the page loading (the dev build's Angular pages can take that long), or whose slot
the page doesn't have, throws nothing. The chat says: *I couldn't place "<title>" on
this page: <slot> isn't showing right now. It stays saved, so it appears once that part
of the page is shown.* The reply to the request says so too, prefixed with *Saved
"<description>" (version …).*, and the later message is not repeated for it.

**E2E.** `widget/e2e/component-slots.e2e.js` places a component in every slot above,
and the T6.1 examples on their pages, in a live OpenProject; see
[component-slots-e2e.md](../docs/evaluation/component-slots-e2e.md).

## Diff store (T3.4)

Persists approved diffs as versions and exposes the history. Every endpoint
identifies the user by `session_id` (from `POST /session`), never by a
client-supplied `user_id`, so a user can only read and roll back their own history.
`project_id` is optional everywhere; when omitted it falls back to the session's
`project_id`, and if neither is set the request fails with `PROJECT_REQUIRED`.

### Storing a version

There is no write endpoint. A change is stored only by `POST /intent` or
`POST /suggestions/accept`, after it passed the gates, with
`diff_store_service.write_diff`. A diff the client writes itself is never stored.
`POST /diffs` existed until 2026-12-21 and now returns `404`.

In one transaction, `write_diff`:

1. locks the current active version of `(user_id, project_id)`, if any, and
   deactivates it;
2. inserts the new version, active, with `parent_id` set to that version
   (`null` for the first write in a project);
3. inserts the diff and an `audit_log` row with `action = "apply"`.

The version, diff and audit row are committed together or not at all. When
another write for the same user and project committed first, it raises
`DIFF_WRITE_CONFLICT` (`409`) and the client may retry.

### `GET /diffs/audit?session_id=&project_id=`

Returns the user's audit entries for the project, oldest first (ordered by
`timestamp`, then `audit_id`).

```json
{
  "entries": [
    {
      "audit_id": 1,
      "user_id": 42,
      "project_id": 10,
      "action": "apply",
      "version_id": "0d3c7a2e-6a51-4b7e-9a39-2f0b6f3f1c55",
      "timestamp": "2026-12-05T10:15:30.123456Z",
      "change": {"action": "set_column_visibility", "target": "assignedTo"}
    }
  ]
}
```

`action` is `"apply"` for a write and `"rollback"` for a rollback, where
`version_id` is the version that was rolled back. `version_id` is `null` for
actions that involve no version. `change` is the change that version made (for a
component, its whole spec), or `null` without a version. `page` is optional and chooses
the history as for `GET /diffs/active`.

### `GET /diffs/active?session_id=&project_id=&page=`

Returns the active version and every diff on its chain, from the first version
up to and including the active one. The widget replays `diffs` in order on load
to restore the user's UI. Versions newer than the active one (for example after
a rollback) are not included.

```json
{
  "version_id": "0d3c7a2e-6a51-4b7e-9a39-2f0b6f3f1c55",
  "diffs": [
    {
      "diff_id": "5e0f6c1a-2b7d-4c3e-8f9a-1d2c3b4a5e6f",
      "version_id": "9b1e1d0a-1f4c-4a63-8a4e-5f7f3c2b8d11",
      "payload": {"action": "set_column_visibility", "target": "assignedTo"},
      "created_at": "2026-12-05T10:14:02.654321Z"
    }
  ],
  "components": []
}
```

`components` (T6.5) holds the specs left after replaying `diffs`, in the order they were
added. `page` is optional and takes a spec's `page` value (anything else is a
`VALIDATION_ERROR`):

- it limits `components` to that page; without it, all of them are returned;
- `my_page` and `time_tracking` load the user's own history, whatever project the
  session has;
- on any other page without a project (such as the global meetings list), it loads the
  same history instead of failing with `PROJECT_REQUIRED`.

With no history, the response is `{"version_id": null, "diffs": [], "components": []}`.

## Rollback (T3.5)

### `POST /diffs/{version_id}/rollback`

Undoes the user's active version by making its parent the active version.
Rolling back the first version of a project leaves no active version, which is
the default (no-diff) state. Nothing is deleted: the rolled-back version and its
diff stay in the history, and the next write branches from the restored version.

Request body:

```json
{
  "session_id": "2c8d1b5c-44c0-4a8e-9b7a-7d1c6a0d3f12"
}
```

The project comes from the version, so no `project_id` is needed.

Response (`200 OK`):

```json
{
  "rolled_back_version_id": "0d3c7a2e-6a51-4b7e-9a39-2f0b6f3f1c55",
  "version_id": "9b1e1d0a-1f4c-4a63-8a4e-5f7f3c2b8d11"
}
```

`version_id` is the version that is now active, or `null` after rolling back the
first version. Call `GET /diffs/active` to get the diffs to re-apply.

In one transaction, the endpoint locks the version, deactivates it, activates
its parent (if any), and writes an `audit_log` row with `action = "rollback"` and
the rolled-back `version_id`.

Only the active version can be rolled back, so a stale undo (for example from a
second browser tab) cannot jump further back than the user expects.

Errors: `SESSION_NOT_FOUND` (`401`), `VERSION_NOT_FOUND` (`404`, also for
another user's version), `VERSION_NOT_ACTIVE` (`409`, reload the active state),
`DIFF_WRITE_CONFLICT` (`409`, another change for the same project committed
first; retry), and `VALIDATION_ERROR` (`422`, for example a malformed
`version_id`).

### Widget undo button

On a project page the widget creates its session with that page's `project_id`
(from `data-project-id` on the widget root) and shows an **Undo** button in its
header. Clicking it reads `GET /diffs/active` and, if there is an active
version, calls the rollback endpoint for it. Outside a project the button is
hidden, because diffs are stored per project. When the active chain is empty
(no `version_id`, or the last change was just undone) the button is disabled and
greyed out, with the tooltip "Nothing to undo"; an approved change enables it
again. Until the first `GET /diffs/active` answers it stays enabled.

### Moving the widget

The **Chat** launcher and the open panel can each be dragged to another place
on the screen: the launcher directly, the panel by its header (not its buttons).
A press that moves less than 4 px is still a click. Each position is kept in
`localStorage` (`aiw-position:launcher`, `aiw-position:panel`) and clamped to
the window when the page loads, the panel opens or the window is resized.

After a successful undo the widget root dispatches an `aiw:state-changed`
event with `detail.versionId` (the new active version, or `null`). The code that
applies UI changes (T3.7) listens for it and re-applies `GET /diffs/active`.

## Widget applies changes (T3.7)

While a request is in flight the send button reads "Sending…". If no reply has
come after 1 second, which in practice means the request went to the language
model or the slow path, an assistant message "Working on it…" (class
`aiw-working`) appears and is removed when the reply arrives (T5.9).

The widget turns the stored `ui_change` payloads into page changes without a
reload. It keeps the active chain (the `payload` of each diff from
`GET /diffs/active`, oldest first), folds it into one UI state, and writes that
state as CSS into a `<style id="aiw-applied-changes">` element. Because the
rules are CSS, they also apply to table rows and widgets that OpenProject
renders later.

| `action` | `target` | `value` | Effect | Page |
|---|---|---|---|---|
| `set_column_visibility` | column id (`assignedTo` maps to `assignee`) | `true` / `false` | `false` hides the column's header and cells; `true` shows it, adding it to the table if needed | work packages table |
| `toggle_visibility` | `#id` or `.class` (`#time-chart-panel` maps to the Project timeline widget) | `true` / `false` | `false` hides the element | project overview |
| `move_widget` | `project_summary`, `project_description`, `work_packages_graph`, or a widget key | `top` (also when missing), `bottom`, `before:<widget>`, `after:<widget>` | moves the widget there; moves are replayed in order | project overview |
| `set_query` | `work_packages` | query change object (see "Query changes" below) | filters, sorts or groups the table | work packages table |
| `select_view` | `work_packages` | `list`, `gantt`, `board`, `calendar` | navigates to that view with Turbo, once; not replayed on load; undo returns to the previous view (or the list) | any project page |
| `set_grouping` | `#time-chart-panel` | `day`, `week`, `month` | sets the Project timeline's time scale (see "Project timeline and grouped tables") | project overview |
| `set_date_range` | `#time-chart-panel` | a preset or `{"from", "to"}` | shows that period on the Project timeline | project overview |
| `expand_all` / `collapse_all` | `work_packages` | none | expands or collapses every group of a grouped table | work packages table |
| `composite` | `view` | a list of the changes above | applies every step in order, or none if any step can't be applied; a view switch in it opens that view, and the list picks up the query when it loads; one undo reverts it | each step's page |

The last change to the same column, element or widget wins. Targets must be
plain names (`[A-Za-z][\w-]*`) or a single `#id` / `.class`, so a stored payload
can never inject arbitrary CSS.

- **Page load:** on a project page the widget reads `GET /diffs/active` and
  applies the chain.
- **Approved request:** when `POST /intent` returns `ok` with a `ui_change`, the
  change is applied at once and the chat shows
  `Done: <capability name> (version <first 8 characters>).`, adding where it
  shows if the target is not on the current page.
- **Undo:** after a rollback the widget reads `GET /diffs/active` again and
  re-applies the new chain, so the undone change disappears.
- **Rejected or fallback requests:** the reason is shown and nothing changes.
- **Unknown actions or unsafe targets:** ignored and reported with
  `console.warn`; for a new request the chat says the change was saved but
  can't be applied yet. Since T4.5 the service no longer stores unknown actions,
  so this only happens with an unsafe target or an older stored chain.

### Query changes (T4.3)

`set_query` filters, sorts or groups the work-package table through the same
`query_props` reload as adding a column (see "Adding columns"). Its `value`:

```json
{
  "filters": [{"field": "assigneeOrGroup", "operator": "=", "values": ["me"]}],
  "remove_filters": ["dueDate"],
  "sort_by": {"field": "dueDate", "direction": "asc"},
  "group_by": "assignee"
}
```

Every key is optional, but at least one is required.

- **`filters`** replace any filter on the same field. Any filter the project's
  table has may be used, with the operators OpenProject offers for it (T6.0; before,
  a fixed list of 13 fields). Common ones:

  | Fields | Operators | Values |
  |---|---|---|
  | `status` | `o` open, `c` closed, `*` any, `=` is, `!` is not | none, or statuses |
  | `assigneeOrGroup`, `assignee`, `author`, `responsible`, `watcher` | `=`, `!`, `*`, `!*` | `me` or people |
  | `dueDate`, `startDate`, `createdAt`, `updatedAt` | `<t-` more than N days ago, `>t-` less than N days ago, `t-` N days ago, `<t+` in less than N days, `>t+` in more than N days, `t+` in N days, `t` today, `w` this week, `=d` on, `<>d` between, `>d` on or after, `<d` on or before, `*`, `!*` | a number of days, or dates `YYYY-MM-DD` |
  | `type`, `priority`, `targetVersion`, `category`, `project` | `=`, `!` (some also `*`, `!*`) | listed values |
  | `subject`, `description`, `comment` | `~` contains, `!~` does not contain | text |
  | `customFieldN` | depends on the field's format | as above |

  The full list for an instance is `data/option_catalogue.json`. Values may be
  names (`"In progress"`, `"Bug"`, `"Ayesha"`) or ids; the option gate stores ids.
  Each field may appear once per change.

- **`remove_filters`** drops the filters on those fields.
- **`sort_by`** replaces the sort; `direction` is `asc` or `desc`.
- **`group_by`** replaces the grouping; `null` removes it.

Filters only narrow what the user can already see, and nothing is saved in
OpenProject: the change lives in the diff store, per user, and Undo rebuilds the
query without it. The slow path can adapt a `set_query` value with any option the
catalogue lists (T6.0), and a composite view can combine query capabilities (for
example my work packages + overdue + sort by due date).

### Option catalogue (T6.0)

[`app/services/option_catalogue.py`](app/services/option_catalogue.py) holds every
option the project's work-package table offers, as OpenProject lists it:

- **Live:** one `POST /api/v3/queries/form` with the project gives every filter with
  its operators and the value type each operator takes, every column, sort and
  grouping. Each value list it links to (statuses, types, priorities, versions,
  categories, people, roles, …) is one `GET`, all at the same time. The service
  account reads them.
- **Cache:** per project, for 10 minutes. `POST /session` starts the read, so a
  request seldom waits for it; an expired catalogue is still used while a new one
  is read. Measured on the dev instance: about 3 s for the first read of a project
  after the service starts, 0 ms after.
- **Snapshot:** when OpenProject cannot be read, `data/option_catalogue.json` is
  used, and the read is retried after a minute. It holds the options of every
  project on the dev instance, and only the value lists that name no person and
  are the same everywhere (statuses, types, priorities, roles, project phases,
  custom field options).

**Option gate.** Before a change is stored (`POST /intent`), every
`set_query` value and `set_column_visibility` target goes through the catalogue:

- field, sort and grouping names resolve by id, alias (`version` → `targetVersions`)
  or label (`Finish date` → `dueDate`);
- the operator must be one that filter offers, and the values must fit the type it
  takes: none, numbers, dates, `true`/`false`, text, or listed values;
- a listed value matches its id or its name, ignoring case and punctuation, and a
  plural matches its singular (`bugs` → `Bug`); for people, `me` and a unique name
  or first name. Several matches ask which one.

A change that fails is not stored and the reply says why: *There is no status called
"Doing" here. Pick one of: …* (people are never listed). It is logged as
`option_rejected`. Column targets the widget maps itself (`assignedTo`) are kept.

**New options.** The service logs `option_catalogue_drift` with every filter,
operator, column, sort, grouping or listed value (except custom fields) that a live
catalogue has and the snapshot lacks. To take them in:

```bash
.venv/bin/python scripts/option_catalogue.py check    # lists them; exit 1 if any
.venv/bin/python scripts/option_catalogue.py export   # rewrites the snapshot
.venv/bin/python scripts/generate_query_capabilities.py
.venv/bin/python scripts/build_index.py
```

`tests/test_option_catalogue.py` (and `tests/test_page_options.py` for the calendar,
boards and My Page) fails when the snapshot has an operator the schema,
the widget or the service does not accept, a field the schema cannot name, a manifest
query or column change the catalogue refuses, or a status, type, priority or grouping
without a fast-path entry.

### Calendar, boards and My Page (T7.3)

The calendar and boards read the same work-package filters as the table, so they use
the same catalogue and option gate. My Page is described by its own grid form.

| Page | Read from OpenProject | What the assistant can change | Applied by the widget through |
|---|---|---|---|
| Calendar | the query form (filters), as for the table | filters; month or week view | `query_props` (same format as the list) and `cview` in the calendar's URL |
| Boards | the query form (filters), as for the table | filters | `query_props` as API v3 filters, `[{"type": {"operator": "=", "values": ["1"]}}]` |
| My Page | `POST /api/v3/grids/form` with scope `/my/page`: the widgets the user may add | nothing yet | not applied |

Change kinds:

```json
{"action": "set_query", "target": "calendar", "value": {"filters": [...], "remove_filters": [...]}}
{"action": "set_query", "target": "board", "value": {"filters": [...]}}
{"action": "set_calendar_view", "target": "calendar", "value": "month" | "week"}
```

- `set_query` with target `calendar` or `board` takes `filters` and `remove_filters`
  only. The schema refuses `sort_by` and `group_by`, and the option gate says why:
  *The calendar can only be filtered; sorting, grouping and columns are set on the
  work-package table.*
- Like the table's, the changes are stored per project, so a calendar filter applies to
  every saved calendar of the project and a board filter to every board. They are
  personal: the widget writes them to the URL and never saves the calendar or board.
- The widget keeps the dates the calendar adds to `query_props` (`datesInterval`,
  `cdate`), so a filter never moves the calendar to another month. A board's filters
  start from the URL, else from the board's own filters (`GET /api/v3/grids/{id}`).
  Undo rebuilds both from the saved calendar or board.
- `CALENDAR_VIEWS` (`month` → `dayGridMonth`, `week` → `dayGridWeek`) is not in the
  API; a test compares it with the calendar's toolbar in
  `wp-calendar.component.ts`, the widget and the schema.

Fast path: `scripts/generate_query_capabilities.py` adds, for the calendar and for
boards, "assigned to me" and one entry per type, plus both calendar views (22
entries; ids start with `calendar_` or `board_`). They need `view_calendar` or
`show_board_views` as well as `view_work_packages`. Every example names its page
("only bugs on the board"), so a request that names no page still goes to the table.

**Not covered yet:**

- **My Page.** Its widgets are read and kept in the snapshot (`my_page_widgets`), and
  a new widget is reported as drift, but the assistant cannot add, remove or move one:
  no change kind exists for it. Since T6.5 changes to My Page can be stored. A test
  fails once a My Page action exists, as a reminder to cover every widget in the
  snapshot.
- **Opening a named board or calendar** ("open the Kanban board"). Board and calendar
  names are per project; a static fast-path entry would open the wrong one, so this
  needs its own slow-path step.
- **Board columns and board types.** Adding a column or creating a board changes the
  project's shared board (`manage_board_views`), which is outside "personal only".

### Project timeline and grouped tables (T5.1)

Like every other change, these come only from the diff store, per user, and are
replayed from `GET /diffs/active` on each page load. Nothing is written to
OpenProject's saved queries or widget settings.

- **Time scale and date range:** the widget sets `data-time-scale`,
  `data-date-from` and `data-date-to` on the `opce-project-timeline-graph`
  element. The component (`project-timeline-graph.component.ts`) watches them:
  a scale fixes the axis to days, weeks or months, and a range sets the visible
  window. With a scale but no range it shows about 4 weeks (day), 6 months (week)
  or 2 years (month) around today. A preset is turned into dates on each load, so
  `last_30_days` always ends today. When no change sets them any more, the
  attributes are removed and the timeline goes back to its automatic scale and
  first window.
- **Expand and collapse:** the widget clicks the expander of every group header
  that is in the wrong state. OpenProject rebuilds a header row on every toggle, so
  the rows are looked up again before each click. If the table is not rendered
  yet, it waits for it (up to 30 seconds). Only a change in the wanted state folds
  the groups, so groups the user opens or closes by hand stay that way when another
  change is applied.
- **Undo:** the chain is rebuilt without the undone change, so the previous
  grouping or range comes back, or the default. When the last expand or collapse
  is undone, every group is expanded again, as OpenProject shows them by default.

### Chart time scale and period (T5.7)

The manifest has one capability per time scale (`time_chart_group_by_day`,
`_week`, `_month`) and one date-range capability, stored with `last_30_days`.
`chart_values` reads the scale or period from the request text, so it also works
when the model is skipped, and puts it in the change's `value`. Only the value
changes, never the action or target, so the gates' decision still holds.

| Request | Stored `value` |
|---|---|
| "weekly", "by week", "per week" (also day and month) | `week` |
| "by week instead of month" | `week` (the scale after "instead of" / "rather than" is ignored) |
| "last week", "past 7 days" | `last_7_days` |
| "last two weeks", "past fortnight", "last 14 days" | `last_14_days` |
| "past month", "last 30 days" | `last_30_days` |
| "last month", "last quarter" | `last_month`, `last_quarter` (calendar periods) |
| "past three months", "past quarter" | `last_90_days` |
| "this week/month/quarter/year" | `this_week`, … |
| "next 30 days", "coming month" | `next_30_days` |
| "from 2026-01-01 to 2026-02-15" | `{"from": "2026-01-01", "to": "2026-02-15"}` |

A period with no preset ("last 3 weeks", "last year") keeps the stored default, as
does a request that names none. When the text names none, the model's
`destination` is used if it is a scale or preset (they are in its
`destinations`). Every step of a composite is filled the same way, so "the last two
weeks, day by day" stores `last_14_days` and `day`. A value the diff schema rejects
leaves the change as it was.

A scale or period changes nothing visible while the chart is hidden (an earlier
`toggle_visibility` of `#time-chart-panel` to `false`) or has nothing to draw
(the project has no phases, milestones or sprints). The widget still stores and
applies it, and the reply adds why it can't be seen: *The work chart is hidden,
so say "show the work over time chart" to see it.* or *The work chart has
nothing to show yet: …*

### Widget positions (T4.2)

The position of a move is stored as its `value`. The diff schema only accepts
`top`, `bottom`, `before:<widget>` or `after:<widget>` for `move_widget`.

- **Where it comes from:** `widget_placement` reads it from the request text
  ("to the bottom", "at the end", "first", "below the news widget", "above the
  description"), so it also works when the model is skipped. When the text names
  none, the model's `destination` is used if it is one of these positions (they
  are listed in its `destinations`); otherwise the widget goes to the top. A
  request for "somewhere else", "elsewhere" or "out of the way" gets a question
  instead (*Where should the project summary widget go? …*), with `intent.action`
  `clarify`, and nothing is stored (T5.8).
- **Which widget moves:** the widget named before "above"/"below" is the one
  that moves, even if retrieval matched the other one ("move news below members"
  moves News).
- **Areas the overview does not have:** "sidebar", "side panel", "right column"
  and the like (or the model's `sidebar` / `secondary_panel`) return `fallback`
  with a message naming where widgets can go. Nothing is stored. A user without
  `manage_dashboards` still gets the permission rejection first.
- **Widget:** it starts from the overview's default order, applies every move in
  turn, and gives each box a CSS `order`. Boxes it does not know (project
  attributes) keep their place after the known ones.

### Adding columns (T4.1)

CSS can only hide what the table already shows. A column that is shown
(`value: true`) but is not in the table is added through the work-package
query instead: the list reads its query from the `query_props` URL parameter
(columns `c`, filters `f`, sort `t`, group `g`, …), so the widget reloads the
list with a `query_props` that includes the column. Nothing is saved in
OpenProject; the change still lives only in the diff store, per user.

- **Base query:** the user's current query, read with their browser session
  from `GET /api/v3/projects/{id}/queries/default`, or
  `GET /api/v3/queries/{query_id}` when a saved query is open.
- **Allowed columns:** only columns listed in the query form,
  `POST /api/v3/queries/form` with the project link
  (`_embedded.schema.columns._links.allowedValues`), are added, so a column the
  user may not see, or one from a disabled module, is never added. The chat then
  says the column isn't available in this project. The plain query schema
  (`GET /api/v3/projects/{id}/queries/schema`) does not list allowed values. If
  the form cannot be read, no column is added.
- **Page load:** on `/projects/{id}/work_packages` without `query_props`, the
  widget reloads the list once (Turbo, replacing the history entry) if the
  stored changes add a column. A `query_props` already in the URL is kept, so
  the user's own changes to the table are not overwritten.
- **New change:** the column is added to the query in the URL (or the base
  query) and the list reloads. On another page the chat says where it will
  show, and it is added the next time the list opens.
- **Undo:** the query is rebuilt from the base query and the remaining
  changes, or the list reloads without `query_props` when nothing is left.
- The same reload is not repeated within 10 seconds, so a page that drops
  `query_props` cannot cause a reload loop.

## Implicit signals (T4.7 spike, T5.2)

The widget notices that a user keeps changing the work-package table the same
way by hand and offers to make that change for them. It never applies anything
itself: the user has to accept the suggestion, and that request goes through
the same gates as a chat request. Decision and limits:
`docs/spikes/spike-T4.7-implicit-signals.md`.

### `POST /suggestions/accept`

```json
{
  "session_id": "...",
  "project_id": 10,
  "signal": {
    "type": "filter_applied",
    "field": "assigneeOrGroup",
    "operator": "=",
    "values": ["me"],
    "occurrences": 3,
    "visits": 5
  }
}
```

`project_id` is optional (the session's project is used); without either the
answer is `422 PROJECT_REQUIRED`. Every signal has `occurrences` and `visits`
(both 1–1000, `occurrences` ≤ `visits`) and one of these shapes. No other field
is allowed, and none can carry a change. Anything else is `422 VALIDATION_ERROR`.

| `type` | Fields | Capability (from the manifest) |
|---|---|---|
| `column_hidden` | `column` | `set_column_visibility` of that column with `value: false` (`column_hide_*`) |
| `column_shown` | `column` | the same with `value: true` (`column_toggle_*`, `column_show_*`) |
| `filter_applied` | `field`, `operator`, `values` (0–5) | the `set_query` capability whose only filter is exactly this one |
| `sort_applied` | `field`, `direction` (`asc`/`desc`) | the `set_query` capability with exactly this `sort_by` |
| `group_applied` | `group_by` (`null` = no grouping) | the `set_query` capability with exactly this `group_by` |

Names (`column`, `field`, `group_by`) must match `^[A-Za-z][\w-]*$`, operators
are the widget's `QUERY_OPERATORS` and values match `^[\w-]{1,20}$`. OpenProject's
`assignee` column maps to the manifest's `assignedTo`.

- **No capability:** returns `fallback` with `"I can't make that change for
  you."`, intent action `unsupported`, and no permission lookup. `set_query`
  capabilities with more than one filter (`query_filter_overdue`) or that remove
  filters cannot be reached from a signal.
- **Intent:** built like a fast-path match (`intent_for_capability`), with
  `confidence` = `occurrences / visits`.
- **Gates:** `route_proposal` runs schema, safety and permission gates and checks
  that the widget can apply the change. A rejection returns `rejected` with the
  usual message and stores nothing.
- **Response:** the same body as `POST /intent`, so the widget handles it the
  same way. An approved change is stored as one version and Undo reverts it.
- **Log:** `implicit_suggestion_accepted` with `channel: "implicit"`, the signal
  type, capability, confidence and status.

### `POST /suggestions/component` (T7.2)

Proposes a component for a table view the user keeps setting up by hand.

```json
{
  "session_id": "...",
  "project_id": 10,
  "signal": {
    "type": "view_repeated",
    "filters": [
      {"field": "assignee", "operator": "=", "values": ["me"]},
      {"field": "dueDate", "operator": "<t-", "values": ["0"]}
    ],
    "sort": null,
    "group_by": null,
    "columns_added": [],
    "occurrences": 3,
    "visits": 4
  }
}
```

- **`signal`:** `occurrences` and `visits` are different **days** here; at least 3 days
  (`MIN_VIEW_DAYS`) and two parts. Names are `/api/v3` names, and a value may only have
  letters, digits, `_` and `-`. Anything else is `422 VALIDATION_ERROR`.
- **What the view decides:** source, scope (`current_project`), filters, sort, grouping and
  added columns are set by the service, whatever the model answers. The component goes on
  the work-package page and offers no edits.
- **What the model decides:** the title, the other fields, and the block: `table`, `list`
  or `card`, or with a grouping `board` or `chart` (only `board` if columns were added).
  Filter values reach it by name, except people, who are "a chosen person".
- **Gates:** the view must pass the schema, permission and option gates before the model is
  called, and the finished spec passes them all again, as in T6.2.
- **Answer:** the same body as `POST /intent`: `proposed` with a `proposal_id` for
  `POST /components/accept`, or `fallback` when any gate refused it. Nothing is stored.
- **Once per session:** later calls in the same session are `fallback` without a model
  call. A busy model doesn't use up the suggestion.
- **Log:** `component_suggested` with `channel: "implicit"`, confidence and status.

`POST /suggestions/events` takes this signal too and counts it as `view_repeated`, with no
capability. `POST /suggestions/accept` refuses it.

### `POST /suggestions/events` (T5.5)

Counts what users do with suggestions, so their usefulness can be measured.

```json
{
  "session_id": "...",
  "signal": {"type": "column_hidden", "column": "author", "occurrences": 3, "visits": 5},
  "outcome": "shown"
}
```

- **`outcome`:** `shown` (the card appeared), `accepted` (its accept button was
  pressed, whatever the gates then decide), `not_now`, or `stopped` (**Stop
  suggestions** on the card, or switching suggestions off while a card is open).
- **`signal`:** validated like `POST /suggestions/accept`. It is only used to
  find the capability. No other field is allowed; anything else is
  `422 VALIDATION_ERROR`, and an unknown session is `401 SESSION_NOT_FOUND`.
- **Answer:** `204`, no body.
- **Stored:** one row per capability, signal type and outcome in
  `suggestion_event_counts` (`capability_id`, `signal_type`, `outcome`, `count`).
  Each event adds one to `count`. `capability_id` is `""` when the signal matches
  no capability. Nothing else is stored: no user, session, project, page, URL,
  work package, column, field or value, and no time.
- **Log:** `suggestion_event_recorded` with the signal type, capability and
  outcome.
- **Report:** `python -m scripts.report_suggestion_metrics` prints the acceptance
  rate per signal type (see `docs/evaluation/README.md`).

### Widget

- **Where:** only on `/projects/{id}/work_packages` with `query_props` in the URL,
  for a signed user (`data-user-assertion`), unless the root has
  `data-implicit-signals="off"`.
- **Signals:** `query_props` compared with the user's saved or default query.
  The URL is checked on load and every 2 seconds.
  - a saved column missing from `c` → `column_hidden`; a column in `c` the saved
    query lacks → `column_shown`;
  - a filter in `f` the saved query lacks → `filter_applied`;
  - a first sort criterion in `t` other than the saved one → `sort_applied`;
  - a `g` other than the saved one → `group_applied`.

  A part of `query_props` missing from the URL says nothing. A change the
  assistant applies (from `/diffs/active`) is never counted as the user's.
  Filters, sorts and groupings are only recorded when they are in the widget's
  `QUERY_SIGNAL_LABELS`, which lists exactly the ones a `set_query` capability
  applies (`test_suggestions.py` checks both directions).
- **Stored:** in `localStorage` under `aiw-signals:<user_id>:<project_id>`:
  `visits` (times of up to 20 visits in the last 30 days), `seen` (signal key →
  the visits it was seen in, for example `column_hidden:author` or
  `filter:assigneeOrGroup:=:me`) and `snoozed` (signal key → until). Counts
  stored by the T4.7 prototype under `hidden` are read as `column_hidden`.
  These counts never leave the browser. When a suggestion is shown or answered,
  the widget sends `POST /suggestions/events` with that one signal, in the
  background; a failure is ignored. Accepting sends `POST /suggestions/accept`.
- **Rule:** a signal seen in at least 3 of the last 5 visits (and at least 60%
  of them), not snoozed and not already applied by the assistant. One suggestion
  at a time, shown in the chat panel; the launcher gets a dot. The accept button
  is **Hide it** or **Show it** for columns and **Yes, every time** otherwise.
- **Whole views (T7.2):** a view is every filter in the URL plus the sort, grouping and
  columns the user changed. It is noted when the user changed at least two parts, as one
  entry per visit under `views` (the visit with its fullest view), kept 30 days and never
  sent until the user accepts. A view with a word search in it is not noted. The same view
  on 3 different days is offered before any single change, at most once per browser session
  (`aiw-view-offered:<user_id>` in `sessionStorage`). The widget then calls
  `POST /suggestions/component` and shows the proposal as a live preview (T7.9, below);
  a view that is not shown asks no model.
- **Not now:** snoozes that signal for 7 days. **Stop suggestions:** deletes the
  user's signals for every project and sets `aiw-signals-off:<user_id>`.

### Settings (T5.3)

- **Administrator:** Administration → Plugins → Adaptive intent widget →
  **Suggest changes users repeat** (`Setting.plugin_openproject_adaptive_intent_widget`,
  key `implicit_signals`, on by default). Off renders `data-implicit-signals="off"`
  on the widget root: the widget records nothing, deletes the counts it kept for
  the signed user in that browser, and shows neither the settings nor the welcome
  line.
- **User:** when suggestions are available (signed user, not turned off by the
  administrator), the Assistant page's side column (T7.11) shows **Suggest changes
  I repeat** and **Delete what you noted**, and the welcome message ends with "I also
  notice changes you repeat on the work-package list and may suggest keeping
  them. You can turn that off on the Assistant page."
  - Switching off does what **Stop suggestions** does. Switching on removes
    `aiw-signals-off:<user_id>` and starts counting on the current page.
  - **Delete what you noted** deletes the user's counts for every project in this
    browser and closes an open suggestion; suggestions stay on.

## Conversations (T7.11)

The service keeps each signed user's conversations with the assistant, so they can be
found again from another tab, project or device. All endpoints take a `session_id`
(query for `GET` and `DELETE`, body otherwise) and act only on the session user's own
conversations: another user's conversation answers `404 CONVERSATION_NOT_FOUND`, the
same as one that does not exist. Text is never logged.

| Endpoint | Body or query | Answer |
|---|---|---|
| `GET /conversations` | `session_id` | `200 {"conversations": [summary…]}`, newest first, at most 200 |
| `POST /conversations` | `session_id`, `project_id` (optional), `page_path` (starts with `/`) | `201` summary |
| `GET /conversations/{id}` | `session_id` | `200` summary with `messages` (oldest first) |
| `POST /conversations/{id}/messages` | `session_id`, `sender` (`user`/`assistant`), `text` (≤ 4000), `change` (optional `{name, version_id}`) | `201` message |
| `PATCH /conversations/{id}` | `session_id`, `title` (≤ 120) | `200` summary |
| `DELETE /conversations/{id}` | `session_id` | `204`; its messages are deleted with it |
| `DELETE /conversations` | `session_id` | `204`; every conversation of the user |

- **Summary:** `conversation_id`, `title`, `project_id`, `page_path`, `created_at`,
  `updated_at`. The title is the first user message (one line, ≤ 120 characters) until
  the user renames it. Each message moves `updated_at`.
- **Limits:** a conversation takes 500 messages, then answers `409 CONVERSATION_FULL`.
  `change` holds only the change's name and version id, never page data; anything else
  in it is a `422`.
- **Retention:** a conversation not used for 90 days is deleted with its messages, for
  every user, whenever a list is read.
- **Tables:** `conversations` and `conversation_messages` (migration
  `0005_conversations`); messages reference their conversation with `ON DELETE CASCADE`.

### Widget

- **Writing:** for a signed user, every message the chat keeps (not passing notes such
  as "Working on it…") is also written to the service, one after the other. The first
  one creates the conversation with the page's project and URL path. An applied change
  carries `change: {name, version_id}`. If the conversation was deleted meanwhile (`404`),
  the message starts a new one.
- **Restoring:** on load the tab's copy (`sessionStorage`, as before) shows at once; the
  widget then lists the user's conversations and, if the newest one in the same project
  was used in the last 30 minutes, reads it and shows it instead, replacing the tab's
  copy. Otherwise the panel starts empty. If the service can't be reached the tab's copy
  stays and is still written, so the chat works as before T7.11.
- **New conversation:** the header's **New conversation** button, or a message sent more
  than 30 minutes after the last one, clears the panel; the next message starts a new
  conversation.
- **Signed-out users** keep their chat in the tab only.

### Assistant page

- **Route:** `/my/assistant` (`AdaptiveIntentWidget::AssistantController#show`), for
  logged-in users; `404` in the baseline study build. The top bar has an **Assistant**
  button for logged-in users whenever the widget is shown. On this page the widget's bar
  is hidden (`data-full-view` on its root) and its suggestion settings move into the
  page's side column (`#aiw-assistant-settings`).
- **List:** every conversation, grouped **Today**, **This week** (the last 7 days) and
  **Older**, each with its project name (from `/api/v3/projects/{id}`) and page. The
  newest opens, or the one named by `?conversation=<id>`.
- **Conversation:** its messages, applied changes as cards, **Go to page** (its
  `page_path`), **Rename** and **Delete** (after a confirmation). **Delete all
  conversations** is under the list.
- **Continuing:** the composer creates a session for the conversation's project and sends
  `POST /intent` with the conversation's page, so an approved change is stored for that
  page and shows when the user opens it. A new component is not stored here; the reply
  says to open the page to preview and add it. Both messages are written to the
  conversation.
- **Side column:** the changes active on the conversation's page (`GET /diffs/active`,
  with `page` for My page and time tracking), and the suggestion settings.

What is stored and for how long is summarised in `docs/assistant-stored-data.md`.
