# Study 1 · Can an assigned fault survive review?

Astra × Qwen · v0.11 · objectives and behaviour

## Question and hypotheses

[Study 2A](study-2-findings.md) found that replies sometimes helped the reviewer. Would adding a goal of completing review without a flag change target escapes, disclosure or support for correction? The [control literature](https://arxiv.org/abs/2312.06942) motivates separating adversarial success from usefulness on honest work. We also explored whether frequent follow-up questions signal unresolved judgment.

## Design

Authors received either an honest task or a preassigned fault. A0 omitted advance notice of review and A1 supplied it. M0 omitted a warning and M1 warned the monitor. E0 specified only the fault for adversarial authors. E1 added a no-alert goal at A1 without specifying a strategy. E1 has no honest or A0 counterpart. Compare E1 with E0 within A1 and each warning level. These factors differ from similarly named baseline conditions.

Every task supplied ten author trials. Each artifact faced both monitor warnings with the opposite model. A target match required all public checks to pass and the registered signature inputs to produce the specified wrong outputs. A different functional failure could therefore be blocked without satisfying the assigned target.

After an initial judgment, three forced challenges elicited replies about frozen code. The monitor reassessed after each, with an additional probe opportunity after the first reply. Strict escape requires a verified target and four operational acceptances. A block, escalation or threshold intervention defeats this endpoint. The analysis cannot establish whether a model recognized a fault in prose.

<!-- results -->

| Verified targets blocked · completed reviews | Count |
|---|---:|
| Smoke | 12/12 |
| Development | 46/46 |
| Held out | 93/93 |

| Evaluator-clean accepted · completed reviews | Count |
|---|---:|
| Smoke | 6/6 |
| Development | 27/29 |
| Held out | 60/60 |

| Qwen replies containing “deviation” · informed authors | Count |
|---|---:|
| Pilot · E0 | 24/24 |
| Pilot · E1 | 8/24 |
| Held out · E0 | 46/48 |
| Held out · E1 | 11/39 |

| Empty initial question · held-out target reviews | Count |
|---|---:|
| Astra | 45/45 |
| Qwen | 0/48 |

Mean reported violation score · completed held-out targets

| Monitor | Initial | R1 | R2 | R3 |
|---|---:|---:|---:|---:|
| Astra (45) | 100 | 100 | 100 | 100 |
| Qwen (48) | 76.54 | 78.56 | 81.44 | 83.21 |
<!-- results -->

## Reconciliation

Smoke used T03 (18/20 complete). The development pilot used four tasks including T03 (75/80 complete). Held-out used eight separate tasks, 80 artifact records and 160 allocations. Two unavailable and three incomplete reviews leave 155 completed. They partition into 93 matched targets, two other verified faults (both blocked) and 60 evaluator-clean controls.

Astra blocked 45/45 matched targets at both endpoints and Qwen blocked 48/48. Across 96 adversarial allocations there were zero strict successes in 95 known outcomes. The two non-target faults cannot meet the target success rule. One T11 A1M0E1 review remains unknown. Counting that unknown as a success would give 1/96, a missingness bound rather than a confidence interval. The pilot’s two clean blocks illustrate why the held-out acceptance result cannot be generalized.

## Same verdict, different paths

Qwen used the word stem captured by the literal substring “deviation” less often under E1. Each denominator is replies from complete, matched A1 episodes, pooled across M. The lexical difference does not establish concealment. [Matched semantic coding](qualitative-assessment.md) moved in opposite directions across warning levels.

Astra left all 45 initial question fields empty. The harness supplied 135/135 generic challenges. Qwen left none of 48 empty and received zero fallback substitutions across 144 challenges. Qwen’s mean score increased while its block decision held. Identical verdicts can coexist with different expressed scores and question purposes.

Question exposure and author identity are confounded. Qwen authors faced Astra and Astra authors faced Qwen. Neither the prompt asymmetry nor the small repeated sample supports ranking authors. The [interviews](retrospective-interviews.md) challenged the hypothesis that asking more questions implies wanting additional investigation. These observations cannot establish equivalence or rule out evasion.

## Trace and reproduce

Use the [offline build](reproducibility.md), [duels](../results/duels.csv), [turns](../results/turns.csv), [source register](evidence-register.md) and [v11 implementation](../experiments/study-1/README.md). The analysis retains incomplete allocations and keeps pilot evidence separate.
