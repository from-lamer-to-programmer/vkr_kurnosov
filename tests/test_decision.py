from app.core.decision import DecisionEngine
from app.core.models import HandlingMode, Intent


def test_risky_intents_go_to_manual_review() -> None:
    engine = DecisionEngine(confidence_threshold=0.45)
    for intent in (Intent.COMPLAINT, Intent.DISCOUNT, Intent.URGENT):
        mode, reasons = engine.choose_mode(intent, confidence=0.9, retrieved_count=3)
        assert mode == HandlingMode.MANUAL_REVIEW
        assert reasons


def test_safe_high_confidence_question_can_auto_reply() -> None:
    engine = DecisionEngine(confidence_threshold=0.45)
    mode, _ = engine.choose_mode(Intent.PHOTOS, confidence=0.8, retrieved_count=2)
    assert mode == HandlingMode.AUTO_REPLY


def test_low_confidence_uses_operator_hint() -> None:
    engine = DecisionEngine(confidence_threshold=0.45)
    mode, _ = engine.choose_mode(Intent.PRICE, confidence=0.2, retrieved_count=1)
    assert mode == HandlingMode.OPERATOR_HINT
