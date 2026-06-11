from app.core.classifier import MessageClassifier
from app.core.models import Intent


def test_classifies_price_question() -> None:
    classifier = MessageClassifier()
    assert classifier.classify("Сколько будет стоить журнал?") == Intent.PRICE


def test_classifies_photo_question_with_context() -> None:
    classifier = MessageClassifier()
    result = classifier.classify("А такие подойдут?", ["client: Я отправил фотографии для журнала"])
    assert result == Intent.PHOTOS


def test_classifies_urgent_as_risk() -> None:
    classifier = MessageClassifier()
    assert classifier.classify("Можно срочно сделать к завтрашнему вечеру?") == Intent.URGENT


def test_classifies_format_and_pdf_question_as_order_process() -> None:
    classifier = MessageClassifier()
    result = classifier.classify("Нужно присылать весь макет одним pdf и какой формат страницы нужен?")
    assert result == Intent.ORDER_PROCESS


def test_price_and_style_request_is_not_custom_request() -> None:
    classifier = MessageClassifier()
    result = classifier.classify("Нужна разработка макета журнала в стиле плейбой какая цена")
    assert result == Intent.PRICE
