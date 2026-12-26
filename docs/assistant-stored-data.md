# What the assistant stores

This note covers what the adaptive assistant keeps about a user's conversations, where,
and for how long. The request and reply formats are in
[`adaptive_ui_service/CONTRACTS.md`](../adaptive_ui_service/CONTRACTS.md#conversations-t711).

## Conversations (service database)

| What | Kept until |
|---|---|
| Each conversation: the user's OpenProject user id, the project id, the page's URL path, a title (the first request, or the name the user gave it), when it was started and last used | the user deletes it, deletes all conversations, or it has not been used for **90 days** |
| Each message: who sent it (the user or the assistant), its text, and for an applied change the change's name and version id | deleted with its conversation |

- Only signed users' conversations are kept; the service knows the user from the
  signed user assertion OpenProject gives the widget.
- A user can reach only their own conversations. Nobody else sees them through the
  assistant, administrators included.
- The 90 days count from the last message. Expired conversations of every user are
  deleted the next time any conversation list is read.
- On the Assistant page (`/my/assistant`), **Delete** removes one conversation with all
  its messages, and **Delete all conversations** removes every one of the user's
  conversations. Both delete the rows from the database; nothing is kept for undo.
- The service's logs record conversation ids, user ids and project ids, never message
  text.

## In the browser

| What | Where | Kept until |
|---|---|---|
| A copy of the current conversation (up to 50 messages), so it shows at once on the next page | `sessionStorage`, per user and project | the tab is closed |
| Counts of changes the user repeats on the work-package list (suggestions) | `localStorage`, per user and project | 30 days, or **Delete what you noted** on the Assistant page |

These never leave the browser, except a suggestion's one signal when it is shown or
answered (see CONTRACTS.md, Implicit signals).

## Not covered here

Applied layout changes, components and edits are part of the user's change history (the
diff store, the component library and the edit log). They are kept so Undo works and are
not deleted with a conversation.
