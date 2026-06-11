from __future__ import annotations

import threading
import time

from app.core.classifier import MessageClassifier
from app.core.database import Database
from app.core.decision import DecisionEngine
from app.core.generator import AnswerGenerator
from app.core.models import AnalysisResult
from app.core.rag import RagEngine


HISTORY_CONTEXT_LIMIT = 50
WARMUP_ATTEMPTS = 18
WARMUP_RETRY_DELAY_SECONDS = 5


class AssistantService:
    def __init__(self, database: Database) -> None:
        self.database = database
        self.classifier = MessageClassifier()
        self.rag = RagEngine(database.list_knowledge_items())
        threshold = float(database.get_setting("confidence_threshold", "0.45"))
        self.decision = DecisionEngine(threshold)
        self.generator = AnswerGenerator(
            api_url=database.get_setting("ollama_api_url", "http://localhost:11434/api/chat"),
            model=database.get_setting("ollama_model", "qwen3:8b"),
        )
        self.last_generation_error = ""
        self._warmup_lock = threading.Lock()
        self._ollama_lock = threading.Lock()
        self._warmup_stop = threading.Event()
        self.model_warmup_state = "idle"
        self.model_warmup_error = ""
        self._warmup_thread: threading.Thread | None = None

    def rebuild_index(self) -> None:
        self.rag.rebuild(self.database.list_knowledge_items())

    def warmup_model_async(self) -> None:
        if self._warmup_thread is not None and self._warmup_thread.is_alive():
            return
        self._warmup_stop.clear()
        self._warmup_thread = threading.Thread(target=self._warmup_model, daemon=True)
        self._warmup_thread.start()

    def _set_warmup_state(self, state: str, error: str = "") -> None:
        with self._warmup_lock:
            self.model_warmup_state = state
            self.model_warmup_error = error

    def _warmup_model(self) -> None:
        self._set_warmup_state("warming")
        last_error = ""

        for attempt in range(1, WARMUP_ATTEMPTS + 1):
            if self._warmup_stop.is_set():
                self._set_warmup_state("idle", "Фоновый прогрев остановлен: запущена генерация ответа.")
                self.generator._log_console("Assistant warmup stopped: generation requested")
                return

            with self._ollama_lock:
                model_loaded = self.generator.is_model_loaded()
            if model_loaded:
                self._set_warmup_state("ready")
                self.generator._log_console("Assistant warmup ready: model already loaded")
                return

            try:
                with self._ollama_lock:
                    self.generator.warmup()
            except RuntimeError as exc:
                last_error = str(exc)
                if not self._is_transient_warmup_error(last_error):
                    self._set_warmup_state("error", last_error)
                    self.generator._log_console(f"Assistant warmup failed: {last_error}")
                    return

                self._set_warmup_state(
                    "warming",
                    (
                        f"{last_error} Qwen еще загружается, "
                        f"попытка прогрева {attempt}/{WARMUP_ATTEMPTS}..."
                    ),
                )
                self.generator._log_console(
                    "Assistant warmup waiting: "
                    f"attempt={attempt}/{WARMUP_ATTEMPTS}, "
                    f"retry_in={WARMUP_RETRY_DELAY_SECONDS}s"
                )
                if self._warmup_stop.wait(WARMUP_RETRY_DELAY_SECONDS):
                    self._set_warmup_state("idle", "Фоновый прогрев остановлен: запущена генерация ответа.")
                    self.generator._log_console("Assistant warmup stopped while waiting: generation requested")
                    return
                continue

            self._set_warmup_state("ready")
            self.generator._log_console("Assistant warmup ready: warmup request ok")
            return

        with self._ollama_lock:
            model_loaded = self.generator.is_model_loaded()
        if model_loaded:
            self._set_warmup_state("ready")
            self.generator._log_console("Assistant warmup ready: model loaded after waiting")
            return

        self._set_warmup_state(
            "idle",
            (
                f"Фоновый прогрев не завершился за "
                f"{WARMUP_ATTEMPTS * WARMUP_RETRY_DELAY_SECONDS} секунд. "
                "Модель Qwen будет загружена при первом запросе."
            ),
        )
        self.generator._log_console(
            f"Assistant warmup timeout: last_error={last_error or 'no response'}"
        )

    @staticmethod
    def _is_transient_warmup_error(message: str) -> bool:
        text = message.lower()
        return any(
            marker in text
            for marker in (
                "пока не готова ответить",
                "не успела ответить",
                "загружается",
                "не завершился",
                "service unavailable",
                "503",
                "timeout",
                "timed out",
                "таймаут",
                "loading",
            )
        )

    def _guidance_instructions(self) -> list[str]:
        items = self.database.list_knowledge_items()
        return [
            item.text
            for item in items
            if item.category in {"tone", "auto_rules", "manual_review"}
        ]

    def analyze(
        self,
        message: str,
        history: list[str] | None = None,
        revision_request: str = "",
        previous_answer: str = "",
    ) -> AnalysisResult:
        self._warmup_stop.set()
        history = (history or [])[-HISTORY_CONTEXT_LIMIT:]
        intent = self.classifier.classify(message, history)
        search_query = "\n".join(history + [message])
        retrieved = self.rag.search(search_query, top_k=4)
        confidence = self.rag.confidence(retrieved)
        mode, reasons = self.decision.choose_mode(intent, confidence, len(retrieved))
        self.generator._log_console(
            "Assistant analyze: "
            f"model={self.generator.model}, url={self.generator.api_url}, "
            f"message_chars={len(message)}, history_messages={len(history)}, "
            f"retrieved={len(retrieved)}, confidence={confidence:.3f}, mode={mode.value}",
        )
        try:
            with self._ollama_lock:
                answer = self.generator.generate(
                    message,
                    history,
                    retrieved,
                    mode,
                    reasons,
                    revision_request=revision_request,
                    previous_answer=previous_answer,
                    guidance=self._guidance_instructions(),
                )
            self.last_generation_error = ""
            self.model_warmup_state = "ready"
            self.model_warmup_error = ""
        except RuntimeError as exc:
            self.last_generation_error = str(exc)
            self.model_warmup_state = "error"
            self.model_warmup_error = str(exc)
            self.generator._log_console(f"Assistant analyze error: {exc}")
            raise
        return AnalysisResult(intent, mode, confidence, reasons, retrieved, answer)
