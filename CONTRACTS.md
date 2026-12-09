# Adaptive UI Service contracts

## Intent normalization

`normalize_intent(raw_text, user_context)` accepts non-empty natural-language text and
a JSON-serializable context dictionary. `user_context.capabilities` is a list of
capability IDs or objects with an `id` field. `user_context.destinations` is a list of
destination IDs or objects with an `id` field. The model may only refer to IDs in
these lists.

The asynchronous function returns an object matching
[`adaptive_ui_service/schemas/intent.json`](adaptive_ui_service/schemas/intent.json):

```json
{
  "action": "move",
  "target_capability_id": "time_charts",
  "destination": "secondary_panel",
  "confidence": 0.95,
  "clarification_question": null
}
```

`action` is one of `move`, `hide`, `show`, `reorder`, `unsupported`, or `clarify`.
`confidence` is between 0 and 1. `target_capability_id`, `destination`, and
`clarification_question` may be `null`; non-null capability and destination values
must be present in `user_context`.

Invalid input raises `IntentValidationError`. Every model output is validated against
`adaptive_ui_service/schemas/intent.json` using `jsonschema`. On malformed JSON
arguments or schema violations, normalization retries up to
`INTENT_VALIDATION_MAX_RETRIES` times (default `1`, 2 total attempts), feeding the
validation error back into the prompt and logging `retry_count` via `loguru`. After
retries are exhausted, it raises `IntentValidationError` (HTTP 422 via the global error
handler).

Low-confidence (`confidence < INTENT_CONFIDENCE_THRESHOLD`, default `0.5`) or
unresolvable intents return a schema-valid fallback intent with
`target_capability_id` and `destination` set to `null` and `clarification_question` set
to `"I couldn't understand that request. Try rephrasing."`. Missing Gemini
configuration, provider failures, absent function calls, or references outside the
supplied context raise `NormalizationError`. The API key is read from `GEMINI_API_KEY`;
model, base URL, timeout, confidence threshold, and retry cap are configurable with
`GEMINI_MODEL`, `GEMINI_BASE_URL`, `GEMINI_TIMEOUT`, `INTENT_CONFIDENCE_THRESHOLD`, and
`INTENT_VALIDATION_MAX_RETRIES`.

Fallback providers: `LLM_PROVIDERS` is a JSON list of OpenAI-compatible providers
(`name`, `base_url`, `api_key`, `model`, optional `timeout`) tried in order after
`GEMINI_*`. Each model must support forced tool calls. A provider that answers `429`
rests for its `Retry-After` (or `LLM_COOLDOWN_SECONDS`, default `60`); `401`, `402`
and `403` rest for at least 10 minutes; `5xx`, timeouts and connection errors rest for
`LLM_COOLDOWN_SECONDS`. Other `4xx` answers and responses without the tool call move on
to the next provider without resting. When every provider is resting, the one that
recovers first is tried. Output that fails schema validation does not move on: it
raises `IntentValidationError` as above. Only when every provider fails is
`NormalizationError` raised. Keys are never logged.

## Session & Intent Pipeline (T2.6)

- `POST /session` resolves the current OpenProject user via `GET /api/v3/users/me`,
  creates an in-memory session, and returns HTTP `201` with
  `{"session_id": "...", "user_id": 42}`.
- `POST /intent` accepts `{"session_id": "...", "raw_text": "...", "project_id": 10}`
  (`project_id` optional), executes `session lookup -> normalize -> candidate
  retrieval -> schema gate -> safety gate -> permissions -> fast-path decision ->
  RBAC gate`,
  logs per-stage latencies via `loguru`, and returns HTTP `200` with:

```json
{
  "status": "ok | fallback | rejected",
  "intent": {},
  "capability": null,
  "message": "..."
}
```

See [`adaptive_ui_service/CONTRACTS.md`](adaptive_ui_service/CONTRACTS.md) for full
response examples, status rules, and error mappings.


## Governance gates (T3.1)

Before permission checks, each retrieved capability diff is validated against
[`adaptive_ui_service/schemas/diff.json`](adaptive_ui_service/schemas/diff.json)
and then checked by the rule-based safety classifier. The schema gate runs first;
the safety gate is skipped when schema validation fails.

The safety gate rejects destructive actions, unknown action types, and bulk
updates outside the user's project scope. Both gates return a `GateResult`
with a pass/fail status and a specific reason. Candidates rejected by governance
are never sent to permission checking or routing.

See [`adaptive_ui_service/CONTRACTS.md`](adaptive_ui_service/CONTRACTS.md)
for the complete schema, gate behavior, and response contract.

## Governance decision (T3.2)

`govern(proposal, permission_set) -> GovernanceDecision` runs the schema, safety
and permission gates in that order and returns `approved` only if all pass. A
rejected proposal is logged, stores nothing, and produces `status: "rejected"`
with a plain-language message.

## Composite views (T4.4)

A request for several changes at once is sent to the slow path, which builds one
`{"action": "composite", "target": "view", "steps": [...]}` diff from actions the
widget can apply. Every step must pass the schema and safety gates, and the user
needs the permissions of every step. If any step fails, nothing is stored. The
composite is stored as one version, so one Undo reverts all of it.

See "Composite views (T4.4)" in
[`adaptive_ui_service/CONTRACTS.md`](adaptive_ui_service/CONTRACTS.md).
