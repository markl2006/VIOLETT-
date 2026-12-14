import json
import threading
import zlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from memory import unified_memory as memory


@pytest.fixture
def vault(monkeypatch, tmp_path):
    monkeypatch.setattr(memory, "DB_FILE", str(tmp_path / "vault.sqlite3"))
    monkeypatch.setattr(memory, "SESSIONS_DIR", str(tmp_path / "notes"))
    return tmp_path


def _turns(question, answer):
    return [{"role": "Mark", "content": question}, {"role": "Violett", "content": answer}]


def _legacy_insert(conn, sid, timestamp, turns):
    data = json.dumps(turns).encode()
    conn.execute("""INSERT INTO archived_sessions
        (session_id,start_time,end_time,turn_count,compressed_transcript,raw_bytes,compressed_bytes)
        VALUES(?,?,?,?,?,?,?)""", (sid, timestamp, timestamp, len(turns), zlib.compress(data), len(data), len(zlib.compress(data))))


def test_dormant_archive_does_not_create_a_vault(vault):
    assert memory.conversation_archive_context("hello", "current", include_recent=True) == []
    assert list(vault.iterdir()) == []


def test_entire_legacy_archive_is_searchable_once_without_losing_speaker_roles(vault, monkeypatch):
    with closing(memory.get_db_connection()) as conn, conn:
        for i in range(65):
            _legacy_insert(conn, f"old-{i:02}", f"2020-01-01T00:{i//60:02}:{i%60:02}",
                           _turns(f"ordinary event {i}", "The gates opened."))
        _legacy_insert(conn, "first", "2018-06-01", [
            {"role": "assistant", "content": "orphaned"},
            {"role": "user", "content": "My choice is Nephrite."},
            {"role": "Iris", "content": "My suggestion was Onyx."},
            {"role": "Mark", "content": "Unanswered question mentioning Nephrite"},
        ])
        _legacy_insert(conn, "corrupt", "2017", [])
        conn.execute("UPDATE archived_sessions SET compressed_transcript=? WHERE session_id='corrupt'", (b"garbled",))
    result, = memory.conversation_archive_context("What did we say about nephrite?", "now")
    assert result["session_id"] == "first"
    assert (result["user"], result["assistant"]) == ("My choice is Nephrite.", "My suggestion was Onyx.")
    assert not (vault / "notes").exists()
    monkeypatch.setattr(memory.zlib, "decompress", lambda _: pytest.fail("Reopened a previously indexed archive"))
    assert memory.conversation_archive_context("Onyx", "now") == [result]
    assert memory.conversation_archive_context("Onyx", "first") == []
    assert memory.conversation_archive_context("galaxies", "now") == []


def test_disconnected_turns_and_pause_corrections_are_durable_and_idempotent(vault):
    memory.checkpoint_conversation_exchange("older", 0, "A sample question", "Earlier answer")
    first = memory.conversation_archive_context("sample", "elsewhere")[0]
    memory.checkpoint_conversation_exchange("older", 0, first["user"], first["assistant"])
    assert memory.conversation_archive_context("sample", "elsewhere") == [first]
    memory.checkpoint_conversation_exchange("newer", 0, "Use violet.", "We can start a mockup.")
    memory.checkpoint_conversation_exchange("newer", 0, "Use saffron for now.", "Got it.")
    memory.checkpoint_conversation_exchange("newer", 1, "Return to it tomorrow.", "I'll remember the plan.")
    memory.checkpoint_conversation_exchange("newer", 2, "I haven't finished", "")
    assert memory.conversation_archive_context("violet", "current") == []
    recent = memory.conversation_archive_context("where did we leave off?", "current", include_recent=True)
    assert [(row["session_id"], row["exchange_index"]) for row in recent] == [("newer", 0), ("newer", 1)]
    assert recent[0]["user"] == "Use saffron for now."
    memory.archive_session_transcript("newer", _turns("Use amber instead.", "Confirmed."))
    memory.checkpoint_conversation_exchange("newer", 0, "Late saffron write", "Old answer")
    assert memory.conversation_archive_context("saffron", "current") == []
    assert memory.conversation_archive_context("tomorrow", "current") == []
    assert memory.conversation_archive_context("amber", "current")[0]["assistant"] == "Confirmed."
    with closing(memory.get_db_connection()) as conn, conn:
        conn.execute("DELETE FROM archived_sessions WHERE session_id='newer'")
    assert memory.conversation_archive_context("amber", "current") == []


def test_late_full_transcript_and_concurrent_checkpoint_writes_keep_sessions_distinct(vault):
    simultaneous = threading.Barrier(4)

    def checkpoint(i):
        simultaneous.wait(timeout=5)
        memory.checkpoint_conversation_exchange(f"session-{i}", 0, f"Ruby fixture {i}", "Safe")
    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(checkpoint, range(8)))
    results = memory.conversation_archive_context('ruby" OR NOT *', "session-5", limit=8)
    assert {r["session_id"] for r in results} == {f"session-{i}" for i in range(8) if i != 5}
    with closing(memory.get_db_connection()) as conn:
        assert conn.execute("SELECT count(*) FROM conversation_exchanges").fetchone()[0] == 8
    # A legacy writer can save a conversation after the search index already exists.
    with closing(memory.get_db_connection()) as conn, conn:
        _legacy_insert(conn, "offline", "2019", _turns("Find the cerulean invoice", "Final receipt"))
    assert memory.conversation_archive_context("cerulean", "now")[0]["session_id"] == "offline"


def test_archive_returns_bounded_quotes_around_a_late_match(vault):
    question = "filler " * 1200 + "Obsidian rehearsal started"
    memory.checkpoint_conversation_exchange("old", 0, question, "Acknowledged.")
    hit, = memory.conversation_archive_context("obsidian", "current")
    assert hit["user"].startswith("…") and "Obsidian rehearsal" in hit["user"]
    assert len(hit["user"]) <= 1402


def test_subject_match_requires_a_specific_word():
    assert memory.conversation_subject_matches("What did we say about garnet?", "The painted GARNET label.")
    assert not memory.conversation_subject_matches("What did we say about garnet?", "What did we say earlier?")
    assert not memory.conversation_subject_matches("Where did we leave off?", "We should leave it there.")


def test_retired_and_corrected_facts_are_excluded_before_top_k_for_match_and_recent(vault):
    memory.checkpoint_conversation_exchange("retired", 0, "Remember that my robot is amber.", "Saved.")
    memory.checkpoint_conversation_exchange("recent", 0, "What robot test is next?", "The robot needs a calibration.")
    memory.checkpoint_conversation_exchange("recent", 1, "What was the paint?", "Your saved notes say: my ROBOT is amber.")
    memory.checkpoint_conversation_exchange("recent", 2, "My robot is still on the workbench.", "We can calibrate it there.")
    memory.checkpoint_conversation_exchange("removed", 0, "My robot has nine limbs.", "Saved.")
    memory.revise_voice_fact({"fact": "My robot is amber", "source": "voice_explicit"}, "My robot is blue")
    memory.revise_voice_fact({"fact": "my robot has nine limbs.", "source": "voice_explicit"})
    for kwargs in [{"question": "robot"}, {"question": "what did we say?", "include_recent": True}]:
        hits = memory.conversation_archive_context(exclude_session_id="current", limit=2, **kwargs)
        assert [(hit["session_id"], hit["exchange_index"]) for hit in hits] == [("recent", 0), ("recent", 2)]
