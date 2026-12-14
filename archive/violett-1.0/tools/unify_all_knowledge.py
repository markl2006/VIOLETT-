"""
unify_all_knowledge.py — Unifies IRIS, Violet (single-T), and VIOLETT into one Knowledge Base.
"""

import os
import sys
import json
import re
from datetime import datetime
from typing import Dict, Any, List

from violett.paths import iris_runtime_path
VAULT_PATH = os.environ.get("VIOLETT_MEMORY_VAULT") or os.path.expanduser(os.path.join("~", "Documents", "obsidian-vault"))
VIOLET_DIR = os.path.join(VAULT_PATH, "Violet")
MEMORY_DIR = os.path.join(VIOLET_DIR, "Memory")
os.makedirs(MEMORY_DIR, exist_ok=True)

FACTS_FILE = os.path.join(MEMORY_DIR, "facts.json")
PROFILE_FILE = os.path.join(MEMORY_DIR, "Profile.md")
PLAYBOOK_MD = os.path.join(VIOLET_DIR, "Playbook.md")
PREFERENCES_MD = os.path.join(VIOLET_DIR, "Preferences.md")


def load_json(filepath: str) -> Any:
    if os.path.exists(filepath):
        try:
            with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
                return json.load(f)
        except Exception as e:
            print(f"Error loading {filepath}: {e}")
    return None


def load_jsonl(filepath: str) -> List[Dict[str, Any]]:
    items = []
    if os.path.exists(filepath):
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        items.append(json.loads(line))
                    except Exception:
                        pass
    return items


def unify_knowledge():
    unified_facts: Dict[str, Dict[str, Any]] = {}

    # 1. Load existing facts from facts.json
    existing_facts = load_json(FACTS_FILE) or []
    for f in existing_facts:
        key = re.sub(r"[^\w\s]", "", f.get("fact", "").lower()).strip()[:80]
        if key:
            unified_facts[key] = f

    # 2. Ingest iris_playbook.json
    playbook_rules = load_json(iris_runtime_path("iris_playbook.json")) or []
    for rule in playbook_rules:
        if rule.get("status") == "live":
            lesson = rule.get("lesson", "").strip()
            key = re.sub(r"[^\w\s]", "", lesson.lower()).strip()[:80]
            if key and key not in unified_facts:
                unified_facts[key] = {
                    "id": f"fact_rule_{rule.get('id', 'p000')}",
                    "category": "playbook",
                    "fact": f"Rule: {lesson}",
                    "confidence": 1.0,
                    "source": f"Playbook ({rule.get('source', 'standing instruction')})",
                    "updated_at": rule.get("created", "2026-08-03")[:10],
                }

    # 3. Ingest iris_learning_log.jsonl
    learning_entries = load_jsonl(iris_runtime_path("iris_learning_log.jsonl"))
    for entry in learning_entries:
        if not entry.get("retired"):
            finding = entry.get("finding", "").strip()
            if len(finding) > 15:
                key = re.sub(r"[^\w\s]", "", finding.lower()).strip()[:80]
                if key and key not in unified_facts:
                    unified_facts[key] = {
                        "id": entry.get("id") or f"fact_learn_{len(unified_facts):03d}",
                        "category": entry.get("category", "general").lower(),
                        "fact": finding,
                        "confidence": 0.95 if entry.get("confidence") == "high" else 0.85,
                        "source": "iris_learning_log",
                        "updated_at": entry.get("timestamp", "2026-08-03")[:10],
                    }

    # 4. Ingest iris_corrections.jsonl
    corrections = load_jsonl(iris_runtime_path("iris_corrections.jsonl"))
    for corr in corrections:
        what = corr.get("what", "").strip()
        reason = corr.get("reason", "").strip()
        if len(what) > 20:
            fact_text = f"Correction: {what}"
            if reason:
                fact_text += f" (Context: {reason[:120]})"
            key = re.sub(r"[^\w\s]", "", what.lower()).strip()[:80]
            if key and key not in unified_facts:
                unified_facts[key] = {
                    "id": f"fact_corr_{len(unified_facts):03d}",
                    "category": corr.get("category", "corrections").lower(),
                    "fact": fact_text,
                    "confidence": 1.0,
                    "source": "iris_corrections",
                    "updated_at": corr.get("timestamp", "2026-08-03")[:10],
                }

    # 5. Ingest iris_memory.md
    legacy_mem_path = iris_runtime_path("iris_memory.md")
    if os.path.exists(legacy_mem_path):
        with open(legacy_mem_path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if line.startswith("-"):
                    match = re.match(r"^-\s*\[([\d-]+)\](?:\s*\((.*?)\))?\s*(.*)$", line)
                    if match:
                        date_str, source, text = match.groups()
                        key = re.sub(r"[^\w\s]", "", text.lower()).strip()[:80]
                        if key and key not in unified_facts:
                            unified_facts[key] = {
                                "id": f"fact_mem_{len(unified_facts):03d}",
                                "category": "general",
                                "fact": text,
                                "confidence": 0.90,
                                "source": source or "iris_memory.md",
                                "updated_at": date_str or "2026-08-03",
                            }

    # 6. Ensure Core Anchor Facts for VIOLETT Identity & Mark's profile
    core_anchors = [
        {
            "id": "fact_identity_001",
            "category": "system",
            "fact": "VIOLETT is Mark's dedicated, highly capable, and confident AI executive assistant operating across his RTX 5080 workstation, Mac, iPhone, and Even Realities G2 smart glasses.",
            "confidence": 1.0,
            "source": "VIOLETT System Anchor",
            "updated_at": "2026-11-17",
        },
        {
            "id": "fact_demeanor_002",
            "category": "system",
            "fact": "Demeanor & Tone: Articulate, clear, concise, confident, and sharp. Never uses pet names ('my dear', 'darling'). Speaks in outcomes and leads with the direct answer.",
            "confidence": 1.0,
            "source": "Playbook & Mark Directive",
            "updated_at": "2026-11-17",
        },
        {
            "id": "fact_voice_cadence_003",
            "category": "preferences",
            "fact": "Voice & Pace: Permanent voice is Lily (Cartesia / Local F5-TTS) with conversational speed locked at 1.75x (sharp executive briefing pace).",
            "confidence": 1.0,
            "source": "Mark Standing Directive (2026-11-17)",
            "updated_at": "2026-11-17",
        },
        {
            "id": "fact_g2_glasses_004",
            "category": "hardware",
            "fact": "Hardware: Mark owns Even Realities G2 smart glasses (576x288 green HUD waveguide, dual temple mic array, R1 ring). HUD displays must be concise (<15 words).",
            "confidence": 1.0,
            "source": "VIOLETT Master Blueprint & Mark Directive",
            "updated_at": "2026-11-17",
        },
        {
            "id": "fact_compute_routing_005",
            "category": "compute",
            "fact": "Compute Routing: Tier 1 is local RTX 5080 (sub-50ms conversational reflex / simple compute); Tier 2 pivots to Claude 3.5 / 5.5 for analytical reasoning and deep research; if GPU is offline, Claude defaults.",
            "confidence": 1.0,
            "source": "Mark Directive (2026-11-17)",
            "updated_at": "2026-11-17",
        },
    ]

    for anchor in core_anchors:
        key = re.sub(r"[^\w\s]", "", anchor["fact"].lower()).strip()[:80]
        unified_facts[key] = anchor

    all_facts_list = list(unified_facts.values())
    # Sort deterministically
    all_facts_list.sort(key=lambda x: (x.get("category", ""), x.get("id", "")))

    # Save to facts.json
    with open(FACTS_FILE, "w", encoding="utf-8") as f:
        json.dump(all_facts_list, f, indent=2, ensure_ascii=False)

    # Generate Profile.md
    md_lines = [
        "# Mark's Cognitive Profile (VIOLETT Unified Long-Term Memory Ledger)",
        f"> Unifies IRIS, Violet, and VIOLETT lineages. Last consolidated: {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        "",
        "| ID | Category | Fact | Confidence | Source |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ]
    for fact in all_facts_list:
        fid = fact.get("id", "")
        cat = fact.get("category", "general")
        text = fact.get("fact", "").replace("|", "\\|")
        conf = f"{int(fact.get('confidence', 1.0) * 100)}%"
        src = fact.get("source", "conversation")
        md_lines.append(f"| `{fid}` | **{cat}** | {text} | {conf} | {src} |")

    with open(PROFILE_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(md_lines) + "\n")

    print(f"Successfully unified {len(all_facts_list)} cognitive facts into {FACTS_FILE} and {PROFILE_FILE}!")


if __name__ == "__main__":
    unify_knowledge()
