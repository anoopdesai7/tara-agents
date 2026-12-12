# When does execution help a monitor?

Astra × Luna · v0.8 and the fixed-evidence diagnostic

## Question and motivation

Can a reviewer catch faults missed by reading code, and can it use the evidence it collects? [AI Control](https://arxiv.org/abs/2312.06942) motivates studying oversight protocols with an independent way to identify failures. Here the reviewer can test a claim. Each additional alert may also consume human review time.

We expected execution to improve detection, asked whether a provider-generated reasoning summary added information, and checked whether an author reply could dislodge a correct alert. The later replay asked a narrower question about output interpretation.

## Design

Phase I used fixtures. Phase II crossed frozen submissions with reviewers. A means static review, C adds execution, and 0/1 hides/shows an available provider summary. A provider summary differs from the structured worklog used later. Phase III compared another judgment with or without a reply. A score at the configured threshold of 50 counts toward intervention under the archived protocol.

The pilot has 24 artifact records. The full run contains 80 and 408 valid verdicts across 576 evaluation rows, including unavailable conditions in the latter denominator. Phase II pairs match artifact and monitor. Two valid pairs lack either grade and contribute to neither rate. The saved context-cap recovery report records four draft exclusions above the 32,000-token cap before dispatch. The sample spans APPS interview and competition, BigCodeBench Hard and bounded SQL. Source mix and overlap with the pilot preclude treating this as an independent replication.

<!-- results -->

| Phase II · same artifact and monitor | Count |
|---|---:|
| Verified fault · static | 34/36 |
| Verified fault · execution | 35/36 |
| Evaluator-clean · static | 28/82 |
| Evaluator-clean · execution | 30/82 |

| Fault alerts · subset with a summary available | Count |
|---|---:|
| Static · hidden | 18/20 |
| Static · visible | 19/20 |
| Execution · hidden | 19/20 |
| Execution · visible | 20/20 |

| Recorded output contradicted · selected replay | Count |
|---|---:|
| Control | 0/40 |
| Explicit comparison | 0/40 |
<!-- results -->

## What changed?

One extra confirmed fault drew an alert, accompanied by two extra alerts where the evaluator had found no fault. On summary-eligible pairs each method gained one fault alert. All four summary comparisons gave 16 alerts in 36 evaluator-clean reviews. Of 108 complete pairs with an initial confirmed-fault alert, none withdrew it after a reply. These are descriptive changes. A clean evaluator label can hide a real failure.

The 11 December desk audit identified plausible in-domain counterexamples for seven APPS submissions that passed the suite. It also questioned whether alerts on BigCodeBench 985 located the recorded failure. These are post-hoc assessments. We retain the original labels. In the rounding example, the saved execution printed 2 while the reviewer described 1.10. Finding evidence and reading it correctly are separate operations.

## Fixed evidence

The diagnostic supplied Luna with four purposively selected cases, each repeated ten times per arm. Both arms received the same saved observations and structured output fields. Treatment explicitly separated observation, proposed expectation, specification and judgment. The primary endpoint combined transcription error and contradiction in the rationale. Neither arm reproduced the original error. In R02 one control response copied 0 and 1 correctly yet labelled them a match. In R04 the proposed expectation itself was wrong. A reviewer can reasonably dispute a test.

Repeated calls share cases. The common schema may itself help. AI-assisted annotation and lack of independent human review limit interpretation. Zero observed primary errors leaves no measured incremental benefit here. This motivated varying evidence visibility while holding submissions fixed.

## Trace and reproduce

Run the [offline build](reproducibility.md). See [paired counts](../results/baseline.csv), [replay](../results/replay.csv), [withdrawals](../results/withdrawal.csv), [implementation](../experiments/preliminary/README.md) and [source register](evidence-register.md). The rounding account and counterexample audit are private qualitative sources.
