# Component slots: live end-to-end run (T6.8)

`widget/e2e/component-slots.e2e.js` checks the page slots of
`widget/component-slots.js` in a real OpenProject with Playwright (Chromium). It
covers:

1. Every slot in the list in [CONTRACTS.md](../../adaptive_ui_service/CONTRACTS.md#page-slots-t68):
   a count card placed there, visible and finished loading, then removed with nothing
   left behind (what Undo does).
2. The T6.1 example specs, each on its own page and slot.
3. In-page navigation: opening a work package's details from the table (Angular, no
   page load) mounts the details panel's component and keeps the table's.
4. A slot missing from the page: reported as `missing_slot`, with no script error.
5. No script errors on any page after signing in.
6. The table, board or calendar of the list pages stays in view under the components.
   Added on 2026-12-26, after the run below: on the work-package page the component had
   pushed the table off the screen.

A slot passes when its component is placed there and visible. The component's own
state (`ready`, `empty`, `error` or still `loading`) is in the detail column: data
comes from the renderer (T6.7) and depends on the instance's data and speed.

The components come from the slots module directly, so the adaptive UI service does
not need to run. The chat's wording for an unplaced component is covered by the widget
tests.

## Running it

The project needs at least one work package, one board and, ideally, one saved
calendar (without one the script uses `calendars/new`). The account must sign in
without a second factor.

```bash
cd frontend && npx playwright install chromium && cd ..
OP_LOGIN=… OP_PASSWORD='…' OP_PROJECT=demo-project node widget/e2e/component-slots.e2e.js
```

| Variable | Default | |
|---|---|---|
| `OP_URL` | `http://localhost:3000` | OpenProject |
| `OP_LOGIN`, `OP_PASSWORD` | | A member of the project. Required. |
| `OP_PROJECT` | `demo-project` | Project identifier |
| `HEADED` | | `true` to watch the browser |

The script replaces the result below and exits with 1 if any check fails. It changes
nothing in OpenProject.

<!-- e2e-result -->

## Result: 42 of 42 checks passed

Run 2026-12-23T15:04:27.736Z against http://localhost:3000, project `demo-project`.

| Result | Check | Detail |
|---|---|---|
| Pass | work_packages / page_top at /projects/demo-project/work_packages | placement placed, visible, state ready, in div |
| Pass | /projects/demo-project/work_packages: removing the components leaves nothing behind | 0 left |
| Pass | work_packages / page_top at /projects/demo-project/work_packages/details/1/overview | placement placed, visible, state ready, in div |
| Pass | work_package / details_panel at /projects/demo-project/work_packages/details/1/overview | placement placed, visible, state ready, in div |
| Pass | example project-team (work_package / details_panel) at /projects/demo-project/work_packages/details/1/overview | placement placed, visible, state ready, in div |
| Pass | /projects/demo-project/work_packages/details/1/overview: removing the components leaves nothing behind | 0 left |
| Pass | work_package / page_top at /projects/demo-project/work_packages/1/activity | placement placed, visible, state ready, in div |
| Pass | work_package / page_bottom at /projects/demo-project/work_packages/1/activity | placement placed, visible, state ready, in div |
| Pass | work_package / details_panel at /projects/demo-project/work_packages/1/activity | placement placed, visible, state ready, in div |
| Pass | example project-team (work_package / details_panel) at /projects/demo-project/work_packages/1/activity | placement placed, visible, state ready, in div |
| Pass | /projects/demo-project/work_packages/1/activity: removing the components leaves nothing behind | 0 left |
| Pass | gantt / page_top at /projects/demo-project/gantt | placement placed, visible, state ready, in div |
| Pass | example milestones-due (gantt / page_top) at /projects/demo-project/gantt | placement placed, visible, state empty, in div |
| Pass | /projects/demo-project/gantt: removing the components leaves nothing behind | 0 left |
| Pass | boards / page_top at /projects/demo-project/boards/3 | placement placed, visible, state ready, in div |
| Pass | example open-bugs-board (boards / page_top) at /projects/demo-project/boards/3 | placement placed, visible, state error, in div |
| Pass | /projects/demo-project/boards/3: removing the components leaves nothing behind | 0 left |
| Pass | calendar / page_top at /projects/demo-project/calendars/new | placement placed, visible, state ready, in div |
| Pass | /projects/demo-project/calendars/new: removing the components leaves nothing behind | 0 left |
| Pass | project_overview / page_top at /projects/demo-project | placement placed, visible, state ready, in div#content-body |
| Pass | project_overview / page_bottom at /projects/demo-project | placement placed, visible, state ready, in div#content-body |
| Pass | example open-versions (project_overview / page_bottom) at /projects/demo-project | placement placed, visible, state empty, in div#content-body |
| Pass | example status-pie (project_overview / page_top) at /projects/demo-project | placement placed, visible, state ready, in div#content-body |
| Pass | /projects/demo-project: removing the components leaves nothing behind | 0 left |
| Pass | my_page / page_top at /my/page | placement placed, visible, state ready, in div#content-body |
| Pass | my_page / page_bottom at /my/page | placement placed, visible, state ready, in div#content-body |
| Pass | example my-open-tasks (my_page / page_bottom) at /my/page | placement placed, visible, state empty, in div#content-body |
| Pass | example overdue-card (my_page / page_top) at /my/page | placement placed, visible, state ready, in div#content-body |
| Pass | /my/page: removing the components leaves nothing behind | 0 left |
| Pass | time_tracking / page_top at /my/work | placement placed, visible, state ready, in div#my-work-list-component |
| Pass | time_tracking / page_bottom at /my/work | placement placed, visible, state ready, in turbo-frame#my-work-view |
| Pass | example hours-by-project (time_tracking / page_bottom) at /my/work | placement placed, visible, state empty, in turbo-frame#my-work-view |
| Pass | example week-time-entries (time_tracking / page_top) at /my/work | placement placed, visible, state empty, in div#my-work-list-component |
| Pass | /my/work: removing the components leaves nothing behind | 0 left |
| Pass | meetings / page_top at /projects/demo-project/meetings | placement placed, visible, state ready, in div#content-body |
| Pass | meetings / page_bottom at /projects/demo-project/meetings | placement placed, visible, state ready, in div#content-body |
| Pass | example upcoming-meetings (meetings / page_top) at /projects/demo-project/meetings | placement placed, visible, state error, in div#content-body |
| Pass | /projects/demo-project/meetings: removing the components leaves nothing behind | 0 left |
| Pass | Before in-page navigation, only the table's component shows | table placed, details panel elsewhere |
| Pass | After opening the details panel in the page, its component appears and the table's stays | both shown, no page load |
| Pass | A slot missing from the page is reported, without an error | placement unplaced, reported missing_slot |
| Pass | No script errors on any page |  |
