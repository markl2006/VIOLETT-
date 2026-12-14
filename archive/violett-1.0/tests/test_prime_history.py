from uuid import uuid4

import pytest
import sqlite3

from violett.prime_history import ConversationHistory


def test_restart_isolates_incomplete_turns_and_preserves_completed_order(tmp_path):
    path = tmp_path / "history.sqlite3"
    first = ConversationHistory(path)
    first.initialize()
    chat = first.create()["id"]
    other = first.create()["id"]
    complete_id, active_id = str(uuid4()), str(uuid4())
    completed = first.begin(chat, complete_id, "A question")
    first.finish(chat, complete_id, "complete", "An answer", private=True)
    first.begin(chat, active_id, "A follow-up")
    first.begin(other, active_id, "A separate conversation")

    recovered = ConversationHistory(path)
    recovered.initialize()
    rows = recovered.turns(chat)
    assert [row["request_id"] for row in rows] == [complete_id, active_id]
    assert [row["status"] for row in rows] == ["complete", "failed"]
    assert rows[0]["assistant_text"] == "An answer"
    assert rows[0]["assistant_id"] == completed["assistant_id"]
    assert rows[0]["private"]
    assert rows[1]["assistant_text"] == ""
    assert [row["user_text"] for row in recovered.turns(other)] == ["A separate conversation"]


def test_delivered_deltas_survive_restart_and_a_stale_attempt_cannot_append(tmp_path):
    path = tmp_path / "history.sqlite3"
    history = ConversationHistory(path)
    history.initialize()
    chat = history.create()["id"]
    request_id = str(uuid4())
    history.begin(chat, request_id, "A question")

    with history.stream_writer(chat, request_id, 1) as append:
        append("First")
        assert history.turn(chat, request_id)["assistant_text"] == "First"
        append(" words")
        assert history.turn(chat, request_id)["assistant_text"] == "First words"

    recovered = ConversationHistory(path)
    recovered.initialize()
    interrupted = recovered.turn(chat, request_id)
    assert interrupted["status"] == "failed"
    assert interrupted["assistant_text"] == "First words"
    assert recovered.retry_failed(chat, request_id, 2)["assistant_text"] == ""
    with recovered.stream_writer(chat, request_id, 1) as append:
        with pytest.raises(RuntimeError, match="no longer active"):
            append(" results from the earlier attempt")
    with recovered.stream_writer(chat, request_id, 2) as append:
        append("A complete answer")
    recovered.finish(chat, request_id, "complete", "A complete answer", False, attempt=2)
    assert recovered.turn(chat, request_id)["assistant_text"] == "A complete answer"


def test_turn_admission_is_unique_and_retry_does_not_replace_original(tmp_path):
    history = ConversationHistory(tmp_path / "history.sqlite3")
    history.initialize()
    chat = history.create()["id"]
    request = str(uuid4())

    history.begin(chat, request, "First request")
    with pytest.raises(sqlite3.IntegrityError):
        history.begin(chat, str(uuid4()), "Competing request")
    history.finish(chat, request, "cancelled", "Partial", private=False)
    with pytest.raises(sqlite3.IntegrityError):
        history.begin(chat, request, "Duplicate request")
    assert len(history.turns(chat)) == 1
    assert history.turn(chat, request)["assistant_text"] == "Partial"
    assert history.get(chat)["title"] == "First request"


def test_retry_migrates_legacy_history_and_archives_failed_attempt(tmp_path):
    path = tmp_path / "history.sqlite3"
    history = ConversationHistory(path)
    history.initialize()
    chat = history.create()["id"]
    before, failed = str(uuid4()), str(uuid4())
    history.begin(chat, before, "Earlier prompt")
    history.finish(chat, before, "complete", "Earlier response", private=False)
    original = history.begin(chat, failed, "Retryable prompt")
    history.finish(chat, failed, "failed", "Original private partial response", private=True)
    with history.connect() as db:
        db.execute("DROP TABLE failed_attempts")
        db.execute("ALTER TABLE turns DROP COLUMN attempt")

    history.initialize()
    assert history.turn(chat, failed)["attempt"] == 1
    assert history.retry_failed(chat, before, 2) is None
    assert history.retry_failed(chat, failed, 3) is None
    retry = history.retry_failed(chat, failed, 2)
    assert [retry[key] for key in ("seq", "user_id", "assistant_id")] == [original[key] for key in ("seq", "user_id", "assistant_id")]
    assert retry["status"] == "streaming"
    assert retry["assistant_text"] == ""
    assert history.retry_failed(chat, failed, 2) is None

    history.finish(chat, failed, "complete", "Stale result", private=False, attempt=1)
    assert history.turn(chat, failed)["status"] == "streaming"
    history.finish(chat, failed, "complete", "New response", private=False, attempt=2)
    assert [(row["attempt"], row["assistant_text"]) for row in history.turns(chat)] == [(1, "Earlier response"), (2, "New response")]
    with history.connect() as db:
        archive = db.execute("SELECT * FROM failed_attempts").fetchone()
        assert archive["assistant_text"] == "Original private partial response"
        assert archive["private"] == 1
        assert archive["attempt"] == 1


def test_only_latest_failed_turn_is_retryable(tmp_path):
    history = ConversationHistory(tmp_path / "history.sqlite3")
    history.initialize()
    chat = history.create()["id"]
    historical, latest = str(uuid4()), str(uuid4())
    for request in (historical, latest):
        history.begin(chat, request, "A prompt")
        history.finish(chat, request, "failed", "", private=False)
    assert history.retry_failed(chat, historical, 2) is None
    assert history.retry_failed(chat, latest, 2)["attempt"] == 2
