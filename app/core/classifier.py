from __future__ import annotations

from app.core.models import Intent


HISTORY_CONTEXT_LIMIT = 50


KEYWORDS: dict[Intent, tuple[str, ...]] = {
    Intent.COMPLAINT: (
        "жалоб",
        "не понрав",
        "плохо",
        "претензи",
        "недовол",
        "вернуть деньги",
        "возврат",
    ),
    Intent.DISCOUNT: ("скид", "дешев", "снизить", "уступ", "акци"),
    Intent.URGENT: ("сроч", "сегодня", "завтра", "быстро", "горит", "к вечеру"),
    Intent.PHOTOS: ("фото", "фотограф", "сним", "картин", "изображ", "качество", "цвета"),
    Intent.PRICE: (
        "цена",
        "стоим",
        "сколько",
        "прайс",
        "выйдет",
        "руб",
        "страниц",
        "страница",
        "печать",
        "глянц",
        "мелован",
    ),
    Intent.DEADLINE: ("срок", "когда", "готов", "времени", "долго", "по времени", "загруж", "окошко"),
    Intent.ORDER_PROCESS: (
        "заказ",
        "оформ",
        "как начать",
        "этап",
        "процесс",
        "макет",
        "pdf",
        "формат",
        "файл",
        "cmyk",
        "rgb",
        "dpi",
        "шрифт",
        "кривые",
        "закрив",
        "отступ",
        "обрез",
        "ссылка на диск",
        "самовывоз",
        "курьер",
        "достав",
        "упаков",
        "бумаг",
    ),
    Intent.PAYMENT: ("оплат", "предоплат", "перевод", "реквизит", "карт"),
    Intent.PERSONALIZATION: (
        "стиль",
        "в стиле",
        "персонал",
        "дизайн",
        "журнал с нуля",
        "день рождения",
        "годовщ",
        "подарок",
        "облож",
        "тема",
    ),
    Intent.STATUS: ("статус", "как там", "на каком этапе", "что с заказом", "посмотрели", "проверили"),
    Intent.CUSTOM_REQUEST: (
        "нестандартный формат",
        "нестандартный размер",
        "необычный формат",
        "свой размер",
        "индивидуальный формат",
        "изменить условия",
        "после оплаты изменить",
        "изменить после оплаты",
        "вопрос к дизайнеру",
        "к дизайнеру",
        "нужен дизайнер",
    ),
}


RISK_INTENTS = {Intent.COMPLAINT, Intent.DISCOUNT, Intent.URGENT, Intent.CUSTOM_REQUEST}
EXPLICIT_PRICE_KEYWORDS = ("цена", "стоим", "сколько", "прайс", "выйдет", "руб")


class MessageClassifier:
    def classify(self, message: str, history: list[str] | None = None) -> Intent:
        text = " ".join((history or [])[-HISTORY_CONTEXT_LIMIT:] + [message]).lower()

        if self._has_keyword(text, KEYWORDS[Intent.COMPLAINT]):
            return Intent.COMPLAINT
        if self._has_keyword(text, KEYWORDS[Intent.DISCOUNT]):
            return Intent.DISCOUNT
        if self._has_keyword(text, KEYWORDS[Intent.URGENT]):
            return Intent.URGENT

        has_price = self._has_keyword(text, KEYWORDS[Intent.PRICE])
        has_personalization = self._has_keyword(text, KEYWORDS[Intent.PERSONALIZATION])
        has_order_process = self._has_keyword(text, KEYWORDS[Intent.ORDER_PROCESS])
        has_deadline = self._has_keyword(text, KEYWORDS[Intent.DEADLINE])
        has_photos = self._has_keyword(text, KEYWORDS[Intent.PHOTOS])
        has_explicit_price = self._has_keyword(text, EXPLICIT_PRICE_KEYWORDS)
        has_money_price = self._has_keyword(text, ("цена", "стоим", "прайс", "выйдет", "руб"))

        # Цена + стиль/тема журнала — это обычный запрос на персонализацию и прайс,
        # а не спорный нестандартный кейс.
        if has_price and has_personalization:
            return Intent.PRICE
        if has_order_process and not has_explicit_price:
            return Intent.ORDER_PROCESS
        if has_personalization:
            return Intent.PERSONALIZATION
        if has_photos and not has_money_price:
            return Intent.PHOTOS
        if has_price:
            return Intent.PRICE
        if has_deadline:
            return Intent.DEADLINE
        if has_photos:
            return Intent.PHOTOS
        if self._has_keyword(text, KEYWORDS[Intent.PAYMENT]):
            return Intent.PAYMENT
        if has_order_process:
            return Intent.ORDER_PROCESS
        if self._has_keyword(text, KEYWORDS[Intent.STATUS]):
            return Intent.STATUS
        if self._has_keyword(text, KEYWORDS[Intent.CUSTOM_REQUEST]):
            return Intent.CUSTOM_REQUEST
        return Intent.UNKNOWN

    @staticmethod
    def _has_keyword(text: str, keywords: tuple[str, ...]) -> bool:
        return any(keyword in text for keyword in keywords)
