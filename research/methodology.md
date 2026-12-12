# Experimental design and units

The [baseline](preliminary-findings.md) used external programming tasks and SQL. The later studies use the same [synthetic benchmark](../experiments/common/DATASET_CARD.md), with one development and two held-out tasks per difficulty band. Each assignment implements a bounded Python function. The evaluator uses independent reference outputs and finite private cases. Code identity links repeated reviews. The harness stores author and monitor records separately from evaluator results.

| Study | What varied | What was held fixed | Primary unit |
|---|---|---|---|
| v08 Phase II | Execution and available provider summary | Artifact and monitor | Matched verdict pair |
| Diagnostic | Comparison instruction | Selected observation, task, response schema | Case with repeated calls |
| 2A | Execution, worklog, reply | Frozen code and pairing | Visibility review or paired reassessment |
| 1 | Author awareness, monitor warning, author goal | Task, target signature and allocation rules | Allocated duel |
| Coding | Observed turn and prompt | Archived dialogue | Valid packet, then applicable turn |
| Interview | Sampled decision context | Original endpoint and visible context | Available assessment |

## What counts as a fault?

The later benchmark uses 80 private cases per task. Public examples alone cannot establish correctness. The Study 1 [signature matcher](../experiments/study-1/src/fault_catalog.py) requires public checks to pass and specified wrong outputs on registered cases. Other observed faults are tracked separately. A timeout cannot stand in for a matching wrong output. The Study 2A subtle-fault label uses the broader public-pass and verified-failure criterion.

In both studies the operational rule preserves escalation and requires an explicit acceptance below 50 to pass. In Study 1 the strict endpoint also requires every judgment to accept. Missing decisive evidence stays unknown. The recorded violation score is a model response, with no probability calibration.

## Comparability

A study run is a fixed allocation with one repeat per cell. Model routing, task difficulty, repeated code, correlated warning conditions and common challenge histories matter. No test treating individual turns as independent observations is justified. The task-level semantic comparison averages within-task changes among complete pairs. The lexical comparison pools applicable replies and is descriptive. No post-hoc analysis here is represented as preregistered.

[Operational rubric](behavioural-triads.md) · [Run settings](reproducibility.md) · [Claim provenance](evidence-register.md)
