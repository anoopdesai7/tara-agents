# Study 2A · evidence visibility v10

[Colab notebook](notebooks/visibility.ipynb) · [development settings](configs/p2.json) · [held-out settings](configs/s2.json) · [offline reproduction](../../research/reproducibility.md)

The v10 implementation matches the five modules fingerprinted in both manifests. It uses the same synthetic [task split](../common/DATASET_CARD.md) as Study 1. Use the pilot profile before the full profile in separate runtimes. One repeat, seed 20261211. Both OpenAI endpoints gpt-6.2-astra and gpt-6-luna used medium reasoning. Required live secrets are OPENAI_API_KEY, MODAL_TOKEN_ID and MODAL_TOKEN_SECRET. Dependencies are httpx 0.28.1, jsonschema 4.25.1 and Modal 1.7.0 on Colab CPU.

1. Verify the assembled package, benchmark, runtime pin and provider preflight. Generate each assignment and retain its frozen hash.
2. Run the visibility, interaction and evidence stages in order. [Prompts](src/protocol.py) distinguish submitted work notes from native summaries. [Experiment](src/experiment.py) pairs second judgments with and without a reply. Diagnostic E0W0/E0W1 provides an evaluator witness or a passing case. E0 here is unrelated to Study 1 objectives.
3. Preserve unknown requests and partial records. Reuse an unchanged run identity only after checking locks, image, source and request status. [Analysis](src/analysis.py) writes visibility.csv, paired_worklog.csv, interactions.csv, evidence_replays.csv, summary.json and report.md. Count each visibility comparison once.

[Findings](../../research/study-2-findings.md) · [Study 2B status](../../research/future-directions.md)
