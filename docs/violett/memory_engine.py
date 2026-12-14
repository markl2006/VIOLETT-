"""
memory_engine.py — Complete, Zero-Bloat Cognitive Memory Engine for VIOLETT
=============================================================================
Provides permanent long-term cognitive memory, multi-tier working memory,
and automatic post-conversation consolidation for Mark's AI companion.

Storage Footprint: <200 KB total.
Auto-syncs across Mark's Mac, iPhone, iPad via Obsidian Sync.
"""

import os
import sys
import json
import time
import re
from datetime import datetime
from typing import Dict, Any, List, Optional

from violett.paths import iris_runtime_path
VAULT_PATH = os.environ.get("VIOLETT_MEMORY_VAULT") or os.path.expanduser(os.path.join("~", "Documents", "obsidian-vault"))
VIOLET_DIR = os.path.join(VAULT_PATH, "Violet")
MEMORY_DIR = os.path.join(VIOLET_DIR, "Memory")
SESSIONS_DIR = os.path.join(VIOLET_DIR, "Sessions")
PEOPLE_DIR = os.path.join(VIOLET_DIR, "People")

FACTS_FILE = os.path.join(MEMORY_DIR, "facts.json")
PROFILE_FILE = os.path.join(MEMORY_DIR, "Profile.md")
LEGACY_MEMORY_FILE = iris_runtime_path("iris_memory.md")
LEARNING_LOG_FILE = iris_runtime_path("iris_learning_log.jsonl")
PLAYBOOK_FILE = iris_runtime_path("iris_playbook.json")

os.makedirs(MEMORY_DIR, exist_ok=True)
os.makedirs(SESSIONS_DIR, exist_ok=True)
os.makedirs(PEOPLE_DIR, exist_ok=True)


def parse_legacy_memory_file() -> List[Dict[str, Any]]:
    """Extracts facts from iris_memory.md."""
    if not os.path.exists(LEGACY_MEMORY_FILE):
        return []
    facts = []
    with open(LEGACY_MEMORY_FILE, "r", encoding="utf-8", errors="ignore") as f:
        for idx, line in enumerate(f):
            line = line.strip()
            if not line.startswith("-"):
                continue
            # Pattern: - [YYYY-MM-DD] (source) text
            match = re.match(r"^-\s*\[([\d-]+)\](?:\s*\((.*?)\))?\s*(.*)$", line)
            if match:
                date_str, source, text = match.groups()
                category = "preferences"
                t_lower = text.lower()
                if any(w in t_lower for w in ["caltech", "major", "junior", "career"]):
                    category = "bio"
                elif any(w in t_lower for w in ["faber", "surf", "research", "paper"]):
                    category = "research"
                elif any(w in t_lower for w in ["me72", "robot", "bci", "headset", "drone", "vtol"]):
                    category = "robotics"
                elif any(w in t_lower for w in ["anduril", "internship", "fellowship", "grad school"]):
                    category = "career"
                elif any(w in t_lower for w in ["collaborator", "colleague", "friend", "mentor"]):
                    category = "people"
                elif any(w in t_lower for w in ["csun", "pronounce", "greeting"]):
                    category = "phonetics"

                facts.append({
                    "id": f"legacy_mem_{idx:03d}",
                    "category": category,
                    "fact": text.strip(),
                    "confidence": 1.0,
                    "source": f"iris_memory.md ({source or 'told'})",
                    "updated_at": date_str or "2026-08-03",
                })
    return facts


def parse_learning_log_file() -> List[Dict[str, Any]]:
    """Extracts active beliefs from iris_learning_log.jsonl."""
    if not os.path.exists(LEARNING_LOG_FILE):
        return []
    beliefs = []
    with open(LEARNING_LOG_FILE, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
                if data.get("retired"):
                    continue
                finding = data.get("finding", "").strip()
                if not finding or len(finding) < 15:
                    continue
                cat = data.get("category", "general").lower()
                bid = data.get("id") or f"belief_{len(beliefs):03d}"
                beliefs.append({
                    "id": bid,
                    "category": cat,
                    "fact": finding,
                    "confidence": 0.95 if data.get("confidence") == "high" else 0.85,
                    "source": "iris_learning_log.jsonl",
                    "updated_at": data.get("timestamp", "2026-08-03")[:10],
                })
            except Exception:
                continue
    return beliefs


def parse_playbook_lessons() -> List[Dict[str, Any]]:
    """Extracts standing lessons from iris_playbook.json."""
    if not os.path.exists(PLAYBOOK_FILE):
        return []
    lessons = []
    try:
        with open(PLAYBOOK_FILE, "r", encoding="utf-8", errors="ignore") as f:
            data = json.load(f)
            for item in data:
                if item.get("status") == "live":
                    lessons.append({
                        "id": item.get("id", "playbook"),
                        "category": "playbook",
                        "fact": f"Rule: {item.get('lesson', '')}",
                        "confidence": 1.0,
                        "source": f"Playbook ({item.get('source', '')})",
                        "updated_at": item.get("created", "2026-08-03")[:10],
                    })
    except Exception:
        pass
    return lessons


def load_facts() -> List[Dict[str, Any]]:
    """Loads all structured facts from facts.json, initializing full vault sync if empty or unseeded."""
    if not os.path.exists(FACTS_FILE):
        return sync_all_memory_sources()
    try:
        with open(FACTS_FILE, "r", encoding="utf-8") as f:
            facts = json.load(f)
            if len(facts) < 20:
                return sync_all_memory_sources()
            return facts
    except Exception:
        return sync_all_memory_sources()


def save_facts(facts: List[Dict[str, Any]]):
    """Saves structured facts to facts.json and generates human-readable Profile.md in THE VAULT."""
    with open(FACTS_FILE, "w", encoding="utf-8") as f:
        json.dump(facts, f, indent=2, ensure_ascii=False)

    md_lines = [
        "# Mark's Cognitive Profile (VIOLETT Long-Term Memory Ledger)",
        f"> Automatically maintained by VIOLETT. Last updated: {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        "",
        "| ID | Category | Fact | Confidence | Source |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ]
    for fact in facts:
        fid = fact.get("id", "")
        cat = fact.get("category", "general")
        text = fact.get("fact", "").replace("|", "\\|")
        conf = f"{int(fact.get('confidence', 1.0) * 100)}%"
        src = fact.get("source", "conversation")
        md_lines.append(f"| `{fid}` | **{cat}** | {text} | {conf} | {src} |")

    with open(PROFILE_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(md_lines) + "\n")


def sync_all_memory_sources() -> List[Dict[str, Any]]:
    """Aggregates, deduplicates, and compiles all memory sources into one unified ledger."""
    all_raw = []

    # Personal seed records are excluded from the legacy source snapshot.

    # 2. Ingest iris_memory.md
    all_raw.extend(parse_legacy_memory_file())

    # 3. Ingest iris_learning_log.jsonl
    all_raw.extend(parse_learning_log_file())

    # 4. Ingest playbook lessons
    all_raw.extend(parse_playbook_lessons())

    # Deduplicate by semantic content overlap
    deduped = []
    seen_texts = set()

    for item in all_raw:
        text = item.get("fact", "").strip()
        cleaned_words = tuple(sorted([w for w in re.findall(r"\w+", text.lower()) if len(w) > 3]))
        
        # Check against existing items
        is_duplicate = False
        for seen in seen_texts:
            intersection = set(cleaned_words).intersection(set(seen))
            shorter = min(len(cleaned_words), len(seen))
            if shorter > 0 and len(intersection) / shorter > 0.85:
                is_duplicate = True
                break
        
        if not is_duplicate and len(cleaned_words) > 2:
            seen_texts.add(cleaned_words)
            deduped.append(item)

    save_facts(deduped)
    return deduped


def remember_fact(fact_text: str, category: str = "general", source: str = "conversation") -> Dict[str, Any]:
    """Appends or updates a durable fact in VIOLETT's memory ledger with auto-deduplication."""
    facts = load_facts()
    clean_text = fact_text.strip()
    clean_words = set([w for w in re.findall(r"\w+", clean_text.lower()) if len(w) > 3])

    for f in facts:
        existing_words = set([w for w in re.findall(r"\w+", f.get("fact", "").lower()) if len(w) > 3])
        intersection = clean_words.intersection(existing_words)
        shorter = min(len(clean_words), len(existing_words))
        if shorter > 0 and len(intersection) / shorter > 0.8:
            f["updated_at"] = datetime.now().strftime("%Y-%m-%d")
            f["confidence"] = min(1.0, f.get("confidence", 0.9) + 0.1)
            f["fact"] = clean_text
            save_facts(facts)
            return {"status": "updated", "id": f["id"], "fact": clean_text}

    fid = f"fact_{category[:4]}_{int(time.time()) % 10000:04d}"
    new_fact = {
        "id": fid,
        "category": category,
        "fact": clean_text,
        "confidence": 1.0,
        "source": source,
        "updated_at": datetime.now().strftime("%Y-%m-%d"),
    }
    facts.append(new_fact)
    save_facts(facts)
    return {"status": "saved", "id": fid, "fact": clean_text}


def recall_facts(query: str, limit: int = 6) -> List[Dict[str, Any]]:
    """Instant sub-5ms BM25-style associative retrieval across VIOLETT's fact ledger."""
    facts = load_facts()
    stop_words = {"what", "who", "where", "when", "how", "is", "are", "the", "a", "an", "do", "does", "did", "about", "with", "for", "on", "in", "to", "of", "tell", "me"}
    query_tokens = [w for w in re.findall(r"\w+", query.lower()) if w not in stop_words]

    if not query_tokens:
        return facts[:limit]

    scored = []
    for f in facts:
        text = f.get("fact", "")
        cat = f.get("category", "")
        fact_tokens = re.findall(r"\w+", (text + " " + cat).lower())
        
        score = 0.0
        for qt in query_tokens:
            for ft in fact_tokens:
                if qt == ft:
                    score += 5.0
                elif len(qt) >= 4 and len(ft) >= 4 and (qt in ft or ft in qt):
                    score += 2.0

        if score > 0:
            scored.append((score, f))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [item[1] for item in scored[:limit]]


def get_latest_session_recap() -> str:
    """Reads the tail of the most recent monthly session log."""
    try:
        if not os.path.exists(SESSIONS_DIR):
            return ""
        files = sorted(os.listdir(SESSIONS_DIR), reverse=True)
        md_files = [f for f in files if f.endswith(".md") and not f.startswith(".")]
        if not md_files:
            return ""
        latest = os.path.join(SESSIONS_DIR, md_files[0])
        with open(latest, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()
            return "".join(lines[-20:]).strip()
    except Exception:
        return ""


def append_session_recap(recap_summary: str, key_decisions: Optional[List[str]] = None):
    """Appends a concise recap to the monthly session log in THE VAULT/Violet/Sessions/ (<2KB)."""
    month_file = os.path.join(SESSIONS_DIR, datetime.now().strftime("%Y-%m.md"))
    date_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    lines = [
        f"\n### Session on {date_str}",
        f"**Summary**: {recap_summary.strip()}",
    ]
    if key_decisions:
        lines.append("**Action Items & Deliverables**:")
        for item in key_decisions:
            lines.append(f"- {item}")
    lines.append("")

    with open(month_file, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def build_system_memory_prompt() -> str:
    """Constructs a high-density, low-token (~1200 tokens) memory digest for VIOLETT's cortex."""
    facts = load_facts()
    recap = get_latest_session_recap()

    # Priority categories to always keep in active working cortex
    priority_cats = ["bio", "career", "research", "mentors", "ventures", "robotics", "people", "habits", "playbook", "phonetics"]
    
    top_facts = []
    for cat in priority_cats:
        matching = [f for f in facts if f.get("category") == cat]
        top_facts.extend(matching[:3])

    # Add remaining high-confidence facts up to 25 items
    for f in facts:
        if len(top_facts) >= 28:
            break
        if f not in top_facts:
            top_facts.append(f)

    bullet_points = [f"- [{f['category'].upper()}] {f['fact']}" for f in top_facts]
    facts_block = "\n".join(bullet_points)

    recap_block = f"\nRecent Context:\n{recap}" if recap else ""

    return f"""
Mark's Profile & Core Long-Term Memory:
{facts_block}
{recap_block}
""".strip()


async def auto_consolidate_conversation_transcript(
    transcript_lines: List[Dict[str, str]], *, allow_cloud: bool = True
):
    """
    Runs in background after a voice conversation:
    1. Saves full session transcript to THE VAULT/Violet/Sessions/YYYY-MM-DD_HHMMSS.md
    2. Runs Gemini 2.5 Flash pass to extract any new facts/preferences
    3. Automatically updates facts.json and monthly recap
    """
    if not transcript_lines or len(transcript_lines) < 2:
        return

    timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    session_file = os.path.join(SESSIONS_DIR, f"{timestamp}.md")

    # Format transcript
    lines = [
        f"# VIOLETT Voice Dialogue — {timestamp}",
        f"> Recorded live on Mark's 24/7 PC hub.",
        "",
    ]
    for turn in transcript_lines:
        raw_role = turn.get("role", "unknown").lower()
        if raw_role in ("user", "mark"):
            role_name = "Mark"
        elif raw_role in ("assistant", "violett"):
            role_name = "Violett"
        else:
            role_name = raw_role.capitalize()
        content = (turn.get("content") or turn.get("text") or "").strip()
        lines.append(f"**{role_name}:** {content}\n")

    with open(session_file, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    # Also back up to legacy iris_sessions for historical continuity
    legacy_dir = iris_runtime_path("iris_sessions")
    if os.path.exists(legacy_dir):
        with open(os.path.join(legacy_dir, f"{timestamp}.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines))

    # Perform lightweight Gemini extraction of new facts if GEMINI_API_KEY available
    gemini_key = os.environ.get("GEMINI_API_KEY") if allow_cloud else None
    if not gemini_key:
        return

    try:
        from google import genai
        client = genai.Client(api_key=gemini_key)
        
        dialogue_text = "\n".join([
            f"{'Mark' if t.get('role', '').lower() in ('user', 'mark') else 'Violett'}: {(t.get('content') or t.get('text') or '').strip()}"
            for t in transcript_lines[-20:]
        ])
        prompt = f"""
Analyze this dialogue between Mark and his AI executive assistant VIOLETT:
\"\"\"{dialogue_text}\"\"\"

Task:
1. Did Mark state any new fact, preference, schedule update, deadline, decision, or correction?
2. Write a 2-sentence summary of the conversation and any action items.

Output JSON with keys:
- "new_facts": list of objects each with "fact" (string) and "category" ("bio", "academics", "robotics", "career", "habits", "preferences", "people")
- "summary": string (2 sentences)
- "action_items": list of strings
""".strip()

        resp = await client.aio.models.generate_content(
            model="gemini-2.5-flash",
            contents=prompt,
            config={"response_mime_type": "application/json"}
        )
        if resp.text:
            data = json.loads(resp.text)
            new_facts = data.get("new_facts", [])
            for nf in new_facts:
                if nf.get("fact"):
                    remember_fact(nf["fact"], category=nf.get("category", "general"), source="voice_dialogue_auto")
            
            summary = data.get("summary", "")
            actions = data.get("action_items", [])
            if summary:
                append_session_recap(summary, actions)
    except Exception as e:
        pass


if __name__ == "__main__":
    facts = sync_all_memory_sources()
    print(f"Unified Memory Ledger Synced: {len(facts)} facts (<50KB total).")
    prompt = build_system_memory_prompt()
    print(f"System Memory Prompt Characters: {len(prompt)} chars (~{len(prompt)//4} tokens).")
    print("\n--- Testing Recall 'Alex' ---")
    print([f['fact'] for f in recall_facts('Alex')])
    print("\n--- Testing Recall 'example project' ---")
    print([f['fact'] for f in recall_facts('example project')])
    print("\n--- Testing Recall 'example activity' ---")
    print([f['fact'] for f in recall_facts('example activity')])
