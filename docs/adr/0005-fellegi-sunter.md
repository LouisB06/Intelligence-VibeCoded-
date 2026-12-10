# ADR-0005: Fellegi–Sunter probabilistic linkage with EM

**Status:** accepted

Per-field agreement levels with m/u probabilities estimated by EM (unsupervised) and optionally
refined on labelled pairs. Match weight is the sum of log-likelihood ratios — decomposable per
field, therefore directly explainable in the review UI. Posterior calibration is checked on
synthetic ground truth. A gradient-boosted/NN scorer may be added later as a challenger model,
never as the sole explainer.
