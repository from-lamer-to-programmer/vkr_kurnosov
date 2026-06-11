from __future__ import annotations

import os
import sys
from pathlib import Path

if __package__ is None or __package__ == "":
    sys.path.append(str(Path(__file__).resolve().parents[1]))

from app.core.database import DEFAULT_DB_PATH, Database
from app.core.env import load_env_file
from app.ui.main_window import run_app


def main() -> int:
    load_env_file()
    database = Database(os.getenv("APP_DATABASE_PATH") or DEFAULT_DB_PATH)
    database.seed_defaults()
    return run_app(database)


if __name__ == "__main__":
    raise SystemExit(main())
