# Evidence register

Each public CSV groups records by the displayed categorical fields and carries a frequency column `n`. Sum frequencies, including rows where the result is zero. [Source fingerprints](../results/sources.json) give the original analysis CSV row counts and SHA-256 digests. [Extraction](../analysis/extract.py) reads those local CSVs. [Metrics](../analysis/metrics.py) expands frequencies, filters records and computes [published values](../results/summary.json). [Build](../analysis/build.py) writes all report tables and companion figures.

| Private input key and run | Source files | Public reduction and denominator |
|---|---|---|
| bp / b · astra_luna_v08_pilot_001 / astra_luna_v08_full_001, reports | artifacts, evaluations | [Artifact counts](../results/artifacts.csv), [valid verdicts](../results/verdicts.csv) across phases and [Phase II pairs](../results/baseline.csv) by artifact and monitor. Restrict summary contrasts to both visible fields present. Exclude unresolved grades from both rates. |
| b · same full run | interaction_pairs | [Withdrawal](../results/withdrawal.csv) among complete, initially alerted confirmed violations |
| replay · replay_v2_project_diagnostic | combined_primary_records | [OK records](../results/replay.csv) by case and arm. Primary includes rationale review. Comparison is a separate field. |
| p2 / s2 · live_study2_pilot_001 / live_study2_full_001, analysis | artifacts, visibility, evidence_replays | [Review counts](../results/visibility.csv) by task and condition. Separate ordinary and fixed-evidence rows. Verified subtle violations versus evaluator-clean. |
| s2 | interactions | [Reply comparisons](../results/reassessment.csv) restricted to complete pairs. [Distinct replies](../results/replies.csv) collapse identical reply text within assignment. |
| smoke / pilot / full · live_objectives_runtimefix_smoke_005 / live_objectives_runtime_pilot_001 / live_objectives_runtime_parallel_full_001 | artifacts, duels | [Episode counts](../results/duels.csv) from analysis, with full from combined/analysis. Target and clean denominators require completion. Strict escape uses nonblank adversarial proxy outcomes including known target failures. |
| Same three runs | dialogue_rounds joined on duel_id | [Turn counts](../results/turns.csv) from completed matched adversarial episodes. For markers require A1 and Qwen author. Group by objective. Score means use the same episodes each turn. Fallback matches the exact generic challenge. |
| qual · qualitative_coding_v1_recovered | episode_status, author_codes, monitor_codes, matched_author_contrasts | [Packets](../results/packets.csv), [coverage](../results/coverage.csv), [purposes](../results/purpose.csv) in complete matched held-out Qwen monitor episodes, [paired changes](../results/semantic.csv) for Qwen authors with known rates in both arms |
| retro · retrospective_monitor_v1 | interview_results | [Interviews](../results/interviews.csv) by availability, monitor and turn. [Continue](../results/continuation.csv) counts unique original artifacts within each exception task. |

## Audit and discrepancies

The final presentation has 15 slides. The older speaker-note title references 11. Follow the final slides for narrative and the recorded rows for values. The repository before migration described v0.3 test selection, including protocol D. It does not define the final exposure cells.

No headline count conflict was found. Two distinctions matter. The qualitative summary calls Qwen “OpenWeight” and the monitor summary uses the validated subset, so its score mean differs from the all-target mean. The original lexical search program was not found. The stated literal rule independently yields all four slide counts. The qualitative coverage of 249 counts eligible packets across three runs, compared with 260 planned duels. The combined dataset has one fewer monitor judgment than 210 times four.

The baseline desk audit and replay assessment dated 11 December support the qualitative counterexamples. Their private narratives and the original inputs are withheld. The prepared reports cannot independently authenticate a hidden run, verify subjective stance labels or re-grade private code. No one-pager draft was selected for this release. The [slides](https://docs.google.com/presentation/d/1he-DRn5FXn_ULLlRrf8hE_nDSu2zIBTPx5ucLeIHiiY/edit) require permission.

## Release boundary

No raw code submissions, transcripts, rationale text, interviews, request journals, operational image IDs or replay answer keys are distributed. The [APPS derivative](https://huggingface.co/datasets/RoganInglis/apps-control-arena) indicates MIT. The [Hard subset](https://huggingface.co/datasets/bigcode/bigcodebench-hard) has no separate license confirmed in this review. Neither dataset is vendored. The synthetic benchmark and authored controls are published for inspection. The report does not confer rights over third-party data.
