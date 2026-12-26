# T5.6: Recruitment and schedule

Participants for the [user study](user-study.md) (section 8). **Only ids go in
this repo.** The list linking names and contact details to ids is kept on the
team's private drive, apart from the data, and is deleted after grading.

## Before recruiting

- [ ] Ethics: the advisor's answer on whether the department needs an ethics
      review is recorded in `user-study.md`, section 8.
- [ ] The pilot is done and its protocol changes are agreed
      ([pilot-notes.md](pilot-notes.md)).
- [ ] Information sheet and consent form ready, including the date after which
      data can no longer be withdrawn.
- [ ] Information sheet says that conversations with the assistant are stored and
      deleted at the end of each session (`user-study.md`, Consent and Data).
- [ ] Notice posted in the department's channels and courses; invitations sent
      through the advisor's and the team's contacts.

## Screener

Asked before a participant is given an id. Anyone who fails the first three is
thanked and not invited.

1. Do you plan or track work in a tool such as OpenProject, Jira, Trello or MS
   Project, at least now and then? (yes / no)
2. Are you a member of the team, or have you seen the assistant during its
   development? (must be no)
3. Did you take part in the pilot? (must be no)
4. Have you used OpenProject before? (yes / no) — keep a mix
5. Which of the session slots below can you make?

## Participants

Ids are given in sign-up order, so the group follows from the id (P01 → group
1, P02 → group 2, …), as section 2 of the protocol requires. 16 are planned and
12 is the minimum. A participant who drops out before their session keeps their
id, marked *withdrawn*, and the next sign-up takes the next id. A participant
excluded for a technical failure is replaced from the same group, as section 9
says.

| Id | Group | First | Second | OpenProject user? | Slot | Status |
|---|---|---|---|---|---|---|
| P01 | 1 | Plain, A | Assistant, B | | | open |
| P02 | 2 | Plain, B | Assistant, A | | | open |
| P03 | 3 | Assistant, A | Plain, B | | | open |
| P04 | 4 | Assistant, B | Plain, A | | | open |
| P05 | 1 | Plain, A | Assistant, B | | | open |
| P06 | 2 | Plain, B | Assistant, A | | | open |
| P07 | 3 | Assistant, A | Plain, B | | | open |
| P08 | 4 | Assistant, B | Plain, A | | | open |
| P09 | 1 | Plain, A | Assistant, B | | | open |
| P10 | 2 | Plain, B | Assistant, A | | | open |
| P11 | 3 | Assistant, A | Plain, B | | | open |
| P12 | 4 | Assistant, B | Plain, A | | | open |
| P13 | 1 | Plain, A | Assistant, B | | | open |
| P14 | 2 | Plain, B | Assistant, A | | | open |
| P15 | 3 | Assistant, A | Plain, B | | | open |
| P16 | 4 | Assistant, B | Plain, A | | | open |

Status: *open* → *screened* → *scheduled* → *done* (or *withdrawn* /
*excluded*, with the reason in the notes below).

## Session schedule (February)

Sessions take about 45 minutes, plus 15 minutes to reset the machine and the
study project. One slot is an hour; at most three a day so the facilitator stays
fresh.

| Slot | Date | Time | Room | Facilitator | Note taker | Id |
|---|---|---|---|---|---|---|
| S01 | | | | | | |
| S02 | | | | | | |
| S03 | | | | | | |
| S04 | | | | | | |
| S05 | | | | | | |
| S06 | | | | | | |
| S07 | | | | | | |
| S08 | | | | | | |
| S09 | | | | | | |
| S10 | | | | | | |
| S11 | | | | | | |
| S12 | | | | | | |
| S13 | | | | | | |
| S14 | | | | | | |
| S15 | | | | | | |
| S16 | | | | | | |
| Spare 1 | | | | | | |
| Spare 2 | | | | | | |

## After each session

1. Export the recorder in both conditions and check the files:
   `python -m scripts.check_study_records study-P<nn>-baseline.json
   study-P<nn>-assistant.json --sus sus.csv`. It must say *Complete*; a problem
   is noted below and, if a whole condition is lost, the participant is replaced.
2. Copy the exports and the SUS sheet to the private drive, then clear the
   browser.
3. Set the participant's status here.

## Notes

| Id | Note |
|---|---|
| | |
