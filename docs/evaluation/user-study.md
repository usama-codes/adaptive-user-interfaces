# T4.9: User study protocol

Status: **draft for review.** Fix it before the Evaluate phase starts in early
February. After the review and the pilot, changes are made only by agreement of
all three members, and each one is recorded in [Changes](#changes) with its reason.

| Review | By | Date | Result |
|---|---|---|---|
| Protocol | Member 1 | | |
| Protocol | Member 2 | | |
| Protocol | Member 3 | | |
| Protocol | Advisor (next review) | | |
| Pilot | See [pilot-notes.md](pilot-notes.md) | | |

## 1. Goal

The study measures proposal objectives 1–4. It compares plain OpenProject with
OpenProject plus the adaptive assistant on the same kinds of task.

| # | Objective | Measure | Target |
|---|---|---|---|
| 1 | Faster tasks | Time on task, assistant vs. plain | **−20%** or better |
| 2 | Fewer clicks | Clicks per task, assistant vs. plain | **−30%** or better |
| 3 | Tasks succeed | Tasks completed with the assistant | **≥ 85%** |
| 4 | Usable | SUS score of the assistant condition | **≥ 70** |

Objective 5 (no unsafe change) is measured separately, in T4.8.

## 2. Design

- **Within subjects.** Every participant does the tasks in both conditions:
  - **Plain:** OpenProject with no assistant.
  - **Assistant:** OpenProject with the chat widget. The participant may use the
    widget, OpenProject's own controls, or both.
- **Two matched task sets, A and B.** A task in A and its partner in B are the
  same kind of change on a different column, filter or widget. No one does the
  same task twice, so the second condition does not gain from having just done it.
- **Counterbalanced.** Participants are assigned in turn to four groups, so each
  condition and each task set comes first equally often:

  | Group | First | Second |
  |---|---|---|
  | 1 | Plain, set A | Assistant, set B |
  | 2 | Plain, set B | Assistant, set A |
  | 3 | Assistant, set A | Plain, set B |
  | 4 | Assistant, set B | Plain, set A |

- Within a condition, tasks run in order T1–T8 (simple to compound), after the
  practice task P.

## 3. Tasks

All tasks are on the work package list or the overview of the participant's
own study project ([setup](#6-setup)). Each one starts from the start state given
below. The participant gets a task card with the **scenario** only, never the
words of the change or the name of a menu, so the card favours neither condition.

**Start state of the work package list:** the default list, with filter
Status = open and the default columns (ID, Subject, Type, Status, Assignee,
Priority), not grouped and not sorted. Before every task, the facilitator brings
the page back to this state outside the timed part:
- plain: open *Work packages* from the project menu, which discards the unsaved
  changes;
- assistant: press *Undo* in the widget until the list is back to default.

**Fairness rule (acceptance criterion):** every task can be done in plain
OpenProject. The plain path below is the shortest one we know. The pilot checks
it on the study build, and any path that fails there is replaced before the study.

| # | Kind | Set A: scenario on the card | Set B: scenario on the card | Done when (success criterion) |
|---|---|---|---|---|
| P | Practice (not scored) | "You never look at the version. Show it in the list." *(Version column)* | same as A | Version column visible |
| T1 | Hide a column | "Priority doesn't matter in this project. Remove it from the list." | "Every item here is a task. You don't need to see the type." | Priority (A) / Type (B) column not shown |
| T2 | Show a column | "You plan by deadlines. Show the finish date of each item in the list." | "You want to see when each item starts. Show that in the list." | Finish date (A) / Start date (B) column shown |
| T3 | Personal filter | "Show only the work assigned to you." | "Show only the items you created yourself." | Only the participant's work packages: filter Assignee (or Assignee or group) = me (A); Author = me (B) |
| T4 | Status filter | "Your manager asks what is already finished. Show the closed items instead of the open ones." | "Show every item, open and closed." | Status filter is *closed* (A) / Status filter removed or *all* (B) |
| T5 | Sort | "Sort the list so the item that is due first is at the top." | "Sort the list so the item changed most recently is at the top." | Sorted by Finish date ascending (A) / Updated on descending (B) |
| T6 | Group | "Group the list by status." | "Group the list by type." | Grouped by Status (A) / Type (B) |
| T7 | Compound | "Set up your morning view: only your own work, grouped by status, without the Priority column." | "Set up your review view: only items you created, grouped by priority, without the Assignee column." | All three parts of the scenario hold |
| T8 | Overview | "On the project overview, you never read the news. Get rid of it, and put the members list at the top." | "On the project overview, get rid of the project description, and put the news at the top." | News widget gone and Members first (A); Description gone and News first (B) |

**Plain path per task** (the shortest known path, to be checked in the pilot):

| # | Plain OpenProject |
|---|---|
| P | Table settings (⋯) → *Insert columns* → add Version → Apply |
| T1 | Click the column header → *Hide column* |
| T2 | Table settings (⋯) → *Insert columns* → add Finish date / Start date → Apply |
| T3 | *Filter* → *+ Add filter* → Assignee / Author → value *me* |
| T4 | *Filter* → Status operator → *closed* (A) / remove the Status filter or set it to *all* (B) |
| T5 | Table settings (⋯) → *Sort by* → Finish date ascending / Updated on descending → Apply. Neither column is shown by default, so the column header can't be used. |
| T6 | Table settings (⋯) → *Group by* → Status / Type |
| T7 | T3 + T6 + T1 |
| T8 | Overview → the News / Description widget's menu (⋯) → *Remove widget*, then drag Members / News to the top by its drag handle. Plain OpenProject changes the overview for every member of the project, while the assistant changes it only for the participant. On the participant's own study project the visible result is the same. |

**With the assistant**, the participant may type anything. One message can do
any task: T7 and T8 as one composite request or as several messages. What the
participant types is not given or coached.

**Not included:**
- Switching to Gantt or a board: one click in the plain project menu, so there is
  nothing to measure.
- Changes the assistant cannot make (work package data, settings), since they
  can't be compared.
- Restricted changes: these are covered by T4.8.

## 4. Measures

| Measure | How | Recorded by |
|---|---|---|
| **Time on task** | From *Start* (the facilitator hands over the card and presses Start) to *Done* (the participant says "done" and the end state matches the success criterion) | Study recorder |
| **Clicks** | Every mouse click on the page during the task, in OpenProject and in the widget. Clicks on the recorder bar are not counted. Pressing Enter to send a chat message is a message, not a click. | Study recorder |
| Assistant clicks, messages, assistant outcomes (ok / rejected / fallback / error) | Clicks inside the widget, chat messages sent, and the result of each message | Study recorder (assistant condition) |
| Page loads | Pages opened during the task | Study recorder |
| **Success** | The end state matches the success criterion **within 4 minutes** with **no hint** from the facilitator. The facilitator presses *Done* (success) or *Failed*. | Facilitator, against the table above |
| **SUS** | The 10-item System Usability Scale, after each condition | Participant, on paper or a form |
| Comments | Think-aloud is off during timed tasks. Two open questions at the end. | Facilitator notes |

**Rules during a timed task:**
- The facilitator answers questions only with "Do what you would normally do."
  Any other help is a hint, and the task counts as failed (its time is still
  kept).
- At 4 minutes the facilitator stops the task and presses *Failed*.
- If the participant says "done" but the end state is not reached, the
  facilitator says "Please check the task again" once and keeps the timer
  running. That is not a hint.
- If a service error stops the assistant (error result), the task still counts.
  The facilitator writes it in the notes and we report such tasks separately.

### The study recorder

The study build turns the recorder on with an environment variable for
OpenProject:

```bash
ADAPTIVE_UI_STUDY=baseline   # plain OpenProject: recorder only, no assistant code is loaded
ADAPTIVE_UI_STUDY=assistant  # widget plus recorder
# unset / any other value      a normal build: no recorder
```

The recorder (`widget/study-recorder.js`) is a small bar in the bottom-left
corner, operated by the facilitator. It has:
- the participant id, task set and task;
- *Start*, then *Done* or *Failed*;
- *Export*, which downloads `study-<participant>-<condition>.json`;
- *Clear*.

Records are kept in the browser's local storage until exported, and they
survive page loads. A record holds only:
- ids, condition, task and outcome;
- start time and duration;
- counts.

It holds **no page content and no chat text**.

Restart OpenProject with the other value between a participant's two
conditions. Export and then clear after every session.

`scripts/check_study_records.py` checks the exports of a session before they
are used. It reports a missing or repeated task, a condition that wasn't
exported, the same task set in both conditions, assistant activity in the plain
condition and a task marked done after the 4-minute limit. It also prints the
per-task table and the SUS scores. Recruitment, ids and the session schedule
are in [recruitment.md](recruitment.md).

## 5. SUS questionnaire

After each condition the participant rates each statement from 1 (strongly
disagree) to 5 (strongly agree). In the plain condition, "this system" is
OpenProject; in the assistant condition, it is OpenProject with the assistant.

1. I think that I would like to use this system frequently.
2. I found the system unnecessarily complex.
3. I thought the system was easy to use.
4. I think that I would need the support of a technical person to be able to use this system.
5. I found the various functions in this system were well integrated.
6. I thought there was too much inconsistency in this system.
7. I would imagine that most people would learn to use this system very quickly.
8. I found the system very cumbersome to use.
9. I felt very confident using the system.
10. I needed to learn a lot of things before I could get going with this system.

Scoring (Brooke, 1996):
- An odd item contributes *score − 1*; an even item contributes *5 − score*.
- The sum (0–40) × 2.5 gives 0–100.
- An unanswered item gets the neutral 3, and this is noted.

**Open questions at the end:**
1. What was the hardest moment in either condition, and why?
2. When would you use the assistant, and when would you not?

## 6. Setup

- **Build:** the release candidate tagged for the study, the same commit in both
  conditions. OpenProject runs with `ADAPTIVE_UI_STUDY` set, plus the assistant
  service and its diff store.
- **Machine:** one laptop with an external mouse, a 1920×1080 screen, Chrome at
  100% zoom, and a clean profile per participant (local storage and assistant
  history empty).
- **Study project per participant:** a copy of the Demo project named
  `Study P<nn>`. The participant is a new user `p<nn>` with the *Project admin*
  role in that project only.
  - That role holds every permission the tasks need, in both conditions:
    editing the overview, `manage_dashboards`, `view_work_packages`.
  - The facilitator assigns 4 work packages to `p<nn>` and makes `p<nn>` the
    author of 3 others, so T3 and T7 show a non-empty list.
  - At least 3 work packages have a finish date in the next two weeks, and at
    least 2 are closed.
  - The overview shows the News, Members and Project description widgets.
- **Assistant service:** the study configuration with `FAST_PATH_THRESHOLD=0.80`
  and the slow path on. The model and provider are written into the session log,
  and are the same for every participant.

## 7. Session script (about 45 minutes)

1. **Welcome (3 min).** Information sheet, consent form, questions. Nothing
   starts without a signed form.
2. **Background (2 min).** Background questions: age range, role, how often they
   use project management tools, whether they have used OpenProject, and whether
   they use chat assistants.
3. **First condition (15 min).**
   - Assistant condition only: a 1-minute explanation of the assistant from a
     fixed script ("Ask in your own words for a change to how this page looks;
     *Undo* takes the last change back").
   - Practice task P, not scored.
   - T1–T8 of the assigned set.
   - SUS.
4. **Short break (2 min).** The facilitator switches the build.
5. **Second condition (15 min).** Same as step 3, with the other condition and
   set.
6. **Open questions (5 min).**
7. **Close (3 min).** Thanks. The facilitator exports the recorder data, deletes
   the participant's conversations on the Assistant page (**Delete all
   conversations**), and clears the browser.

## 8. Participants

- **Number:** 16, four per counterbalancing group. 12 (three per group) is the
  minimum. If fewer than 12 take part, we report the study as exploratory.
  - With 16 paired participants, a large within-subject effect (dz ≈ 0.8) is
    found with about 80% power at α = 0.05 (two-sided). The study is **not**
    powered for small effects, and we will say so.
- **Who:**
  - Adults who plan or track work in a tool such as OpenProject, Jira, Trello or
    MS Project, at least now and then: students in project courses, research
    staff, people from industry contacts.
  - Not members of the team, not people who saw the assistant during
    development, and not the pilot participant.
  - Mix OpenProject users and non-users; the screener records which.
- **Recruitment:**
  - Notices in the department's channels and courses, and direct invitations
    through the advisor's and the team's contacts.
  - A short screener: tool use, OpenProject experience, availability.
  - Participants are assigned to groups in the order they sign up.
- **Compensation:** none planned. If the department provides vouchers, every
  participant gets the same voucher whatever they do in the study.
- **Consent:**
  - Before the session, each participant reads an information sheet (purpose,
    procedure, duration, data recorded, storage, withdrawal) and signs a consent
    form.
  - The sheet says that in the assistant condition the requests they type and the
    assistant's replies are stored in the assistant's database under the study
    account, and deleted at the end of their session (see Data).
  - Participation is voluntary. Anyone may stop at any time without giving a
    reason, and may have their data deleted until the analysis starts (date
    stated on the sheet).
  - No audio, video or screen recording is made.
- **Ethics:** before recruiting, ask the advisor whether the department requires
  an ethics review for a usability study with non-sensitive data, and record the
  answer here. *(Open: ask at the next review.)*
- **Data:**
  - Participants are known only by `P<nn>`. The list linking names to ids is
    kept apart from the data, on the team's private drive, and is deleted after
    grading.
  - Recorder exports, SUS sheets and notes are stored on the team's private
    drive. Only aggregated results are committed to `docs/evaluation/`.
  - The assistant keeps conversations in its database (T7.11,
    `docs/assistant-stored-data.md`), keyed by the study account, not by name. At the
    end of each session the facilitator opens the Assistant page and presses
    **Delete all conversations**, so the next participant starts with none. Without
    that, the service deletes them 90 days after their last use. Conversation text is
    not exported or analysed; the recorder's counts are.

## 9. Analysis

The analysis is planned before data collection, as follows. Anything else is
reported as exploratory.

- **Time (objective 1):**
  - For each participant, sum the time of the tasks completed in **both**
    conditions (T1–T8, P excluded).
  - Reduction = 1 − assistant / plain.
  - Report the median reduction with a bootstrap 95% CI, and a Wilcoxon
    signed-rank test on the paired totals.
  - Target met if the median reduction is ≥ 20%.
- **Clicks (objective 2):** the same as time, on clicks. Target met if the
  median reduction is ≥ 30%.
- **Success (objective 3):** tasks completed with the assistant ÷ tasks
  attempted with the assistant, over all participants, with a Wilson 95% CI.
  Plain success is reported next to it. Target met if the rate is ≥ 85%.
- **SUS (objective 4):** mean SUS of the assistant condition with a 95% CI. The
  plain SUS and the paired difference are reported next to it. Target met if
  the mean is ≥ 70.
- **Per task:**
  - Median time and clicks for each task and condition.
  - Success per task.
  - Assistant outcomes (ok / proposed / not_applied / fallback / rejected / error; not_applied is an approved change the widget could not show, so it rolled it back; proposed is a new component that was not added) and messages per task.
- **Order and set:** we check that the first condition and the task set do not
  change the result (time ratio by group). A large effect is reported.
- **Suggestions (secondary, T5.5):** in the assistant condition, the widget's
  suggestions stay on. After each session, `scripts.report_suggestion_metrics`
  gives the number shown and the acceptance rate per signal type:
  accepted ÷ (accepted + not now + stopped). The not-now and stop rates are
  reported next to it. Sessions are short, so few suggestions are expected. The
  numbers are reported as descriptive, not tested, and are not used for
  objectives 1–4. A task where the participant accepted a suggestion still
  counts toward time and clicks. The facilitator notes it, so we can see
  whether suggestions shortened the task.
- **Exclusions:**
  - A session is excluded only for a technical failure that stopped a whole
    condition (the build or the service down for more than one task). The
    exclusion is reported, and the participant is replaced from the same group.
  - Single failed tasks are never excluded.

A script reads the recorder exports and the SUS sheets and produces the
tables. It is written and tested on the pilot data before the study.

## 10. Pilot

One person outside the team runs the whole session once on the study build, as
a participant (group 1). The pilot checks that:
- every plain path above works on the study build (the fairness rule);
- the start state and the facilitator's reset work;
- each task card is understood without help;
- the recorder counts clicks, page loads and messages as described, and the
  export opens;
- the session fits into 45 minutes.

Findings and resulting changes go into [pilot-notes.md](pilot-notes.md). Pilot
data is not part of the results.

## Changes

| Date | Change | Reason | Agreed by |
|---|---|---|---|
| | | | |
