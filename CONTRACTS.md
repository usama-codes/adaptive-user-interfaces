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
configuration or references outside the supplied context raise `NormalizationError`;
provider failures and absent function calls raise `LlmUnavailableError` (below). The API key is read from `GEMINI_API_KEY`;
model, base URL, timeout, confidence threshold, and retry cap are configurable with
`GEMINI_MODEL`, `GEMINI_BASE_URL`, `GEMINI_TIMEOUT`, `INTENT_CONFIDENCE_THRESHOLD`, and
`INTENT_VALIDATION_MAX_RETRIES`.

Retries: every model call (normalization and slow path) that gets `429` or `503` is
retried on the same provider up to `LLM_MAX_RETRIES` times (default `2`). The wait is
the provider's `Retry-After`, or exponential backoff with jitter: between half and all
of `LLM_RETRY_BASE_SECONDS * 2^attempt` (default `0.5`), capped at
`LLM_RETRY_MAX_DELAY_SECONDS` (default `4`). A wait longer than that cap is not taken.
A retry is only made when its wait ends within `LLM_RETRY_BUDGET_SECONDS` (default
`15`) of the start of the `POST /intent` request, shared by all of its model calls;
after that, a `429` or `503` moves straight on to the next provider.
Other errors are not retried. Each answer logs `llm_provider_answered` with the
`provider`, `model` and `retries`; each retry logs `llm_provider_retry`.

Fallback providers: `LLM_PROVIDERS` is a JSON list of OpenAI-compatible providers
(`name`, `base_url`, `api_key`, `model`, optional `timeout`) tried in order after
`GEMINI_*`, once a provider has failed after its retries. Each model must support
forced tool calls. A provider that still answers `429`
rests for its `Retry-After` (or `LLM_COOLDOWN_SECONDS`, default `60`); `401`, `402`
and `403` rest for at least 10 minutes; `5xx`, timeouts and connection errors rest for
`LLM_COOLDOWN_SECONDS`. Other `4xx` answers and responses without the tool call move on
to the next provider without resting. When every provider is resting, the one that
recovers first is tried. Output that fails schema validation does not move on: it
raises `IntentValidationError` as above. Only when every provider fails is
`LlmUnavailableError` raised; `POST /intent` turns it into a `fallback` saying the
assistant is busy (see the service `CONTRACTS.md`), never a `502`. Keys are never
logged.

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
  "status": "ok | proposed | fallback | rejected",
  "intent": {},
  "capability": null,
  "message": "...",
  "proposal_id": null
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

## Component spec (T6.1)

Generated components are described by a declarative spec, validated against
[`adaptive_ui_service/schemas/component_spec.json`](adaptive_ui_service/schemas/component_spec.json)
and carried through the diff pipeline as `add_component` / `remove_component`.
See [`adaptive_ui_service/CONTRACTS.md`](adaptive_ui_service/CONTRACTS.md#component-spec-t61)
for the fields, sources, limits and examples.

## Governance decision (T3.2)

`govern(proposal, permission_set) -> GovernanceDecision` runs the schema, safety
and permission gates in that order and returns `approved` only if all pass. A
rejected proposal is logged, stores nothing, and produces `status: "rejected"`
with a plain-language message.
