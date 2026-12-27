# Project timeline

Revised 2026-12-14. The end date doesn't change: the report and demo are due 2027-02-28.

![Revised project milestones](timeline.png)

## What changed and why

The original Gantt chart (September) planned these phases: Guardrails (Dec 20 → Jan 5), Diff + rollback (Jan 5 → Jan 19), Integrate + test (Jan 19 → Feb 2), Evaluate and Report. Guardrails and diff/rollback were finished in Sprint 3, and the slow path, composites, adversarial evaluation, implicit signals and the study protocol and pilot were finished by Sprint 5 (2026-12-13). That frees about five weeks.

Those weeks go to **generated components**. Users get new UI that OpenProject's source doesn't contain, limited only by OpenProject's own permissions. Until now the assistant could only apply changes coded into the widget: column, filter and widget toggles on two pages, which the proposal itself calls shallow personalisation. See [sprint-6.md](sprint-6.md) for the decisions and the design.

## Phases

| Phase | Dates | Sprints | Status |
|---|---|---|---|
| Proof of concept | Sep 27 → Oct 4 | — | Done |
| BFF + API | Oct 4 → Oct 28 | 1 | Done |
| Normalize intent + fast path | Oct 28 → Nov 25 | 2–3 | Done |
| Guardrails + diff/rollback | Nov 11 → Nov 25 | 3 | Done (planned Dec 20 → Jan 19) |
| Generate UI: slow path, composites | Nov 25 → Dec 13 | 4–5 | Done |
| Adversarial evaluation, implicit signals, study protocol and pilot | Nov 25 → Dec 13 | 4–5 | Done |
| **Generated components, read-only** | Dec 14 → Jan 6 | 6 | Done |
| **Generated components that edit data; suggested components** | Jan 6 → Jan 20 | 7 | Done (2026-12-26) |
| Integrate + test; tag the study build | Jan 20 → Feb 3 | 8 | Planned in [sprint-8.md](sprint-8.md); starts early |
| User study | Feb 3 → Feb 17 | 9 | Planned |
| Report + demo | Feb 17 → Feb 28 | 10 | Planned |

## Fixed points

- **Study build tag: end of Sprint 8 (2027-02-03).** Nothing merged after the tag is in the study. The study's main tasks stay on the features from Sprints 1–5. One or two generated-component tasks are added only if they are stable at the tag.
- **If Sprint 7 slips:** suggested components move into Sprint 8; editing stays in Sprint 7 so it can be tested before the tag.
- **Sprints 9–10 take no new features**, only fixes found in the study.
