from __future__ import annotations

from app.core.classifier import RISK_INTENTS
from app.core.models import HandlingMode, Intent


SAFE_AUTO_INTENTS = {
    Intent.PRICE,
    Intent.DEADLINE,
    Intent.PHOTOS,
    Intent.ORDER_PROCESS,
    Intent.PAYMENT,
    Intent.PERSONALIZATION,
}


class DecisionEngine:
    def __init__(self, confidence_threshold: float = 0.45) -> None:
        self.confidence_threshold = confidence_threshold

    def choose_mode(self, intent: Intent, confidence: float, retrieved_count: int) -> tuple[HandlingMode, list[str]]:
        reasons: list[str] = []
        if intent in RISK_INTENTS:
            reasons.append(f"Категория {intent.value} требует участия оператора.")
            return HandlingMode.MANUAL_REVIEW, reasons
        if retrieved_count == 0:
            reasons.append("Не найдены релевантные инструкции в базе знаний.")
            return HandlingMode.MANUAL_REVIEW, reasons
        if confidence < self.confidence_threshold:
            reasons.append("Уверенность поиска ниже порога.")
            return HandlingMode.OPERATOR_HINT, reasons
        if intent in SAFE_AUTO_INTENTS:
            reasons.append("Типовой безопасный вопрос с достаточной уверенностью.")
            return HandlingMode.AUTO_REPLY, reasons
        reasons.append("Сценарий требует проверки оператором.")
        return HandlingMode.OPERATOR_HINT, reasons
