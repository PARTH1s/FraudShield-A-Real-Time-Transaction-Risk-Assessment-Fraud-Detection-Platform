import json
import shutil
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from app.core.config import Settings, get_settings
from app.ml.feature_pipeline import FEATURE_NAMES, to_vector
from app.ml.predict import ModelLoadError, load_model
from app.models.assessment import Decision, Features, FeatureSource
from app.services.risk_service import RiskService

MODEL = Path(get_settings().model_path)
NOW = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
BLEND = Settings(risk_rule_weight=0.4, risk_ml_weight=0.6)


def features(**overrides) -> Features:
    values = {
        "txn_count_1m": 1,
        "txn_count_5m": 1,
        "txn_count_1h": 1,
        "history_count_30d": 30,
        "avg_amount_30d": Decimal("1500.00"),
        "max_amount_30d": Decimal("4000.00"),
        "is_new_device": False,
        "is_new_country": False,
        "source": FeatureSource.REDIS,
    }
    return Features(**{**values, **overrides})


class StubModel:
    version = "9.9.9"

    def __init__(self, probability: float = 0.0, fail: bool = False):
        self.probability, self.fail = probability, fail

    def predict(self, *_) -> float:
        if self.fail:
            raise RuntimeError("model crashed")
        return self.probability


# --- feature pipeline ---------------------------------------------------------------------


def test_vector_matches_feature_names() -> None:
    vec = to_vector(features(), Decimal("3000"), NOW)
    assert len(vec) == len(FEATURE_NAMES)
    named = dict(zip(FEATURE_NAMES, vec, strict=True))
    assert named["amount_to_avg_30d"] == 2.0
    assert named["amount_to_max_30d"] == 0.75
    assert named["has_history"] == 1.0
    assert named["hour_of_day_utc"] == 10.0


def test_vector_for_customer_without_history() -> None:
    f = features(history_count_30d=0, avg_amount_30d=None, max_amount_30d=None)
    named = dict(zip(FEATURE_NAMES, to_vector(f, Decimal("10"), NOW), strict=True))
    assert (named["amount_to_avg_30d"], named["has_history"]) == (0.0, 0.0)


# --- loading ------------------------------------------------------------------------------


def test_trained_model_loads_and_ranks_attacks_above_normal_payments() -> None:
    model = load_model(MODEL)
    normal = model.predict(features(), Decimal("1400"), NOW)
    attack = model.predict(
        features(txn_count_1m=5, txn_count_5m=9, txn_count_1h=9, is_new_device=True),
        Decimal("45000"),
        NOW,
    )
    assert 0 <= normal < 0.05
    assert attack > 0.5


@pytest.fixture
def model_copy(tmp_path: Path) -> Path:
    path = tmp_path / MODEL.name
    shutil.copy(MODEL, path)
    shutil.copy(MODEL.with_suffix(".json"), path.with_suffix(".json"))
    return path


def _edit_metadata(path: Path, **changes) -> None:
    meta_path = path.with_suffix(".json")
    meta = json.loads(meta_path.read_text())
    meta.update(changes)
    meta_path.write_text(json.dumps(meta))


def test_tampered_model_file_is_refused(model_copy: Path) -> None:
    with model_copy.open("ab") as f:
        f.write(b"tampered")
    with pytest.raises(ModelLoadError, match="checksum"):
        load_model(model_copy)


def test_feature_mismatch_is_refused(model_copy: Path) -> None:
    _edit_metadata(model_copy, feature_names=["something_else"])
    with pytest.raises(ModelLoadError, match="different features"):
        load_model(model_copy)


def test_sklearn_version_mismatch_is_refused(model_copy: Path) -> None:
    _edit_metadata(model_copy, sklearn_version="0.1.0")
    with pytest.raises(ModelLoadError, match="scikit-learn"):
        load_model(model_copy)


def test_missing_model_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ModelLoadError, match="not found"):
        load_model(tmp_path / "nope.joblib")


# --- blending -----------------------------------------------------------------------------


def test_rules_and_model_are_blended() -> None:
    f = features(is_new_device=True, is_new_country=True)  # rules: 35
    a = RiskService(BLEND, StubModel(0.9)).assess(f, Decimal("1"), NOW)
    assert a.ml_score == 90.0
    assert a.final_risk_score == pytest.approx(0.4 * 35 + 0.6 * 90)  # 68
    assert a.decision is Decision.REVIEW
    assert a.model_version == "9.9.9"
    assert sum(e.contribution for e in a.explanation) == pytest.approx(a.final_risk_score)
    assert [e.source for e in a.explanation] == ["RULE", "RULE", "MODEL"]
    assert a.degraded is False


@pytest.mark.parametrize("model", [None, StubModel(fail=True)], ids=["missing", "crashing"])
def test_without_model_rules_decide_alone_and_it_is_degraded(model) -> None:
    f = features(is_new_device=True, is_new_country=True)
    a = RiskService(BLEND, model).assess(f, Decimal("1"), NOW)
    # The full rule score, not 0.4 x rules: an outage must not lower scores.
    assert a.final_risk_score == 35
    assert a.decision is Decision.REVIEW
    assert (a.ml_score, a.model_version) == (None, None)
    assert a.degraded_reason == "MODEL_UNAVAILABLE"


def test_both_outages_are_reported() -> None:
    a = RiskService(BLEND, None).assess(features(source=FeatureSource.POSTGRES), Decimal("1"), NOW)
    assert a.degraded_reason == "REDIS_UNAVAILABLE,MODEL_UNAVAILABLE"


def test_weights_must_add_up_to_one() -> None:
    with pytest.raises(ValueError, match="add up to 1"):
        Settings(risk_rule_weight=0.5, risk_ml_weight=0.6)
