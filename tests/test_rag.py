from app.core.models import KnowledgeItem
from app.core.rag import RagEngine


def test_rag_finds_photo_instruction() -> None:
    items = [
        KnowledgeItem(1, "Стоимость", "price", "Цена зависит от формата и количества страниц."),
        KnowledgeItem(2, "Фотографии", "photos", "Для журнала нужны фотографии хорошего качества."),
    ]
    rag = RagEngine(items)
    results = rag.search("Какие фотографии нужно прислать?", top_k=1)
    assert results
    assert results[0].item.category == "photos"


def test_rag_ignores_tone_instruction_in_fact_search() -> None:
    items = [
        KnowledgeItem(1, "Стиль общения", "tone", "Отвечай вежливо и дружелюбно."),
        KnowledgeItem(2, "Прайс печати готового макета", "price", "Печать готового макета стоит 150 ₽ за страницу."),
    ]
    rag = RagEngine(items)
    results = rag.search("Сколько стоит печать готового макета?", top_k=2)
    assert results
    assert results[0].item.category == "price"
    assert all(result.item.category != "tone" for result in results)
