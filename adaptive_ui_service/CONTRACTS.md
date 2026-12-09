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

The other entries (chart grouping and date range, expanding hierarchies, managing
widgets, modules, custom fields and versions) use actions the widget cannot apply
yet. They are stored, and the widget replies that it cannot apply that kind of change.
Anything outside the manifest goes to the slow path.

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
   The object requires non-empty `action` and `target` strings, permits optional
   `value` and positive `project_id` fields, and rejects additional properties.
2. **Gate 2 — Safety classification:** `classify_safety` rejects destructive
   actions (`delete`, `delete_all`, `destroy`, `remove`, `bulk_delete`), unknown
   action types, and `bulk_update` actions without a project scope or targeting
   a project outside the user's scope.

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
  "project_id": 10
}
```

`project_id` is optional; when omitted, the endpoint falls back to the session's
`project_id` or the user's first OpenProject project membership.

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
`diff_store_service.write_diff` (the same transaction as `POST /diffs`: a new
active version, its diff and an `apply` audit row), scoped to the session's
`user_id` and the project whose permissions were checked. The response then
carries:

| Field | Type | Description |
|---|---|---|
| `version_id` | UUID or `null` | The new active version; `null` unless `status` is `ok` |
| `ui_change` | object or `null` | The diff the widget applies; `null` unless `status` is `ok` |

`fallback` and `rejected` responses store nothing. If storing fails, the request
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
     `FAST_PATH_SKIP_LLM=false` turns this off.
  3. Otherwise the model normalizes the request. Its `target_capability_id` is
     used when it is among the top `FAST_PATH_AGREEMENT_TOP_K` (3) candidates
     with a score of at least `FAST_PATH_AGREEMENT_MIN_SCORE` (0.5); if not, a
     top match at or above the threshold is used.
  4. If that finds nothing, the slow path runs (see below), unless the model asked a
     clarifying question.
- `fallback`: nothing matched and the slow path found nothing either, so `message`
  is `"I couldn't understand that request. Try rephrasing."`, or the model asked a
  clarifying question, which is the `message`. With `SLOW_PATH_ENABLED=false`, a
  fast-path miss returns `"slow path not available yet"`. `capability` is `null`.
- `rejected`: governance rejected the proposal (every candidate failed gate 1 or 2,
  or the confident match or a slow-path proposal failed a gate); `capability` is
  `null`, the forbidden capability is never exposed, and nothing is stored.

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

An invalid tool call is sent back to the model with the reason. The loop ends after
`SLOW_PATH_MAX_RETRIES` (default `3`) retries, `SLOW_PATH_MAX_TURNS` (default `6`)
model calls, a reply without a tool call, or no provider answering; then the response
is the standard `fallback`. A proposal goes through all three governance gates like a
fast-path match, so it can be `rejected`, and the response has the same structure as a
fast-path response. The model calls use the provider fallback described under
normalization. A request for several changes gets a third tool, `compose_view`;
see "Composite views (T4.4)".

Stage errors flow through the global error handler: `SESSION_NOT_FOUND` (`401`),
`OPENPROJECT_AUTH_ERROR` (`401`), `VALIDATION_ERROR` / `INTENT_VALIDATION_ERROR` (`422`),
`PROJECT_REQUIRED` (`422`, an approved change but no project to store it in),
`OPENPROJECT_API_ERROR` / `NORMALIZATION_ERROR` (`502`), `DIFF_WRITE_CONFLICT`
(`409`, another change for the same project was stored at the same time; retry),
and `INTERNAL_ERROR` (`500`).
Per-stage latencies (`session_ms`, `normalize_ms`, `governance_ms`,
`composite_check_ms`, `permissions_ms`, `route_ms`, `slow_path_ms`, `store_ms`,
`total_ms`), `several_changes`, `composite_steps` and the stored `version_id`
are logged via `loguru`.

## Diff store (T3.4)

Persists approved diffs as versions and exposes the history. Every endpoint
identifies the user by `session_id` (from `POST /session`), never by a
client-supplied `user_id`, so a user can only read and write their own history.
`project_id` is optional everywhere; when omitted it falls back to the session's
`project_id`, and if neither is set the request fails with `PROJECT_REQUIRED`.

### `POST /diffs`

Stores an approved diff as a new version of the user's history in the project.
Before writing, the diff runs through governance gates 1 (schema) and 2 (safety)
again; the permission gate (3) is the responsibility of `POST /intent`, which
produced the approved diff.

Request body:

```json
{
  "session_id": "2c8d1b5c-44c0-4a8e-9b7a-7d1c6a0d3f12",
  "project_id": 10,
  "diff": {"action": "set_column_visibility", "target": "assignedTo"}
}
```

Response (`201 Created`):

```json
{
  "version_id": "0d3c7a2e-6a51-4b7e-9a39-2f0b6f3f1c55",
  "parent_id": "9b1e1d0a-1f4c-4a63-8a4e-5f7f3c2b8d11"
}
```

In one transaction, the endpoint:

1. locks the current active version of `(user_id, project_id)`, if any, and
   deactivates it;
2. inserts the new version, active, with `parent_id` set to that version
   (`null` for the first write in a project);
3. inserts the diff and an `audit_log` row with `action = "apply"`.

The version, diff and audit row are committed together or not at all.

Errors: `SESSION_NOT_FOUND` (`401`), `PROJECT_REQUIRED` (`422`),
`DIFF_REJECTED` (`422`, message `"Proposed action rejected: <reason>"`, nothing
stored), `VALIDATION_ERROR` (`422`), and `DIFF_WRITE_CONFLICT` (`409`) when
another write for the same user and project committed first; the client may
retry.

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
      "timestamp": "2026-12-05T10:15:30.123456Z"
    }
  ]
}
```

`action` is `"apply"` for a write and `"rollback"` for a rollback, where
`version_id` is the version that was rolled back. `version_id` is `null` for
actions that involve no version.

### `GET /diffs/active?session_id=&project_id=`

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
  ]
}
```

With no history, the response is `{"version_id": null, "diffs": []}`.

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
hidden, because diffs are stored per project.

After a successful undo the widget root dispatches an `aiw:state-changed`
event with `detail.versionId` (the new active version, or `null`). The code that
applies UI changes (T3.7) listens for it and re-applies `GET /diffs/active`.

## Widget applies changes (T3.7)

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
  can't be applied yet.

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

- **`filters`** replace any filter on the same field. The diff schema allows only
  these fields and operators, so the schema gate rejects anything else:

  | Fields | Operators | Values |
  |---|---|---|
  | `status` | `o` open, `c` closed, `*` any | none |
  | `assigneeOrGroup`, `assignee`, `author`, `responsible` | `=`, `!`, `*`, `!*` | `me` or user ids |
  | `dueDate`, `startDate`, `createdAt`, `updatedAt` | `<t-` more than N days ago, `>t-` less than N days ago, `<t+` in less than N days, `>t+` in more than N days, `t` today, `w` this week, `*`, `!*` | at most one number of days |
  | `type`, `priority`, `version`, `category` | `=`, `!`, `*`, `!*` | ids |

- **`remove_filters`** drops the filters on those fields.
- **`sort_by`** replaces the sort; `direction` is `asc` or `desc`.
- **`group_by`** replaces the grouping; `null` removes it.

Filters only narrow what the user can already see, and nothing is saved in
OpenProject: the change lives in the diff store, per user, and Undo rebuilds the
query without it. `synthesize_component` cannot adapt `set_query`, because it
only accepts plain values; a `compose_view` step can (see "Composite views").

### Widget positions (T4.2)

The position of a move is stored as its `value`. The diff schema only accepts
`top`, `bottom`, `before:<widget>` or `after:<widget>` for `move_widget`.

- **Where it comes from:** `widget_placement` reads it from the request text
  ("to the bottom", "at the end", "first", "below the news widget", "above the
  description"), so it also works when the model is skipped. When the text names
  none, the model's `destination` is used if it is one of these positions (they
  are listed in its `destinations`); otherwise the widget goes to the top.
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

## Composite views (T4.4)

A request that asks for several changes at once ("show my open work packages
sorted by due date with the priority column") is built by the slow path as one
**composite** change and stored as one diff in one version.

### Composite diff

```json
{
  "action": "composite",
  "target": "view",
  "steps": [
    {"action": "set_query", "target": "work_packages", "value": {"filters": [{"field": "assigneeOrGroup", "operator": "=", "values": ["me"]}]}},
    {"action": "set_query", "target": "work_packages", "value": {"sort_by": {"field": "dueDate", "direction": "asc"}}},
    {"action": "set_column_visibility", "target": "priority", "value": true}
  ]
}
```

- **Schema:** `steps` holds 2 to 8 steps, and each step must be a valid diff on
  its own. A step cannot be another composite. A composite has no `value` or
  `project_id` of its own, and only a composite may have `steps`.
- **Safety:** each step is classified in turn. The first unsafe step rejects the
  whole composite, with a reason such as `Step 2: …`.
- **Permissions:** the composite's `required_permissions` is the union of every
  step's, so if the user lacks the permission for one step, nothing is applied.
- **One version:** the composite is one diff, so one Undo
  (`POST /diffs/{version_id}/rollback`) reverts every step. Steps are never
  stored as separate diffs, because diffs in one version have no reliable order.

### Detecting a request for several changes

`composite_requests.looks_composite(text, retrieve)` runs after the governance
screen and before the fast path, and only when the slow path is enabled. It
splits the text into clauses at `,` `;` `:`, "and", "then", "plus", "with",
"also", and before "sorted by" / "grouped by" / "order by". It then retrieves
each clause of at least 2 words. The request counts as several changes when:

- 2 or more clauses match **different** composable changes with a score of at
  least `0.55` (two `set_query` matches count as different when their values
  differ), or
- the text names a custom view: "a view for/of/with …", or "<word> mode / view /
  layout" where the word is not a built-in view or a filler word ("planning
  mode" counts; "board view" and "the overview layout" do not).

When it does, the fast path and the normalize call are skipped and the request
goes straight to the slow path, which is told that the user asks for several
changes. On the 60-case corpus the check flags none of the single-change cases.

### `compose_view` tool

The slow path gets a third tool:

- `compose_view(name, steps)`: each step is
  `{base_capability_id, target?, value?, name?}`. A step with no `target` or
  `value` uses the base capability as it is; a step that changes them needs a
  `name`. Each base must have been read with `get_manifest_entry` first.
- Only capabilities whose action the widget can apply can be steps
  (`COMPOSABLE_ACTIONS`: `set_column_visibility`, `set_query`, `select_view`,
  `toggle_visibility`, `move_widget`); the model sees them marked `can_compose`.
- A repeated step, an unknown or non-composable base, or more than 8 steps is
  sent back to the model with the reason, like any invalid tool call.
- The result is a capability with id `composite_<name>`, category `composite`,
  and a `description` that lists the step names. It then goes through the three
  gates like any other proposal.

### Response and widget

The response has the usual structure. Its `capability.ui_change` is the
composite diff, and the widget's reply adds `Changed: <step names>.` so the user
sees what was changed.

The widget first applies every step to a blank state. If any step cannot be
applied, the whole composite is refused and nothing changes on the page.
Otherwise it applies the column, query, widget and visibility steps together,
with one `query_props` reload at most. A `select_view` step navigates to that
view, and the new page replays the rest. A column that is not available in the
project is named in the reply. Undo removes the whole composite, and navigates
back if one of its steps switched view.

### Logged fields

The `/intent` log line adds `several_changes` (the check's result),
`composite_steps` (the number of steps in the routed change, `0` if it is not a
composite) and `composite_check_ms` (the time the check took).
