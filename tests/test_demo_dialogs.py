from app.core.database import DEMO_DIALOGS, Database


def test_database_can_reset_demo_dialogs_and_append_follow_up(tmp_path) -> None:
    db = Database(tmp_path / "test.db")
    db.seed_defaults()

    row = db.connection.execute(
        "SELECT id FROM dialogs WHERE source = ? AND client_name = ?",
        ("demo", "Мария"),
    ).fetchone()
    assert row is not None
    dialog_id = int(row["id"])

    db.add_message(dialog_id, "operator", "Тестовый ответ")
    follow_up = db.append_demo_follow_up(dialog_id)

    assert follow_up is not None
    assert db.list_messages(dialog_id)[-1]["sender"] == "client"

    removed = db.reset_demo_dialogs()

    assert removed == len(DEMO_DIALOGS)
    assert db.count_dialogs("demo") == len(DEMO_DIALOGS)
    db.close()
