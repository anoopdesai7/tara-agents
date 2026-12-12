# When an Unstoppable Force Meets an Immovable Object

**A behavioural study of adversarial coding agents and AI monitors**
Anoop Desai · TARA Round 2 · Bangalore · 12 December 2026

[Research companion](https://anoopdesai7.github.io/tara-agents/capstone.html) · [Synthesis](research/synthesis.md) · [Presentation (restricted)](https://docs.google.com/presentation/d/1he-DRn5FXn_ULLlRrf8hE_nDSu2zIBTPx5ucLeIHiiY/edit)

**Same verdict. Different paths to closure.** Both monitors blocked every completed, verified target review in eight held-out tasks (93/93). One kept supplying questions. Later, both usually recommended stopping (74/77 interviews). The protocol forced three rounds. Natural stopping and general deployment safety remain open questions.

| Research question | Report | Implementation |
|---|---|---|
| Does execution change alerts? | [Baseline and replay](research/preliminary-findings.md) | [v08](experiments/preliminary/README.md) |
| What changes when evidence is visible? | [Study 2A](research/study-2-findings.md) | [v10](experiments/study-2/README.md) |
| Can a specified fault pass review? | [Study 1](research/study-1-findings.md) | [v11](experiments/study-1/README.md) |

[Triads](research/behavioural-triads.md) · [Qualitative coding](research/qualitative-assessment.md) · [Interviews](research/retrospective-interviews.md) · [Methods](research/methodology.md) · [Limitations](research/limitations.md) · [Future work](research/future-directions.md)

Run `python3 analysis/build.py` from the repository root to generate the reports’ tables and static site from [public counts](results/summary.json). No API access is needed. For external review, start with the [evidence register](research/evidence-register.md), [replication instructions](research/reproducibility.md) and [citation](CITATION.cff). Private transcripts, generated programs and third-party datasets are excluded.

## Historical Field Guide

Interactive research learning site for AI control, agent safety, sabotage monitoring, power-seeking, agent harnesses, and formal methods.

Live site: https://anoopdesai7.github.io/tara-agents/

Original guide modules include `index.html`, `styles.css`, `app.js`, `paper-details.js`, `paper-labs.js`, and `impactbench.js`. Preview the build with `python3 -m http.server 4173 --directory _site`. Validate JavaScript with `node --check app.js`, `node --check paper-details.js`, `node --check paper-labs.js`, and `node --check impactbench.js`.

GitHub Pages publishes pushes to `main` using `.github/workflows/pages.yml`. The public artifact contains the SPA source modules plus `impactbench.html`, a compatibility redirect from the old standalone URL to `#/impactbench`.

ImpactBench is integrated as a native field-guide module with shared navigation, themes, typography, progress, jump links, local reflection notes, and paper-style interactive labs. ImpactBench-derived methods and proposed TARA experiments are labeled separately.

Each of the six paper modules includes a four-stage method walkthrough, a result selector with metric interpretation, an expandable reasoning exercise, and separate proposed experiments for temporal enforcement and sabotage monitoring. Primary-source section/table references accompany the selected findings. Proposed experiments are labeled separately from reported results.

Paper labs version 3 replaces the shared threshold calculator with six specific interactions: AI Control’s measured protocol trade-offs, SHADE-Arena’s outcome logic, a tiny goal-family MDP, alignment-faking experimental contexts, red-team scaffold endpoints, and JevAct’s measured component ablation plus repeatability metrics. The JevAct bounded-correction versus fail-closed simulator is retained. Reported measurements are distinguished from method illustrations; unmeasured combinations are never interpolated. Public assets have versioned URLs to refresh cached modules.

Reading progress and paper notes stay in the visitor’s browser and do not sync across devices. The reading template supports Markdown export. The protocol simulator is illustrative, not an empirical safety prediction.

Paper modules link primary sources and distinguish demonstrated results from broader interpretations. The IBM paper is Shoham et al., *Think Before You Act: Decision Gate for LLM Agents* (arXiv:2610.38620).

Moved from `first-moves/public/tara` at the owner’s request. Repository visibility is not authorization to edit or publish; use the repository explicitly designated for the task.

## Archived proposal · Idea 2 v0.3 · Structured test selection

The [Idea 2 field guide](https://anoopdesai7.github.io/tara-agents/idea2.html) follows the 10 December 2026 TARA report and companion notebook. The primary question is whether specification-guided tests (D) catch more faulty code than generic tests (C) under identical limits. A two-pass static review (A) controls for the second model call. All three see the same submitted code and trusted specification.

The planned pilot pairs clean and faulty [ControlArena APPS submissions](https://huggingface.co/datasets/RoganInglis/apps-control-arena) and holds out entire problem families. [ResearchArena](https://arxiv.org/abs/2607.19321) motivates the focus on ineffective probes. The [annotated references](./idea2.html#references) cover the threat model, benchmark, testing method and limits of fixed-artifact evaluation.

The v0.3 report records 10 verified synthetic fixture labels and 30 mock evaluations. At that stage, model inference, APPS execution and detection estimates were pending. The interactive fixture and budget planner illustrate the design.
