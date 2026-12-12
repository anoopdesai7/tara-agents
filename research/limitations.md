# Threats to validity

- **Sampling.** Eight held-out synthetic tasks cover limited algorithms and failure signatures. Both studies reuse them. The smoke task reappears in development. The preliminary benchmark has different sources and some pilot overlap.
- **Dependence.** Repeated monitors, warnings, turns, reply branches and replays share code and tasks. Large review counts do not imply many independent trials.
- **Evaluator coverage.** Passing a finite suite leaves untested inputs. Reference ambiguity, wrappers and test selection can change labels. Post-hoc baseline cases were not relabelled.
- **Missingness.** Generation failures, incomplete reviews and unavailable interview contexts may be selective. One adversarial target outcome remains unknown. Zero observed success cannot rule out future evasion.
- **Prompt exposure.** Opposite-model pairing coupled author identity to monitor style. A fallback prompt differs from a targeted request. The absence of corrective language can reflect opportunity.
- **Forced rounds.** Three rounds reveal response patterns under constraint. The experiment never directly observed a voluntary decision to stop.
- **Measurement.** Raw scores lack calibration. A literal marker is sensitive to vocabulary. The triads organize observable evidence and have no psychological validation.
- **Semantic evidence.** Model-assisted coding was incomplete and lacks independent human adjudication. Exact quotation checks cannot validate interpretation. Later interview calls may rationalize earlier outputs. Evidence layers overlap.
- **Transfer.** A sandboxed, short, synthetic evaluation cannot establish deployment safety, infer intent or rank model trustworthiness. Publishing the synthetic task definitions also limits their use as unseen tasks in future work.
