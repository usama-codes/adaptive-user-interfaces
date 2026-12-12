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

## Result: not run yet
