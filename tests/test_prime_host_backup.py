from contextlib import closing
from pathlib import Path
import sqlite3

import pytest

from tools.prime_host.conversations import DATABASE_NAME, snapshot
from violett.prime_history import ConversationHistory


def test_backup_reads_committed_wal_and_restore_recovers_only_the_staged_copy(tmp_path):
    source = tmp_path / DATABASE_NAME
    history = ConversationHistory(source)
    history.initialize()
    with closing(sqlite3.connect(source)) as writer:
        writer.execute("PRAGMA journal_mode = WAL")
        chat = history.create()["id"]
        history.begin(chat, "first", "A fixture question")
        history.finish(chat, "first", "complete", "A fixture answer", private=True)
        history.begin(chat, "second", "A fixture interrupted turn")
        assert source.with_name(DATABASE_NAME + "-wal").stat().st_size > 0
        writer.execute("INSERT INTO conversations VALUES ('uncommitted', 'Title', 'Timestamp')")
        backup = snapshot(source, tmp_path / "backups")
        writer.rollback()

    assert (backup["quick_check"], backup["conversations"], backup["turns"]) == ("ok", 1, 2)
    backup_file = Path(backup["file"])
    backup_history = ConversationHistory(backup_file)
    assert backup_history.turn(chat, "second")["status"] == "streaming"
    staged = snapshot(backup_file, tmp_path / "staged", rehearse_restore=True)
    stage_history = ConversationHistory(Path(staged["file"]))
    rows = stage_history.turns(chat)
    assert [row["request_id"] for row in rows] == ["first", "second"]
    assert [row["status"] for row in rows] == ["complete", "failed"]
    assert rows[0]["assistant_text"] == "A fixture answer"
    assert rows[0]["private"] == 1
    assert history.turn(chat, "second")["status"] == "streaming"
    assert backup_history.turn(chat, "second")["status"] == "streaming"
    assert list(backup_file.parent.iterdir()) == [backup_file]


def test_restore_rejects_device_store_before_creating_a_copy(tmp_path):
    devices = tmp_path / "devices.sqlite3"
    with closing(sqlite3.connect(devices)) as db:
        db.execute("CREATE TABLE sessions (id INTEGER PRIMARY KEY)")
    output = tmp_path / "staged"
    with pytest.raises(ValueError, match="Prime conversation schema"):
        snapshot(devices, output, rehearse_restore=True)
    assert not output.exists()


def test_invalid_conversation_references_do_not_leave_a_backup(tmp_path):
    source = tmp_path / DATABASE_NAME
    ConversationHistory(source).initialize()
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("""
            INSERT INTO turns (conversation_id, request_id, user_id, assistant_id, user_text, status)
            VALUES ('absent', 'request', 'user', 'assistant', 'Fixture', 'complete')
        """)
    output = tmp_path / "backups"
    with pytest.raises(ValueError, match="invalid references"):
        snapshot(source, output)
    assert list(output.iterdir()) == []
