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

1. Make sure `ADAPTIVE_UI_SHARED_SECRET` has the same value in the repo-root `.env`
   (OpenProject) and in `adaptive_ui_service/.env`. Without it, the widget cannot tell
   the viewer from the admin. Then start the stack:
   ```bash
   cd adaptive_ui_service && docker compose up -d && cd ..
   .venv/bin/alembic -c adaptive_ui_service/alembic.ini upgrade head
   bin/dev
   .venv/bin/uvicorn main:app --port 8000
   ```
   Restart both after changing either `.env`.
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
| 8 | Admin | Demo project → Overview | `Move the project summary widget` **(no LLM)** | The summary widget moves to the top of the overview | Admins can rearrange the overview |
| 9 | Viewer | Demo project → Overview | `Move the project summary widget` **(no LLM)** | "You do not have permission to perform this action."; nothing moves | Same request, but the Reader role lacks `manage_dashboards`, so governance rejects it and nothing is stored |
| 10 | Viewer | Work packages | `Hide the Status column` **(no LLM)** | Column disappears for the viewer only | Permissions are per capability, and changes are per user |
| 11 | Admin | Work packages | `asdf qwer` | "I couldn't understand that request. Try rephrasing." | Nonsense is never applied |
| 12 | Admin | Work packages | `hide the type column` (optional; check it in the dry run) | Type column disappears (~2–3 s) | No capability hides Type; the slow path adapts "Hide the Assignee column" and the result still passes all three gates |
| 13 | Admin | Work packages | `focus mode for my overdue tasks` (check it in the dry run) | The list reloads with only my overdue work packages, sorted by due date; the reply lists each change (~3–5 s) | No single capability does this; the slow path composes a view from several, and every step passes the gates |
| 14 | Admin | Work packages | Click **Undo** | The whole view is reverted at once | A composite view is one version, so one Undo reverts all of it |
| 15 | Admin | Demo project → Overview | `clean up the overview: hide the news and members widgets` (check it in the dry run) | Both widgets disappear | Composite views work on the overview too |
| 16 | Viewer | Demo project → Overview | `put the description at the top and hide the news widget` (optional) | "You do not have permission to perform this action."; nothing changes | One step (the move) needs `manage_dashboards`, so the whole view is rejected |

Finish by switching to the results tab (do not type this into the chat). It shows
17/18 on the baseline, 55/60 overall and 0 permission violations, and every number
traces to a committed run.

Avoid in the demo:
- Adding a column on a page other than the work-package list: it is added the next
  time the list opens, so show it from the list itself. Story Points only appears if
  the Backlogs module is enabled for the project.
- Saying "to the sidebar": the overview has no sidebar, so the assistant explains where
  widgets can go and moves nothing. Use "to the bottom" or "below the news widget".

Optional evidence for step 9, from the backup terminal:
`curl -s "localhost:8000/diffs/audit?session_id=<viewer session>" | jq` shows no
new row.

### Afterwards

Reset both accounts with **Undo**, as in step 4 of the preparation.

## Fallback plan

| Problem | What to do |
|---|---|
| Gemini rate limit (429) or outage, or no internet | Steps 2–5 and 7–10 do not call the model. Skip 6 and 11–16, or show their screenshots. With a second provider set (preparation step 5), 6 and 11 usually still work |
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
