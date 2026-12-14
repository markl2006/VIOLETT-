"""Durable browser conversations on the Prime host."""

from contextlib import contextmanager
from datetime import datetime, timezone
import sqlite3
from uuid import uuid4


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class ConversationHistory:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=3.0)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                yield db
        finally:
            db.close()

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS turns (
                    seq INTEGER PRIMARY KEY,
                    conversation_id TEXT NOT NULL REFERENCES conversations(id),
                    request_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    assistant_id TEXT NOT NULL,
                    user_text TEXT NOT NULL,
                    assistant_text TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL CHECK(status IN ('streaming','complete','cancelled','failed')),
                    private INTEGER NOT NULL DEFAULT 0,
                    attempt INTEGER NOT NULL DEFAULT 1 CHECK(attempt >= 1),
                    UNIQUE(conversation_id, request_id)
                );
                CREATE UNIQUE INDEX IF NOT EXISTS one_live_turn
                    ON turns(conversation_id) WHERE status = 'streaming';
                CREATE INDEX IF NOT EXISTS turns_by_conversation ON turns(conversation_id, seq);
                CREATE TABLE IF NOT EXISTS failed_attempts (
                    conversation_id TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    attempt INTEGER NOT NULL,
                    assistant_text TEXT NOT NULL,
                    private INTEGER NOT NULL,
                    archived_at TEXT NOT NULL,
                    PRIMARY KEY (conversation_id, request_id, attempt),
                    FOREIGN KEY (conversation_id, request_id) REFERENCES turns(conversation_id, request_id)
                );
            """)
            if not any(column["name"] == "attempt" for column in db.execute("PRAGMA table_info(turns)")):
                db.execute("ALTER TABLE turns ADD COLUMN attempt INTEGER NOT NULL DEFAULT 1 CHECK(attempt >= 1)")
            # A previous process could have exited after accepting a request.
            db.execute("UPDATE turns SET status = 'failed' WHERE status = 'streaming'")

    def create(self):
        conversation = {"id": uuid4().hex, "title": "New conversation", "updated_at": timestamp()}
        with self.connect() as db:
            db.execute("INSERT INTO conversations VALUES (:id, :title, :updated_at)", conversation)
        return conversation

    def list(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM conversations ORDER BY updated_at DESC, id")]

    def get(self, conversation_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        return dict(row) if row else None

    def turns(self, conversation_id):
        with self.connect() as db:
            return db.execute("SELECT * FROM turns WHERE conversation_id = ? ORDER BY seq", (conversation_id,)).fetchall()

    def turn(self, conversation_id, request_id):
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM turns WHERE conversation_id = ? AND request_id = ?", (conversation_id, request_id),
            ).fetchone()

    @contextmanager
    def stream_writer(self, conversation_id, request_id, attempt):
        """Commit each delta before any client can receive it."""
        with self.connect() as db:
            def append(text):
                with db:
                    updated = db.execute("""
                        UPDATE turns SET assistant_text = assistant_text || ?
                        WHERE conversation_id = ? AND request_id = ? AND attempt = ? AND status = 'streaming'
                    """, (text, conversation_id, request_id, attempt))
                    if updated.rowcount != 1:
                        raise RuntimeError("The reply attempt is no longer active.")

            yield append

    def begin(self, conversation_id, request_id, prompt):
        user_id, assistant_id = uuid4().hex, uuid4().hex
        title = " ".join(prompt.split())[:72]
        with self.connect() as db:
            db.execute("""
                INSERT INTO turns (conversation_id, request_id, user_id, assistant_id, user_text, status)
                VALUES (?, ?, ?, ?, ?, 'streaming')
            """, (conversation_id, request_id, user_id, assistant_id, prompt))
            db.execute("""
                UPDATE conversations SET updated_at = ?,
                    title = CASE WHEN (SELECT COUNT(*) FROM turns WHERE conversation_id = ?) = 1
                            THEN ? ELSE title END WHERE id = ?
            """, (timestamp(), conversation_id, title, conversation_id))
        return self.turn(conversation_id, request_id)

    def finish(self, conversation_id, request_id, status, reply, private, *, attempt=1):
        with self.connect() as db:
            finished = db.execute("""
                UPDATE turns SET assistant_text = ?, status = ?, private = ?
                WHERE conversation_id = ? AND request_id = ? AND status = 'streaming' AND attempt = ?
            """, (reply, status, private, conversation_id, request_id, attempt))
            if finished.rowcount:
                db.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (timestamp(), conversation_id))

    def retry_failed(self, conversation_id, request_id, attempt):
        """Archive the latest failed attempt and reuse its ordered turn and message IDs."""
        now = timestamp()
        with self.connect() as db:
            saved = db.execute("""
                INSERT INTO failed_attempts (conversation_id, request_id, attempt, assistant_text, private, archived_at)
                SELECT conversation_id, request_id, attempt, assistant_text, private, ?
                FROM turns WHERE conversation_id = ? AND request_id = ? AND status = 'failed' AND attempt = ?
                    AND seq = (SELECT MAX(seq) FROM turns WHERE conversation_id = ?)
            """, (now, conversation_id, request_id, attempt - 1, conversation_id))
            if saved.rowcount != 1:
                return None
            db.execute("""
                UPDATE turns SET status = 'streaming', attempt = ?, assistant_text = '', private = 0
                WHERE conversation_id = ? AND request_id = ?
            """, (attempt, conversation_id, request_id))
            db.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now, conversation_id))
        return self.turn(conversation_id, request_id)

    def speech_turn(self, conversation_id, message_id):
        with self.connect() as db:
            return db.execute("""
                SELECT user_text, assistant_text FROM turns
                WHERE conversation_id = ? AND assistant_id = ? AND status = 'complete'
            """, (conversation_id, message_id)).fetchone()
