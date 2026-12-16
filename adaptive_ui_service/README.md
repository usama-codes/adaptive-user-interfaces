# Adaptive UI Service

## Local setup

From the repository root:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt
pre-commit install
cp adaptive_ui_service/.env.example adaptive_ui_service/.env
python -m scripts.build_index
uvicorn main:app --reload
```

## Database

The diff store runs on PostgreSQL. Start it and apply the migrations from the
repository root:

```bash
docker compose -f adaptive_ui_service/docker-compose.yml up -d
alembic -c adaptive_ui_service/alembic.ini upgrade head
```

Postgres listens on host port `5433`, so it does not clash with OpenProject's
database. Set `ADAPTIVE_UI_DB_PORT` to use a different port, and update
`DATABASE_URL` in `adaptive_ui_service/.env` to match.

To run the schema tests, point `TEST_DATABASE_URL` at a database they may wipe.
They are skipped when it is unset:

```bash
TEST_DATABASE_URL=postgresql+asyncpg://adaptive_ui:adaptive_ui@localhost:5433/adaptive_ui \
  python -m pytest adaptive_ui_service/tests/test_db_schema.py
```

To add a migration after changing `app/db/models.py`:

```bash
alembic -c adaptive_ui_service/alembic.ini revision --autogenerate -m "describe change"
```

The schema and the rules for changing the active version are described in
`docs/decisions/adr-0001-diff-store-postgres-schema.md`.

## Retrieval index

The first index build downloads the configured Sentence Transformers model if it
is not cached locally. Set `EMBEDDING_MODEL_NAME` in
`adaptive_ui_service/.env` to select a different model. The generated index is
stored in `adaptive_ui_service/data/index/` and is not committed; rebuild it
after changing the capability manifest or model.

## Fast-path configuration

`FAST_PATH_THRESHOLD` sets the minimum cosine-similarity score for a capability
to be returned as a hit. It defaults to `0.85` and accepts values from `0.0` to
`1.0`; scores are similarities, not probabilities.

`FAST_PATH_CANDIDATE_K` sets how many ranked candidates are checked for a
permitted match. It defaults to `10` and must be at least `1`. Values below the
manifest size can miss a permitted capability ranked below the candidate limit.

Run the T2.9 retrieval-only benchmark from the repository root after building
the local index:

```bash
python scripts/benchmark_fast_path.py
```

The command evaluates the fixed corpus at thresholds `0.75`, `0.80`, and `0.85`,
then writes the detailed per-case results to
`docs/spikes/artifacts/spike-1-results.json`. It measures embedding plus FAISS
search, not Gemini, OpenProject, or HTTP latency.

The service listens on `http://127.0.0.1:8000`. Verify it with:

```bash
curl http://127.0.0.1:8000/health
```

Expected response:

```json
{"status":"ok","version":"0.1.0"}
```

## Required `.env` values

Fill these in `adaptive_ui_service/.env` (copied from `.env.example`):

- `OPENPROJECT_URL` (e.g. `http://localhost:3000`)
- `OPENPROJECT_API_TOKEN` (service account token, from an OpenProject admin. The service uses it to read every user's memberships and roles, so it must be able to see all of them. A user's own token, sent to `POST /session` as `Authorization: Bearer <token>`, only identifies who they are. OpenProject must include this repo's `lib/api/v3/roles/role_representer.rb`)
- `ADAPTIVE_UI_SHARED_SECRET`: a long random string, for example from
  `openssl rand -hex 32`. Put the same value in OpenProject's `.env` at the repo
  root. OpenProject uses it to sign the logged-in user's id into the page, so the
  widget's session belongs to that user. Without it, the widget cannot sign in.
- `GEMINI_API_KEY`
- `GEMINI_MODEL` (default `gemini-3.5-flash-lite`)
- `LLM_PROVIDERS` (optional): more providers to try, in order, when Gemini is rate
  limited or down. It is one line of JSON. Each model must support forced tool calls.
  For example, a second Gemini key, then Groq, then OpenRouter:

  ```
  LLM_PROVIDERS=[{"name":"gemini-2","base_url":"https://generativelanguage.googleapis.com/v1beta/openai","api_key":"...","model":"gemini-3.5-flash-lite"},{"name":"groq","base_url":"https://api.groq.com/openai/v1","api_key":"...","model":"openai/gpt-oss-120b"},{"name":"openrouter","base_url":"https://openrouter.ai/api/v1","api_key":"...","model":"<a model with tool support>"}]
  ```

  A second provider is strongly recommended: with Gemini alone, bursts of requests
  get `429`s and some fail. To set one up, for example Groq:

  1. Create a key at https://console.groq.com/keys.
  2. Add it to `adaptive_ui_service/.env` (never commit it):
     `LLM_PROVIDERS=[{"name":"groq","base_url":"https://api.groq.com/openai/v1","api_key":"<key>","model":"openai/gpt-oss-120b"}]`
  3. Restart the service. Each answered model call logs `llm_provider_answered`
     with the provider's name, and each request logs `llm_providers` in
     `intent_pipeline_completed`, so you can see when the second one is used.

- `GEMINI_REASONING_EFFORT` (optional, default `low`): sent to Gemini as
  `reasoning_effort`. With `low`, the median normalization call took about 2.1 s
  instead of 3.2 s, with the same answers (T5.9). Empty sends nothing; `none` is
  refused by Gemini 3.5. Another provider in `LLM_PROVIDERS` can set its own
  `"reasoning_effort"`; leave it out for a model that does not accept the field.

- `LLM_MAX_RETRIES`, `LLM_RETRY_BASE_SECONDS`, `LLM_RETRY_MAX_DELAY_SECONDS`,
  `LLM_RETRY_BUDGET_SECONDS` (optional): a `429` or `503` is retried on the same
  provider with exponential backoff and jitter (defaults `2`, `0.5`, `4`, `15`)
  before the next provider is tried, until 15 s into the request. When every provider fails, the widget is told
  the assistant is busy and nothing is stored. See `CONTRACTS.md`.

Clear requests such as "hide assignee" are matched without a model call (see
`FAST_PATH_SKIP_LLM` in `CONTRACTS.md`), so most requests do not use the quota.
After changing `data/capability_manifest.json`, rebuild the index with
`python -m scripts.build_index`.

Which filters, sorts, groupings and columns the work-package table has is read
from OpenProject at runtime (the option catalogue, see `CONTRACTS.md`). When the
service logs `option_catalogue_drift`, OpenProject has options the committed
snapshot lacks; refresh it, and the capabilities generated from it, with:

```bash
python scripts/option_catalogue.py check      # what is new; exit 1 if anything
python scripts/option_catalogue.py export     # rewrite data/option_catalogue.json
python scripts/generate_query_capabilities.py
python -m scripts.build_index
```

## Quick pipeline test (`POST /session` → `POST /intent`)

```bash
SESSION_ID=$(curl -s -X POST http://127.0.0.1:8000/session \
  -H "Content-Type: application/json" \
  -d '{"project_id": 1}' | python3 -c "import sys, json; print(json.load(sys.stdin)['session_id'])")

curl -s -X POST http://127.0.0.1:8000/intent \
  -H "Content-Type: application/json" \
  -d "{\"session_id\": \"$SESSION_ID\", \"raw_text\": \"Hide the Assignee column in the work-package list\", \"project_id\": 1}"
```

To test a different OpenProject user (e.g. a viewer), pass `-H "Authorization: Bearer <token>"` to `POST /session`. See `adaptive_ui_service/CONTRACTS.md` for full request/response contracts.
