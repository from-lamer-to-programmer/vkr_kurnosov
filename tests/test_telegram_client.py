import asyncio

from app.core.telegram_client import TelegramGateway, TelegramSettings


def test_telegram_gateway_uses_demo_mode_without_settings():
    gateway = TelegramGateway(TelegramSettings())

    assert gateway.demo_mode is True
    assert asyncio.run(gateway.send_message("demo", "Здравствуйте")) is None
    assert asyncio.run(gateway.fetch_recent_messages()) == []
