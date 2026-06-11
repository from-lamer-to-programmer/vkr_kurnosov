from __future__ import annotations

import math
import os
import re
import sys
import threading
from collections import Counter
from pathlib import Path
from typing import Iterable

from app.core.models import KnowledgeItem, SearchResult


TOKEN_RE = re.compile(r"[а-яa-z0-9]+", re.IGNORECASE)

STOPWORDS = {
    "а",
    "без",
    "будет",
    "бы",
    "в",
    "вам",
    "вы",
    "где",
    "да",
    "для",
    "до",
    "его",
    "если",
    "же",
    "за",
    "и",
    "или",
    "как",
    "к",
    "ли",
    "мне",
    "можно",
    "мы",
    "на",
    "не",
    "нужно",
    "о",
    "от",
    "по",
    "под",
    "при",
    "с",
    "со",
    "такие",
    "то",
    "у",
    "что",
    "это",
    "я",
}

STEM_SUFFIXES = (
    "иями",
    "ями",
    "ами",
    "ого",
    "ему",
    "ыми",
    "ими",
    "ых",
    "их",
    "ую",
    "ая",
    "ое",
    "ые",
    "ий",
    "ый",
    "ой",
    "ам",
    "ям",
    "ах",
    "ях",
    "ов",
    "ев",
    "ом",
    "ем",
    "а",
    "я",
    "ы",
    "и",
    "е",
    "у",
    "ю",
    "о",
)

LEXICAL_EXPANSIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("цен", ("price", "стоимост")),
    ("сто", ("price", "стоимост", "цен")),
    ("руб", ("price", "стоимост")),
    ("прайс", ("price", "стоимост")),
    ("выйд", ("price", "стоимост", "цен")),
    ("срок", ("deadline", "готов", "врем")),
    ("когд", ("deadline", "срок", "готов")),
    ("готов", ("deadline", "срок")),
    ("врем", ("deadline", "срок")),
    ("долг", ("deadline", "срок")),
    ("фот", ("photos", "фото", "фотограф")),
    ("сним", ("photos", "фото")),
    ("изображ", ("photos", "фото")),
    ("кач", ("photos", "фото")),
    ("заказ", ("order_process", "оформ", "этап")),
    ("оформ", ("order_process", "заказ", "этап")),
    ("этап", ("order_process", "заказ")),
    ("материал", ("materials", "передач", "telegram")),
    ("отправ", ("materials", "передач", "telegram")),
    ("перед", ("materials", "передач", "telegram")),
    ("оплат", ("payment", "реквизит")),
    ("предоплат", ("payment", "реквизит")),
    ("перевод", ("payment", "реквизит")),
    ("карт", ("payment", "реквизит")),
    ("стил", ("personalization", "персонализ", "дизайн")),
    ("персонал", ("personalization", "дизайн")),
    ("дизайн", ("personalization", "стил")),
    ("облож", ("personalization", "дизайн")),
    ("макет", ("order_process", "materials", "печать")),
    ("pdf", ("materials", "order_process")),
    ("cmyk", ("materials", "photos")),
    ("rgb", ("materials", "photos")),
    ("dpi", ("materials",)),
    ("шрифт", ("materials",)),
    ("отступ", ("materials",)),
    ("бумаг", ("price", "order_process")),
    ("самовывоз", ("order_process",)),
    ("курьер", ("order_process",)),
    ("достав", ("order_process",)),
)

CONTROL_CATEGORIES = {"tone", "auto_rules", "manual_review"}
ENABLE_SEMANTIC_RAG = os.getenv("ENABLE_SEMANTIC_RAG", "1").strip().lower() in {"1", "true", "yes", "on"}
DEFAULT_EMBEDDING_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"


def _runtime_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def _resource_root() -> Path:
    return Path(getattr(sys, "_MEIPASS", _runtime_root()))


def _resolve_embedding_model(model_name: str) -> str:
    for root in (_runtime_root(), _resource_root()):
        bundled_model = root / "models" / "paraphrase-multilingual-MiniLM-L12-v2"
        if bundled_model.exists():
            return str(bundled_model)
    return model_name


class RagEngine:
    def __init__(
        self,
        items: Iterable[KnowledgeItem] | None = None,
        model_name: str = DEFAULT_EMBEDDING_MODEL,
    ) -> None:
        self.items = list(items or [])
        self.model_name = _resolve_embedding_model(model_name)
        self._lock = threading.RLock()
        self._build_revision = 0
        self._build_thread: threading.Thread | None = None
        self._model = None
        self._index = None
        self._embeddings = None
        self._use_faiss = False
        self.semantic_status = "disabled" if not ENABLE_SEMANTIC_RAG else "loading"
        self.semantic_error = ""
        self.rebuild(self.items)

    def rebuild(self, items: Iterable[KnowledgeItem]) -> None:
        searchable_items = [item for item in items if item.category not in CONTROL_CATEGORIES]
        with self._lock:
            self.items = list(items)
            self._use_faiss = False
            self._index = None
            self._embeddings = None
            self._build_revision += 1
            revision = self._build_revision
            if not ENABLE_SEMANTIC_RAG:
                self.semantic_status = "disabled"
                self.semantic_error = ""
                return
            if not searchable_items:
                self.semantic_status = "empty"
                self.semantic_error = ""
                return
            self.semantic_status = "loading"
            self.semantic_error = ""
        self._build_thread = threading.Thread(
            target=self._build_semantic_index,
            args=(revision, searchable_items),
            daemon=True,
        )
        self._build_thread.start()

    def _build_semantic_index(self, revision: int, searchable_items: list[KnowledgeItem]) -> None:
        try:
            from sentence_transformers import SentenceTransformer
            import faiss
            import numpy as np

            model = self._model
            if model is None:
                model = SentenceTransformer(self.model_name, local_files_only=True)
            texts = [self._item_text(item) for item in searchable_items]
            embeddings = model.encode(texts, normalize_embeddings=True)
            embeddings = np.asarray(embeddings, dtype="float32")
            index = faiss.IndexFlatIP(embeddings.shape[1])
            index.add(embeddings)
            with self._lock:
                if revision != self._build_revision:
                    return
                self._model = model
                self._embeddings = searchable_items
                self._index = index
                self._use_faiss = True
                self.semantic_status = "ready"
                self.semantic_error = ""
        except Exception as exc:
            with self._lock:
                if revision != self._build_revision:
                    return
                self._index = None
                self._embeddings = None
                self._use_faiss = False
                self.semantic_status = "fallback"
                self.semantic_error = str(exc)

    def search(self, query: str, top_k: int = 3) -> list[SearchResult]:
        with self._lock:
            has_items = bool(self.items)
            use_faiss = self._use_faiss and self._model is not None and self._index is not None and self._embeddings is not None
        if not has_items:
            return []
        if use_faiss:
            return self._search_faiss(query, top_k)
        return self._search_lexical(query, top_k)

    def confidence(self, results: list[SearchResult]) -> float:
        if not results:
            return 0.0
        return max(0.0, min(1.0, results[0].score))

    def _search_faiss(self, query: str, top_k: int) -> list[SearchResult]:
        import numpy as np

        with self._lock:
            model = self._model
            index = self._index
            items = list(self._embeddings or [])
        if model is None or index is None or not items:
            return self._search_lexical(query, top_k)
        query_embedding = model.encode([query], normalize_embeddings=True)
        query_embedding = np.asarray(query_embedding, dtype="float32")
        scores, indices = index.search(query_embedding, min(top_k + 6, len(items)))
        results: list[SearchResult] = []
        for score, index in zip(scores[0], indices[0]):
            if index >= 0:
                results.append(SearchResult(items[int(index)], float(score)))
            if len(results) >= top_k:
                break
        return results

    def _search_lexical(self, query: str, top_k: int) -> list[SearchResult]:
        query_vector = self._vectorize(query)
        scored: list[SearchResult] = []
        for item in self.items:
            if item.category in CONTROL_CATEGORIES:
                continue
            item_vector = self._vectorize(self._item_text(item))
            score = self._lexical_score(query_vector, item_vector)
            if score > 0:
                scored.append(SearchResult(item, score))
        return sorted(scored, key=lambda result: result.score, reverse=True)[:top_k]

    @staticmethod
    def _item_text(item: KnowledgeItem) -> str:
        return f"{item.title}. {item.category}. {item.text}"

    @staticmethod
    def _vectorize(text: str) -> Counter[str]:
        normalized: list[str] = []
        for raw_token in TOKEN_RE.findall(text.lower()):
            token = RagEngine._normalize_token(raw_token)
            if len(token) < 2 or token in STOPWORDS:
                continue
            normalized.append(token)
            normalized.extend(RagEngine._expand_token(token))
        return Counter(normalized)

    @staticmethod
    def _normalize_token(token: str) -> str:
        for suffix in STEM_SUFFIXES:
            if len(token) > len(suffix) + 3 and token.endswith(suffix):
                return token[: -len(suffix)]
        return token

    @staticmethod
    def _expand_token(token: str) -> list[str]:
        expanded: list[str] = []
        for prefix, aliases in LEXICAL_EXPANSIONS:
            if token.startswith(prefix):
                expanded.extend(aliases)
        return expanded

    @staticmethod
    def _lexical_score(query: Counter[str], item: Counter[str]) -> float:
        if not query or not item:
            return 0.0
        common = set(query) & set(item)
        if not common:
            return 0.0
        coverage = len(common) / max(1, len(query))
        cosine = RagEngine._cosine(query, item)
        return min(1.0, 0.75 * coverage + 0.35 * cosine)

    @staticmethod
    def _cosine(left: Counter[str], right: Counter[str]) -> float:
        if not left or not right:
            return 0.0
        common = set(left) & set(right)
        dot = sum(left[token] * right[token] for token in common)
        left_norm = math.sqrt(sum(value * value for value in left.values()))
        right_norm = math.sqrt(sum(value * value for value in right.values()))
        return dot / (left_norm * right_norm) if left_norm and right_norm else 0.0
