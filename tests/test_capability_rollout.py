from dataclasses import replace

import pytest

from tools import conversation_rollout as rollout


def test_capability_rollback_preserves_active_conversation_implementation(tmp_path):
    release = rollout.CAPABILITY
    assert release.parent_stage == "conversation-20261119-live-v1"
    base = {n: ("memory-enabled build " + n).encode() for n in rollout.CONVERSATION.runtime}
    base["violett/reply_policy.py"] = b"old policy"
    candidate = {n: ("grounded " + n).encode() for n in release.runtime}
    for name, data in base.items():
        rollout.write(tmp_path/name, data)
    rollout.switch(tmp_path, base, candidate, candidate, release.runtime)
    assert all((tmp_path/n).read_bytes() == data for n, data in candidate.items())
    rollout.switch(tmp_path, base, candidate, base, release.runtime)
    assert all((tmp_path/n).read_bytes() == data for n, data in base.items())


def test_parent_source_and_both_receipts_must_agree(tmp_path, monkeypatch):
    stage = tmp_path/"parent"
    body = b"fictional archived conversation implementation"
    name = "memory/unified_memory.py"
    manifest = {name: rollout.sha(body)}
    pin = rollout.sha(rollout.encoded(manifest))
    release = replace(rollout.CAPABILITY, pin=pin)
    monkeypatch.setattr(rollout, "stage_path", lambda name: stage)
    for path, data in [
        (name, body),
        ("conversation-manifest.json", rollout.encoded(manifest)),
        ("conversation-tested.json", rollout.encoded({"candidate":pin})),
        ("conversation-activation.json", rollout.encoded({"candidate":pin,"state":"active"})),
    ]:
        rollout.write(stage/path, data)
    assert rollout.release_baseline(tmp_path, release) == {name:body}
    rollout.write(stage/name, b"damaged backup")
    with pytest.raises(ValueError, match="recovery check"):
        rollout.release_baseline(tmp_path, release)
    rollout.write(stage/"conversation-activation.json", rollout.encoded({"candidate":pin, "state":"restored"}))
    with pytest.raises(ValueError, match="receipts"):
        rollout.release_baseline(tmp_path, release)
