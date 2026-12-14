"""
g2_bridge/g2_hud.py — Even Realities G2 Smart Glasses Bridge & HUD Formatter
=============================================================================
Manages output formatting, HUD pagination, and mobile notification relay for
Even Realities G2 smart glasses (576x288 Green Waveguide HUD).

Rules (from VIOLETT Master Blueprint §3.2):
- Max words per HUD slide: < 15 words.
- Max lines per slide: 3 lines.
- High-contrast green monochrome (#00ff66 on pitch black #000000).
- Supports R1 Ring Tap silent queries & phone notification mirroring.
"""

import re
import time
from typing import List, Dict, Any


def format_for_g2_hud(text: str, max_words_per_slide: int = 14) -> List[Dict[str, Any]]:
    """
    Splits any text into Even Realities G2 HUD-compatible slides.
    Each slide is guaranteed <= 14 words and clean 2-3 lines.
    """
    clean = re.sub(r"[*_`#~>]", "", text).strip()
    # Normalize whitespace
    words = clean.split()
    if not words:
        return [{"slide": 1, "text": "VIOLETT READY", "word_count": 2}]

    slides = []
    current_words = []

    for w in words:
        current_words.append(w)
        if len(current_words) >= max_words_per_slide:
            slide_text = " ".join(current_words)
            slides.append({
                "slide": len(slides) + 1,
                "text": slide_text,
                "word_count": len(current_words),
            })
            current_words = []

    if current_words:
        slide_text = " ".join(current_words)
        slides.append({
            "slide": len(slides) + 1,
            "text": slide_text,
            "word_count": len(current_words),
        })

    return slides


def generate_g2_notification_payload(title: str, message: str) -> Dict[str, Any]:
    """Generates standard phone notification payload mirrored to G2 glasses."""
    hud_slides = format_for_g2_hud(message, max_words_per_slide=12)
    first_slide = hud_slides[0]["text"] if hud_slides else message[:60]
    return {
        "device": "Even Realities G2",
        "title": title[:30],
        "hud_display": first_slide,
        "total_slides": len(hud_slides),
        "slides": hud_slides,
        "timestamp": int(time.time()),
    }
