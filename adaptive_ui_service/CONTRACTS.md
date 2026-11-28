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
