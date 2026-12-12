# Implicit signals: live end-to-end run (T5.3, spike S5-e)

`widget/e2e/implicit-signals.e2e.js` runs the demo script from
[spike-T4.7-implicit-signals.md](../spikes/spike-T4.7-implicit-signals.md) in a
real OpenProject with Playwright (Chromium). It covers:

1. The welcome line and the panel switch.
2. Hiding a column by hand on three visits, then **Hide it** on the suggestion.
3. **Undo**.
4. **Not now** and **Stop suggestions**, with seeded counts as in the demo script.
5. Nothing counted while suggestions are off; the panel switch turning them back
   on; **Delete what you noted**.
6. With `OP_ADMIN=true`: the administrator setting turned off (nothing stored, no
   switch, no welcome line), then turned back on.

## Running it

OpenProject and the adaptive UI service must both run with the same
`ADAPTIVE_UI_SHARED_SECRET`. The project's default work-package table must show
one of Author, Priority, Type or Assignee.

```bash
cd frontend && npx playwright install chromium && cd ..
OP_LOGIN=admin OP_PASSWORD='…' OP_PROJECT=demo-project OP_ADMIN=true \
  node widget/e2e/implicit-signals.e2e.js
```

| Variable | Default | |
|---|---|---|
| `OP_URL` | `http://localhost:3000` | OpenProject |
| `OP_LOGIN`, `OP_PASSWORD` | | A member of the project. Required. |
| `OP_PROJECT` | `demo-project` | Project identifier |
| `OP_ADMIN` | | `true` to also check the administrator setting |
| `HEADED` | | `true` to watch the browser |

The script replaces the result below and exits with 1 if any check fails. It
changes the user's browser storage only, and with `OP_ADMIN=true` turns the
plugin setting off and back on.

<!-- e2e-result -->

## Result: 20 of 20 checks passed

Run 2026-12-12T15:39:22.085Z against http://localhost:3000, project `demo-project`.

| Result | Check | Detail |
|---|---|---|
| Pass | Widget is signed for the user | user 5 |
| Pass | Suggestions are on by default |  |
| Pass | Default table has a column to hide | columns id, subject, type, status, assignee, priority |
| Pass | Welcome message says repeated changes are noticed |  |
| Pass | Panel shows the suggestion switch, on |  |
| Pass | Suggestion after hiding priority by hand on 3 visits |  |
| Pass | Suggestion card counts the visits | You hid the Priority column on 3 of your last 3 visits. Hide it for you? |
| Pass | Hide it is applied by the assistant | Done: Hide the Priority column (version 8e548ee9). You'll see it on the work packages table. |
| Pass | Undo reverts the accepted change | Undid the last change. Your view is back to the default. |
| Pass | Not now snoozes the suggestion | OK. I won't ask about the Priority column for a week. |
| Pass | Stop suggestions deletes the counts | Suggestions are off, and what I had noted about how you use this page is deleted. You can turn them back on below. |
| Pass | Stop suggestions turns the panel switch off |  |
| Pass | Nothing is counted while suggestions are off |  |
| Pass | Panel switch turns suggestions back on | Suggestions are on. I'll offer to keep a change once you've made it by hand on 3 of your last 5 visits. |
| Pass | Counting starts again on the current page |  |
| Pass | Delete what you noted removes the counts | I deleted what I had noted about how you use this page. |
| Pass | Administrator setting renders data-implicit-signals=off |  |
| Pass | With the setting off nothing is stored |  |
| Pass | With the setting off the panel shows no switch |  |
| Pass | With the setting off the welcome line is left out |  |
