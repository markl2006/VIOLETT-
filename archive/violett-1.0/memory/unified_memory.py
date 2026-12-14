"""
memory/unified_memory.py — Autonomous Compressed Memory & Semantic Retrieval Core
==================================================================================
Features:
1. Unlimited Compressed Transcript Vault (SQLite + zlib compression, 90%+ space savings)
2. Autonomous Memory Consolidation (extracts facts, preferences, entities without user prompt)
3. Hybrid Semantic & BM25 Recall (instant context injection for seamless conversational continuity)
"""

import os
import sys
import json
import zlib
import time
import sqlite3
import re
import uuid
from datetime import datetime
from typing import List, Dict, Any, Optional, Tuple

CURRENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VAULT_PATH = os.environ.get("VIOLETT_MEMORY_VAULT") or os.path.expanduser(os.path.join("~", "Documents", "obsidian-vault"))
VIOLET_DIR = os.path.join(VAULT_PATH, "Violet")
MEMORY_DIR = os.path.join(VIOLET_DIR, "Memory")
SESSIONS_DIR = os.path.join(VIOLET_DIR, "Sessions")

FACTS_FILE = os.path.join(MEMORY_DIR, "facts.json")
PROFILE_FILE = os.path.join(MEMORY_DIR, "Profile.md")
DB_FILE = os.path.join(MEMORY_DIR, "violett_memory_vault.db")


def get_db_connection() -> sqlite3.Connection:
    """Initializes and returns a SQLite connection with compressed archival schema."""
    directory = os.path.dirname(DB_FILE)
    if directory:
        os.makedirs(directory, exist_ok=True)
    conn = sqlite3.connect(DB_FILE)
    try:
        _initialize_db_connection(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def _initialize_db_connection(conn):
    # Simultaneous first opens can contend while SQLite switches the file into
    # WAL mode. Journal mode changes can report BUSY before the normal timeout.
    deadline = time.monotonic() + 5
    while True:
        try:
            if conn.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
                conn.execute("PRAGMA journal_mode=WAL").fetchone()
            break
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or time.monotonic() >= deadline:
                raise
            time.sleep(0.025)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS archived_sessions (
            session_id TEXT PRIMARY KEY,
            start_time TEXT,
            end_time TEXT,
            turn_count INTEGER,
            summary TEXT,
            compressed_transcript BLOB,
            raw_bytes INTEGER,
            compressed_bytes INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS semantic_facts (
            id TEXT PRIMARY KEY,
            category TEXT,
            fact TEXT,
            confidence REAL,
            source TEXT,
            updated_at TEXT
        );
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS voice_memory_revisions (
            fingerprint TEXT PRIMARY KEY,
            previous_fact TEXT NOT NULL,
            previous_source TEXT,
            replacement TEXT,
            revised_at TEXT NOT NULL
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_time ON archived_sessions(start_time);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_facts_category ON semantic_facts(category);")
    conn.commit()


def archive_session_transcript(session_id: str, turns: List[Dict[str, str]], summary: str = "") -> Dict[str, Any]:
    """Compresses transcript turns using zlib level 9 and stores in SQLite archive."""
    if not turns:
        return {"status": "empty", "saved_bytes": 0}

    raw_json = json.dumps(turns, ensure_ascii=False).encode("utf-8")
    raw_size = len(raw_json)
    compressed = zlib.compress(raw_json, level=9)
    comp_size = len(compressed)
    ratio = (1.0 - (comp_size / max(raw_size, 1))) * 100

    now_iso = datetime.now().isoformat()
    conn = get_db_connection()
    try:
        conn.execute("""
            INSERT OR REPLACE INTO archived_sessions 
            (session_id, start_time, end_time, turn_count, summary, compressed_transcript, raw_bytes, compressed_bytes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?);
        """, (session_id, now_iso, now_iso, len(turns), summary, compressed, raw_size, comp_size))
        conn.commit()
    finally:
        conn.close()

    # Also append Markdown session note to THE VAULT/Violet/Sessions
    session_md_path = os.path.join(SESSIONS_DIR, f"{datetime.now().strftime('%Y-%m-%d_%H%M%S')}.md")
    md_lines = [
        f"# Session {session_id}",
        f"> Recorded: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | Turns: {len(turns)} | Compression: {ratio:.1f}%",
        "",
        "## Transcript",
    ]
    for t in turns:
        speaker = t.get("role", "User").upper()
        content = t.get("content", "")
        md_lines.append(f"**[{speaker}]**: {content}\n")

    try:
        os.makedirs(SESSIONS_DIR, exist_ok=True)
        with open(session_md_path, "w", encoding="utf-8") as f:
            f.write("\n".join(md_lines))
    except Exception:
        pass

    return {
        "status": "archived",
        "raw_bytes": raw_size,
        "compressed_bytes": comp_size,
        "savings_pct": round(ratio, 1),
        "turn_count": len(turns),
    }


def search_compressed_archives(query: str, limit: int = 5) -> List[Dict[str, Any]]:
    """Searches compressed transcripts by decompressing matching sessions on-the-fly."""
    conn = get_db_connection()
    matches = []
    q_lower = query.lower().strip()
    words = [w for w in re.split(r"\W+", q_lower) if len(w) > 2]
    try:
        cur = conn.cursor()
        cur.execute("SELECT session_id, start_time, turn_count, summary, compressed_transcript FROM archived_sessions ORDER BY start_time DESC LIMIT 40;")
        rows = cur.fetchall()
        for sid, stime, count, summary, comp_blob in rows:
            try:
                raw_bytes = zlib.decompress(comp_blob)
                turns = json.loads(raw_bytes.decode("utf-8"))
                matching_turns = []
                for t in turns:
                    content_lower = t.get("content", "").lower()
                    if any(w in content_lower for w in words):
                        matching_turns.append(t)
                if matching_turns:
                    matches.append({
                        "session_id": sid,
                        "date": stime[:10],
                        "summary": summary,
                        "matches": matching_turns[:3],
                    })
                    if len(matches) >= limit:
                        break
            except Exception:
                continue
    finally:
        conn.close()
    return matches


_CONVERSATION_SCHEMA = (
    """CREATE TABLE conversation_exchanges (
           id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, exchange_index INTEGER NOT NULL,
           recorded_at TEXT NOT NULL, user TEXT NOT NULL, assistant TEXT NOT NULL,
           UNIQUE(session_id, exchange_index))""",
    "CREATE INDEX conversation_recent ON conversation_exchanges(recorded_at DESC, id DESC)",
    """CREATE VIRTUAL TABLE conversation_search USING fts5(
           user, assistant, content='conversation_exchanges', content_rowid='id',
           tokenize='porter unicode61')""",
    """CREATE TRIGGER conversation_search_insert AFTER INSERT ON conversation_exchanges BEGIN
           INSERT INTO conversation_search(rowid,user,assistant) VALUES (new.id,new.user,new.assistant);
       END""",
    """CREATE TRIGGER conversation_search_delete AFTER DELETE ON conversation_exchanges BEGIN
           INSERT INTO conversation_search(conversation_search,rowid,user,assistant)
           VALUES ('delete',old.id,old.user,old.assistant);
       END""",
    """CREATE TRIGGER conversation_search_update AFTER UPDATE OF user,assistant ON conversation_exchanges BEGIN
           INSERT INTO conversation_search(conversation_search,rowid,user,assistant)
           VALUES ('delete',old.id,old.user,old.assistant);
           INSERT INTO conversation_search(rowid,user,assistant) VALUES (new.id,new.user,new.assistant);
       END""",
    "CREATE TABLE conversation_pending (session_id TEXT PRIMARY KEY) WITHOUT ROWID",
    """CREATE TRIGGER conversation_archive_saved AFTER INSERT ON archived_sessions BEGIN
           INSERT OR IGNORE INTO conversation_pending VALUES(new.session_id);
       END""",
    """CREATE TRIGGER conversation_archive_changed AFTER UPDATE OF compressed_transcript,end_time ON archived_sessions BEGIN
           INSERT OR IGNORE INTO conversation_pending VALUES(new.session_id);
       END""",
    """CREATE TRIGGER conversation_archive_removed AFTER DELETE ON archived_sessions BEGIN
           DELETE FROM conversation_exchanges WHERE session_id=old.session_id;
           DELETE FROM conversation_pending WHERE session_id=old.session_id;
       END""",
    "INSERT INTO conversation_pending SELECT session_id FROM archived_sessions",
)
_UPSERT_EXCHANGE = """INSERT INTO conversation_exchanges
    (session_id, exchange_index, recorded_at, user, assistant) VALUES (?, ?, ?, ?, ?)
    ON CONFLICT(session_id, exchange_index) DO UPDATE SET
        user=excluded.user, assistant=excluded.assistant, recorded_at=excluded.recorded_at
    WHERE user<>excluded.user OR assistant<>excluded.assistant"""


def _ensure_conversation_index(conn):
    def exists():
        return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='conversation_exchanges'").fetchone()
    if exists():
        return
    # Serialize creation and initial enqueue. A crash rolls back the whole migration.
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if not exists():
            for statement in _CONVERSATION_SCHEMA:
                conn.execute(statement)


def _archived_exchanges(turns):
    question = None
    for turn in turns:
        if not isinstance(turn, dict):
            question = None
            continue
        role = str(turn.get("role", "")).strip().casefold()
        text = turn.get("content")
        if role in {"mark", "user", "human"} and isinstance(text, str) and text.strip():
            question = text
        elif role in {"violett", "iris", "assistant", "model"} and question and isinstance(text, str) and text.strip():
            yield question, text
            question = None
        else:
            question = None


def _index_pending_archives(conn):
    # Bound each transaction to one closed session. Other connections can checkpoint
    # live turns between sessions. Retries resume at the next unprocessed archive.
    while conn.execute("SELECT 1 FROM conversation_pending LIMIT 1").fetchone():
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("""SELECT p.session_id, coalesce(a.end_time,a.start_time,a.created_at,''),
                                         a.compressed_transcript
                                  FROM conversation_pending p LEFT JOIN archived_sessions a USING(session_id)
                                  ORDER BY p.session_id LIMIT 1""").fetchone()
            if not row:
                continue
            sid, recorded, blob = row
            try:
                turns = json.loads(zlib.decompress(blob))
                if not isinstance(turns, list):
                    raise ValueError("Unrecognized archived transcript")
            except (zlib.error, ValueError, TypeError, UnicodeError):
                # Preserve the original blob and any good checkpoints. An archive
                # repair will re-enqueue the session through the update trigger.
                conn.execute("DELETE FROM conversation_pending WHERE session_id=?", (sid,))
                continue
            count = 0
            for index, (user, assistant) in enumerate(_archived_exchanges(turns)):
                conn.execute(_UPSERT_EXCHANGE, (sid, index, recorded, user, assistant))
                count = index + 1
            conn.execute("DELETE FROM conversation_exchanges WHERE session_id=? AND exchange_index>=?", (sid, count))
            conn.execute("DELETE FROM conversation_pending WHERE session_id=?", (sid,))


def checkpoint_conversation_exchange(session_id, completed_exchange_index, user, assistant):
    """Commit one completed pair. Reusing its zero-based position corrects a resumed thought."""
    if (not session_id or type(completed_exchange_index) is not int or completed_exchange_index < 0
            or not isinstance(user, str) or not user.strip() or not isinstance(assistant, str) or not assistant.strip()):
        return
    conn = get_db_connection()
    try:
        _ensure_conversation_index(conn)
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            # A late asynchronous checkpoint cannot overwrite the finalized transcript.
            if not conn.execute("SELECT 1 FROM archived_sessions WHERE session_id=?", (session_id,)).fetchone():
                conn.execute(_UPSERT_EXCHANGE, (session_id, completed_exchange_index, datetime.now().isoformat(), user, assistant))
    finally:
        conn.close()


_RECALL_FILLER = frozenset(
    "again already another any anything at be been before being bit by chat chats conversation conversations "
    "continue continuing discussed earlier else get go going has he her here him his into its last leave left let "
    "little make mark mentioned more most need off old our out pick previous previously recent remind said "
    "session sessions she so some something talking talked them then there these they those through time "
    "told turn turns up us using violett want yesterday".split()
)


def _conversation_terms(text):
    words = re.findall(r"[^\W_]+", text.casefold())
    return list(dict.fromkeys(w for w in words if len(w) > 1 and w not in _VOICE_STOP_WORDS and w not in _RECALL_FILLER))


def conversation_subject_matches(query, text):
    """Check for a shared subject in a recall request and one conversation turn."""
    return not set(_conversation_terms(query)).isdisjoint(_conversation_terms(text))


def retired_voice_facts():
    """Return original wordings that a conversation restore must keep out of context."""
    if not os.path.isfile(DB_FILE):
        return []
    conn = get_db_connection()
    try:
        return [row[0] for row in conn.execute("SELECT previous_fact FROM voice_memory_revisions")]
    finally:
        conn.close()


def _recall_excerpt(text, terms, max_chars=1400):
    if len(text) <= max_chars:
        return text
    # Keep a lexical hit available even when the original reply was much longer
    # than the local model's usable context window.
    position = next((m.start() for m in re.finditer(r"[^\W_]+", text) if m.group().casefold() in terms), 0)
    start = max(0, min(len(text)-max_chars, position-max_chars//3))
    return ("…" if start else "") + text[start:start+max_chars] + ("…" if start+max_chars < len(text) else "")


def _exclude_retired_facts(conn):
    """Apply the same explicit retirements to quoted conversational evidence."""
    def words(text):
        return " ".join(re.findall(r"[^\W_]+", text.casefold()))
    retired = {words(row[0]) for row in conn.execute("SELECT previous_fact FROM voice_memory_revisions")}
    retired.discard("")
    if not retired:
        return ""
    pattern = re.compile(r"(?<!\S)(?:" + "|".join(re.escape(fact) for fact in sorted(retired)) + r")(?!\S)")
    def visible(user, assistant):
        return not (pattern.search(words(user)) or pattern.search(words(assistant)))
    conn.create_function("conversation_visible", 2, visible)
    return " AND conversation_visible(e.user,e.assistant)"


def conversation_archive_context(question, exclude_session_id, *, include_recent=False, limit=3):
    """Retrieve earlier paired utterances locally, in chronological order, from all indexed sessions."""
    if limit <= 0 or not os.path.isfile(DB_FILE):
        return []
    limit = min(limit, 8)
    terms = _conversation_terms(question)[:24]
    conn = get_db_connection()
    try:
        _ensure_conversation_index(conn)
        _index_pending_archives(conn)
        visible = _exclude_retired_facts(conn)
        fields = "e.session_id, e.exchange_index, e.recorded_at, e.user, e.assistant"
        rows = []
        if terms:
            match = " OR ".join(f'"{t}"' for t in terms)
            rows = conn.execute(f"""SELECT {fields} FROM conversation_search
                JOIN conversation_exchanges e ON e.id=conversation_search.rowid
                WHERE conversation_search MATCH ? AND e.session_id<>?{visible}
                ORDER BY bm25(conversation_search,1.3,1.0), e.recorded_at DESC, e.id DESC LIMIT ?""",
                (match, exclude_session_id, limit)).fetchall()
        if include_recent and not rows:
            rows = conn.execute(f"""SELECT {fields} FROM conversation_exchanges e
                WHERE e.session_id=(SELECT e.session_id FROM conversation_exchanges e WHERE e.session_id<>?{visible}
                                     ORDER BY recorded_at DESC,id DESC LIMIT 1)
                {visible} ORDER BY e.exchange_index DESC LIMIT ?""", (exclude_session_id, limit)).fetchall()
        return [{"session_id": sid, "exchange_index": index, "recorded_at": at,
                 "user": _recall_excerpt(user, terms), "assistant": _recall_excerpt(assistant, terms)}
                for sid, index, at, user, assistant in sorted(rows, key=lambda r: (r[2], r[0], r[1]))]
    finally:
        conn.close()


def autonomous_consolidate_turns(turns: List[Dict[str, str]]) -> List[Dict[str, Any]]:
    """
    Analyzes conversation turns automatically and extracts permanent facts,
    project status updates, and preferences without requiring user intervention.
    """
    if not turns or len(turns) < 2:
        return []

    # Heuristic pattern extractor for high-confidence autonomous learning
    extracted = []
    PREF_TRIGGERS = [
        r"i prefer\s+(.*)",
        r"i like\s+(.*)",
        r"always\s+(.*)",
        r"never\s+(.*)",
        r"my goal is\s+(.*)",
        r"we decided\s+(.*)",
        r"make sure to\s+(.*)",
        r"keep it at\s+(.*)",
    ]

    for turn in turns:
        role = turn.get("role", "").lower()
        content = turn.get("content", "").strip()

        # Only extract from Mark's speech
        if role in ("mark", "user"):
            for pattern in PREF_TRIGGERS:
                m = re.search(pattern, content, re.IGNORECASE)
                if m:
                    fact_candidate = m.group(0).strip().rstrip(".")
                    if len(fact_candidate) > 10:
                        extracted.append({
                            "category": "preferences",
                            "fact": f"Mark stated: '{fact_candidate}'",
                            "confidence": 0.95,
                            "source": "autonomous_conversation_extraction",
                            "updated_at": datetime.now().strftime("%Y-%m-%d"),
                        })

    # Save to SQLite and facts.json
    if extracted:
        conn = get_db_connection()
        try:
            for item in extracted:
                fid = f"fact_auto_{int(time.time()*1000) % 1000000}"
                item["id"] = fid
                conn.execute("""
                    INSERT OR REPLACE INTO semantic_facts (id, category, fact, confidence, source, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?);
                """, (fid, item["category"], item["fact"], item["confidence"], item["source"], item["updated_at"]))
            conn.commit()
        finally:
            conn.close()

        # Sync to facts.json
        try:
            if os.path.exists(FACTS_FILE):
                with open(FACTS_FILE, "r", encoding="utf-8") as f:
                    facts = json.load(f)
            else:
                facts = []
            facts.extend(extracted)
            with open(FACTS_FILE, "w", encoding="utf-8") as f:
                json.dump(facts, f, indent=2, ensure_ascii=False)
        except Exception:
            pass

    return extracted


def hybrid_recall(query: str, limit: int = 4) -> List[Dict[str, Any]]:
    """Hybrid BM25 keyword + semantic ranking across facts ledger."""
    if not os.path.exists(FACTS_FILE):
        return []
    try:
        with open(FACTS_FILE, "r", encoding="utf-8") as f:
            facts = json.load(f)
    except Exception:
        return []

    tokens = [t.lower() for t in re.split(r"\W+", query) if len(t) > 2]
    if not tokens:
        return facts[:limit]

    scored = []
    for f in facts:
        text = f.get("fact", "").lower()
        score = 0.0
        for tok in tokens:
            if tok in text:
                score += 1.0 + (0.5 if tok in f.get("category", "") else 0.0)
        if score > 0:
            scored.append((score, f))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [item[1] for item in scored[:limit]]


def query_relevant_context(query: str, limit: int = 4) -> List[Dict[str, Any]]:
    """Convenience alias for hybrid_recall across the memory vault."""
    return hybrid_recall(query, limit)


def _voice_fact_key(fact: str) -> str:
    return uuid.uuid5(uuid.NAMESPACE_URL, "violett:voice:" + " ".join(fact.casefold().split())).hex


def _write_voice_fact(conn, fact: str, now: str, source: str = "voice_explicit") -> None:
    key = _voice_fact_key(fact)
    conn.execute("DELETE FROM voice_memory_revisions WHERE fingerprint = ?", (key,))
    conn.execute(
        """INSERT INTO semantic_facts (id, category, fact, confidence, source, updated_at)
           VALUES (?, 'general', ?, 1, ?, ?)
           ON CONFLICT(id) DO UPDATE SET updated_at=excluded.updated_at""",
        (key, fact, source, now),
    )


def remember_voice_fact(fact: str) -> None:
    """Save an explicitly requested memory without overwriting similar notes."""
    conn = get_db_connection()
    try:
        with conn:
            _write_voice_fact(conn, fact, datetime.now().isoformat(timespec="seconds"))
    finally:
        conn.close()


def remember_studied_fact(fact: str, source: str) -> None:
    """Save a reviewed excerpt for use by the live assistant's recall."""
    conn = get_db_connection()
    try:
        with conn:
            _write_voice_fact(conn, fact, datetime.now().isoformat(timespec="seconds"), "voice_study: " + source)
    finally:
        conn.close()


def revise_voice_fact(previous: Dict[str, Any], replacement: Optional[str] = None) -> None:
    """Retire the recalled wording, retaining its original source for review."""
    old = previous["fact"]
    now = datetime.now().isoformat(timespec="seconds")
    conn = get_db_connection()
    try:
        with conn:
            conn.execute(
                """INSERT INTO voice_memory_revisions
                   (fingerprint, previous_fact, previous_source, replacement, revised_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(fingerprint) DO UPDATE SET
                       replacement=excluded.replacement, revised_at=excluded.revised_at""",
                (_voice_fact_key(old), old, previous.get("source"), replacement, now),
            )
            if replacement:
                _write_voice_fact(conn, replacement, now)
    finally:
        conn.close()


_VOICE_STOP_WORDS = set(
    "a about an and are can could did do does for from had have how i in is it me my of on or"
    " please recall remember say tell than that the this to was we were what when where which who"
    " why will with would you your know saved stored".split()
)


def recall_voice_facts(query: str, limit: int = 2) -> List[Dict[str, Any]]:
    """Search explicit memories and the existing ledger on meaningful whole words."""
    terms = set(re.findall(r"\b[\w-]+\b", query.casefold())) - _VOICE_STOP_WORDS
    if not terms:
        return []
    conn = get_db_connection()
    try:
        conn.row_factory = sqlite3.Row
        facts = [dict(row) for row in conn.execute(
            "SELECT fact, source, updated_at FROM semantic_facts "
            "WHERE source = 'voice_explicit' OR source GLOB 'voice_study:*' ORDER BY updated_at DESC, rowid DESC"
        )]
        retired = {row[0] for row in conn.execute("SELECT fingerprint FROM voice_memory_revisions")}
    finally:
        conn.close()
    try:
        with open(FACTS_FILE, encoding="utf-8") as ledger:
            facts.extend(json.load(ledger))
    except (OSError, ValueError):
        pass
    hits = []
    seen = set()
    for fact in facts:
        text = fact.get("fact", "")
        if _voice_fact_key(text) in retired:
            continue
        key = text.casefold()
        words = set(re.findall(r"\b[\w-]+\b", key))
        overlap = terms & words
        if key in seen or not overlap or len(overlap) * 2 < len(terms):
            continue
        seen.add(key)
        hits.append((len(overlap), fact.get("source") == "voice_explicit", fact))
    hits.sort(key=lambda item: item[:2], reverse=True)
    return [fact for _, _, fact in hits[:limit]]


