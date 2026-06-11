from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from app.core.env import PROJECT_ROOT


@dataclass
class TelegramSettings:
    api_id: str = ""
    api_hash: str = ""
    phone: str = ""

    @property
    def configured(self) -> bool:
        return bool(self.api_id and self.api_hash and self.phone)


@dataclass(frozen=True)
class IncomingTelegramMessage:
    peer_id: str
    sender_name: str
    text: str
    sender: str = "client"
    message_id: int | None = None
    created_at: str | None = None


class TelegramGateway:
    def __init__(self, settings: TelegramSettings, session_path: str | Path | None = None) -> None:
        self.settings = settings
        self.demo_mode = not settings.configured
        self.client = None
        self.last_error = ""
        self.session_path = Path(session_path or PROJECT_ROOT / "app" / "data" / "telegram_session")
        self.session_path.parent.mkdir(parents=True, exist_ok=True)

    @property
    def session_file(self) -> Path:
        return Path(f"{self.session_path}.session")

    def has_saved_session(self) -> bool:
        return self.session_file.exists()

    @staticmethod
    def _format_message_date(value) -> str | None:
        if value is None:
            return None
        try:
            return value.astimezone().isoformat(sep=" ", timespec="seconds")
        except Exception:
            return value.isoformat(sep=" ", timespec="seconds")

    async def connect(
        self,
        code_callback: Callable[[], str | None] | None = None,
        password_callback: Callable[[], str | None] | None = None,
    ) -> bool:
        if self.demo_mode:
            self.last_error = "Telegram settings are empty."
            return False
        try:
            from telethon import TelegramClient
            from telethon.errors import SessionPasswordNeededError

            self.client = TelegramClient(
                str(self.session_path),
                int(self.settings.api_id),
                self.settings.api_hash,
                connection_retries=0,
                request_retries=1,
                retry_delay=1,
                timeout=6,
            )
            await self.client.connect()
            if not await self.client.is_user_authorized():
                await self.client.send_code_request(self.settings.phone)
                if code_callback is None:
                    self.last_error = "Telegram authorization code is required."
                    await self.client.disconnect()
                    self.client = None
                    return False
                code = (code_callback() or "").strip()
                if not code:
                    self.last_error = "Telegram authorization was cancelled."
                    await self.client.disconnect()
                    self.client = None
                    return False
                try:
                    await self.client.sign_in(self.settings.phone, code)
                except SessionPasswordNeededError:
                    if password_callback is None:
                        self.last_error = "Telegram cloud password is required."
                        await self.client.disconnect()
                        self.client = None
                        return False
                    password = password_callback() or ""
                    if not password:
                        self.last_error = "Telegram cloud password was not entered."
                        await self.client.disconnect()
                        self.client = None
                        return False
                    await self.client.sign_in(password=password)
            self.demo_mode = False
            self.last_error = ""
            return True
        except Exception as exc:
            self.last_error = str(exc)
            self.demo_mode = True
            self.client = None
            return False

    async def send_message(self, peer: str, text: str) -> int | None:
        if self.demo_mode or self.client is None:
            return None
        peer_id = int(peer) if str(peer).lstrip("-").isdigit() else peer
        sent = await self.client.send_message(peer_id, text)
        return getattr(sent, "id", None) or 0

    async def fetch_recent_messages(self, dialogs_limit: int = 20, messages_per_dialog: int = 50) -> list[IncomingTelegramMessage]:
        if self.demo_mode or self.client is None:
            return []
        try:
            messages: list[IncomingTelegramMessage] = []
            dialogs = await self.client.get_dialogs(limit=dialogs_limit)
            for dialog in dialogs:
                if getattr(dialog, "is_channel", False) and not getattr(dialog, "is_group", False):
                    continue
                async for message in self.client.iter_messages(dialog.entity, limit=messages_per_dialog):
                    text = (getattr(message, "raw_text", "") or getattr(message, "text", "") or "").strip()
                    if not text:
                        continue
                    sender = "operator" if getattr(message, "out", False) else "client"
                    messages.append(
                        IncomingTelegramMessage(
                            peer_id=str(dialog.id),
                            sender_name=getattr(dialog, "name", "") or str(dialog.id),
                            text=text,
                            sender=sender,
                            message_id=getattr(message, "id", None),
                            created_at=self._format_message_date(getattr(message, "date", None)),
                        )
                    )
            return sorted(
                messages,
                key=lambda item: (item.peer_id, item.created_at or "", item.message_id or 0),
            )
        except Exception as exc:
            self.last_error = str(exc)
            self.demo_mode = True
            return []

    async def watch_new_messages(self, callback) -> bool:
        if self.demo_mode or self.client is None:
            return False
        try:
            from telethon import events

            @self.client.on(events.NewMessage(incoming=True))
            async def _handler(event) -> None:
                text = (getattr(event, "raw_text", "") or "").strip()
                if not text:
                    return
                sender = await event.get_sender()
                name = getattr(sender, "first_name", None) or getattr(sender, "username", None) or str(event.chat_id)
                incoming = IncomingTelegramMessage(
                    peer_id=str(event.chat_id),
                    sender_name=name,
                    text=text,
                    sender="client",
                    message_id=getattr(event.message, "id", None),
                    created_at=self._format_message_date(getattr(event.message, "date", None)),
                )
                await callback(incoming)

            return True
        except Exception as exc:
            self.last_error = str(exc)
            self.demo_mode = True
            return False

    async def disconnect(self) -> None:
        if self.client is not None:
            await self.client.disconnect()
            self.client = None
