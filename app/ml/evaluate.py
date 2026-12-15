"""Metrics for an imbalanced problem.

Accuracy is useless here: with under 1% fraud, a model that approves everything is 99%
"accurate". We use precision (how many alerts are real fraud), recall (how much fraud we
catch) and PR-AUC (both together, across every threshold).
"""

import numpy as np
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)


def ranking_metrics(y: np.ndarray, score: np.ndarray) -> dict[str, float]:
    return {
        "pr_auc": round(float(average_precision_score(y, score)), 4),
        "roc_auc": round(float(roc_auc_score(y, score)), 4),
    }


def threshold_metrics(y: np.ndarray, flagged: np.ndarray) -> dict[str, float]:
    return {
        "precision": round(float(precision_score(y, flagged, zero_division=0)), 4),
        "recall": round(float(recall_score(y, flagged, zero_division=0)), 4),
        "f1": round(float(f1_score(y, flagged, zero_division=0)), 4),
        "alert_rate": round(float(np.mean(flagged)), 4),
    }


def probability_metrics(y: np.ndarray, proba: np.ndarray) -> dict[str, float]:
    return {
        **ranking_metrics(y, proba),
        "brier": round(float(brier_score_loss(y, proba)), 5),
        "mean_predicted": round(float(np.mean(proba)), 5),
        "actual_rate": round(float(np.mean(y)), 5),
    }
