# Suggested component E2E (T7.9)

Run on 2026-12-26 against http://localhost:3000 with the service at http://localhost:8000,
project `demo-project`. 21 of 21 checks passed.

The view set up by hand: `{"f":[{"n":"status","o":"o","v":[]},{"n":"assignee","o":"=","v":["me"]}],"t":"dueDate:asc"}` (open work packages assigned to me,
by due date). Each part opens it once, copies the view the widget noted to the two days
before, as T5.3's run seeds earlier visits, and opens it again in the same browser session.

| Result | Check | Detail |
|---|---|---|
| pass | Not now: the view set up on 3 days is previewed as a component | Preview of My open work packages |
| pass | Not now: the launcher shows there is a suggestion |  |
| pass | the preview says why it was suggested | Suggested because you set up the table this way on all 3 days you opened it (filtered by assignee, status; sorted by due date). |
| pass | the preview offers Add, Not now and Stop suggestions | Add, Not now, Stop suggestions |
| pass | the preview reads live data from OpenProject | empty |
| pass | nothing is stored or placed while the preview is open | 0 store request(s), 0 placed |
| pass | the shown suggestion is counted (T5.5) | shown |
| pass | Not now closes the preview and snoozes the view | OK. I won't suggest "My open work packages" for a week. |
| pass | Not now stores nothing and is counted | shown, not_now |
| pass | Add: the view set up on 3 days is previewed as a component | Preview of My Open Work Packages |
| pass | Add: the launcher shows there is a suggestion |  |
| pass | nothing is stored before Add | 0 store request(s) |
| pass | Add stores the component and places it on the page | my-open-work-packages; Done: My Open Work Packages (version 09e1ef95). |
| pass | Add is counted (T5.5) | shown, accepted |
| pass | Undo removes the added component | Undid the last change. Your view is back to the default. |
| pass | Stop suggestions: the view set up on 3 days is previewed as a component | Preview of My Open Work Packages |
| pass | Stop suggestions: the launcher shows there is a suggestion |  |
| pass | Stop suggestions closes the preview and deletes what was noted | Suggestions are off, and what I had noted about how you use this page is deleted. You can turn them back on below. |
| pass | Stop suggestions turns the panel switch off |  |
| pass | Stop suggestions stores nothing and is counted | shown, stopped |
| pass | no script errors on the page |  |

## Running it

OpenProject, the adaptive UI service (migrated to the latest revision, with a language
model key) and its database must be up, with suggestions on for the account
(Administration → Plugins → Adaptive intent widget). The account must not use two-factor
authentication.

    OP_LOGIN=… OP_PASSWORD=… OP_PROJECT=demo-project node widget/e2e/suggested-component.e2e.js

`HEADED=true` shows the browser. Each of the three parts asks the model for one
component. The run leaves no component and turns suggestions back on.
