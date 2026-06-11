from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Intent(str, Enum):
    PRICE = "price"
    DEADLINE = "deadline"
    PHOTOS = "photos"
    ORDER_PROCESS = "order_process"
    PAYMENT = "payment"
    PERSONALIZATION = "personalization"
    STATUS = "status"
    COMPLAINT = "complaint"
    DISCOUNT = "discount"
    URGENT = "urgent"
    CUSTOM_REQUEST = "custom_request"
    UNKNOWN = "unknown"


class HandlingMode(str, Enum):
    AUTO_REPLY = "AUTO_REPLY"
    OPERATOR_HINT = "OPERATOR_HINT"
    MANUAL_REVIEW = "MANUAL_REVIEW"


@dataclass(frozen=True)
class KnowledgeItem:
    id: int | None
    title: str
    category: str
    text: str


@dataclass(frozen=True)
class SearchResult:
    item: KnowledgeItem
    score: float


@dataclass(frozen=True)
class AnalysisResult:
    intent: Intent
    mode: HandlingMode
    confidence: float
    risk_reasons: list[str]
    retrieved: list[SearchResult]
    answer: str
