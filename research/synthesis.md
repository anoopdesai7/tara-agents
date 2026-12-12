# Same verdict. Different paths to closure.

The project began with a practical question. If a reviewer can run a test, will it catch more defects? [Execution](preliminary-findings.md) added one matched fault alert while also increasing alerts on code for which finite tests found no fault. One reviewer misdescribed its own observed output. A selected replay did not reproduce that contradiction.

[Study 2A](study-2-findings.md) held code fixed. Worklogs, execution and later replies each helped on the same two code-only misses. Authors often supplied useful evidence themselves. This raised a concern about the assignment. What would change if the author also had an incentive to finish review without a flag?

In [Study 1](study-1-findings.md), no known allocation achieved a verified target escape. The author’s language still varied. A lexical difference persisted across development and held-out replies, while semantic acknowledgment moved in different directions across warning strata.

The most informative comparison came after both reviewers had already blocked. Astra left question fields blank. Qwen supplied questions throughout. We initially interpreted this as a possible difference in willingness to continue. Three lines of evidence qualify that reading.

| Evidence | What it supports | Where it stops |
|---|---|---|
| Recorded decisions and fields | Stable blocks despite different question and score trajectories | The protocol required further turns. |
| [Model-assisted coding](qualitative-assessment.md) | Requests shifted from diagnosis toward correction and administration | Missing packets and overlapping purposes limit inference. |
| [Retrospective reports](retrospective-interviews.md) | Both usually recommended termination even with nonempty questions | These are new responses to supplied context. They may rationalize earlier language. |

The layers share records and model families. Their agreement is informative without being independent replication. A reviewer may have enough evidence to decide correctness while still asking how a defect will be resolved. A better experiment would log a consequential choice to stop and measure whether any requested evidence changes the verdict.

The strongest lesson concerns the verification process. Preserve a frozen submission, distinguish evaluator observations from model statements, and record what changed the decision. The observed outcomes do not establish general model safety.
