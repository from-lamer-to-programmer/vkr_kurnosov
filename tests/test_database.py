from app.core.database import Database


def test_database_stores_knowledge_and_messages(tmp_path) -> None:
    db = Database(tmp_path / "test.db")
    db.add_knowledge_item("Тест", "test", "Текст инструкции")
    assert db.list_knowledge_items()[0].title == "Тест"
    dialog_id = db.add_dialog("Клиент")
    db.add_message(dialog_id, "client", "Здравствуйте")
    message = db.list_messages(dialog_id)[0]
    assert message["text"] == "Здравствуйте"
    assert message["created_at"].endswith(("+03:00", "+04:00", "+05:00", "+06:00", "+07:00", "+08:00", "+09:00", "+10:00", "+11:00", "+12:00", "-01:00", "-02:00", "-03:00", "-04:00", "-05:00", "-06:00", "-07:00", "-08:00", "-09:00", "-10:00", "-11:00", "-12:00", "+00:00"))
    db.close()


def test_database_does_not_duplicate_telegram_messages(tmp_path) -> None:
    db = Database(tmp_path / "test.db")
    dialog_id = db.get_or_create_dialog("Мария", source="telegram", external_id="100")
    second_dialog_id = db.get_or_create_dialog("Мария", source="telegram", external_id="100")
    assert dialog_id == second_dialog_id

    db.add_message(dialog_id, "client", "Здравствуйте", external_id="tg:100:1")
    db.add_message(dialog_id, "client", "Здравствуйте", external_id="tg:100:1")

    messages = db.list_messages(dialog_id)
    assert len(messages) == 1
    assert db.message_exists(dialog_id, "client", "tg:100:1")
    db.close()


def test_database_dialog_summaries_do_not_load_full_history(tmp_path) -> None:
    db = Database(tmp_path / "test.db")
    dialog_id = db.add_dialog("Клиент")
    db.add_message(dialog_id, "client", "Первое")
    db.add_message(dialog_id, "operator", "Ответ")
    db.add_message(dialog_id, "client", "Последний вопрос")

    summaries = db.list_dialog_summaries()

    assert len(summaries) == 1
    assert summaries[0]["id"] == dialog_id
    assert summaries[0]["message_count"] == 3
    assert summaries[0]["preview_text"] == "Последний вопрос"
    assert summaries[0]["preview_sender"] == "client"
    assert summaries[0]["last_client_text"] == "Последний вопрос"
    assert summaries[0]["status"] == "new"
    db.close()


def test_database_can_mark_dialog_for_manual_review(tmp_path) -> None:
    db = Database(tmp_path / "test.db")
    dialog_id = db.add_dialog("Клиент")

    db.set_dialog_status(dialog_id, "manual")

    assert db.get_dialog(dialog_id)["status"] == "manual"
    assert db.list_dialog_summaries()[0]["status"] == "manual"
    db.close()


def test_database_updates_dialog_status_from_messages(tmp_path) -> None:
    db = Database(tmp_path / "test.db")
    dialog_id = db.add_dialog("Клиент")

    db.add_message(dialog_id, "operator", "Ответ")
    assert db.get_dialog(dialog_id)["status"] == "answered"

    db.add_message(dialog_id, "client", "Новый вопрос")
    assert db.get_dialog(dialog_id)["status"] == "new"
    db.close()


def test_database_limited_messages_are_selected_in_sql_order(tmp_path) -> None:
    db = Database(tmp_path / "test.db")
    dialog_id = db.add_dialog("Клиент")
    for index in range(5):
        db.add_message(dialog_id, "client", f"Сообщение {index}")

    messages = db.list_messages(dialog_id, limit=2)

    assert [row["text"] for row in messages] == ["Сообщение 3", "Сообщение 4"]
    db.close()


def test_database_orders_telegram_messages_by_date_and_external_id(tmp_path) -> None:
    db = Database(tmp_path / "test.db")
    dialog_id = db.add_dialog("Клиент", source="telegram", external_id="100")
    db.add_message(
        dialog_id,
        "client",
        "Новое",
        external_id="tg:100:3",
        external_message_id=3,
        created_at="2026-05-16 12:00:03+00:00",
    )
    db.add_message(
        dialog_id,
        "client",
        "Старое",
        external_id="tg:100:1",
        external_message_id=1,
        created_at="2026-05-16 12:00:01+00:00",
    )
    db.add_message(
        dialog_id,
        "operator",
        "Ответ",
        external_id="tg:100:2",
        external_message_id=2,
        created_at="2026-05-16 12:00:02+00:00",
    )

    messages = db.list_messages(dialog_id)

    assert [row["text"] for row in messages] == ["Старое", "Ответ", "Новое"]
    assert db.list_dialog_summaries()[0]["preview_text"] == "Новое"
    db.close()


def test_database_normalizes_naive_dates_on_startup(tmp_path) -> None:
    db_path = tmp_path / "test.db"
    db = Database(db_path)
    dialog_id = db.add_dialog("Клиент")
    db.connection.execute(
        "INSERT INTO messages(dialog_id, sender, text, created_at) VALUES (?, ?, ?, ?)",
        (dialog_id, "operator", "Ответ", "2026-05-16 01:38:15"),
    )
    db.connection.commit()
    db.close()

    db = Database(db_path)
    message = db.list_messages(dialog_id)[0]

    assert message["created_at"] != "2026-05-16 01:38:15"
    assert ":" in message["created_at"][-6:]
    db.close()


def test_database_can_drop_non_telegram_dialogs(tmp_path) -> None:
    db = Database(tmp_path / "test.db")
    telegram_id = db.get_or_create_dialog("Мария", source="telegram", external_id="100")
    demo_id = db.get_or_create_dialog("Демо", source="demo", external_id="demo-1")
    db.add_message(telegram_id, "client", "Здравствуйте")
    db.add_message(demo_id, "client", "Тест")

    removed = db.delete_dialogs_excluding_source("telegram")

    assert removed == 1
    assert db.count_dialogs("telegram") == 1
    assert db.count_dialogs() == 1
    assert db.list_messages(telegram_id)[0]["text"] == "Здравствуйте"
    db.close()
