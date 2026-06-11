from __future__ import annotations

import hashlib
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from app.core.models import HandlingMode, SearchResult


CONTROL_CATEGORIES = {"tone", "auto_rules", "manual_review"}
HISTORY_CONTEXT_LIMIT = 50
GENERATION_RETRY_ATTEMPTS = 5
GENERATION_RETRY_DELAY_SECONDS = 8

SYSTEM_PROMPT_BASE = (
    "Ты помощник владельца бизнеса по изготовлению персонализированных журналов. "
    "Отвечай по-русски, естественно, дружелюбно и по делу. "
    "Пиши сразу клиенту, как готовое сообщение в чат, без комментариев для оператора. "
    "Не начинай ответ фразами вроде «можно ответить клиенту», «я бы предложил», "
    "«здесь можно сориентировать так» или «как вариант». "
    "Используй только факты из переданного контекста и истории диалога. "
    "Никогда не цитируй внутренние инструкции или базу знаний дословно как готовый ответ клиенту. "
    "Не придумывай скидки, возвраты, индивидуальные сроки и условия, которых нет в фактах. "
    "Если клиент спрашивает про срок или срочность, не подтверждай точную дату и не обещай, что успеем, "
    "пока в фактах нет прямого подтверждения. Для журнала с разработкой макета говори о готовности фотографий, "
    "текстов и материалов; слово «файл» используй только когда клиент спрашивает про печать готового макета. "
    "Пиши осторожно: «по срокам выглядит реально, если материалы уже готовы», а точный срок подтверждается "
    "после понимания материалов, количества страниц и текущей загрузки. "
    "Если в фактах есть конкретные цены, обязательно назови их прямо. "
    "Если данных недостаточно, задай один короткий уточняющий вопрос или аккуратно напиши, что детали нужно уточнить. "
    "Не перечисляй клиенту чеклист уточнений и не переспрашивай то, что клиент уже написал в истории."
)

DESIGN_PRICE_BLOCK = (
    "Цена зависит только от количества страничек:\n\n"
    "12 страниц - 8.790\n\n"
    "16 страниц - 11.290\n\n"
    "20 страниц - 13.790\n\n"
    "24 страницы - 16.290\n\n"
    "+4 страницы - 2500"
)
DESIGN_PRICES = {
    12: "8.790",
    16: "11.290",
    20: "13.790",
    24: "16.290",
}

PRINT_PRICE_TEXT = (
    "Если у вас уже есть готовый макет и нужна только печать, "
    "стоимость выходит 150 ₽ за страницу на мелованной бумаге "
    "и 200 ₽ за страницу на глянцевой."
)

PRICE_KEYWORDS = (
    "сколько",
    "цена",
    "стоимость",
    "прайс",
    "сколько выйдет",
    "сколько будет",
)
PRINT_PRICE_MARKERS = (
    "печать",
    "распечат",
    "готовый макет",
    "готового макета",
    "печатаете",
    "макет для печати",
)
DESIGN_PRICE_MARKERS = (
    "делаете макет",
    "вы делаете",
    "сами делаете",
    "разработка макета",
    "стоимость журнала",
    "сколько стоит журнал",
    "сколько будет стоить журнал",
)
DEADLINE_MARKERS = (
    "срок",
    "сроки",
    "по времени",
    "к какому",
    "когда",
    "успе",
    "на этой неделе",
    "до ",
)


class AnswerGenerator:
    def __init__(
        self,
        api_url: str = "http://localhost:11434/api/chat",
        model: str = "qwen3:8b",
        timeout: float = 180.0,
    ) -> None:
        self.api_url = self._normalize_local_ollama_url(api_url)
        self.model = model
        self.timeout = timeout

    def warmup(self) -> None:
        try:
            import httpx

            self._log_console(f"Ollama warmup start: url={self.api_url}, model={self.model}")
            response = httpx.post(
                self.api_url,
                json={
                    "model": self.model,
                    "stream": False,
                    "think": False,
                    "keep_alive": "10m",
                    "options": {
                        "num_ctx": 2048,
                        "num_predict": 1,
                    },
                    "messages": [
                        {"role": "user", "content": "."},
                    ],
                },
                timeout=60.0,
                trust_env=False,
            )
            response.raise_for_status()
            self._log_console(f"Ollama warmup ok: status={response.status_code}, model={self.model}")
        except Exception as exc:
            self._log_ollama_exception(exc, operation="warmup", attempt=1, attempts=1)
            raise RuntimeError(self._format_ollama_error(exc)) from exc

    def is_model_loaded(self) -> bool:
        try:
            import httpx

            ps_url = f"{self._ollama_base_url()}/api/ps"
            response = httpx.get(ps_url, timeout=5.0, trust_env=False)
            response.raise_for_status()
            models = response.json().get("models", [])
            loaded_names = [
                str(model.get("name") or model.get("model") or "")
                for model in models
            ]
            loaded = self.model in loaded_names
            self._log_console(
                f"Ollama ps: loaded={loaded}, expected={self.model}, "
                f"models={loaded_names or '[]'}"
            )
            return loaded
        except Exception as exc:
            self._log_ollama_exception(exc, operation="ps", attempt=1, attempts=1)
            return False

    def generate(
        self,
        message: str,
        history: list[str],
        retrieved: list[SearchResult],
        mode: HandlingMode,
        risk_reasons: list[str],
        revision_request: str = "",
        previous_answer: str = "",
        guidance: list[str] | None = None,
    ) -> str:
        factual_results = [result for result in retrieved if result.item.category not in CONTROL_CATEGORIES]
        prompt = self._build_user_prompt(
            message,
            history,
            factual_results,
            mode,
            revision_request,
            previous_answer,
        )
        system_prompt = self._build_system_prompt(guidance or [])

        import httpx

        payload = self._chat_payload(system_prompt, prompt)
        prompt_chars = len(system_prompt) + len(prompt)
        for attempt in range(1, GENERATION_RETRY_ATTEMPTS + 1):
            try:
                self._log_console(
                    "Ollama generate start: "
                    f"url={self.api_url}, model={self.model}, "
                    f"attempt={attempt}/{GENERATION_RETRY_ATTEMPTS}, "
                    f"prompt_chars={prompt_chars}, history_messages={len(history)}, "
                    f"facts={len(factual_results)}"
                )
                response = httpx.post(
                    self.api_url,
                    json=payload,
                    timeout=self.timeout,
                    trust_env=False,
                )
                response.raise_for_status()
                data = response.json()
                content = data.get("message", {}).get("content", "").strip()
                if content:
                    self._log_console(
                        f"Ollama generate ok: status={response.status_code}, "
                        f"answer_chars={len(content)}"
                    )
                    normalized = self._normalize_answer(content)
                    normalized = self._strip_model_reasoning(normalized)
                    normalized = self._strip_operator_preamble(normalized)
                    normalized = self._apply_revision_request(
                        normalized,
                        message,
                        history,
                        revision_request,
                        previous_answer,
                        factual_results,
                    )
                    if self._should_force_price_answer(message, factual_results):
                        context_text = self._dialog_context(message, history)
                        if not self._has_required_price_details(normalized, context_text):
                            normalized = self._generate_rule_based_answer(
                                message,
                                history,
                                factual_results,
                                mode,
                                risk_reasons,
                                revision_request,
                                previous_answer,
                            )
                    return normalized
                raise RuntimeError("Ollama вернула пустой ответ.")
            except Exception as exc:
                self._log_ollama_exception(
                    exc,
                    operation="generate",
                    attempt=attempt,
                    attempts=GENERATION_RETRY_ATTEMPTS,
                )
                if attempt < GENERATION_RETRY_ATTEMPTS and self._should_retry_ollama_error(exc):
                    self._log_console(
                        f"Ollama generate retry in {GENERATION_RETRY_DELAY_SECONDS}s..."
                    )
                    time.sleep(GENERATION_RETRY_DELAY_SECONDS)
                    continue
                raise RuntimeError(self._format_ollama_error(exc)) from exc
        raise RuntimeError("Ollama не вернула ответ после повторной попытки.")

    def _generate_rule_based_answer(
        self,
        message: str,
        history: list[str],
        retrieved: list[SearchResult],
        mode: HandlingMode,
        risk_reasons: list[str] | None = None,
        revision_request: str = "",
        previous_answer: str = "",
        guidance: list[str] | None = None,
    ) -> str:
        factual_results = [result for result in retrieved if result.item.category not in CONTROL_CATEGORIES]
        if not factual_results and not self._mentions_price(message):
            answer = (
                "Спасибо за сообщение. Уточню детали и вернусь к вам с корректным ответом."
            )
            return self._apply_revision_request(answer, message, history, revision_request, previous_answer, factual_results)

        intro = self._intro_for_mode(mode, message, revision_request)
        body = self._compose_fact_answer(factual_results, message, history)
        suffix = self._follow_up_for_results(factual_results, message, history, mode)
        answer = self._normalize_answer(f"{intro} {body}{suffix}".strip())
        answer = self._strip_operator_preamble(answer)
        return self._apply_revision_request(answer, message, history, revision_request, previous_answer, factual_results)

    def _chat_payload(self, system_prompt: str, prompt: str) -> dict[str, object]:
        return {
            "model": self.model,
            "stream": False,
            "think": False,
            "keep_alive": "10m",
            "options": {
                "num_ctx": 2048,
                "num_predict": 320,
                "temperature": 0.78,
                "top_p": 0.93,
                "repeat_penalty": 1.08,
            },
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ],
        }

    def _ollama_base_url(self) -> str:
        if "/api/" in self.api_url:
            return self.api_url.split("/api/", 1)[0].rstrip("/")
        return self.api_url.rstrip("/")

    @staticmethod
    def _normalize_local_ollama_url(api_url: str) -> str:
        return api_url.strip().replace("http://localhost:", "http://127.0.0.1:")

    @staticmethod
    def _format_ollama_error(exc: Exception) -> str:
        message = f"Не удалось получить ответ от Ollama: {exc}"
        try:
            import httpx

            if isinstance(exc, httpx.HTTPStatusError):
                status = exc.response.status_code
                response_text = AnswerGenerator._response_text(exc.response)
                if status == 404:
                    return (
                        "Ollama не нашла указанную модель. "
                        "Проверьте, что в настройках написано ровно qwen3:8b "
                        "и эта модель есть в списке Ollama."
                    )
                if status == 503:
                    return (
                        "Ollama доступна, но модель пока не готова ответить. "
                        "Обычно это означает прогрев Qwen после запуска или нехватку ресурсов. "
                        "Подождите 30-90 секунд и повторите запрос."
                    )
                if status >= 500:
                    return (
                        f"Ollama вернула ошибку сервера ({status}). "
                        "Проверьте, что модель qwen3:8b успела загрузиться и на компьютере хватает памяти. "
                        f"Ответ Ollama: {response_text or 'без текста'}"
                    )
            if isinstance(exc, httpx.TimeoutException):
                return (
                    "Ollama не успела ответить вовремя. "
                    "Скорее всего, модель qwen3:8b еще загружается или сейчас отвечает слишком медленно."
                )
            if isinstance(exc, httpx.ConnectError):
                return (
                    "Не удалось подключиться к Ollama. "
                    "Проверьте, что локальный сервер Ollama запущен по адресу http://localhost:11434."
                )
        except Exception:
            pass
        return message

    @staticmethod
    def _response_text(response: object) -> str:
        text = getattr(response, "text", "") or ""
        return " ".join(text.split())[:600]

    @staticmethod
    def _should_retry_ollama_error(exc: Exception) -> bool:
        try:
            import httpx

            if isinstance(exc, httpx.TimeoutException):
                return True
            if isinstance(exc, httpx.HTTPStatusError):
                return exc.response.status_code in {408, 429, 500, 502, 503, 504}
        except Exception:
            pass
        return False

    def _log_ollama_exception(self, exc: Exception, operation: str, attempt: int, attempts: int) -> None:
        status = ""
        response_text = ""
        try:
            import httpx

            if isinstance(exc, httpx.HTTPStatusError):
                status = f", status={exc.response.status_code}"
                response_text = self._response_text(exc.response)
        except Exception:
            pass
        self._log_console(
            f"Ollama {operation} error: model={self.model}, url={self.api_url}, "
            f"attempt={attempt}/{attempts}, type={type(exc).__name__}{status}, error={exc}"
        )
        if response_text:
            self._log_console(f"Ollama response body: {response_text}")

    @staticmethod
    def _log_console(message: str) -> None:
        line = f"[LLM DEBUG] {message}"
        print(line, file=sys.stderr, flush=True)
        try:
            log_line = f"{datetime.now().isoformat(timespec='seconds')} {line}\n"
            with (Path.cwd() / "llm_debug.log").open("a", encoding="utf-8") as log_file:
                log_file.write(log_line)
        except Exception:
            pass

    @staticmethod
    def _manual_review_answer(risk_reasons: list[str]) -> str:
        return (
            "Спасибо, я уточню детали по вашему вопросу и вернусь к вам с корректным ответом."
        )

    @staticmethod
    def _build_system_prompt(guidance: list[str]) -> str:
        guidance_block = "\n".join(f"- {text}" for text in guidance if text.strip())
        if not guidance_block:
            return SYSTEM_PROMPT_BASE
        return (
            f"{SYSTEM_PROMPT_BASE}\n\n"
            "Ниже внутренние инструкции для стиля и ограничений. Соблюдай их, но не цитируй клиенту:\n"
            f"{guidance_block}"
        )

    @staticmethod
    def _build_user_prompt(
        message: str,
        history: list[str],
        retrieved: list[SearchResult],
        mode: HandlingMode,
        revision_request: str = "",
        previous_answer: str = "",
    ) -> str:
        facts = "\n".join(f"- {result.item.title}: {result.item.text}" for result in retrieved[:4])
        recent_history = history[-HISTORY_CONTEXT_LIMIT:]
        history_text = "\n".join(recent_history) if recent_history else "История почти пустая."
        prompt = (
            f"Режим обработки: {mode.value}\n"
            f"История диалога:\n{history_text}\n\n"
            f"Последнее сообщение клиента: {message}\n\n"
            "Факты из базы знаний:\n"
            f"{facts or '- Фактов не найдено.'}\n\n"
            "Сформируй готовый ответ клиенту. "
            "Ответ должен звучать как живое сообщение менеджера, а не как пересказ инструкции. "
            "Не добавляй вводные для оператора и не объясняй, что это вариант ответа. "
            "Учитывай всю историю: не повторяй уже названные цены и вопросы, если клиент уже ответил на них. "
            "Не задавай несколько уточняющих вопросов списком; выбери один самый важный следующий вопрос."
        )
        if any(result.item.category == "price" for result in retrieved) or any(keyword in message.lower() for keyword in PRICE_KEYWORDS):
            prompt += (
                "\nЕсли в фактах есть цены, назови их прямо. "
                "Не уходи в общие описания процесса вместо конкретного прайса."
            )
            if AnswerGenerator._extract_design_page_count(message.lower()) in DESIGN_PRICES:
                prompt += " Если клиент уже назвал количество страниц, сначала дай цену именно для этого количества страниц."
        if AnswerGenerator._mentions_deadline(message.lower()):
            prompt += (
                "\nЕсли клиент спрашивает про сроки и это не печать готового макета, "
                "не пиши «если готов файл». Говори «если фотографии, тексты и материалы уже собраны» "
                "или спроси, когда клиент сможет прислать материалы. Не обещай «точно успеем» без подтвержденного окна."
            )
        if previous_answer:
            prompt += f"\n\nПредыдущий вариант ответа:\n{previous_answer}"
        if revision_request:
            prompt += (
                "\n\nКомментарий оператора к новому варианту:\n"
                f"{revision_request}\n\n"
                "Перепиши ответ с учётом комментария. Сохрани факты и ограничения. "
                "Комментарий оператора важнее предыдущего варианта ответа. "
                "Если комментарий просит задать вопрос клиенту, обязательно добавь этот вопрос в ответ. "
                "Если оператор пишет, что цена уже указана, не повторяй прайс. "
                "Если оператор просит ответить про бронь, ответь клиенту про возможность поставить бронь."
            )
        return prompt

    @staticmethod
    def _normalize_answer(text: str) -> str:
        text = re.sub(r"\s+\n", "\n", text.strip())
        text = re.sub(r"\n{3,}", "\n\n", text)
        text = re.sub(r"(?<=\d)\s+(Подскажите,)", r"\n\n\1", text)
        text = re.sub(r"(?<=\?)\s+(Добрый день!|Здравствуйте!|Конечно!|Подскажу\.)$", "", text)
        return text.strip()

    @staticmethod
    def _strip_model_reasoning(text: str) -> str:
        return re.sub(r"<think>.*?</think>", "", text, flags=re.IGNORECASE | re.DOTALL).strip()

    @staticmethod
    def _strip_operator_preamble(text: str) -> str:
        cleaned = text.strip()
        replacements = (
            r"^(?:конечно[!,.]?\s*)?да,\s*здесь\s+можно\s+сориентировать\s+так:?\s*",
            r"^(?:конечно[!,.]?\s*)?можно\s+ответить\s+клиенту\s+так:?\s*",
            r"^(?:конечно[!,.]?\s*)?я\s+бы\s+предложил(?:а)?\s+такой\s+вариант\s+ответа:?\s*",
            r"^(?:конечно[!,.]?\s*)?для\s+клиента\s+это\s+можно\s+сформулировать\s+так:?\s*",
            r"^(?:конечно[!,.]?\s*)?как\s+вариант,\s*можно\s+ответить\s+так:?\s*",
        )
        for pattern in replacements:
            cleaned = re.sub(pattern, "", cleaned, flags=re.IGNORECASE).strip()
        return cleaned[:1].upper() + cleaned[1:] if cleaned else cleaned

    def _intro_for_mode(self, mode: HandlingMode, message: str, revision_request: str) -> str:
        seed = self._variant_seed(message, revision_request)
        auto_variants = (
            "Добрый день!",
            "Здравствуйте!",
            "Конечно!",
            "Подскажу.",
        )
        hint_variants = (
            "Добрый день!",
            "Здравствуйте!",
            "Конечно!",
            "Подскажу.",
        )
        variants = auto_variants if mode == HandlingMode.AUTO_REPLY else hint_variants
        return variants[seed % len(variants)]

    def _compose_fact_answer(self, retrieved: list[SearchResult], message: str, history: list[str]) -> str:
        top_categories = [result.item.category for result in retrieved[:3]]
        joined = " ".join(result.item.text.strip() for result in retrieved[:2] if result.item.text.strip())
        sentences = self._split_sentences(joined)
        context_text = self._dialog_context(message, history)

        if self._mentions_price(message) or any(category == "price" for category in top_categories):
            return self._summarize_price(retrieved, context_text)
        if any(category == "deadline" for category in top_categories):
            return self._summarize_deadline(sentences)
        if any(category == "materials" for category in top_categories):
            return self._summarize_materials(sentences)
        if any(category == "service" for category in top_categories):
            return self._summarize_service(sentences)

        return " ".join(sentences[:3]).strip()

    def _summarize_price(self, retrieved: list[SearchResult], message: str) -> str:
        message_lower = message.lower()
        deadline_note = self._deadline_excerpt(retrieved) if self._mentions_deadline(message_lower) else ""

        if self._is_print_price_question(message_lower):
            if deadline_note:
                return f"{PRINT_PRICE_TEXT} По срокам: {deadline_note}"
            return PRINT_PRICE_TEXT

        page_counts = self._extract_design_page_counts(message_lower)
        if len(page_counts) > 1:
            prices = [f"{page_count} страниц - {DESIGN_PRICES[page_count]}" for page_count in page_counts]
            design_text = "По стоимости:\n" + "\n".join(prices)
        elif page_counts:
            page_count = page_counts[0]
            design_text = f"Для разработки журнала на {page_count} страниц стоимость — {DESIGN_PRICES[page_count]}."
        else:
            design_text = DESIGN_PRICE_BLOCK
        if deadline_note:
            design_text = f"{design_text}\n\nПо срокам: {deadline_note}"
        return design_text

    @staticmethod
    def _summarize_deadline(sentences: list[str]) -> str:
        useful = [sentence for sentence in sentences if sentence]
        return " ".join(useful[:3]).strip()

    @staticmethod
    def _summarize_materials(sentences: list[str]) -> str:
        useful = [sentence for sentence in sentences if sentence]
        return " ".join(useful[:3]).strip()

    @staticmethod
    def _summarize_service(sentences: list[str]) -> str:
        useful = [sentence for sentence in sentences if sentence]
        return " ".join(useful[:3]).strip()

    def _follow_up_for_results(self, retrieved: list[SearchResult], message: str, history: list[str], mode: HandlingMode) -> str:
        categories = {result.item.category for result in retrieved}
        context_text = self._dialog_context(message, history)
        if "price" in categories or self._mentions_price(message):
            if self._is_print_price_question(message.lower()):
                return " Если хотите, можете сразу написать, сколько страниц в макете и какую бумагу рассматриваете."
            if self._extract_design_page_count(context_text) in DESIGN_PRICES:
                return " Подскажите, к какому числу нужен журнал?"
            return " Подскажите, к какому числу и на сколько страничек планируете журнал?"
        if "deadline" in categories:
            return " Подскажите, фотографии и тексты уже готовы или их ещё нужно собрать?"
        if "materials" in categories or "order_process" in categories:
            return " Если удобно, можете прислать фотографии, тексты или основные пожелания, и я подскажу точнее."
        if mode == HandlingMode.OPERATOR_HINT:
            return " Детали можно будет уточнить перед оформлением."
        return ""

    def _should_force_price_answer(self, message: str, retrieved: list[SearchResult]) -> bool:
        return self._mentions_price(message) or any(result.item.category == "price" for result in retrieved)

    def _has_required_price_details(self, answer: str, message: str) -> bool:
        answer_lower = answer.lower()
        if self._is_print_price_question(message.lower()):
            return "150" in answer_lower and "200" in answer_lower
        page_counts = self._extract_design_page_counts(message.lower())
        if page_counts:
            return all(
                DESIGN_PRICES[page_count] in answer_lower
                or DESIGN_PRICES[page_count].replace(".", "") in answer_lower
                for page_count in page_counts
            )
        return ("8.790" in answer_lower or "8790" in answer_lower) and ("11.290" in answer_lower or "11290" in answer_lower)

    def _deadline_excerpt(self, retrieved: list[SearchResult]) -> str:
        deadline_items = [result.item.text for result in retrieved if result.item.category == "deadline" and result.item.text.strip()]
        if not deadline_items:
            return "точный срок подтверждается после понимания материалов, количества страниц и текущей загрузки."
        sentences = self._split_sentences(deadline_items[0])
        if not sentences:
            return "точный срок подтверждается после понимания материалов, количества страниц и текущей загрузки."
        return " ".join(sentences[:2]).strip()

    @staticmethod
    def _split_sentences(text: str) -> list[str]:
        normalized = re.sub(r"\s+", " ", text).strip()
        if not normalized:
            return []
        parts = re.split(r"(?<=[.!?])\s+", normalized)
        unique: list[str] = []
        seen: set[str] = set()
        for part in parts:
            sentence = part.strip()
            key = sentence.lower()
            if sentence and key not in seen:
                unique.append(sentence)
                seen.add(key)
        return unique

    @staticmethod
    def _variant_seed(message: str, revision_request: str) -> int:
        payload = f"{message}|{revision_request}".encode("utf-8", errors="ignore")
        return int(hashlib.md5(payload).hexdigest()[:8], 16)

    @staticmethod
    def _mentions_price(message: str) -> bool:
        message_lower = message.lower()
        return any(keyword in message_lower for keyword in PRICE_KEYWORDS)

    @staticmethod
    def _dialog_context(message: str, history: list[str]) -> str:
        return "\n".join(history[-HISTORY_CONTEXT_LIMIT:] + [message]).lower()

    @staticmethod
    def _extract_due_date(text_lower: str) -> str:
        match = re.search(
            r"\b(?:на|к|до)\s+(\d{1,2}\s+(?:января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря))",
            text_lower,
        )
        if match:
            return match.group(1)
        match = re.search(r"\b(\d{1,2}[./-]\d{1,2}(?:[./-]\d{2,4})?)\b", text_lower)
        return match.group(1) if match else ""

    @staticmethod
    def _extract_design_page_count(message_lower: str) -> int | None:
        counts = AnswerGenerator._extract_design_page_counts(message_lower)
        return counts[0] if counts else None

    @staticmethod
    def _extract_design_page_counts(message_lower: str) -> list[int]:
        counts: list[int] = []

        def add(raw_value: str) -> None:
            value = int(raw_value)
            if value in DESIGN_PRICES and value not in counts:
                counts.append(value)

        grouped_pattern = (
            r"\b((?:(?:12|16|20|24)\s*(?:,|и|или|/)\s*)+"
            r"(?:12|16|20|24))\s*(?:стр|страниц|страницы|странич)"
        )
        for match in re.finditer(grouped_pattern, message_lower):
            for raw_value in re.findall(r"\b(12|16|20|24)\b", match.group(1)):
                add(raw_value)

        for match in re.finditer(r"\b(12|16|20|24)\s*(?:стр|страниц|страницы|странич)", message_lower):
            add(match.group(1))
        return counts

    @staticmethod
    def _is_print_price_question(message_lower: str) -> bool:
        return any(marker in message_lower for marker in PRINT_PRICE_MARKERS)

    @staticmethod
    def _mentions_deadline(message_lower: str) -> bool:
        return any(marker in message_lower for marker in DEADLINE_MARKERS)

    def _apply_revision_request(
        self,
        answer: str,
        message: str,
        history: list[str],
        revision_request: str,
        previous_answer: str,
        retrieved: list[SearchResult],
    ) -> str:
        if not revision_request:
            return answer

        request = revision_request.lower()
        revised = answer.strip()
        context_text = self._dialog_context(message, history)

        if "брон" in request:
            due_date = self._extract_due_date(context_text)
            if due_date:
                revised = f"Да, можем поставить бронь на {due_date}."
            else:
                revised = "Да, можем поставить бронь."
            if "фото" in context_text or "фотограф" in context_text:
                revised = self._append_question_once(revised, "Фотографии уже готовы?")
            else:
                revised = self._append_question_once(revised, "Фотографии готовы или их ещё нужно подготовить?")

        if "цена" in request and any(keyword in request for keyword in ("указан", "уже", "была", "писал", "называл")):
            revised = self._remove_price_details(revised)
            if not revised.strip() or self._looks_like_only_greeting(revised):
                due_date = self._extract_due_date(context_text)
                revised = f"Хорошо, тогда можем поставить бронь на {due_date}." if due_date else "Хорошо, тогда можем поставить бронь."

        if any(keyword in request for keyword in ("короче", "сократи", "кратко", "покороче")):
            if self._mentions_price(revised):
                revised = revised.split("Подскажите,")[0].strip()
            else:
                sentences = self._split_sentences(revised)
                revised = " ".join(sentences[:2]).strip()

        if any(keyword in request for keyword in ("подробнее", "детальнее", "больше деталей", "раскрой")) and len(retrieved) > 1:
            extra_sentences = self._split_sentences(retrieved[1].item.text)
            extra = " ".join(extra_sentences[:2]).strip()
            if extra and extra not in revised:
                revised = f"{revised} {extra}".strip()

        if any(keyword in request for keyword in ("мягче", "теплее", "дружелюбнее", "вежливее")):
            if not revised.lower().startswith(("добрый день", "конечно", "с радостью")):
                revised = "Конечно! " + revised[:1].lower() + revised[1:]

        if any(keyword in request for keyword in ("понятнее", "проще", "яснее")) and not revised.lower().startswith("если коротко:"):
            revised = "Если коротко: " + revised[:1].lower() + revised[1:]

        if ("фото" in request or "фотограф" in request) and "фотограф" not in revised.lower():
            if any(keyword in request for keyword in ("готов", "есть", "подготов", "налич")):
                revised = self._append_question_once(revised, "Фотографии уже готовы?")
            else:
                revised = self._append_question_once(revised, "Фотографии можете прислать?")

        if any(keyword in request for keyword in ("без обещаний", "осторожнее", "не обещай")):
            revised = (
                revised.replace("точный срок", "ориентировочный срок")
                .replace("гарантируем", "обычно можем")
                .replace("будет готово", "ориентировочно будет готово")
            )

        if any(keyword in request for keyword in ("добавь цену", "нужна цена", "с ценой")) and self._mentions_price(revised):
            revised = f"{DESIGN_PRICE_BLOCK} Подскажите, к какому числу и на сколько страничек планируете журнал?"

        if revised == previous_answer.strip():
            revised = self._general_rephrase(revised)

        return self._strip_operator_preamble(self._normalize_answer(revised))

    @staticmethod
    def _looks_like_only_greeting(text: str) -> bool:
        cleaned = re.sub(r"[!\s.]+", " ", text.strip().lower()).strip()
        return cleaned in {"добрый день", "здравствуйте", "конечно", "подскажу"}

    @staticmethod
    def _remove_price_details(text: str) -> str:
        cleaned = re.sub(r"Цена зависит только от количества страничек:?", "", text, flags=re.IGNORECASE)
        cleaned = re.sub(r"\b(?:12|16|20|24)\s+страниц[а-я\s-]*\d{1,2}[.,]\d{3}\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\+4\s+страниц[а-я\s-]*\d{3,5}\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"Для разработки журнала на \d+\s+страниц[а-я\s—-]*\d{1,2}[.,]\d{3}\.?", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s{2,}", " ", cleaned)
        return cleaned.strip()

    @staticmethod
    def _append_question_once(answer: str, question: str) -> str:
        normalized = answer.strip()
        existing = normalized.lower()
        question_key = question.lower().rstrip("?")
        if question_key in existing:
            return normalized
        return f"{normalized}\n\n{question}"

    def _general_rephrase(self, text: str) -> str:
        stripped = text.strip()
        if not stripped:
            return stripped
        replacements = (
            ("Добрый день!", "Здравствуйте!"),
            ("Здравствуйте!", "Добрый день!"),
            ("Конечно!", "Добрый день!"),
            ("Подскажу.", "Добрый день!"),
        )
        for old, new in replacements:
            if stripped.startswith(old):
                return f"{new}{stripped[len(old):]}"
        return f"Добрый день! {stripped[:1].lower() + stripped[1:]}"
