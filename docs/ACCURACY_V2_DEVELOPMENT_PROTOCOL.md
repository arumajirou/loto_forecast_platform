# Accuracy-v2 development evidence

> **Implementation status:** only the standalone parts exist: `loto.evaluation.feature_factory`,
> `loto.evaluation.accuracy_v2` and `DecodeObjective.DIRECT_UTILITY`. They are not connected to
> `unified_campaign` or `parallel_campaign`, so no campaign yet uses these features, hashes this
> identity into its protocol, or writes the per-arm records and JSON files described below.
> Connecting them changes the default features and the protocol hash of every candidate model, and
> is a separate decision.

Accuracy-v2 is development-only and uses clean chronological OOF evidence. It cannot use
`時系列予測モデル_精度解析結果_2025-08-21` as training, validation, OOF, Holdout,
Prospective, or direct model-selection evidence. That archive is represented only as a
hypothesis-generation prior; its broad-model hints do not establish Numbers4 accuracy.

`configs/evaluation/accuracy_v2_feature_identities.json` freezes the engineered feature families:

- `G1_frequency`
- `G2_gap`
- `G3_distance_within_tau`
- `G4_transition`
- `G5_cross_position`

The full identity is hashed into the protocol. Outer-OOF feature selection is forbidden. The
current configuration uses every frozen group; a later subset experiment must create its
selection evidence entirely inside inner Train OOF.

For Numbers4, every successful arm records `position_1_hit_at_1` through
`position_4_hit_at_1` for each seed and fold, plus position × seed and position × fold summaries.
Position heterogeneity is described but not presumed. Position-specific modeling or calibration
remains unpromoted unless it reproduces on clean development OOF.

When explicit A/B/C arms are supplied, `PAIRED_DRAW_STATISTICS.json` retains B−A, C−A, and C−B
Hit@±1 comparisons. The bootstrap samples draws (keeping all four positions together), with
10,000 repetitions, fixed seed `20260814`, and a 95% CI.

Direct within-tau models retain q(c) = P(|Y-c| ≤ 1) before actuals are read. Their binary Brier,
utility ECE, and binary log-loss are diagnostic-only. q(c) is not a categorical PMF and is not
required to sum to one across candidate values.

`DEVELOPMENT_PROMOTION.json` records a development decision only. A new arm is
`DEVELOPMENT_IMPROVED` when its mean Hit@±1 delta is positive, neither worst-seed nor worst-fold
Hit@±1 deteriorates beyond the frozen zero tolerance, and retained paired draw evidence exists.
A delta of at least 0.02 sets `strong_improvement`. The 0.90 Hit@±1 value is preserved solely as
a stretch target and is never a development acceptance gate; automatic promotion remains false.
