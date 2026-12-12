# T4.7 — Spike: implicit intent signals

**Owner:** `MuhammadArsll` · **Timebox:** 2 days · **Branch:** `spike/T4.7-implicit-signals`

## Question

The proposal promises two intent channels: the chat, and implicit signals from
how people use the UI. Only the chat exists. This spike decides how the second
channel works before we build it:

1. Which signals can the widget capture without touching OpenProject core?
2. How does a signal become an Intent JSON, and how confident must it be?
3. How is the change offered and, once accepted, applied through the normal gates?
4. What is stored, for how long, and how does a user turn it off?

Acceptance criterion: **no change is ever applied without the user accepting it.**

## Decision

- **Capture in the widget, count in the browser.** The widget reads what the page
  already exposes (the URL and OpenProject's own API with the user's session).
  OpenProject core is not changed.
- **Rules and counts, not the LLM.** A signal is already structured, so it maps
  straight to one manifest capability. The model would add cost, latency and
  nondeterminism, and it would need the user's behaviour sent to a provider.
- **Suggest, never apply.** The widget shows a suggestion in the chat panel. Only
  **Hide it** sends anything, and that goes to `POST /suggestions/accept`, which
  runs the same governance, permission and widget-support checks as the chat
  and then stores one version that Undo can revert.
- **Private by default.** The counts stay in the browser's `localStorage`, scoped
  to the signed user and project, for 30 days at most. One click deletes them and
  turns the feature off.
- **Start with one signal:** a column removed from the work-package table by
  hand. It is the strongest and clearest signal, and it maps 1:1 to the 26
  `column_hide_*` capabilities. The prototype implements it end to end.

## 1. Signals we can capture

All of these can be read by the widget alone. "Maps to" is the capability the
signal could lead to; without one, a signal has nothing to suggest.

| Signal | How the widget sees it | Strength | Maps to | Decision |
|---|---|---|---|---|
| **Same column removed by hand** | `query_props.c` in the URL vs. the columns of the saved/default query | Strong: a deliberate act, repeated | `column_hide_*` (26) | **Prototype** |
| Same filter applied every visit | `query_props.f` vs. the saved query's filters | Strong | `set_query` capabilities (T4.3): "only my tasks", "only open", "overdue" | **Built in T5.2** (single-filter capabilities; not "overdue") |
| Same sort / grouping every visit | `query_props.t` / `query_props.g` | Strong | `set_query` sort and group capabilities | **Built in T5.2** |
| Column added by hand every visit | Columns in `query_props.c` that are not in the saved query | Strong | `column_toggle_*` / `column_show_*` | **Built in T5.2** |
| View switches (list → Gantt / board) | Path on each widget load (`/work_packages`, `/gantt`, `/boards`) | Medium | `select_view`, but it is a one-off navigation that is never replayed, so there is no lasting change to offer | Later: needs a "default view" change first |
| Repeated navigation (overview → work packages, every visit) | Sequence of paths per visit | Weak: shows a habit, not a wish to change the page | Nothing in the manifest (no "landing page" change) | No |
| Dwell time / ignored widgets | Page Visibility API, scroll position | Weak and noisy: a long time on a page can mean interest or confusion | Weak link to `toggle_visibility` | No: highest privacy cost, lowest value |

How the strong signals work: when the user changes the table, OpenProject
pushes the whole query into the URL as `query_props`
(`frontend/src/app/features/work-packages/components/wp-list/wp-list-checksum.service.ts`,
`maintainUrlQueryState`), with the column ids in `c`
(`url-params-helper.ts`). The widget compares that with the query it already
reads for T4.1 (`GET /api/v3/projects/{id}/queries/default` or
`/api/v3/queries/{query_id}`). The widget only ever **adds** columns to
`query_props`, so a saved column that is missing was removed by the user. Changes
made by the assistant can never be counted as the user's.

## 2. From signal to Intent JSON

**Rules and counts.** Each signal type has a rule that names the capability and
a threshold that decides whether to suggest it:

- A **visit** is one page load of the list. Changing the table several times in
  one visit counts once. That keeps "always" separate from "fiddled a lot today".
- **Suggest when** the column was missing in **at least 3 of the last 5 visits**
  and in **at least 60%** of them. A one-off change never triggers it. A weekly
  user sees the suggestion in their third week, a daily user on their third day.
- **Confidence** = `occurrences / visits`. It goes into the Intent's
  `confidence`, which is built with the existing `intent_for_capability`, so the
  intent has the same shape as a fast-path match:

```json
{
  "action": "hide",
  "target_capability_id": "column_hide_author",
  "destination": null,
  "confidence": 0.6,
  "clarification_question": null
}
```

**Where the threshold lives.** The threshold only decides whether the
widget *asks*. The service does not trust the counts (any browser can send
any numbers), and it does not need to. Accepting a suggestion is an explicit
request from the user, just like typing "hide the author column", so the
service's gates are what keep it safe. The service does check that the counts
are consistent (`occurrences ≤ visits`) and logs the confidence for evaluation.

**Why not the LLM.** We considered sending a usage summary to the model and
letting it pick a capability. We rejected that:

- The mapping is already exact. A model can only make it worse.
- Every suggestion would cost a model call and around a second of latency.
- The user's behaviour would leave the server for a third-party provider, which
  is the main privacy cost we want to avoid.
- Two runs could suggest different things, so the suggestions could not be tested.

If later signals are harder to map (for example a mix of filters), the model
can be asked to *word* a suggestion. It should still never choose the change.

**Cost of mistakes.** A wrong suggestion costs the user one click ("Not now"), but
a stream of them erodes trust in the assistant. So at most one suggestion is
open at a time, "Not now" snoozes that column for a week, and a column the
assistant already hides is never suggested again.

## 3. Suggest vs. apply

```
observe (widget) ──► count (localStorage) ──► rule met? ──► suggestion card
                                                               │
                         ┌──────────────┬──────────────────────┼─────────────────┐
                         ▼              ▼                      ▼                 │
                     "Hide it"      "Not now"          "Stop suggestions"        │
                         │          snooze 7 days      delete signals,           │
                         │          (nothing sent)     opt out (nothing sent)    │
                         ▼                                                       │
        POST /suggestions/accept {column, occurrences, visits}                    │
                         │                                                       │
   manifest capability ─► schema ─► safety ─► RBAC ─► widget can apply ─► store   │
                         │                                    (one version, Undo)
                         ▼
             same reply as /intent; widget applies it
```

How the acceptance criterion holds:

1. **The widget never applies a change without a click.** Observing only reads and
   counts. The only code that sends a change is the **Hide it** handler. Tests
   check that three qualifying visits produce a card and no request to
   `/intent` or `/suggestions/accept`, and that the table CSS is unchanged.
2. **The service cannot be tricked into an arbitrary change.** The request
   carries a column id and two counts, never a `ui_change` (extra fields are
   rejected with `422`). The change comes from the manifest, as on the fast path.
3. **Same gates, same store, same Undo.** `route_proposal` runs the schema,
   safety and permission gates and the widget-support check. A rejection stores
   nothing and the user sees the reason.

## 4. Privacy

| Question | Answer |
|---|---|
| What is stored? | Per user and project, in the browser's `localStorage` (`aiw-signals:<user_id>:<project_id>`): timestamps of up to 20 recent visits to the list, which of those visits each signal was seen in (a column removed or added, or one of the filters, sorts and groupings a capability applies, such as "assigned to me"), and snoozes. Other filters are not recorded, so no filter values that could name people or work. No work-package data, no table contents, no other URLs, no dwell times. |
| Where? | Only in that browser. Nothing goes to the service or OpenProject until the user accepts. Then only the column id and two counts are sent. The service logs them with `channel: "implicit"` but keeps no signal history. |
| For how long? | 30 days, rolling. Older visits are dropped on every visit. A snooze lasts 7 days. |
| Shared computers | Keyed by the user id OpenProject signs into the page. Without a signed user, nothing is recorded. |
| How is it turned off? | **Stop suggestions** on any suggestion, or the **Suggest changes I repeat** switch in the panel, deletes the user's signals for every project in that browser and records the opt-out; the switch turns it back on. **Delete what you noted** deletes the counts and keeps suggestions on. An administrator turns it off for everyone in Administration → Plugins → Adaptive intent widget, which renders `data-implicit-signals="off"` on the widget root. |
| What's missing | The opt-out following the user across browsers. Turning suggestions back on (a switch in the panel), the welcome line and the administrator setting were added in T5.3. |

Keeping the counts in the browser is a deliberate choice for this phase.
Server-side storage would let suggestions follow the user across devices. It
would also make us hold behavioural data, which needs a retention job, an export
and deletion path, and an entry in the privacy notice. That isn't worth it until
the user study shows people want the suggestions.

## 5. Prototype

What it does: remove the **Author** column from the work-package table by hand
on three visits, and the chat launcher gets a dot. The panel shows:

> You hid the Author column on 3 of your last 3 visits. Hide it for you?
> **[Hide it]** [Not now] [Stop suggestions]

**Hide it** stores and applies `column_hide_author` (`Done: Hide the Author
column (version …).`), and Undo reverts it.

| Part | File |
|---|---|
| Signal capture, rule, suggestion card, opt-out | `widget/adaptive-intent-widget.js` (search "Implicit signals") |
| Card styles | `widget/adaptive-intent-widget.css` |
| Signal model and capability lookup | `adaptive_ui_service/app/services/implicit_signals.py` |
| `POST /suggestions/accept` | `adaptive_ui_service/app/routes/suggestions.py` |
| Contract | `adaptive_ui_service/CONTRACTS.md` → "Implicit signals (T4.7 spike)" |
| Tests | `widget/tests/adaptive-intent-widget.test.js` (10 tests), `adaptive_ui_service/tests/test_suggestions.py` (12 tests) |

### Demo script (sprint review)

1. Start OpenProject and the service as usual and sign in as a project member.
   Open **Work packages** in a project whose default table shows Author.
2. Remove the Author column with the table's column settings. **Don't save the
   query.** The URL now has `query_props` without `author`.
3. Repeat step 2 on two more visits (reload, or go to the overview and back,
   then remove it again). On the third visit the launcher shows a dot.
4. Open the chat: the suggestion is there. Press **Hide it**. The column is
   hidden by the assistant and the reply names the version.
5. Press **Undo** to show it is a normal change. Then show **Not now** and
   **Stop suggestions** on a second run.

To skip the three visits, seed the counts in the browser console (user 4,
project 1; adjust to yours), then reload with Author removed:

```js
const t = Date.now() - 60000;
localStorage.setItem("aiw-signals:4:1", JSON.stringify({
  visits: [t, t + 1], hidden: { author: [t, t + 1] }, snoozed: {} }));
```

### Verified live (T5.3)

`widget/e2e/implicit-signals.e2e.js` runs this demo script in a live OpenProject
with Playwright: the column hidden by hand on three visits, **Hide it**, **Undo**,
**Not now**, **Stop suggestions**, and the T5.3 settings. All 20 checks passed;
the result is in [`implicit-signals-e2e.md`](../evaluation/implicit-signals-e2e.md).

## Update: more signals (T5.2)

S5-a and S5-b are built. The widget now counts four more signals the same way
as the prototype (3 of the last 5 visits, at least 60%, one suggestion at a time):

| Signal | Seen as | Suggestion | Capability |
|---|---|---|---|
| Column added by hand | a column in `query_props.c` the saved query lacks | "You added the Story points column on 3 of your last 3 visits. Show it for you?" **[Show it]** | `column_toggle_*`, `column_show_*` |
| Filter applied by hand | a filter in `query_props.f` the saved query lacks | "You filtered the table to only work assigned to you on 3 of your last 5 visits. Show only work assigned to you every time?" **[Yes, every time]** | single-filter `set_query` capabilities |
| Sort chosen by hand | a first sort criterion in `query_props.t` other than the saved one | "You sorted the table by due date …" | `query_sort_*` |
| Grouping chosen by hand | a `query_props.g` other than the saved one | "You grouped the table by status …" or "You removed the grouping …" | `query_group_*`, `query_ungroup` |

Decisions made while building it:

- **The widget only records query changes it can suggest.** A filter such as
  "type is Bug" has no capability, so suggesting it would only end in "I can't
  make that change". The widget keeps a table of the 18 filters, sorts and
  groupings that a `set_query` capability applies (`QUERY_SIGNAL_LABELS`, which
  also words the suggestion) and ignores the rest. This also keeps filter values
  that could name people or work out of `localStorage`. A service test parses
  the table and checks it matches the manifest in both directions, so it cannot
  drift.
- **Not reachable from a signal:** `query_filter_overdue` (two filters at once)
  and the capabilities that remove filters (`query_filter_everyone`,
  `query_filter_clear_dates`). A removed filter is a weaker signal and its
  capability can remove more than the user did.
- **The assistant's own changes are never counted.** The widget writes the
  assistant's `set_query` changes and shown columns into `query_props`; any
  difference that matches an active change from `/diffs/active` is skipped when
  counting and when suggesting.
- **Storage:** counts are now kept per signal key (`seen`, for example
  `column_hidden:author` or `filter:assigneeOrGroup:=:me`) instead of per hidden
  column. Counts saved by the prototype are read as `column_hidden`, so nobody
  loses progress.
- **Service:** `implicit_signals.py` has one model per type, and
  `POST /suggestions/accept` takes any of them (a discriminated union on `type`).
  Each model finds its capability by exact match, so the change still always
  comes from the manifest and runs through the same governance, RBAC and
  widget-support checks.

Tests: `widget/tests/adaptive-intent-widget.test.js` (8 new: each signal type,
accepting, Not now, the assistant's own changes, unsupported changes, prototype
counts) and `adaptive_ui_service/tests/test_suggestions.py` (21 new).

The column flow was verified live in T5.3 (S5-e). The filter, sort and group
signals are covered by the widget and service tests only.

## Tasks for Sprint 5

| # | Task | Effort |
|---|---|---|
| S5-a | **Filter, sort and group signals.** Count `query_props.f`, `t` and `g` against the saved query the same way, and map them to the T4.3 `set_query` capabilities. Extend `implicit_signals` with one signal model per type. **Done in T5.2.** | M |
| S5-b | **Column-added signal.** The opposite direction of the prototype → `column_show_*`. **Done in T5.2.** | S |
| S5-c | **Settings and transparency.** A toggle in the chat panel to turn suggestions back on, and one line in the welcome message. Add a plugin setting that renders `data-implicit-signals="off"` so an administrator can disable it. **Done in T5.3.** | S |
| S5-d | **Measure it.** Log shown / accepted / not now / stop (counts only) and add acceptance rate to `docs/evaluation/`. Tune the 3-of-5 threshold from real data. | S |
| S5-e | **Live end-to-end check.** A Playwright (or manual, scripted) run in OpenProject covering the demo script, including Undo. **Done in T5.3.** | S |
| S5-f | **Decide on server-side storage.** Only if the user study asks for cross-device suggestions. It needs retention, deletion and a privacy-notice entry. | spike |

Not planned: dwell time and navigation sequences (weak signal, high privacy
cost), and view switches until a lasting "default view" change exists.
