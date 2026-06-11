from app.core.classifier import MessageClassifier
from app.core.generator import AnswerGenerator
from app.core.models import HandlingMode


def test_classifier_uses_signal_from_last_50_messages_only() -> None:
    classifier = MessageClassifier()
    history = [f"client: обычное сообщение {index}" for index in range(60)]
    history[5] = "client: срочно нужно к завтрашнему вечеру"
    history[55] = "client: фотографии уже готовы"

    result = classifier.classify("А такие подойдут?", history)

    assert result.name == "PHOTOS"


def test_generator_dialog_context_uses_last_50_messages_only() -> None:
    history = [f"client: сообщение {index}" for index in range(60)]
    history[5] = "client: нужна бронь на 12 июня"
    history[55] = "client: фотографии уже готовы"

    context = AnswerGenerator._dialog_context("Ответьте, пожалуйста", history)

    assert "12 июня" not in context
    assert "фотографии уже готовы" in context
    assert "ответьте, пожалуйста" in context


def test_generator_prompt_limits_history_to_last_50_messages() -> None:
    history = [f"client: сообщение {index}" for index in range(60)]
    prompt = AnswerGenerator._build_user_prompt(
        "Последнее сообщение",
        history,
        [],
        HandlingMode.AUTO_REPLY,
    )

    assert "сообщение 0" not in prompt
    assert "сообщение 10" in prompt
    assert "сообщение 59" in prompt
