# Component edits E2E (T7.8)

Run on 2026-12-26 against http://localhost:3000 with the service at http://localhost:8000,
project `demo-project`. 11 of 11 checks passed.

Request typed in the chat: "Add a table of the open work packages above the table where I can change their status"

| Result | Check | Detail |
|---|---|---|
| pass | the project has work packages to edit | 1 found |
| pass | the chat adds an editable component | library |
| pass | Add places it on the page with editable status cells | open-work-packages |
| pass | the status choices come from the work package's form | 5 choices |
| pass | the change is confirmed with its old and new value | Change Status of "Slot survey test work package" from New to In progress? |
| pass | the edit is saved through POST /actions/run | Saved: Status of "Slot survey test work package" is now In progress. |
| pass | OpenProject holds the new status | #1: New → In progress |
| pass | the chat offers to undo the edit | Status of "Slot survey test work package" is now In progress. Undo changes it back. |
| pass | Undo in the chat writes the old status back | Undid your edit: Status of "Slot survey test work package" is back to New. |
| pass | the next Undo removes the component again | Undid the last change. Your view is back to the default. |
| pass | no script errors on the page |  |

This run found the component in the test account's library (T6.3), so it was placed at
once. The run before it, the first after a clean start, generated the component and
showed the preview with Add; it passed the same steps (10 of 11, the 11th being an
error thrown by OpenProject's own sign-in page, which the script no longer counts).

## Running it

OpenProject, the adaptive UI service (migrated to the latest revision) and its database
must be up, with the service on the same host name as OpenProject so the browser sends
the OpenProject session cookie with each edit (T7.4). The account must be able to edit
work packages in the project and must not use two-factor authentication.

    OP_LOGIN=… OP_PASSWORD=… OP_PROJECT=demo-project node widget/e2e/component-edits.e2e.js

`HEADED=true` shows the browser. `E2E_REQUEST` changes what is typed in the chat.
The run changes one work package's status and puts it back, and leaves no component.
