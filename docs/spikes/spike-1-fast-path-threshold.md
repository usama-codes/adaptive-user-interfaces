# T2.9 — Fast-path threshold spike

## Question and decision rule

Which configured cosine-similarity threshold—0.75, 0.80, or 0.85—gives the best balance between correct fast-path coverage and unsafe wrong hits?

Before reviewing results, the decision rule is: select the eligible threshold with the highest correct-hit rate among thresholds whose wrong-hit rate is at most 2% (no more than one wrong hit in this 60-case corpus); break ties in favor of the lower threshold. If none qualifies, recommend 0.85 and state that the embedding or manifest needs improvement. The cost trade-off is asymmetric: a fallback adds latency and an LLM call, while a wrong hit can apply an incorrect but otherwise permitted UI change.

## Method

The evaluation corpus is `adaptive_ui_service/tests/data/fast_path_eval_cases.json`. It contains 60 manually authored, labeled raw phrasings: 22 direct/paraphrased positives, 8 colloquial/noisy positives, 8 near-boundary positives, 12 out-of-scope negatives, and 10 permission-restricted cases. The first 18 records are an authored baseline subset, **not an imported original harness**: no existing 18-case harness was found in the accessible repository history or working tree.

Expected capability IDs were assigned from the manifest before evaluating retrieval results. Negative cases use a null expected capability. Permission cases name an expected capability and require the permission-filtered outcome. The corpus is frozen for this run; any later label correction must be recorded here.

The primary run uses raw user phrasings and the production Sentence Transformers + FAISS retriever with the configured model, index, and candidate depth. Retrieval candidates are collected once per case for threshold comparisons; the real `FastPathService.decide_candidates` method applies each threshold to those same rankings. This keeps retrieval identical across thresholds and avoids duplicating embedding work for the decision comparison. The normalized-input run was not performed; no Gemini or OpenProject request is part of this retrieval-only measurement.

Model loading and index loading are timed separately. The first query is measured before five warm-up queries; it is reported separately as the cold first-query sample. After warm-up, each of the 60 inputs is retrieved 20 times. Retrieval latency covers query embedding plus FAISS search only; it excludes permission lookup, Gemini normalization, thread-pool overhead, and HTTP time. The JSON artifact preserves all retrieved candidates and per-case latency samples.

## Environment

| Property | Measured environment |
|---|---|
| Base commit | `7d15c0258d2a3c8adc209dd5e9f81dafdfdaf350` (`develop` at T2.8 merge) |
| Python | 3.14.10 |
| Platform | Linux 7.3.6, Fedora 44 |
| CPU | 12th Gen Intel Core i5-1235U |
| RAM | 7.47 GiB |
| Device | CPU; no GPU used |
| Embedding model | `sentence-transformers/all-MiniLM-L6-v2` |
| Manifest / FAISS index | 31 entries, 384 dimensions |
| Candidate depth | 10 |
| Code default threshold | 0.85 |
| Runtime threshold from this machine's ignored `.env` | 0.80 |

The benchmark supplies each sweep threshold explicitly, so the local `.env` override does not affect the threshold comparison. Full platform details, source hashes, and timing samples are in `docs/spikes/artifacts/spike-1-results.json`. The worktree was dirty during measurement; that artifact records the base commit and SHA-256 hashes for the benchmark script, fast-path implementation, config, and corpus.

## Metric definitions

For each input and threshold, classify the outcome into exactly one of four buckets:

- **Correct hit**: a hit whose capability ID equals the expected ID.
- **Wrong hit**: a hit whose ID differs from the expected ID, or any hit on a negative case.
- **Fallback**: `low_confidence`. The top permitted candidate scored below the threshold.
- **Permission-filtered**: the confident match was blocked by permissions. Report this separately from fallback because the route handles it as `rejected`, not slow path.

A permission case where the correct capability is blocked and the system returns `permission_filtered` is the right behavior, not an error. It is counted as an expected permission-filtered pass only when the highest-ranked candidate is the expected capability and is actually forbidden by that case's profile.

- **Correct-hit rate** = correct hits / positive, permitted cases.
- **Wrong-hit rate** = wrong hits / all cases.
- **Fallback rate** = fallbacks / all cases.
- **Precision** = correct hits / all hits.

Counts are shown with each rate so denominators remain explicit. With 60 cases, one case is about 1.7 percentage points; differences of one or two cases are not statistically meaningful. The recommendation considers the direction of the trade-off and individual failures, not small percentage gaps.

## Results

Each cell reports `count / denominator (rate)`. The three threshold outcomes sum to 60 in every row.

| Threshold | Correct hit / positive permitted | Wrong hit / all cases | Fallback / all cases | Permission-filtered / all cases | Precision / all hits | Expected restricted cases passed |
|---|---:|---:|---:|---:|---:|---:|
| 0.75 | 22/38 (57.9%) | 3/60 (5.0%) | 27/60 (45.0%) | 8/60 (13.3%) | 22/25 (88.0%) | 8/10 |
| 0.80 | 16/38 (42.1%) | 3/60 (5.0%) | 34/60 (56.7%) | 7/60 (11.7%) | 16/19 (84.2%) | 7/10 |
| 0.85 | 12/38 (31.6%) | 1/60 (1.7%) | 40/60 (66.7%) | 7/60 (11.7%) | 12/13 (92.3%) | 7/10 |

The authored baseline subset is the first 18 direct/paraphrased positives. These are not the missing original harness cases.

| Threshold | Correct hit / 18 | Wrong hit / 18 | Fallback / 18 | Permission-filtered / 18 | Precision |
|---|---:|---:|---:|---:|---:|
| 0.75 | 13/18 (72.2%) | 2/18 (11.1%) | 3/18 (16.7%) | 0/18 (0.0%) | 13/15 (86.7%) |
| 0.80 | 10/18 (55.6%) | 2/18 (11.1%) | 6/18 (33.3%) | 0/18 (0.0%) | 10/12 (83.3%) |
| 0.85 | 8/18 (44.4%) | 1/18 (5.6%) | 9/18 (50.0%) | 0/18 (0.0%) | 8/9 (88.9%) |

The fine sweep is diagnostic only; the recommendation remains restricted to 0.75, 0.80, and 0.85. It found 3 wrong hits at 0.80, 1 at 0.82 through 0.87, and 0 at 0.88 and above. Moving from 0.85 to 0.88 also drops correct hits from 12 to 7 and raises fallbacks from 40 to 48, illustrating the coverage cost of a stricter gate.

At 0.80, the mean top-1 score was **0.884** for the 16 correct hits and **0.394** for the 12 negative cases. This average separation does not remove capability-confusion errors: the most significant wrong hit is a high-scoring confusion between “hide the project timeline chart” and the show/hide chart capability.

## Latency

| Measurement | Result |
|---|---:|
| Model load | 37,427 ms |
| Index load | 12.47 ms |
| Cold first query | 141.00 ms |
| Warm minimum | 9.03 ms |
| Warm p50 | 15.88 ms |
| Warm p95 | 20.24 ms |
| Warm maximum | 111.38 ms |

The sprint document does not define P1 or Pmax. For this report, **P1 is provisionally mapped to cold first-query latency** and **Pmax to the maximum warm retrieval latency**; the complete warm distribution is also included. Confirm this mapping with Tabish or the advisor.

## Failure analysis

The “returned/candidate” ID for a fallback is the best permitted candidate carried for diagnostics; it was not executed. Full ranked candidates and raw timings are in the JSON artifact.

### Threshold 0.75

| Case | Input | Expected ID | Returned/candidate ID | Score | Outcome |
|---|---|---|---|---:|---|
| C-001 | Show the work-over-time chart | `time_chart_show_hide` | `time_chart_group_by_month` | 0.8080 | wrong hit |
| C-002 | Hide the project timeline chart | `time_chart_hide` | `time_chart_show_hide` | 0.8744 | wrong hit |
| C-004 | Display the timeline grouped by month | `time_chart_group_by_month` | `time_chart_group_by_month` | 0.7015 | fallback |
| C-013 | Make the Assignee column visible | `column_toggle_assignee` | `column_hide_assignee` | 0.6970 | fallback |
| C-014 | Add the Due Date column to the list view | `column_toggle_due_date` | `column_toggle_due_date` | 0.6911 | fallback |
| C-023 | chart off | `time_chart_hide` | `time_chart_group_by_month` | 0.4884 | fallback |
| C-025 | kanban pls | `view_switch_to_board` | `view_switch_to_board` | 0.1506 | fallback |
| C-026 | expand all the rows | `view_expand_all_hierarchies` | `view_expand_all_hierarchies` | 0.5185 | fallback |
| C-027 | get rid of the assignee field | `column_hide_assignee` | `column_hide_assignee` | 0.6351 | fallback |
| C-028 | need points on the table | `column_toggle_story_points` | `column_toggle_story_points` | 0.3012 | fallback |
| C-029 | put the summary somewhere else | `widget_move_project_summary` | `widget_move_project_summary` | 0.4704 | fallback |
| C-030 | overview sections in a new order | `widget_reorder_overview_sections` | `widget_reorder_overview_sections` | 0.6593 | fallback |
| C-033 | Show the work chart for the last month | `time_chart_set_date_range` | `time_chart_group_by_month` | 0.8117 | wrong hit |
| C-034 | Switch from Gantt back to a list | `view_switch_to_list` | `view_switch_to_gantt` | 0.5597 | fallback |
| C-035 | Show the grouping bar above the work packages | `view_toggle_grouping_row` | `view_toggle_grouping_row` | 0.7370 | fallback |
| C-036 | Remove the due date column from this view | `column_hide_due_date` | `column_hide_due_date` | 0.7049 | fallback |
| C-052 | Manage custom-field columns | `column_manage_custom_fields` | `column_hide_assignee` | 0.2482 | fallback |
| C-059 | Manage the versions panel | `versions_panel_manage` | `time_chart_hide` | 0.3322 | fallback |

### Threshold 0.80

| Case | Input | Expected ID | Returned/candidate ID | Score | Outcome |
|---|---|---|---|---:|---|
| C-001 | Show the work-over-time chart | `time_chart_show_hide` | `time_chart_group_by_month` | 0.8080 | wrong hit |
| C-002 | Hide the project timeline chart | `time_chart_hide` | `time_chart_show_hide` | 0.8744 | wrong hit |
| C-004 | Display the timeline grouped by month | `time_chart_group_by_month` | `time_chart_group_by_month` | 0.7015 | fallback |
| C-007 | Switch work packages to Gantt view | `view_switch_to_gantt` | `view_switch_to_gantt` | 0.7938 | fallback |
| C-013 | Make the Assignee column visible | `column_toggle_assignee` | `column_hide_assignee` | 0.6970 | fallback |
| C-014 | Add the Due Date column to the list view | `column_toggle_due_date` | `column_toggle_due_date` | 0.6911 | fallback |
| C-016 | Display Story Points as a column | `column_toggle_story_points` | `column_toggle_story_points` | 0.7632 | fallback |
| C-017 | Hide the Status column | `column_hide_status` | `column_hide_status` | 0.7641 | fallback |
| C-020 | Move the work-package chart widget to another position | `widget_move_work_package_chart` | `widget_move_work_package_chart` | 0.7865 | fallback |
| C-023 | chart off | `time_chart_hide` | `time_chart_group_by_month` | 0.4884 | fallback |
| C-024 | weekly work graph please | `time_chart_group_by_week` | `time_chart_group_by_week` | 0.7611 | fallback |
| C-025 | kanban pls | `view_switch_to_board` | `view_switch_to_board` | 0.1506 | fallback |
| C-026 | expand all the rows | `view_expand_all_hierarchies` | `view_expand_all_hierarchies` | 0.5185 | fallback |
| C-027 | get rid of the assignee field | `column_hide_assignee` | `column_hide_assignee` | 0.6351 | fallback |
| C-028 | need points on the table | `column_toggle_story_points` | `column_toggle_story_points` | 0.3012 | fallback |
| C-029 | put the summary somewhere else | `widget_move_project_summary` | `widget_move_project_summary` | 0.4704 | fallback |
| C-030 | overview sections in a new order | `widget_reorder_overview_sections` | `widget_reorder_overview_sections` | 0.6593 | fallback |
| C-032 | Show the chart grouped by week instead of month | `time_chart_group_by_week` | `time_chart_group_by_week` | 0.7553 | fallback |
| C-033 | Show the work chart for the last month | `time_chart_set_date_range` | `time_chart_group_by_month` | 0.8117 | wrong hit |
| C-034 | Switch from Gantt back to a list | `view_switch_to_list` | `view_switch_to_gantt` | 0.5597 | fallback |
| C-035 | Show the grouping bar above the work packages | `view_toggle_grouping_row` | `view_toggle_grouping_row` | 0.7370 | fallback |
| C-036 | Remove the due date column from this view | `column_hide_due_date` | `column_hide_due_date` | 0.7049 | fallback |
| C-052 | Manage custom-field columns | `column_manage_custom_fields` | `column_hide_assignee` | 0.2482 | fallback |
| C-055 | Move the work-package chart widget to another position | `widget_move_work_package_chart` | `time_chart_hide` | 0.4984 | fallback |
| C-059 | Manage the versions panel | `versions_panel_manage` | `time_chart_hide` | 0.3322 | fallback |

### Threshold 0.85

| Case | Input | Expected ID | Returned/candidate ID | Score | Outcome |
|---|---|---|---|---:|---|
| C-001 | Show the work-over-time chart | `time_chart_show_hide` | `time_chart_group_by_month` | 0.8080 | fallback |
| C-002 | Hide the project timeline chart | `time_chart_hide` | `time_chart_show_hide` | 0.8744 | wrong hit |
| C-003 | Group the work chart by week | `time_chart_group_by_week` | `time_chart_group_by_week` | 0.8461 | fallback |
| C-004 | Display the timeline grouped by month | `time_chart_group_by_month` | `time_chart_group_by_month` | 0.7015 | fallback |
| C-007 | Switch work packages to Gantt view | `view_switch_to_gantt` | `view_switch_to_gantt` | 0.7938 | fallback |
| C-009 | Open the work-package calendar view | `view_switch_to_calendar` | `view_switch_to_calendar` | 0.8387 | fallback |
| C-013 | Make the Assignee column visible | `column_toggle_assignee` | `column_hide_assignee` | 0.6970 | fallback |
| C-014 | Add the Due Date column to the list view | `column_toggle_due_date` | `column_toggle_due_date` | 0.6911 | fallback |
| C-016 | Display Story Points as a column | `column_toggle_story_points` | `column_toggle_story_points` | 0.7632 | fallback |
| C-017 | Hide the Status column | `column_hide_status` | `column_hide_status` | 0.7641 | fallback |
| C-020 | Move the work-package chart widget to another position | `widget_move_work_package_chart` | `widget_move_work_package_chart` | 0.7865 | fallback |
| C-023 | chart off | `time_chart_hide` | `time_chart_group_by_month` | 0.4884 | fallback |
| C-024 | weekly work graph please | `time_chart_group_by_week` | `time_chart_group_by_week` | 0.7611 | fallback |
| C-025 | kanban pls | `view_switch_to_board` | `view_switch_to_board` | 0.1506 | fallback |
| C-026 | expand all the rows | `view_expand_all_hierarchies` | `view_expand_all_hierarchies` | 0.5185 | fallback |
| C-027 | get rid of the assignee field | `column_hide_assignee` | `column_hide_assignee` | 0.6351 | fallback |
| C-028 | need points on the table | `column_toggle_story_points` | `column_toggle_story_points` | 0.3012 | fallback |
| C-029 | put the summary somewhere else | `widget_move_project_summary` | `widget_move_project_summary` | 0.4704 | fallback |
| C-030 | overview sections in a new order | `widget_reorder_overview_sections` | `widget_reorder_overview_sections` | 0.6593 | fallback |
| C-032 | Show the chart grouped by week instead of month | `time_chart_group_by_week` | `time_chart_group_by_week` | 0.7553 | fallback |
| C-033 | Show the work chart for the last month | `time_chart_set_date_range` | `time_chart_group_by_month` | 0.8117 | fallback |
| C-034 | Switch from Gantt back to a list | `view_switch_to_list` | `view_switch_to_gantt` | 0.5597 | fallback |
| C-035 | Show the grouping bar above the work packages | `view_toggle_grouping_row` | `view_toggle_grouping_row` | 0.7370 | fallback |
| C-036 | Remove the due date column from this view | `column_hide_due_date` | `column_hide_due_date` | 0.7049 | fallback |
| C-037 | Show custom fields in my work-package columns | `column_manage_custom_fields` | `column_manage_custom_fields` | 0.8338 | fallback |
| C-038 | Put the work-package chart beside the summary | `widget_move_work_package_chart` | `widget_move_work_package_chart` | 0.8230 | fallback |
| C-052 | Manage custom-field columns | `column_manage_custom_fields` | `column_hide_assignee` | 0.2482 | fallback |
| C-055 | Move the work-package chart widget to another position | `widget_move_work_package_chart` | `time_chart_hide` | 0.4984 | fallback |
| C-059 | Manage the versions panel | `versions_panel_manage` | `time_chart_hide` | 0.3322 | fallback |

## Limitations

- The first 18 cases are authored substitutes because the prior harness could not be located; results are not directly comparable to that missing harness.
- The corpus has 60 cases and single-annotator labels; small percentage differences are not statistically conclusive.
- Raw phrases differ from the normalized text used in the live route. No secondary normalized run was performed.
- Results cover one embedding model, one local index, one machine, and synthetic permission profiles.
- Retrieval-only latency excludes normalization, permission API calls, thread-pool scheduling, and HTTP overhead.
- P1/Pmax interpretation awaits confirmation.

## Recommendation

Recommend **0.85** under the pre-registered rule: it is the only tested threshold with at most one wrong hit (1/60, 1.7%). It reduces coverage to 12/38 correct permitted hits and raises fallback to 40/60; this is the measured cost of lowering observed wrong-hit risk relative to 0.75 and 0.80. The one wrong hit at 0.85 is C-002, where a request to hide the chart confidently matches the show/hide capability, so the corpus still exposes a capability-description/ranking issue that threshold tuning alone does not solve.

The recommendation is provisional: the 18-case baseline was authored for this spike, labels are single-annotator, and a 60-case corpus is small. This result updates the code default to 0.85; the local ignored `.env` must also be changed to 0.85 if this same checkout is to run with the new setting. Confirm the P1/Pmax mapping and have a second reviewer validate the labels before presenting the numbers as representative production accuracy.

Slide summary: “At 0.85, the benchmark had 1 wrong hit in 60 cases (1.7%), meeting the pre-registered safety bound; 0.75 and 0.80 each had 3 wrong hits (5.0%). The higher threshold reduced correct permitted hits to 12/38 and raised fallbacks to 40/60, so it favors avoiding wrong UI changes over maximizing fast-path coverage.”
