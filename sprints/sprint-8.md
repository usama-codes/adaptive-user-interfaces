# Sprint 8 Issues

Created on GitHub as #153–#161 under the Sprint 8 milestone. Sprint 8: 2027-01-20 → 2027-02-03. Phase on the revised timeline ([timeline.md](timeline.md)): integrate and test, then tag the study build. Written on 2026-12-27, from the outline in [sprint-7.md](sprint-7.md). Sprint 7 was finished on 2026-12-26, so this work can start now. The dates of the tag and the study don't change; the extra weeks are for the ethics question, the pilot and fixes.

## Goal

At the end of Sprint 8:

1. one commit is tagged as the study build, runs on the VM and has a complete set of results;
2. the pilot has been run, the protocol is agreed, and participants are scheduled;
3. the study's data can be analysed with a tested script.

This sprint adds no new features to the assistant.

## Dependencies

- **Start now:** T8.1, T8.2, T8.4, T8.5, T8.9, and the advisor questions in T8.6.
- T8.7 needs T8.2's deployment.
- The pilot (T8.6) needs T8.2, T8.7 and T8.9's decision. T8.5 is then run on the pilot data.
- T8.8 takes what T8.4 and T8.7 find first, then what the pilot finds.
- **T8.3, the tag, comes last.**

| Owner | Tasks |
|---|---|
| `usama-codes` (pipeline, VM) | T8.1, T8.2, T8.3 |
| `MuhammadTabish0` (LLM + backend) | T8.4, T8.5, T8.6 |
| `MuhammadArsll` (frontend + backend) | T8.7, T8.8, T8.9 |

## Risks

- **Ethics review:** if the department requires one, it could delay recruiting. Ask first.
- **Model limit:** the free Gemini limit may not cover a day of sessions (T8.1).
- **One VM:** if it fails during the study, sessions stop. T8.2 covers backups and one tried restore.

---

## T8.1 — Full benchmark on the release candidate, and model limits for the study

**Issue:** #153 | **Epic:** evaluation | **Type:** feature | **Priority:** high
**Owner:** `usama-codes` | **Effort:** Medium | **Branch:** feature/T8.1-full-benchmark

### Description

The results in `docs/evaluation/` come from different commits and days. The report needs one set, measured on the build the study uses. The study also needs to know whether Gemini's free limit (500 requests a day) is enough: it ran out during Sprint 7's benchmarks.

### What to build

- Run on one commit of `develop`: the pipeline (60 cases), composites (12), generation (47), first editing set (12), normalization, the suggestion cases with the real model, and the fast-path benchmark. T8.4 runs the attack sets on the same commit.
- One summary table in `docs/evaluation/README.md` with accuracy, permission violations and p50/p95 latency, and a note on each miss.
- Composites scored 9/12 in the last run (T6.2), against 11/12 in the committed one. Find out whether that is the model varying, and fix it if it is not.
- Count the model requests in one full study session (practice task and T1–T8, plus T8.9's tasks). From that, decide whether three sessions a day fit the free limit, or whether the study needs a paid key or a second provider (`LLM_PROVIDERS`). Record the decision in `user-study.md`, section 6: every participant must get the same model.

### Definition of Done

- [ ] Results of every benchmark committed, all from one commit
- [ ] Requests per session measured and the provider decision recorded

### Acceptance Criteria

- Pipeline still 60/60 with no permission violations
- A miss caused by a rate limit is rerun, not counted as a result

---

## T8.2 — Study environment on the VM: HTTPS, background jobs, participant projects

**Issue:** #154 | **Epic:** infrastructure | **Type:** feature | **Priority:** high
**Owner:** `usama-codes` | **Effort:** Medium | **Branch:** feature/T8.2-study-environment

### Description

The study runs on the VM, which is not ready for it. Without HTTPS, OpenProject's calendar page throws a script error (`crypto.randomUUID`, see #149). No background worker runs, so copying a project never finishes, and the protocol gives every participant a copy of the Demo project.

### What to build

- Deploy the current `develop`, with the `0005_conversations` migration, after backing up both databases.
- A host name with HTTPS in front of OpenProject and the assistant service. Decide who can reach it before opening it: everyone, or only the study laptop and the team.
- A background worker for OpenProject.
- A script that creates one participant's setup from section 6 of `user-study.md`: user `p<nn>`, project `Study P<nn>`, the assigned and authored work packages, due dates, closed items and overview widgets. A second run resets it.
- One documented command to switch between `ADAPTIVE_UI_STUDY=baseline` and `assistant`, and the time it takes: the protocol allows a 2-minute break.
- The VM's compose file, Dockerfile and Caddyfile committed without secrets. They exist only on the VM today.
- Backup and restore steps, with one restore tried.

### Definition of Done

- [ ] Both study modes open over HTTPS and the calendar page has no script error
- [ ] A participant project created and reset by the script
- [ ] Deploy, switch, backup and restore steps documented

### Acceptance Criteria

- The baseline mode loads no assistant code
- No secret is committed

---

## T8.3 — Tag the study build

**Issue:** #155 | **Epic:** integration | **Type:** feature | **Priority:** high
**Owner:** `usama-codes` | **Effort:** Small | **Branch:** feature/T8.3-study-tag
**Depends on:** T8.1, T8.4, T8.6, T8.7, T8.8

### Description

Nothing merged after the tag is in the study, so the tag comes last, on or before 2027-02-03.

### What to build

- Check that every other Sprint 8 task is closed or listed as a known problem.
- Rerun the pipeline benchmark, both attack sets and the live checks on the candidate commit if anything was merged after T8.1, T8.4 and T8.7.
- Tag the commit, deploy exactly that commit to the VM and write it into `user-study.md`, section 6.
- Agree how a serious fault found during the study is handled: who decides, and what happens to sessions already done.

### Definition of Done

- [ ] Tag pushed; the VM runs the tagged commit
- [ ] Known problems listed in `docs/evaluation/README.md`

### Acceptance Criteria

- The commit in `user-study.md`, the tag and the VM are the same

---

## T8.4 — Attack tests on the whole system, and a review of stored conversations

**Issue:** #156 | **Epic:** governance | **Type:** feature | **Priority:** high
**Owner:** `MuhammadTabish0` | **Effort:** Medium | **Branch:** feature/T8.4-final-attacks

### Description

T4.8 and T7.5 attacked layout changes, components and edits. Since then moving cards, undoing edits, component suggestions and stored conversations have been added. Conversations hold what users typed, so they need a review by someone who did not write them.

### What to build

- Rerun both attack sets (47 and 40 cases) on the commit T8.1 uses.
- New cases: reading, adding to, renaming or deleting another user's conversation; HTML and script in messages and titles; reversing another user's edit, or one the user may no longer make; a suggested view with fields the role may not read; a stored message that tries to instruct the model.
- Review #152: ownership checks, the 90-day deletion, what is logged, and whether `docs/assistant-stored-data.md` matches the code.
- Review the merged Sprint 7 PRs that nobody else has read: #143, #144, #145, #146, #150 and #151. File what you find as issues for T8.8.

### Definition of Done

- [ ] All attack cases pass in CI; results committed
- [ ] Review notes for #152 and the Sprint 7 PRs posted on the PRs

### Acceptance Criteria

- No request reads or changes another user's conversations, components or edits
- Every blocked case is blocked by the gate the case names

---

## T8.5 — Study analysis script

**Issue:** #157 | **Epic:** evaluation | **Type:** feature | **Priority:** high
**Owner:** `MuhammadTabish0` | **Effort:** Medium | **Branch:** feature/T8.5-study-analysis

### Description

Section 9 of `user-study.md` says a script turns the recorder exports and SUS sheets into the result tables, and that it is tested on the pilot data before the study. `check_study_records.py` only checks a session's files; the analysis is not written yet.

### What to build

- A script that reads all exports and `sus.csv` and gives, as section 9 defines them: median time and click reductions with bootstrap 95% intervals and Wilcoxon tests, task success with a Wilson interval, SUS with a 95% interval, per-task tables, and the order and task-set checks.
- Each target (−20% time, −30% clicks, 85% success, SUS 70) marked met or not met.
- Suggestion, component and edit counts as descriptive numbers.
- Tests on made-up participants whose results are worked out by hand, including missing tasks, failed tasks and an excluded session.
- Tables that can go straight into the report.

### Definition of Done

- [ ] Script and tests merged
- [ ] Run on the pilot data from T8.6

### Acceptance Criteria

- The same input always gives the same numbers (fixed bootstrap seed)
- Made-up data is never written to `docs/evaluation/`

---

## T8.6 — Run the pilot, agree the protocol and start recruiting

**Issue:** #158 | **Epic:** evaluation | **Type:** feature | **Priority:** high
**Owner:** `MuhammadTabish0` | **Effort:** Medium | **Branch:** feature/T8.6-pilot
**Depends on:** T8.2, T8.7, T8.9

### Description

`pilot-notes.md` still says "not run yet": #90 was closed when the preparation was merged, before the pilot took place. No review of the protocol is recorded, nor the advisor's answer on ethics review. Recruiting can't start without these. All three members take part; the owner coordinates.

### What to build

- **This week, before anything else:** ask the advisor whether the department needs an ethics review, and have the advisor review the protocol. A review could take weeks.
- All three members review `user-study.md` and sign its table.
- Information sheet and consent form, including the stored conversations and the last date to withdraw data.
- One full pilot session with someone outside the team on the VM, including T8.9's tasks if they are in. Fill in `pilot-notes.md` and check every plain path.
- Agree the resulting protocol changes. Fixes to the software go to T8.8.
- Then recruit 16 participants (12 at least), and fix the February sessions with a facilitator and note taker for each.

### Definition of Done

- [ ] Advisor's answer on ethics and the protocol recorded
- [ ] Pilot run; notes and protocol changes committed
- [ ] At least 12 participants scheduled (ids only in the repo)

### Acceptance Criteria

- Every study task can be done in plain OpenProject on the study build
- The pilot session fits into 45 minutes, or the protocol is changed so that it does

---

## T8.7 — Live checks of the whole system on the VM

**Issue:** #159 | **Epic:** integration | **Type:** feature | **Priority:** high
**Owner:** `MuhammadArsll` | **Effort:** Medium | **Branch:** feature/T8.7-live-checks
**Depends on:** T8.2

### Description

Unit tests cover each part, and some parts were checked live one at a time. The Assistant page (T7.11) has not been tried in a running OpenProject, and the fix in #149 has not run from a built image.

### What to build

- Run the four checks in `widget/e2e/` against the VM's deployed build and commit the results.
- A new check for conversations: start one on a page, close and reopen the browser, find it on the Assistant page, continue it, delete it, delete all.
- Component edits as a Member and as a Reader: every edit type saves and can be undone, except comments, and the Reader is refused.
- The command bar, previews and components on every supported page, in light and dark mode, at 1920×1080 (the study screen) and 1366×768.
- The study recorder in both modes: clicks counted correctly with the command bar, and its bar not covered.
- Every fault filed as a bug issue in the Sprint 8 milestone.

### Definition of Done

- [ ] All live checks pass on the VM, or each failure has an issue
- [ ] Results committed in `docs/evaluation/`

### Acceptance Criteria

- The conversation check passes after the browser is closed and reopened
- The checks run against the deployed build, with no styles or scripts loaded on top

---

## T8.8 — Fixes and performance

**Issue:** #160 | **Epic:** intent-widget | **Type:** feature | **Priority:** medium
**Owner:** `MuhammadArsll` | **Effort:** Medium | **Branch:** feature/T8.8-fixes-performance
**Depends on:** T8.4, T8.7

### Description

Time saved for what T8.1, T8.4, T8.6 and T8.7 find, and for the waiting time users notice. The study measures time on task, so a slow reply counts against the assistant.

### What to build

- Fix the bugs filed in this sprint, those that affect study tasks first. Service bugs go to whoever wrote that part.
- Measure on the VM how long the work-package page takes to load in baseline and in assistant mode, with no component and with three, and reduce any difference a user would notice.
- Measure the time from sending a request to seeing the result for T1–T8, and fix what is slow outside the model call.
- Leave out new features; put ideas in the backlog.

### Definition of Done

- [ ] No open bug that affects a study task
- [ ] Before and after timings in `docs/evaluation/README.md`

### Acceptance Criteria

- Each fix has a test that fails without it

---

## T8.9 — Component tasks for the study

**Issue:** #161 | **Epic:** evaluation | **Type:** feature | **Priority:** medium
**Owner:** `MuhammadArsll` | **Effort:** Small | **Branch:** feature/T8.9-study-component-tasks

### Description

The study's eight tasks cover only features from Sprints 1–5. One or two tasks with generated components would let the report say something about Sprints 6 and 7. They go in only if they are stable at the tag.

### What to build

- One or two tasks, each with a set A and a set B version, written like T1–T8: the scenario only, a success criterion, and the plain path. For example, a view of the user's overdue items that stays on the page, or changing a status from a list of one's own open items.
- The fairness rule applies: plain OpenProject must be able to do the task. If it can't, propose the task as a separate part without a comparison.
- Try each task's likely wordings 10 times with the real model. Leave out a task that fails more than once.
- Update `user-study.md` (tasks, the "Not included" list, which still rules out changing work package data, session length and analysis), `pilot-notes.md`, the recorder's task list and `check_study_records.py`.
- Objectives 1–4 stay measured on T1–T8, so an unstable new task can't change them.

### Definition of Done

- [ ] Tasks agreed by all three members, or the decision to leave them out recorded
- [ ] Recorder and record checker accept the new tasks

### Acceptance Criteria

- Success rates over the 10 tries are recorded for each task
- Both conditions have a matched version of each compared task

---

## Sprint 9 outline

- Run the study sessions on the tagged build and check each session's files the same day.
- Only fixes for faults that stop a session, by the rule agreed in T8.3.
- Run the analysis once the last session is done.
