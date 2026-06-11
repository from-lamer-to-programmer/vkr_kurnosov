import pytest

from app.core.generator import AnswerGenerator
from app.core.models import HandlingMode, KnowledgeItem, SearchResult


def test_generation_raises_when_ollama_is_unavailable() -> None:
    generator = AnswerGenerator(api_url="http://127.0.0.1:1/no-server", timeout=0.1)

    with pytest.raises(RuntimeError, match="Ollama"):
        generator.generate("Какая цена?", [], [], HandlingMode.AUTO_REPLY, [])


def test_rule_based_generation_uses_retrieved_context() -> None:
    generator = AnswerGenerator(api_url="http://127.0.0.1:1/no-server", timeout=0.1)
    item = KnowledgeItem(1, "Фотографии", "photos", "Лучше отправлять исходные фотографии хорошего качества.")
    answer = generator._generate_rule_based_answer(
        "Какие фото нужны?",
        [],
        [SearchResult(item, 0.8)],
        HandlingMode.AUTO_REPLY,
        [],
    )
    assert "фото" in answer.lower()


def test_manual_review_generation_is_client_ready() -> None:
    answer = AnswerGenerator._manual_review_answer(["Скидки согласует оператор."])
    assert "уточню детали" in answer.lower()
    assert "оператор" not in answer.lower()


def test_rule_based_regeneration_can_shorten_answer() -> None:
    generator = AnswerGenerator(api_url="http://127.0.0.1:1/no-server", timeout=0.1)
    item = KnowledgeItem(
        1,
        "Сроки",
        "deadline",
        "Обычно на печать закладываются сутки после проверки файла. Точный срок зависит от загрузки и подтверждается после просмотра макета.",
    )
    answer = generator._generate_rule_based_answer(
        "Сколько по времени?",
        [],
        [SearchResult(item, 0.82)],
        HandlingMode.OPERATOR_HINT,
        [],
        revision_request="Сделай короче и проще.",
        previous_answer=(
            "Можно ответить клиенту так: Обычно на печать закладываются сутки после проверки файла. "
            "Точный срок зависит от загрузки и подтверждается после просмотра макета."
        ),
    )
    assert "если коротко:" in answer.lower()


def test_rule_based_prefers_fact_instruction_over_tone_instruction() -> None:
    generator = AnswerGenerator(api_url="http://127.0.0.1:1/no-server", timeout=0.1)
    tone_item = KnowledgeItem(1, "Стиль общения", "tone", "Ответы должны быть вежливыми и спокойными.")
    price_item = KnowledgeItem(2, "Прайс печати", "price", "Печать готового макета стоит 150 ₽ за страницу.")
    answer = generator._generate_rule_based_answer(
        "Сколько стоит печать готового макета?",
        [],
        [SearchResult(tone_item, 0.95), SearchResult(price_item, 0.82)],
        HandlingMode.AUTO_REPLY,
        [],
    )
    assert "150" in answer
    assert "вежливыми и спокойными" not in answer.lower()


def test_rule_based_can_offer_embedded_design_price_table() -> None:
    generator = AnswerGenerator(api_url="http://127.0.0.1:1/no-server", timeout=0.1)
    design_item = KnowledgeItem(
        1,
        "Прайс разработки макета",
        "price",
        "Цена зависит только от количества страничек: 12 страниц — 8790 ₽, 16 страниц — 11290 ₽, 20 страниц — 13790 ₽, 24 страницы — 16290 ₽.",
    )
    answer = generator._generate_rule_based_answer(
        "Если вы делаете макет, какая стоимость?",
        [],
        [SearchResult(design_item, 0.94)],
        HandlingMode.AUTO_REPLY,
        [],
    )
    assert "12 страниц - 8.790" in answer
    assert "к какому числу" in answer.lower()
    assert "здесь можно сориентировать" not in answer.lower()
    assert "можно ответить клиенту" not in answer.lower()


def test_price_question_still_returns_price_if_context_is_process_like() -> None:
    generator = AnswerGenerator(api_url="http://127.0.0.1:1/no-server", timeout=0.1)
    process_item = KnowledgeItem(
        1,
        "Порядок оформления",
        "order_process",
        "Сначала уточняются страницы, бумага, формат и итоговые параметры.",
    )
    answer = generator._generate_rule_based_answer(
        "Если вы делаете макет, какая стоимость?",
        [],
        [SearchResult(process_item, 0.93)],
        HandlingMode.AUTO_REPLY,
        [],
    )
    assert "12 страниц - 8.790" in answer
    assert "16 страниц - 11.290" in answer


def test_rule_based_uses_exact_design_price_when_page_count_is_known() -> None:
    generator = AnswerGenerator(api_url="http://127.0.0.1:1/no-server", timeout=0.1)
    design_item = KnowledgeItem(
        1,
        "Прайс разработки макета",
        "price",
        "Цена зависит только от количества страничек: 12 страниц — 8790 ₽, 16 страниц — 11290 ₽, 20 страниц — 13790 ₽, 24 страницы — 16290 ₽.",
    )

    answer = generator._generate_rule_based_answer(
        "Нужна разработка, фотографии есть, 16 страниц",
        [],
        [SearchResult(design_item, 0.94)],
        HandlingMode.AUTO_REPLY,
        [],
    )

    assert "16 страниц" in answer
    assert "11.290" in answer
    assert "12 страниц - 8.790" not in answer
    assert "к какому числу" in answer.lower()


def test_rule_based_uses_requested_design_prices_when_multiple_page_counts_are_known() -> None:
    generator = AnswerGenerator(api_url="http://127.0.0.1:1/no-server", timeout=0.1)
    design_item = KnowledgeItem(
        1,
        "Прайс разработки макета",
        "price",
        "Цена зависит только от количества страничек: 12 страниц — 8790 ₽, 16 страниц — 11290 ₽, 20 страниц — 13790 ₽, 24 страницы — 16290 ₽.",
    )

    answer = generator._generate_rule_based_answer(
        "Хорошо, соберу тогда содержимое и вернусь к вам. А по стоимости можете сориентировать на 12 и 16 страниц?",
        [],
        [SearchResult(design_item, 0.94)],
        HandlingMode.AUTO_REPLY,
        [],
    )

    assert "12 страниц - 8.790" in answer
    assert "16 страниц - 11.290" in answer
    assert "20 страниц - 13.790" not in answer
    assert "2 990" not in answer
    assert "3 490" not in answer


def test_rule_based_regeneration_can_ask_if_photos_are_ready() -> None:
    generator = AnswerGenerator(api_url="http://127.0.0.1:1/no-server", timeout=0.1)
    design_item = KnowledgeItem(
        1,
        "Прайс разработки макета",
        "price",
        "Цена зависит только от количества страничек: 12 страниц — 8790 ₽, 16 страниц — 11290 ₽.",
    )

    answer = generator._generate_rule_based_answer(
        "Нужна разработка, 16 страниц",
        [],
        [SearchResult(design_item, 0.94)],
        HandlingMode.AUTO_REPLY,
        [],
        revision_request="Спроси готовы ли фото",
        previous_answer="Добрый день! Для разработки журнала на 16 страниц стоимость — 11.290. Подскажите, к какому числу нужен журнал?",
    )

    assert "фотографии уже готовы?" in answer.lower()
    assert not answer.endswith("Добрый день!")


def test_generator_strips_operator_preamble_from_model_answer() -> None:
    answer = AnswerGenerator._strip_operator_preamble(
        "Конечно! да, здесь можно сориентировать так: цена зависит от количества страниц."
    )

    assert answer == "Цена зависит от количества страниц."
