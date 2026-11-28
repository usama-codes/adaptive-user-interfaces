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

`FAST_PATH_THRESHOLD` defaults to `0.80`, must be in `[0.0, 1.0]`, and uses
`score >= threshold` for a hit. Scores are cosine similarities, not
probabilities. `FAST_PATH_CANDIDATE_K` defaults to `10` and must be at least
`1`; a value smaller than the capability manifest only checks that many
highest-ranked candidates and can miss a permitted candidate below that rank.

The caller must fetch the `PermissionSet` before calling the fast-path lookup.
Embedding is CPU-bound, so call the lookup from a synchronous endpoint or wrap
it in `run_in_threadpool` from an asynchronous endpoint. On
`permission_filtered`, the pipeline must not route to the LLM fallback as if it
were a plain miss; any fallback proposal must pass the same permission check.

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

Runs: `session lookup -> permissions -> normalize -> fast-path lookup -> response`.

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
- `rejected`: fast-path returned `permission_filtered`; `capability` is `null` and the
  forbidden capability is never exposed.

Stage errors flow through the global error handler: `SESSION_NOT_FOUND` (`401`),
`OPENPROJECT_AUTH_ERROR` (`401`), `VALIDATION_ERROR` / `INTENT_VALIDATION_ERROR` (`422`),
`OPENPROJECT_API_ERROR` / `NORMALIZATION_ERROR` (`502`), and `INTERNAL_ERROR` (`500`).
Per-stage latencies (`session_ms`, `permissions_ms`, `normalize_ms`, `route_ms`,
`total_ms`) are logged via `loguru`.
