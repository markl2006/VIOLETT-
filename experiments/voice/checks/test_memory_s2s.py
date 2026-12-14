"""
test_memory_s2s.py — Unit tests for VIOLETT Cognitive Memory & S2S Native Engine
"""

import os
import sys
import pytest

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from violett import memory_engine
from violett import s2s_engine


def test_memory_engine_seed_facts():
    facts = memory_engine.load_facts()
    assert len(facts) >= 10
    categories = {f["category"] for f in facts}
    assert "bio" in categories
    assert "research" in categories or "career" in categories
    assert "mentors" in categories or "academics" in categories


def test_memory_engine_recall_accuracy():
    jatin_results = memory_engine.recall_facts("Jatin")
    assert len(jatin_results) > 0
    assert any("Jatin" in f["fact"] for f in jatin_results)

    faber_results = memory_engine.recall_facts("Faber")
    assert len(faber_results) > 0
    assert any("Faber" in f["fact"] for f in faber_results)

    me72_results = memory_engine.recall_facts("ME72")
    assert len(me72_results) > 0
    assert any("ME72" in f["fact"] for f in me72_results)


def test_memory_engine_remember_and_deduplicate():
    test_fact = "Mark tested the new water-tight seal for the ME72 amphibious chassis."
    res1 = memory_engine.remember_fact(test_fact, category="robotics", source="test")
    assert res1["status"] in ("saved", "updated")

    res2 = memory_engine.remember_fact(test_fact, category="robotics", source="test")
    assert res2["status"] == "updated"


def test_s2s_engine_vault_resolver():
    w47_path = s2s_engine.resolve_vault_file("W47")
    assert w47_path is not None
    assert "W47.md" in w47_path

    w47_notes_path = s2s_engine.resolve_vault_file("W47 Notes")
    assert w47_notes_path is not None
    assert "W47.md" in w47_notes_path

    wikilink_path = s2s_engine.resolve_vault_file("[[W47]]")
    assert wikilink_path is not None
    assert "W47.md" in wikilink_path


def test_s2s_engine_voice_and_prompt():
    assert s2s_engine.DEFAULT_VOICE == "Leda"
    instruction = s2s_engine.build_system_instruction()
    assert "genuine personal warmth" in instruction
    assert "C-Sun" in instruction
    assert "Jay-thin" in instruction
    assert "Week 47" in instruction


def test_enhance_transcript_punctuation():
    assert s2s_engine.enhance_transcript_punctuation("can you read W47.") == "can you read W47?"
    assert s2s_engine.enhance_transcript_punctuation("who is alex example") == "who is alex example?"
    assert s2s_engine.enhance_transcript_punctuation("wow that was awesome.") == "wow that was awesome!"
    assert s2s_engine.enhance_transcript_punctuation("let us work on memory first.") == "let us work on memory first."


def test_unified_memory_rich_recall():
    alex = memory_engine.recall_facts("Alex")
    assert len(alex) > 0
    assert any("Alex" in f["fact"] for f in alex)

    bci = memory_engine.recall_facts("BCI headset")
    assert len(bci) > 0
    assert any("Cognitogram" in f["fact"] or "ultrasound" in f["fact"] for f in bci)

    goggins = memory_engine.recall_facts("Kobe Goggins")
    assert len(goggins) > 0
    assert any("Kobe" in f["fact"] for f in goggins)

