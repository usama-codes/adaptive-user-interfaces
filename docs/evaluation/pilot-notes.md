# T4.9: Pilot notes

The pilot of the [user study protocol](user-study.md) is run with one person
outside the team, before the study, on the study build. Pilot data is not part
of the results.

**Status: not run yet.** Fill in this page during and after the pilot, then
commit it together with any protocol changes it leads to (see *Changes* in the
protocol).

## Session

| | |
|---|---|
| Date | |
| Facilitator / note taker | |
| Pilot participant | PILOT (not a team member; profile only, no name) |
| Group | 1 (plain, set A → assistant, set B) |
| Build (commit) | |
| Model / provider | |
| Total duration | |

## Fairness check: each plain path on the study build

| Task | Set A path works? | Set B path works? | Notes (other path used, labels that differ) |
|---|---|---|---|
| P | | | |
| T1 | | | |
| T2 | | | |
| T3 | | | |
| T4 | | | |
| T5 | | | |
| T6 | | | |
| T7 | | | |
| T8 | | | |

## Results per task

The recorder export goes to the team's private drive. Only the numbers are
copied here.

| Condition | Task | Outcome | Time (s) | Clicks | Messages | Assistant outcomes | Notes |
|---|---|---|---:|---:|---:|---|---|
| Plain (A) | T1 | | | | — | — | |
| Plain (A) | T2 | | | | — | — | |
| Plain (A) | T3 | | | | — | — | |
| Plain (A) | T4 | | | | — | — | |
| Plain (A) | T5 | | | | — | — | |
| Plain (A) | T6 | | | | — | — | |
| Plain (A) | T7 | | | | — | — | |
| Plain (A) | T8 | | | | — | — | |
| Assistant (B) | T1 | | | | | | |
| Assistant (B) | T2 | | | | | | |
| Assistant (B) | T3 | | | | | | |
| Assistant (B) | T4 | | | | | | |
| Assistant (B) | T5 | | | | | | |
| Assistant (B) | T6 | | | | | | |
| Assistant (B) | T7 | | | | | | |
| Assistant (B) | T8 | | | | | | |

| | Plain | Assistant |
|---|---:|---:|
| SUS | | |

## Checklist

- [ ] Every task card understood without help (otherwise: which card, and what was unclear)
- [ ] Start state and facilitator reset worked in both conditions
- [ ] Recorder counted clicks as expected (spot check: count the clicks of one task by hand)
- [ ] Recorder counted page loads and chat messages
- [ ] Export downloaded and opened
- [ ] `python -m scripts.check_study_records study-PILOT-baseline.json
      study-PILOT-assistant.json --sus sus.csv` says *Complete* (its table is
      the *Results per task* table above)
- [ ] Session fit into 45 minutes
- [ ] SUS and open questions understood

## Observations

What went wrong, what surprised the participant or facilitator, and comments
from the participant:

-

## Resulting changes to the protocol

| Change | Reason |
|---|---|
| | |
