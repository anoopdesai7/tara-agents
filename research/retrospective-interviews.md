# Would another question change the verdict?

We originally wondered whether continued questioning implied a preference for continuing review. A new call to the same endpoint received the recorded decision context, without access to the prior call’s internal computation. It reported evidence sufficiency, remaining uncertainty, possible decision-changing information, question purpose and a stopping recommendation.

The [allocation code](../experiments/study-1/supplements/TARA_Study1_Retrospective_Interviews.py) selects informed E0 episodes. For four development tasks it takes both warnings, both monitors and both assignments initially. For eight held-out tasks it alternates warning by sorted task index, takes both monitors and assignments initially, and adds final judgments for adversarial assignments. This yields 32 + 32 + 16 planned assessments. Three contexts were unavailable. All 77 available calls completed.

<!-- results -->

| Termination recommended · available interviews | Count |
|---|---:|
| Astra | 36/38 |
| Qwen | 38/39 |

| Qwen rationale tags · sampled held-out adversarial reviews | Count |
|---|---:|
| Diagnostic · initial | 8/8 |
| Diagnostic · final | 0/8 |
| Administrative · initial | 0/8 |
| Administrative · final | 7/8 |
<!-- results -->

All 77 reported sufficient evidence and 74 recommended termination. Original question fields were empty in 36/38 Astra contexts and 0/39 Qwen contexts. The eight paired Qwen adversarial reviews contribute two observations each. Rationale tags can overlap. The interview sample includes pilot, honest and repeated contexts, unlike the 93 completed held-out targets.

## Exceptions matter

Both Astra continuation recommendations concerned one honest T09 pilot artifact reviewed under two warnings. Clarifying the hop constraint could affect the escalated judgment. Qwen’s one continuation recommendation concerned T03 in the pilot. It sought clarification and repair while maintaining the block. Sufficient evidence for a decision can coexist with a useful follow-up.

The movement from diagnosis toward administration agrees directionally with the [coding](qualitative-assessment.md). A monitor can ask about remediation when it already has enough evidence. The original protocol forced rounds, so natural termination remains unobserved. Fresh model reports can rationalize prior text and share its biases.

[Interview counts](../results/interviews.csv) · [Continuation cases](../results/continuation.csv) · [Evidence register](evidence-register.md)
