"""Inert answer plans for clients. This slice has no privileged UI actions."""

from dataclasses import dataclass
from typing import Literal

from .types import BrainResponse


@dataclass(frozen=True)
class DisplayPlan:
    text: str
    sources: tuple[str, ...]
    size: Literal["inline", "panel"] = "inline"
    component: Literal["Answer"] = "Answer"


def display(response: BrainResponse, suggestion: object = None) -> DisplayPlan:
    """Bind content and sources to the verified response, accepting only layout hints."""
    if isinstance(suggestion, dict) and suggestion == {"component": "Answer", "size": "panel"}:
        return DisplayPlan(response.text, response.sources, "panel")
    return DisplayPlan(response.text, response.sources)
