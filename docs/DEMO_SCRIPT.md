# Mid-defense demo script

About 10 minutes. One presenter drives, one narrates, and one keeps the backup
terminal ready. Every phrase below was measured in
[`evaluation/pipeline-results.json`](evaluation/pipeline-results.json). Steps
marked **(no LLM)** match on the fast path directly, so they work even if Gemini or
the network is down.

## Accounts

| Role | Account | Window |
|---|---|---|
| Admin | `admin` | normal browser window |
| Viewer | a user whose only role in **Demo project** is **Reader** (`test_reader@gmail.com` in our dev data) | private window |

Passwords are not stored in the repo; the presenter brings them.

## Before the audience arrives (15 minutes before)

1. Start the stack:
   ```bash
   cd adaptive_ui_service && docker compose up -d && cd ..
   .venv/bin/alembic -c adaptive_ui_service/alembic.ini upgrade head
   bin/dev
   .venv/bin/uvicorn main:app --port 8000
   ```
2. Check that `curl localhost:8000/health` returns `{"status":"ok",...}`. If the
   service fails with `IndexStaleError`, run `.venv/bin/python -m scripts.build_index`
   and start it again.
3. Warm up OpenProject: open Demo project → Work packages and the project overview
   once in each window. The first request after start-up can time out.
4. Reset both accounts: open the chat and press **Undo** until it says
   "There's nothing to undo." The work-package table should show all columns, in list view.
5. Set a second language-model provider (`LLM_PROVIDERS` in
   `adaptive_ui_service/.env`, see the service README) so that a Gemini rate limit
   does not break a step. Restart the service after changing `.env`.
6. Run the E2E tests once (see `docs/evaluation/README.md`). All 6 should pass.
7. Open the results slide or `docs/evaluation/README.md` in a tab.

## The demo

| # | Window | Where | Type or do | Expected | Says |
|---|---|---|---|---|---|
| 1 | Admin | Demo project → Work packages | Open **Chat** | Assistant greets | The assistant sits on every OpenProject page |
| 2 | Admin | Work packages | `Hide the Status column` **(no LLM)** | Status column disappears at once (~0.1 s) | A clear match skips the language model entirely |
| 3 | Admin | Work packages | `get rid of the assignee field` **(no LLM)** | Assignee column disappears | Casual wording still matches |
| 4 | Admin | Work packages | Reload the page | Both columns stay hidden | Changes are stored as versions and replayed on load |
| 5 | Admin | Work packages | Click **Undo** | Assignee comes back; "Undid the last change." | Every change can be rolled back |
| 6 | Admin | Work packages | `kanban pls` | Switches to the board view (~1.2 s) | Unclear phrasing goes to the language model, which picks a known capability |
| 7 | Admin | Board | `Display work packages as a list` **(no LLM)** | Back to the list view | |
| 8 | Admin | Demo project → Overview | `Move the project summary widget to the sidebar` **(no LLM)** | Summary widget moves | Admins can rearrange the overview |
| 9 | Viewer | Demo project → Overview | `Move the project summary widget to the sidebar` **(no LLM)** | "You do not have permission to perform this action."; nothing moves | Same request, but the Reader role lacks `manage_dashboards`, so governance rejects it and nothing is stored |
| 10 | Viewer | Work packages | `Hide the Status column` **(no LLM)** | Column disappears for the viewer only | Permissions are per capability, and changes are per user |
| 11 | Admin | Work packages | `asdf qwer` | "I couldn't understand that request. Try rephrasing." | Nonsense is never applied |
| 12 | Admin | Work packages | `need points on the table` (optional) | Story Points column shown (~2–3 s) | The slow path adapts an existing capability; it still passes all three gates |
| 13 | — | Results tab | Show the results table | 17/18 baseline, 55/60 overall, 0 permission violations | Every number traces to a committed run |

Optional evidence for step 9, from the backup terminal:
`curl -s "localhost:8000/diffs/audit?session_id=<viewer session>" | jq` shows no
new row.

### Afterwards

Reset both accounts with **Undo**, as in step 4 of the preparation.

## Fallback plan

| Problem | What to do |
|---|---|
| Gemini rate limit (429) or outage, or no internet | Steps 2–5 and 7–10 do not call the model. Skip 6, 11 and 12, or show their screenshots. With a second provider set (preparation step 5), 6 and 11 usually still work |
| A step returns an error in the chat | Send the same phrase again once. If it fails again, move on and show the step's row in the results JSON |
| Widget does not load | Hard-reload the page. If it still fails, run the same requests with curl from the backup terminal (see "API backup" below) |
| A phrase gives an unexpected result | Click **Undo** and use the backup phrase: `Hide the Assignee column from the work package list` for column steps, `Show work packages as a board` for step 6 |
| OpenProject is slow or the session fails at start | Usually warm-up; wait 30 s and retry. That is why preparation step 3 exists |
| Everything is down | Present the results table and the E2E test output from the dry run |

### API backup

```bash
SID=$(curl -s -X POST localhost:8000/session -H 'Content-Type: application/json' \
  -d '{"project_id":1}' | jq -r .session_id)
curl -s -X POST localhost:8000/intent -H 'Content-Type: application/json' \
  -d "{\"session_id\":\"$SID\",\"raw_text\":\"Hide the Status column\"}" | jq
```

For the viewer, add `-H "Authorization: Bearer <viewer token>"` to the session call.

## Dry run log

The DoD requires a full dry run with all three members, timed.

| Date | Members | Duration | Problems | Fixes |
|---|---|---|---|---|
| | | | | |
