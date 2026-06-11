from __future__ import annotations

import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from app.core.env import load_env_file
from app.core.models import KnowledgeItem


def _runtime_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def _resource_root() -> Path:
    return Path(getattr(sys, "_MEIPASS", _runtime_root()))


DEFAULT_DB_PATH = _runtime_root() / "data" / "app.db"
DEFAULT_KB_PATH = _resource_root() / "data" / "default_knowledge_base.json"


DEMO_DIALOGS: dict[str, list[tuple[str, str]]] = {
    "Мария": [
        ("client", "Здравствуйте! Хочу журнал в подарок девушке, сколько примерно выйдет?"),
        ("client", "И сколько фотографий нужно отправить?"),
    ],
    "Алексей": [
        ("client", "Можно очень срочно сделать к завтрашнему вечеру?"),
    ],
    "Ирина": [
        ("client", "Добрый день, а какие фото лучше прислать для журнала?"),
        ("client", "А такие фото подойдут?"),
    ],
    "Дмитрий": [
        ("client", "Мне не понравился прошлый вариант, хочу вернуть деньги."),
    ],
    "Екатерина": [
        ("client", "Добрый день! Если у меня уже есть готовый макет, вы сможете просто распечатать?"),
        ("client", "И какая тогда стоимость за страницу?"),
    ],
    "София": [
        ("client", "Здравствуйте! Хочу журнал в стиле old money для подруги."),
        ("client", "Подскажите, пожалуйста, какая цена на 16 страниц?"),
    ],
    "Артем": [
        ("client", "Добрый вечер, а файл нужно присылать одним pdf или можно отдельными страницами?"),
    ],
    "Полина": [
        ("client", "Здравствуйте! А если журнал нужен к следующей пятнице, по срокам это реально?"),
    ],
    "Владислав": [
        ("client", "Добрый день! Хочу сделать невесте свадебный подарок в виде memory-book. Идея такая: каждый разворот будет от друзей и родственников, там будет текст и 1-2 фотографии. Это вообще реализуемо?"),
        ("client", "Страниц будет примерно 12-16, точнее пойму, когда соберу материалы. Журнал нужен к 10 июля."),
    ],
    "Татьяна": [
        ("client", "Добрый день. Хотела уточнить стоимость и сроки."),
        ("client", "Фотограф сегодня обещала прислать фото. Мне нужно самой выбирать фотографии или можно отправить вам все? Там будет около 40 обработанных фото."),
    ],
}

DEMO_FOLLOW_UPS: dict[str, list[str]] = {
    "Мария": [
        "Было бы супер 16 страничек. А что обычно печатают внутри журнала, нужны какие-то истории или факты?",
        "Мы бы хотели поздравительный журнал, девушка любит розовый цвет. Факты и пожелания сможем собрать чуть позже.",
    ],
    "Алексей": [
        "Понял, тогда можете хотя бы примерно сориентировать по ближайшей возможной дате?",
        "Если получится не завтра, то какая дата была бы реальной?",
    ],
    "Ирина": [
        "Хорошо, а если часть фото будет с телефона, это допустимо?",
        "Можно тогда прислать вам все фотографии, а вы выберете подходящие?",
    ],
    "Дмитрий": [
        "Хорошо, тогда подскажите, пожалуйста, кто сможет со мной связаться для уточнения ситуации?",
    ],
    "Екатерина": [
        "Поняла, а если у меня 24 страницы и нужна глянцевая бумага, сколько примерно выйдет?",
        "А готовый макет лучше прислать одним PDF или можно отдельными страницами?",
    ],
    "София": [
        "Спасибо! А если взять 20 страниц, можете сразу сориентировать по цене?",
        "И сколько примерно фотографий лучше подготовить для 20 страниц?",
    ],
    "Артем": [
        "И если я поменяю только несколько страниц, все равно нужен полный итоговый PDF?",
    ],
    "Полина": [
        "Поняла, тогда что лучше подготовить заранее, чтобы не терять время?",
        "Фотографии почти готовы, тексты смогу собрать завтра. В таком случае по срокам лучше?",
    ],
    "Владислав": [
        "Хорошо, соберу тогда содержимое и вернусь к вам. А по стоимости можете сориентировать на 12 и 16 страниц?",
        "Можем тогда поставить бронь на ближайшее свободное окно?",
    ],
    "Татьяна": [
        "К 14 числу было бы супер, но к 21 тоже подойдет. А визуально 12 страниц хорошо смотрится?",
        "Я в Санкт-Петербурге. Как тогда будет с доставкой?",
        "Можно пока подождать с бронью, пока я просмотрю фотографии?",
    ],
}

GENERIC_DEMO_FOLLOW_UPS = [
    "Спасибо! А по срокам можете сориентировать чуть точнее?",
    "И подскажите, пожалуйста, что лучше прислать следующим сообщением?",
]


class Database:
    def __init__(self, path: str | Path = DEFAULT_DB_PATH) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self.initialize()

    def initialize(self) -> None:
        cursor = self.connection.cursor()
        cursor.executescript(
            """
            CREATE TABLE IF NOT EXISTS knowledge_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                text TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS dialogs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                client_name TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'demo',
                external_id TEXT,
                status TEXT NOT NULL DEFAULT 'new'
            );

            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                dialog_id INTEGER NOT NULL,
                sender TEXT NOT NULL,
                text TEXT NOT NULL,
                external_id TEXT,
                external_message_id INTEGER,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(dialog_id) REFERENCES dialogs(id)
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        self._ensure_column("dialogs", "status", "TEXT NOT NULL DEFAULT 'new'")
        self._ensure_column("messages", "external_id", "TEXT")
        self._ensure_column("messages", "external_message_id", "INTEGER")
        cursor.executescript(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_dialogs_source_external_id
                ON dialogs(source, external_id)
                WHERE external_id IS NOT NULL;

            CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_dialog_sender_external_id
                ON messages(dialog_id, sender, external_id)
                WHERE external_id IS NOT NULL;

            CREATE INDEX IF NOT EXISTS idx_messages_dialog_id_id
                ON messages(dialog_id, id);

            CREATE INDEX IF NOT EXISTS idx_messages_dialog_sender_id
                ON messages(dialog_id, sender, id);

            CREATE INDEX IF NOT EXISTS idx_messages_dialog_created_external
                ON messages(dialog_id, created_at, external_message_id, id);
            """
        )
        self.connection.execute(
            """
            UPDATE dialogs
            SET status = COALESCE(
                (
                    SELECT CASE
                        WHEN sender = 'operator' THEN 'answered'
                        ELSE 'new'
                    END
                    FROM messages
                    WHERE messages.dialog_id = dialogs.id
                    ORDER BY created_at DESC, COALESCE(external_message_id, id) DESC, id DESC
                    LIMIT 1
                ),
                status
            )
            WHERE status <> 'manual'
            """
        )
        self._normalize_naive_message_dates()
        self.connection.commit()

    def _ensure_column(self, table: str, column: str, definition: str) -> None:
        columns = {row["name"] for row in self.connection.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in columns:
            self.connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def _normalize_naive_message_dates(self) -> None:
        rows = self.connection.execute(
            """
            SELECT id, created_at
            FROM messages
            WHERE created_at NOT LIKE '%+__:__'
                AND created_at NOT LIKE '%-__:__'
                AND created_at NOT LIKE '%Z'
            """
        ).fetchall()
        for row in rows:
            try:
                value = datetime.fromisoformat(row["created_at"]).replace(tzinfo=timezone.utc).astimezone()
                normalized = value.isoformat(sep=" ", timespec="seconds")
            except ValueError:
                normalized = row["created_at"]
            self.connection.execute(
                "UPDATE messages SET created_at = ? WHERE id = ?",
                (normalized, row["id"]),
            )

    def seed_defaults(self, force: bool = False) -> None:
        load_env_file()
        default_items = load_default_knowledge_items()
        if force:
            self.connection.execute("DELETE FROM knowledge_items")
        count = self.connection.execute("SELECT COUNT(*) FROM knowledge_items").fetchone()[0]
        if count == 0:
            self.add_knowledge_items(default_items)
        else:
            for item in default_items:
                self.upsert_knowledge_item(item.title, item.category, item.text)

        dialog_count = self.connection.execute("SELECT COUNT(*) FROM dialogs").fetchone()[0]
        if dialog_count == 0:
            self._seed_demo_dialogs()
        else:
            self.ensure_demo_dialogs()

        defaults = {
            "ollama_api_url": os.getenv("LLM_API_URL") or os.getenv("OLLAMA_API_URL") or "http://localhost:11434/api/chat",
            "ollama_model": os.getenv("OLLAMA_MODEL") or "qwen3:8b",
            "confidence_threshold": os.getenv("CONFIDENCE_THRESHOLD") or "0.45",
            "auto_reply_delay_seconds": os.getenv("AUTO_REPLY_DELAY_SECONDS") or "300",
            "telegram_api_id": os.getenv("TELEGRAM_API_ID") or "",
            "telegram_api_hash": os.getenv("TELEGRAM_API_HASH") or "",
            "telegram_phone": os.getenv("TELEGRAM_PHONE") or "",
        }
        for key, default in defaults.items():
            self.set_setting(key, self.get_setting(key, "") or default)

    def _seed_demo_dialogs(self) -> None:
        for name, messages in DEMO_DIALOGS.items():
            dialog_id = self.add_dialog(name, source="demo")
            for sender, text in messages:
                self.add_message(dialog_id, sender, text)

    def ensure_demo_dialogs(self) -> None:
        for name, messages in DEMO_DIALOGS.items():
            row = self.connection.execute(
                "SELECT id FROM dialogs WHERE source = ? AND client_name = ? ORDER BY id LIMIT 1",
                ("demo", name),
            ).fetchone()
            if row:
                dialog_id = int(row["id"])
            else:
                dialog_id = self.add_dialog(name, source="demo")
            existing = {(message["sender"], message["text"]) for message in self.list_messages(dialog_id)}
            for sender, text in messages:
                if (sender, text) not in existing:
                    self.add_message(dialog_id, sender, text)

    def reset_demo_dialogs(self) -> int:
        rows = self.connection.execute("SELECT id FROM dialogs WHERE source = ?", ("demo",)).fetchall()
        dialog_ids = [int(row["id"]) for row in rows]
        if dialog_ids:
            placeholders = ", ".join("?" for _ in dialog_ids)
            self.connection.execute(f"DELETE FROM messages WHERE dialog_id IN ({placeholders})", dialog_ids)
            self.connection.execute(f"DELETE FROM dialogs WHERE id IN ({placeholders})", dialog_ids)
            self.connection.commit()
        self._seed_demo_dialogs()
        return len(dialog_ids)

    def append_demo_follow_up(self, dialog_id: int) -> str | None:
        dialog = self.get_dialog(dialog_id)
        if dialog is None or dialog["source"] != "demo":
            return None
        messages = self.list_messages(dialog_id)
        if messages and messages[-1]["sender"] != "operator":
            return None
        follow_ups = DEMO_FOLLOW_UPS.get(dialog["client_name"]) or GENERIC_DEMO_FOLLOW_UPS
        if not follow_ups:
            return None
        existing_client_texts = {
            message["text"]
            for message in messages
            if message["sender"] == "client"
        }
        for text in follow_ups:
            if text not in existing_client_texts:
                self.add_message(dialog_id, "client", text)
                return text
        return None

    def add_knowledge_items(self, items: Iterable[KnowledgeItem]) -> None:
        self.connection.executemany(
            "INSERT INTO knowledge_items(title, category, text) VALUES (?, ?, ?)",
            [(item.title, item.category, item.text) for item in items],
        )
        self.connection.commit()

    def add_knowledge_item(self, title: str, category: str, text: str) -> int:
        cursor = self.connection.execute(
            "INSERT INTO knowledge_items(title, category, text) VALUES (?, ?, ?)",
            (title, category, text),
        )
        self.connection.commit()
        return int(cursor.lastrowid)

    def upsert_knowledge_item(self, title: str, category: str, text: str) -> int:
        row = self.connection.execute("SELECT id FROM knowledge_items WHERE title = ?", (title,)).fetchone()
        if row:
            self.connection.execute(
                "UPDATE knowledge_items SET category = ?, text = ? WHERE id = ?",
                (category, text, row["id"]),
            )
            self.connection.commit()
            return int(row["id"])
        return self.add_knowledge_item(title, category, text)

    def list_knowledge_items(self) -> list[KnowledgeItem]:
        rows = self.connection.execute("SELECT id, title, category, text FROM knowledge_items ORDER BY id").fetchall()
        return [KnowledgeItem(row["id"], row["title"], row["category"], row["text"]) for row in rows]

    def update_knowledge_item(self, item_id: int, title: str, category: str, text: str) -> None:
        self.connection.execute(
            "UPDATE knowledge_items SET title = ?, category = ?, text = ? WHERE id = ?",
            (title, category, text, item_id),
        )
        self.connection.commit()

    def delete_knowledge_item(self, item_id: int) -> None:
        self.connection.execute("DELETE FROM knowledge_items WHERE id = ?", (item_id,))
        self.connection.commit()

    def add_dialog(self, client_name: str, source: str = "demo", external_id: str | None = None) -> int:
        cursor = self.connection.execute(
            "INSERT INTO dialogs(client_name, source, external_id) VALUES (?, ?, ?)",
            (client_name, source, external_id),
        )
        self.connection.commit()
        return int(cursor.lastrowid)

    def get_or_create_dialog(self, client_name: str, source: str = "demo", external_id: str | None = None) -> int:
        if external_id:
            row = self.connection.execute(
                "SELECT id FROM dialogs WHERE source = ? AND external_id = ?",
                (source, external_id),
            ).fetchone()
            if row:
                self.connection.execute(
                    "UPDATE dialogs SET client_name = ? WHERE id = ?",
                    (client_name, row["id"]),
                )
                self.connection.commit()
                return int(row["id"])
        return self.add_dialog(client_name, source, external_id)

    def get_dialog(self, dialog_id: int) -> sqlite3.Row | None:
        return self.connection.execute("SELECT * FROM dialogs WHERE id = ?", (dialog_id,)).fetchone()

    def list_dialogs(self) -> list[sqlite3.Row]:
        return self.connection.execute(
            """
            SELECT dialogs.*, COALESCE(MAX(messages.id), 0) AS last_message_id, MAX(messages.created_at) AS last_message_at
            FROM dialogs
            LEFT JOIN messages ON messages.dialog_id = dialogs.id
            GROUP BY dialogs.id
            ORDER BY last_message_at DESC, last_message_id DESC, dialogs.id DESC
            """
        ).fetchall()

    def list_dialog_summaries(self) -> list[sqlite3.Row]:
        return self.connection.execute(
            """
            SELECT
                dialogs.*,
                (
                    SELECT COUNT(*)
                    FROM messages
                    WHERE messages.dialog_id = dialogs.id
                ) AS message_count,
                last_message.text AS preview_text,
                last_message.sender AS preview_sender,
                last_message.created_at AS preview_created_at,
                last_client.text AS last_client_text,
                COALESCE(last_message.id, 0) AS last_message_id
            FROM dialogs
            LEFT JOIN messages AS last_message
                ON last_message.id = (
                    SELECT id
                    FROM messages
                    WHERE messages.dialog_id = dialogs.id
                    ORDER BY created_at DESC, COALESCE(external_message_id, id) DESC, id DESC
                    LIMIT 1
                )
            LEFT JOIN messages AS last_client
                ON last_client.id = (
                    SELECT id
                    FROM messages
                    WHERE messages.dialog_id = dialogs.id
                        AND sender = 'client'
                    ORDER BY created_at DESC, COALESCE(external_message_id, id) DESC, id DESC
                    LIMIT 1
                )
            ORDER BY preview_created_at DESC, last_message_id DESC, dialogs.id DESC
            """
        ).fetchall()

    def set_dialog_status(self, dialog_id: int, status: str) -> None:
        if status not in {"new", "manual", "answered"}:
            raise ValueError(f"Unknown dialog status: {status}")
        self.connection.execute("UPDATE dialogs SET status = ? WHERE id = ?", (status, dialog_id))
        self.connection.commit()

    def count_messages(self, dialog_id: int) -> int:
        return int(
            self.connection.execute(
                "SELECT COUNT(*) FROM messages WHERE dialog_id = ?",
                (dialog_id,),
            ).fetchone()[0]
        )

    def count_dialogs(self, source: str | None = None) -> int:
        if source is None:
            return int(self.connection.execute("SELECT COUNT(*) FROM dialogs").fetchone()[0])
        return int(self.connection.execute("SELECT COUNT(*) FROM dialogs WHERE source = ?", (source,)).fetchone()[0])

    def delete_dialogs_excluding_source(self, source: str) -> int:
        rows = self.connection.execute("SELECT id FROM dialogs WHERE source <> ?", (source,)).fetchall()
        dialog_ids = [int(row["id"]) for row in rows]
        if not dialog_ids:
            return 0
        placeholders = ", ".join("?" for _ in dialog_ids)
        self.connection.execute(f"DELETE FROM messages WHERE dialog_id IN ({placeholders})", dialog_ids)
        self.connection.execute(f"DELETE FROM dialogs WHERE id IN ({placeholders})", dialog_ids)
        self.connection.commit()
        return len(dialog_ids)

    def add_message(
        self,
        dialog_id: int,
        sender: str,
        text: str,
        external_id: str | None = None,
        external_message_id: int | None = None,
        created_at: str | None = None,
    ) -> int:
        created_at = created_at or self._local_timestamp()
        columns = ["dialog_id", "sender", "text"]
        values: list[object] = [dialog_id, sender, text]
        if external_id:
            columns.append("external_id")
            values.append(external_id)
        if external_message_id is not None:
            columns.append("external_message_id")
            values.append(external_message_id)
        columns.append("created_at")
        values.append(created_at)
        placeholders = ", ".join("?" for _ in columns)
        cursor = self.connection.execute(
            f"INSERT OR IGNORE INTO messages({', '.join(columns)}) VALUES ({placeholders})",
            values,
        )
        self.connection.commit()
        if cursor.rowcount == 0 and external_id:
            row = self.connection.execute(
                "SELECT id FROM messages WHERE dialog_id = ? AND sender = ? AND external_id = ?",
                (dialog_id, sender, external_id),
            ).fetchone()
            if row:
                updates: list[str] = []
                update_values: list[object] = []
                if external_message_id is not None:
                    updates.append("external_message_id = ?")
                    update_values.append(external_message_id)
                if created_at:
                    updates.append("created_at = ?")
                    update_values.append(created_at)
                if updates:
                    update_values.append(row["id"])
                    self.connection.execute(
                        f"UPDATE messages SET {', '.join(updates)} WHERE id = ?",
                        update_values,
                    )
                    self.connection.commit()
                return int(row["id"])
        if cursor.rowcount:
            if sender == "client":
                self.connection.execute(
                    "UPDATE dialogs SET status = 'new' WHERE id = ? AND status <> 'manual'",
                    (dialog_id,),
                )
            elif sender == "operator":
                self.connection.execute(
                    "UPDATE dialogs SET status = 'answered' WHERE id = ?",
                    (dialog_id,),
                )
            self.connection.commit()
        return int(cursor.lastrowid)

    def message_exists(self, dialog_id: int, sender: str, external_id: str) -> bool:
        row = self.connection.execute(
            "SELECT 1 FROM messages WHERE dialog_id = ? AND sender = ? AND external_id = ?",
            (dialog_id, sender, external_id),
        ).fetchone()
        return row is not None

    @staticmethod
    def _local_timestamp() -> str:
        return datetime.now().astimezone().isoformat(sep=" ", timespec="seconds")

    def list_messages(self, dialog_id: int, limit: int | None = None) -> list[sqlite3.Row]:
        if limit is None:
            return self.connection.execute(
                """
                SELECT *
                FROM messages
                WHERE dialog_id = ?
                ORDER BY created_at, COALESCE(external_message_id, id), id
                """,
                (dialog_id,),
            ).fetchall()
        return self.connection.execute(
            """
            SELECT *
            FROM (
                SELECT *
                FROM messages
                WHERE dialog_id = ?
                ORDER BY created_at DESC, COALESCE(external_message_id, id) DESC, id DESC
                LIMIT ?
            )
            ORDER BY created_at, COALESCE(external_message_id, id), id
            """,
            (dialog_id, limit),
        ).fetchall()

    def get_setting(self, key: str, default: str = "") -> str:
        row = self.connection.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.connection.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()


def load_default_knowledge_items(path: str | Path = DEFAULT_KB_PATH) -> list[KnowledgeItem]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [KnowledgeItem(None, row["title"], row["category"], row["text"]) for row in data]
