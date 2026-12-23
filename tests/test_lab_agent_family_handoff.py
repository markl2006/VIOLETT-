"""Exercise Windows manager handoffs without an installed agent or a network."""

import sys
from contextlib import redirect_stdout
from dataclasses import replace
from io import BytesIO, StringIO
from threading import RLock
from types import SimpleNamespace
from unittest.mock import patch

from test_lab_agent import CONFIG, SERVICE

with patch.object(sys, "path", [str(SERVICE), *sys.path]):
    import manager
    from lab_agent.contracts import FAMILIES, MODELS, decode
    from lab_agent.development import managed_loop

FAMILY_PINS = {
    family: {"tag": family.ljust(128, "x"), "digest": str(i) * 64}
    for i, family in enumerate(FAMILIES)
}
APPROVED = replace(
    CONFIG,
    model=max(MODELS, key=len),
    candidate_model="v" * 128,
    candidate_digest="f" * 64,
    candidate_models_by_family=FAMILY_PINS,
)


def handoff(config):
    agent = SimpleNamespace(config=config, owner="7" * 32, lock=RLock())
    server = SimpleNamespace(agent=agent, serve_forever=lambda: None, shutdown=lambda: None)
    with (
        patch.object(sys, "stdin", SimpleNamespace(buffer=BytesIO())),
        redirect_stdout(StringIO(newline="\r\n")) as out,
    ):
        managed_loop(server, {**manager.WIRE, "attempt": None})
    pipe = BytesIO(out.getvalue().encode())
    frame = pipe.readline(512)
    assert frame.endswith(b"\r\n") and not pipe.read()
    return manager.agent_identity(decode(frame), config.commit)


def test_bounded_handoff_binds_long_candidate_and_all_family_approvals():
    identity = handoff(APPROVED)
    assert identity["candidate_digest"] == APPROVED.candidate_digest
    assert "candidate_models_by_family" not in identity
    reordered = dict(reversed(FAMILY_PINS.items()))
    updated = replace(APPROVED, commit="b" * 40, candidate_models_by_family=reordered)
    assert handoff(updated) == identity
    assert handoff(replace(APPROVED, candidate_model="v" * 127 + "w")) != identity
    assert handoff(replace(APPROVED, candidate_digest="c" * 64)) != identity
    for family, entry in FAMILY_PINS.items():
        for change in ({"tag": entry["tag"][:-1] + "y"}, {"digest": "e" * 64}):
            pins = FAMILY_PINS | {family: entry | change}
            assert handoff(replace(APPROVED, candidate_models_by_family=pins)) != identity


def test_handoff_preserves_legacy_candidate_and_optional_family_map():
    legacy = replace(APPROVED, candidate_models_by_family=None)
    assert handoff(legacy) == {
        **manager.WIRE,
        "owner": "7" * 32,
        "model": legacy.model,
        "digest": legacy.digest,
        "candidate_model": legacy.candidate_model,
        "candidate_digest": legacy.candidate_digest,
    }
    short = replace(APPROVED, candidate_model="violett-adapter-8:latest")
    assert handoff(short) != handoff(replace(short, candidate_models_by_family=None))
    family_only = replace(CONFIG, candidate_models_by_family=FAMILY_PINS)
    assert handoff(family_only) != handoff(CONFIG)
