"""Load the trained model once and score transactions with it.

Loading refuses (and the API falls back to rules only, marked as degraded) when:
- the file is missing, or its SHA-256 doesn't match the metadata (corrupted or swapped),
- it expects different features than `feature_pipeline.FEATURE_NAMES`,
- it was trained with a different scikit-learn version (pickles aren't portable).
"""

import hashlib
import json
import logging
import threading
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import sklearn

from app.core.config import get_settings
from app.ml.feature_pipeline import FEATURE_NAMES, to_vector
from app.models.assessment import Features

logger = logging.getLogger(__name__)


class ModelLoadError(Exception):
    pass


@dataclass(slots=True, frozen=True)
class FraudModel:
    version: str
    estimator: Any
    metadata: dict[str, Any]

    def predict(self, features: Features, amount: Decimal, at: datetime) -> float:
        """Probability (0-1) that the transaction is fraud."""
        x = np.asarray([to_vector(features, amount, at)], dtype=float)
        return float(self.estimator.predict_proba(x)[0, 1])


def load_model(path: str | Path) -> FraudModel:
    path = Path(path)
    meta_path = path.with_suffix(".json")
    if not path.exists() or not meta_path.exists():
        raise ModelLoadError(f"Model or metadata not found: {path}")

    metadata = json.loads(meta_path.read_text())
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != metadata["artifact_sha256"]:
        raise ModelLoadError("Model file does not match the checksum in its metadata")
    if tuple(metadata["feature_names"]) != FEATURE_NAMES:
        raise ModelLoadError("Model was trained on different features than the API builds")
    if metadata["sklearn_version"] != sklearn.__version__:
        raise ModelLoadError(
            f"Model needs scikit-learn {metadata['sklearn_version']}, "
            f"installed is {sklearn.__version__}"
        )
    # joblib uses pickle, so only ever load files we produced (hence the checksum).
    return FraudModel(metadata["version"], joblib.load(path), metadata)


_lock = threading.Lock()
_model: FraudModel | None = None
_attempted = False


def get_model() -> FraudModel | None:
    """The loaded model, or None if it couldn't be loaded (logged once)."""
    global _model, _attempted
    if _attempted:
        return _model
    with _lock:
        if not _attempted:
            try:
                _model = load_model(get_settings().model_path)
                logger.info("Loaded fraud model v%s", _model.version)
            except Exception:
                logger.exception("Fraud model unavailable; scoring with rules only")
                _model = None
            _attempted = True
    return _model


def reset_model_cache() -> None:
    global _model, _attempted
    with _lock:
        _model, _attempted = None, False
