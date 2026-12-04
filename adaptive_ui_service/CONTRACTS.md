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

Resolves the current OpenProject user via `GET /api/v3/users/me` using `OpenProjectClient`
(or an optional `Authorization: Bearer <token>` header override), creates an in-memory
session, and returns HTTP `201`:

Request body (optional):

```json
{
  "project_id": 10
}
```

Response (`201 Created`):

```json
{
  "session_id": "2c8d1b5c-44c0-4a8e-9b7a-7d1c6a0d3f12",
  "user_id": 42
}
```

## Intent Pipeline (`POST /intent`) (T2.6)

Runs: `session lookup -> normalize -> candidate retrieval -> schema gate -> safety gate -> permissions -> fast-path decision -> RBAC gate -> response`.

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
  "message": "Hide the Assignee column"
}
```

Status values:

- `ok`: fast-path `hit`; `capability` is populated with the matched manifest entry.
- `fallback`: either normalization returned a low-confidence/unresolvable fallback
  (`"I couldn't understand that request. Try rephrasing."`) or fast-path returned
  `low_confidence` (`"slow path not available yet"`); `capability` is `null`.
- `rejected`: governance rejected the proposal (every candidate failed gate 1 or 2,
  or the confident match failed gate 3); `capability` is `null`, the forbidden
  capability is never exposed, and nothing is stored.

Stage errors flow through the global error handler: `SESSION_NOT_FOUND` (`401`),
`OPENPROJECT_AUTH_ERROR` (`401`), `VALIDATION_ERROR` / `INTENT_VALIDATION_ERROR` (`422`),
`OPENPROJECT_API_ERROR` / `NORMALIZATION_ERROR` (`502`), and `INTERNAL_ERROR` (`500`).
Per-stage latencies (`session_ms`, `normalize_ms`, `governance_ms`,
`permissions_ms`, `route_ms`, `total_ms`) are logged via `loguru`.
