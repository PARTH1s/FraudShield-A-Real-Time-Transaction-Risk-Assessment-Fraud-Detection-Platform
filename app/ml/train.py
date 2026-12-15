"""Train, evaluate and save the fraud model.

    python -m scripts.generate_data
    python -m app.ml.train --version 1.0.0

Writes app/ml/artifacts/fraud-model-v{version}.joblib (+ .json metadata) and
docs/model-card.md with every number below.
"""

import argparse
import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import HistGradientBoostingClassifier, IsolationForest
from sklearn.inspection import permutation_importance

from app.core.config import get_settings
from app.fraud_engine.rule_engine import RuleEngine
from app.fraud_engine.rule_registry import build_rules
from app.fraud_engine.scoring import decide, rule_score
from app.ml.evaluate import probability_metrics, ranking_metrics, threshold_metrics
from app.ml.feature_pipeline import FEATURE_NAMES, to_vector
from app.ml.preprocessing import point_in_time_features, to_features

ARTIFACTS = Path("app/ml/artifacts")
SEED = 42
PARAM_GRID = [
    {"learning_rate": lr, "max_iter": it, "max_leaf_nodes": leaves}
    for lr in (0.05, 0.1)
    for it in (150, 300)
    for leaves in (15, 31)
]


def build_matrix(df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Model input (via the same `to_vector` the API uses) and the rule score per row."""
    engine = RuleEngine(build_rules(get_settings()))
    x, rules = [], []
    for row in df.itertuples(index=False):
        features = to_features(row)
        amount = Decimal(str(row.amount))
        x.append(to_vector(features, amount, row.created_at))
        rules.append(rule_score(engine.evaluate(features, amount)))
    return np.asarray(x, dtype=float), np.asarray(rules, dtype=float)


def time_split(df: pd.DataFrame, val_frac: float = 0.15, test_frac: float = 0.15):
    """Oldest data for training, newest for testing. Never a random split: that would let
    the model learn from the future and look better than it really is."""
    times = df["created_at"]
    val_start = times.quantile(1 - val_frac - test_frac)
    test_start = times.quantile(1 - test_frac)
    return (
        (times < val_start).to_numpy(),
        ((times >= val_start) & (times < test_start)).to_numpy(),
        (times >= test_start).to_numpy(),
        val_start,
        test_start,
    )


def model(params: dict) -> HistGradientBoostingClassifier:
    # No class weighting: we want the output to stay a real probability, because the API
    # mixes it with the rule score.
    return HistGradientBoostingClassifier(
        **params, l2_regularization=1.0, early_stopping=False, random_state=SEED
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Train the FraudShield model")
    parser.add_argument("--data", type=Path, default=Path("ml_training/datasets/transactions.csv"))
    parser.add_argument("--version", default="1.0.0")
    args = parser.parse_args()
    settings = get_settings()

    raw = pd.read_csv(args.data, dtype={"device_id": str})
    df = point_in_time_features(raw).sort_values("created_at").reset_index(drop=True)
    x, rules = build_matrix(df)
    y = df["is_fraud"].to_numpy()
    train, val, test, val_start, test_start = time_split(df)
    print(f"rows={len(df):,} train={train.sum():,} val={val.sum():,} test={test.sum():,}")

    # 1. Pick hyperparameters on the validation period.
    search = []
    for params in PARAM_GRID:
        proba = model(params).fit(x[train], y[train]).predict_proba(x[val])[:, 1]
        search.append({**params, **ranking_metrics(y[val], proba)})
    best = max(search, key=lambda r: r["pr_auc"])
    best_params = {k: best[k] for k in ("learning_rate", "max_iter", "max_leaf_nodes")}
    print("best params:", best_params, "val PR-AUC", best["pr_auc"])

    # 2. Choose how to blend rules and ML on validation too (never on test).
    val_model = model(best_params).fit(x[train], y[train])
    val_proba = val_model.predict_proba(x[val])[:, 1]
    weights = []
    for w in (0.0, 0.2, 0.4, 0.6, 0.8, 1.0):
        combined = (1 - w) * rules[val] + w * 100 * val_proba
        weights.append({"ml_weight": w, **ranking_metrics(y[val], combined)})

    # 3. Final model on train + validation, judged once on the untouched test period.
    fit_rows = train | val
    final = model(best_params).fit(x[fit_rows], y[fit_rows])
    proba = final.predict_proba(x[test])[:, 1]
    ml_w = settings.risk_ml_weight
    combined = (1 - ml_w) * rules[test] + ml_w * 100 * proba
    decisions = np.array(
        [
            decide(
                s,
                review_threshold=settings.risk_review_threshold,
                flag_threshold=settings.risk_flag_threshold,
            ).value
            for s in combined
        ]
    )

    iso = IsolationForest(n_estimators=200, random_state=SEED).fit(x[fit_rows])
    iso_score = -iso.score_samples(x[test])  # higher = more unusual

    yt = y[test]
    importance = permutation_importance(
        final, x[test], yt, scoring="average_precision", n_repeats=5, random_state=SEED
    )
    test_types = df.loc[test, "fraud_type"]
    recall_by_type = {
        kind: round(float((decisions[(test_types == kind).to_numpy()] != "APPROVE").mean()), 3)
        for kind in sorted(test_types[test_types != "legit"].unique())
        if kind != "legit_burst"
    }

    metrics = {
        "test": {
            "model": probability_metrics(yt, proba),
            "rules_only": ranking_metrics(yt, rules[test]),
            "isolation_forest": ranking_metrics(yt, iso_score),
            "combined": ranking_metrics(yt, combined),
        },
        "decisions": {
            "weights": {"rule": 1 - ml_w, "ml": ml_w},
            "review_or_flag": threshold_metrics(yt, decisions != "APPROVE"),
            "flag": threshold_metrics(yt, decisions == "FLAG"),
            "share": {
                d: round(float((decisions == d).mean()), 4) for d in ("APPROVE", "REVIEW", "FLAG")
            },
            "caught_by_fraud_type": recall_by_type,
        },
        "validation": {"param_search": search, "blend_weights": weights},
    }

    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    path = ARTIFACTS / f"fraud-model-v{args.version}.joblib"
    joblib.dump(final, path)
    metadata = {
        "version": args.version,
        "algorithm": "HistGradientBoostingClassifier",
        "params": best_params,
        "feature_names": list(FEATURE_NAMES),
        "sklearn_version": sklearn.__version__,
        "artifact_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "trained_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "dataset": {
            "rows": len(df),
            "fraud_rate": round(float(y.mean()), 5),
            "train_until": str(val_start),
            "test_from": str(test_start),
            "test_rows": int(test.sum()),
            "test_frauds": int(yt.sum()),
        },
        "permutation_importance": dict(
            sorted(
                (
                    (n, round(float(v), 4))
                    for n, v in zip(FEATURE_NAMES, importance.importances_mean, strict=True)
                ),
                key=lambda kv: -kv[1],
            )
        ),
        "metrics": metrics,
    }
    path.with_suffix(".json").write_text(json.dumps(metadata, indent=2))
    write_model_card(metadata)
    print(json.dumps(metrics["test"], indent=2))
    print(json.dumps(metrics["decisions"], indent=2))


def write_model_card(m: dict) -> None:
    t, d, ds = m["metrics"]["test"], m["metrics"]["decisions"], m["dataset"]
    rows = "\n".join(
        f"| {name} | {v['pr_auc']} | {v['roc_auc']} |"
        for name, v in (
            ("Rules only", t["rules_only"]),
            ("Isolation Forest (unsupervised)", t["isolation_forest"]),
            ("Gradient boosting model", t["model"]),
            (
                f"Combined ({d['weights']['rule']:.1f} rules + {d['weights']['ml']:.1f} ML)",
                t["combined"],
            ),
        )
    )
    blend = "\n".join(
        f"| {w['ml_weight']:.1f} | {w['pr_auc']} |"
        for w in m["metrics"]["validation"]["blend_weights"]
    )
    types = "\n".join(f"| {k} | {v:.0%} |" for k, v in d["caught_by_fraud_type"].items())
    imp = "\n".join(f"| {k} | {v} |" for k, v in m["permutation_importance"].items())
    decision_rows = "\n".join(
        f"| {label} | {v['precision']:.1%} | {v['recall']:.1%} | {v['alert_rate']:.2%} |"
        for label, v in (("REVIEW or FLAG", d["review_or_flag"]), ("FLAG only", d["flag"]))
    )
    Path("docs/model-card.md").write_text(f"""# Model card: fraud model v{m["version"]}

_Generated by `python -m app.ml.train`. Do not edit by hand._

> **Read this first:** the model was trained and tested on **synthetic data** made by
> `scripts/generate_data.py`. The numbers show the pipeline works and is honest. They are
> **not** evidence of how well it would catch real fraud.

## Summary

| | |
| --- | --- |
| Algorithm | `{m["algorithm"]}` `{m["params"]}` |
| Features | {len(m["feature_names"])}, built by `app/ml/feature_pipeline.py` (same code as the API) |
| Data | {ds["rows"]:,} transactions, {ds["fraud_rate"]:.2%} fraud |
| Split | by time: train/validation before `{ds["train_until"][:10]}`, test from `{ds["test_from"][:10]}` ({ds["test_rows"]:,} rows, {ds["test_frauds"]} frauds) |
| scikit-learn | {m["sklearn_version"]} |

## Test results (newest 15% of the data, never used for any choice)

| Approach | PR-AUC | ROC-AUC |
| --- | --- | --- |
{rows}

PR-AUC is the main number: with {ds["fraud_rate"]:.2%} fraud, a random guess scores about
{ds["fraud_rate"]:.3f}. ROC-AUC looks good for almost any model on imbalanced data, so it is
shown only for reference.

Isolation Forest finds *unusual* transactions, not *fraudulent* ones: big legitimate purchases
and trips abroad are unusual too. That's why the supervised model does much better.

Model probability quality: Brier score {t["model"]["brier"]}, average predicted
{t["model"]["mean_predicted"]:.4f} vs actual fraud rate {t["model"]["actual_rate"]:.4f}.

## Decisions at the current thresholds (30 = REVIEW, 70 = FLAG)

| Decision | Precision | Recall | Share of transactions |
| --- | --- | --- | --- |
{decision_rows}

Share of all test transactions: APPROVE {d["share"]["APPROVE"]:.2%}, REVIEW {d["share"]["REVIEW"]:.2%}, FLAG {d["share"]["FLAG"]:.2%}.

### Fraud caught (REVIEW or FLAG) by type

| Fraud type | Caught |
| --- | --- |
{types}

`subtle` fraud (known device, home country, a few times the usual amount) is built to look
normal. Missing most of it is expected, and it is the honest limit of these features.

## Blend weight chosen on validation data

| ML weight | Validation PR-AUC |
| --- | --- |
{blend}

## What the model relies on (permutation importance, test data)

These are **global** importances: how much test PR-AUC drops when a feature is shuffled. They
do not explain one particular transaction.

| Feature | Importance |
| --- | --- |
{imp}

## Known limitations

- Synthetic data: the model learns the fraud patterns we wrote, and nothing else.
- Training counts every earlier transaction as normal behaviour, but the API skips FLAGGED
  ones. So inside an attack burst, the attacker's device looks "known" in training and
  "new" in the API.
- No merchant, IP or failed-payment features yet.
- Thresholds and weights are demo values, chosen without a business cost model.
""")


if __name__ == "__main__":
    main()
