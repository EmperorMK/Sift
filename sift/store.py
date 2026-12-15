"""Per-chat state in SQLite.

Every Telegram chat gets its own row keyed by chat id, so one user's last
answer, usage and corpus can never leak into another's. The corpus itself is
shared and read-only; only conversation state is per user.

Path: $SIFT_DB, default ~/.sift/sift.db.
"""
import json
import os
import sqlite3

DEFAULT_DB = os.path.join(os.path.expanduser("~"), ".sift", "sift.db")


class Store:
    def __init__(self, path=None):
        self.path = path or os.environ.get("SIFT_DB") or DEFAULT_DB
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.execute("CREATE TABLE IF NOT EXISTS chat_state ("
                        "chat_id TEXT PRIMARY KEY, data TEXT NOT NULL, updated_at REAL NOT NULL)")
        self.db.commit()

    def get(self, chat_id):
        row = self.db.execute("SELECT data FROM chat_state WHERE chat_id = ?",
                              (str(chat_id),)).fetchone()
        return json.loads(row[0]) if row else {}

    def set(self, chat_id, state):
        self.db.execute(
            "INSERT INTO chat_state (chat_id, data, updated_at) VALUES (?, ?, strftime('%s','now')) "
            "ON CONFLICT(chat_id) DO UPDATE SET data = excluded.data, updated_at = excluded.updated_at",
            (str(chat_id), json.dumps(state, default=str)))
        self.db.commit()

    def close(self):
        self.db.close()
