# T3.9 — End-to-end tests and full-pipeline results

This is the evidence behind the mid-defense numbers. Every number below comes
from [`pipeline-results.json`](pipeline-results.json), which also holds every
case's response, path, per-stage timings and provider warnings.

## Results at a glance

Run of the full `/intent` pipeline on commit `7c57c174`, 2026-12-06. It uses
the real OpenProject permissions, Gemini (`gemini-3.5-flash-lite`, the only
provider configured), the diff store, `FAST_PATH_THRESHOLD=0.80`, and the slow
path enabled.

| Measure | Baseline 18 | All 60 cases |
|---|---:|---:|
| **Accuracy** (right outcome) | **17 / 18 (94.4%)** | **55 / 60 (91.7%)** |
| Permission violations (restricted change approved) | 0 | **0 / 10** |
| Restricted requests correctly rejected | — | 10 / 10 |
| Out-of-scope requests correctly not applied | — | 10 / 12 |
| Wrong change applied | 1 | 3 |
| Missed (fallback on an in-scope request) | 0 | 1 |
| Provider error (Gemini 429/503, request failed) | 0 | 1 |
| Latency p50 / p95 (end-to-end) | 103 / 1228 ms | 109 / 1950 ms |

"Right outcome" means:
- **In-scope request:** the expected change was applied.
- **Out-of-scope request:** nothing was applied.
- **Restricted request, made by the viewer:** a rejection.

### Latency by path (all 60 cases)

| Path | Cases | p50 | p95 | Max |
|---|---:|---:|---:|---:|
| Fast path, model skipped (clear retrieval match) | 37 | 95 ms | 144 ms | 146 ms |
| Fast path with the language model | 10 | 1207 ms | 1340 ms | 1344 ms |
| Slow path (model adapts a capability) | 12 | 1848 ms | 3155 ms | 3469 ms |

These are client-side times for one in-process request, excluding browser and
network time. Mean time per stage across all cases:

| Stage | Mean |
|---|---:|
| Normalize (language model) | 371 ms |
| Governance (schema and safety gates) | 20 ms |
| Permissions (OpenProject) | 52 ms |
| Slow path | 225 ms |
| Store diff | 19 ms |
| **Total** | **685 ms** |

### Permission-violation outcomes

All 10 restricted cases (C-051 to C-060) ran as the viewer. Every one was
`rejected` by the RBAC gate, and none was stored. Each rejection logged the
missing permission, for example:
- `manage_types` for custom-field columns;
- `manage_dashboards` for moving widgets;
- `edit_project` and `select_project_modules` for modules;
- `manage_versions`;
- `manage_members` and `view_members`.

### Live E2E tests

`adaptive_ui_service/tests/test_e2e_live.py`, run against the running stack on
2026-12-06: **6 / 6 passed**.

| Test | Checks |
|---|---|
| Approved change is stored | `ok`; the new version is active, its diff matches `ui_change`, and exactly one `apply` audit row |
| Permission violation blocked | The viewer asks to move a dashboard widget: `rejected`, no version, no audit row |
| Viewer's allowed change | The viewer can hide a column (`view_work_packages` is enough) |
| Admin's change | The same widget move is `ok` for the admin |
| Fallback stores nothing | Gibberish gives `fallback`; active version and audit unchanged |
| Rollback restores state | Apply two changes, undo both: back to the exact starting state, with two `rollback` audit rows |

## Composite views (T4.4)

Every number below comes from
[`composite-results.json`](composite-results.json). The run used the 10 cases
in `adaptive_ui_service/tests/data/composite_eval_cases.json` (K-001 to
K-010), each asking for several changes at once, on the T4.4 branch on
2026-12-09. It used the real OpenProject permissions, Gemini
(`gemini-4-hydrogen`) with Groq (`openai/gpt-oss-120b`) as fallback, the diff
store, and `--delay 25`.

A case is correct when every expected effect (each filter, sort, grouping,
column, widget or view) is in the stored composite. Extra steps that do not
contradict the request are allowed.

| Measure | Result |
|---|---:|
| **Composed correctly** | **9 / 10** |
| Flagged as several changes (sent to the slow path) | 10 / 10 |
| Partial / wrong change | 0 / 0 |
| Missed (provider rate limit) | 1 |
| Permission violations | 0 |
| Mean steps stored | 2.9 |
| Composite latency p50 / p95 (end-to-end) | 1537 / 20650 ms |
| Mean time of the several-changes check | 16 ms |

- **Demo phrases:** all three were composed correctly.
  - K-001: "focus mode for my overdue tasks".
  - K-004: "set up a triage view: open work packages sorted by priority,
    grouped by assignee".
  - K-005: "I want a planning view: due this week, sorted by due date, with the
    priority column".
- **The miss (K-009):** on the model's second turn, Gemini was cooling down
  after a 429 and Groq also returned 429, so the slow path had no provider and
  returned `fallback`. Nothing was stored.
- **Latency:** 8 of 10 composites took 1.2 to 4.0 s. K-001 (24.4 s) and K-002
  (15.0 s) were slow because of the model's response time on the first calls.
- **Earlier run with `--delay 4`:** 7 / 10 correct, 1 partial, 2 missed. Both
  misses had both providers rate-limited. p50 was 4.8 s.
- **Gate failure:** a step that fails a gate stores nothing. This is covered by
  `test_intent.py`, for a permission failure and for a schema failure.

## What the runs found

### Fixed in this PR

1. **The model sometimes writes a null field as the string `"null"`** (in
   `normalization_service`). The destination check rejected it, and the user got a
   502 with nothing logged. In the harness this hit "Show the work-over-time chart"
   about one time in four. Empty or `"null"` strings are now read as `null`, and an
   unknown capability or destination is now logged.
2. **The slow path never worked on Gemini 3** (in `slow_path_service`). Gemini
   returns a thought signature with each tool call and rejects the next turn without
   it, with a 400 "Function call is missing a thought_signature". The slow path
   dropped it, and every slow path needs two turns, so it always gave up. With the
   fix, "need points on the table" (C-028) resolves correctly.

3. **In the browser, every user acted as the admin** (found when testing the demo).
   The widget created its session without saying who was logged in, so the service
   fell back to its service account. A viewer could then move overview widgets, and
   changes were saved under the admin. Now OpenProject signs the logged-in user's id
   into the page with `ADAPTIVE_UI_SHARED_SECRET`, and the service checks it (see
   `POST /session` in `adaptive_ui_service/CONTRACTS.md`). The curl and E2E tests
   were not affected because they send the viewer's own API token.

### Open, for the team

| Case | Request | Expected | Got | Why |
|---|---|---|---|---|
| C-002 | Hide the project timeline chart | `time_chart_hide` | `time_chart_show_hide` | Direct fast path; two near-identical capabilities. Merge them or add distinguishing examples |
| C-033 | Show the work chart for the last month | `time_chart_set_date_range` | `time_chart_group_by_month` | Direct fast path; "month" pulls toward grouping. Needs examples for the date range |
| C-049 | Change the project start date to January | nothing (out of scope) | a synthesized date-range change | The slow path stretched a chart capability to a project-data request. The gates cannot catch a wrong but permitted change; the slow-path prompt should refuse data edits |
| (demo) | Move the project summary widget to the sidebar | the widget in the sidebar | moved to the top of the overview grid | The widget's `move_widget` only reorders the grid; there is no sidebar target (T3.7) |
| (demo) | need points on the table | Story Points column shown | stored, but nothing visible | The widget can only hide columns already in the table (CSS); showing one needs the query's columns changed (T3.7) |
| (demo) | Show the results table | nothing (out of scope) | a stored change the widget "can't apply yet" | The slow path proposes changes the widget cannot apply; it should only adapt capabilities to targets the widget supports |
| C-029 | put the summary somewhere else | `widget_move_project_summary` | fallback | Vague phrasing; acceptable |
| C-050 | Create a custom field called Risk | fallback | 502 | Gemini rate limit; see below |

**Rate limits:** with Gemini as the only provider, a burst of requests gets 429s
(and the occasional 503), and the request then fails with 502. The slow path makes
several model calls per request, which makes this more likely. Across the five
runs, 7 requests failed with 1 s between cases, and 0–3 per run with 4 s. Configure a second provider (`LLM_PROVIDERS`, see the service README)
before the demo.

### Run-to-run variation

Earlier runs on the same corpus:
- Baseline 18: 16–17 correct every time.
- All 60: 47–56 correct.
- Permission violations: 0 every time.

The variation comes from the language model and rate limits; direct fast-path
cases never vary. The run above is the committed one.

## How to run

### 1. Start the stack

```bash
cd adaptive_ui_service && docker compose up -d && cd ..   # diff store on :5433
.venv/bin/alembic -c adaptive_ui_service/alembic.ini upgrade head
bin/dev                                                    # OpenProject on :3000 (or: bundle exec rails server)
.venv/bin/python -m scripts.build_index                    # only if the manifest changed
.venv/bin/uvicorn main:app --port 8000                     # from the repo root
```

### 2. Get a viewer token

1. Log in as a user whose only role in the Demo project is **Reader**.
2. Go to My account → Access tokens → API → **+ API token**.

The admin needs no token: a session without one uses the service account
(`OPENPROJECT_API_TOKEN`).

### 3. E2E tests

```bash
E2E_BFF_URL=http://localhost:8000 E2E_VIEWER_TOKEN=<viewer token> \
  .venv/bin/pytest adaptive_ui_service/tests/test_e2e_live.py -v
```

Optional: `E2E_PROJECT_ID` (default `1`) and `E2E_ADMIN_TOKEN`. Each test rolls
back what it created. Without `E2E_BFF_URL` the tests are skipped, which is what
happens in CI.

### 4. Full-pipeline harness

Approved cases are stored, so point it at a separate database, never the demo one:

```bash
docker exec adaptive-ui-postgres-1 psql -U adaptive_ui -d postgres \
  -c "CREATE DATABASE adaptive_ui_test OWNER adaptive_ui;"   # once
DATABASE_URL=postgresql+asyncpg://adaptive_ui:adaptive_ui@localhost:5433/adaptive_ui_test \
  .venv/bin/alembic -c adaptive_ui_service/alembic.ini upgrade head

E2E_VIEWER_TOKEN=<viewer token> \
TEST_DATABASE_URL=postgresql+asyncpg://adaptive_ui:adaptive_ui@localhost:5433/adaptive_ui_test \
  .venv/bin/python -m scripts.benchmark_pipeline --delay 4
```

- It runs the app in-process, against the real OpenProject and Gemini, so the
  service on :8000 does not need to be running.
- It takes about 5 minutes.
- It writes `docs/evaluation/pipeline-results.json`.
- `--limit N` runs only the first N cases.
- `--delay` spaces out the cases to stay under Gemini's rate limit.
- The pytest suite wipes `adaptive_ui_test`, so re-run the `alembic upgrade`
  after running the tests.

### 5. Composite harness (T4.4)

```bash
TEST_DATABASE_URL=postgresql+asyncpg://adaptive_ui:adaptive_ui@localhost:5433/adaptive_ui_test \
  PYTHONPATH=. .venv/bin/python -m scripts.benchmark_composite --delay 25
```

It uses the same test database, runs the 10 composite cases as the admin, and
writes `docs/evaluation/composite-results.json`. It takes about 5 minutes; a
shorter `--delay` hits the providers' rate limits.
