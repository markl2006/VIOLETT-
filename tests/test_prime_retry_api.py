"""Tests retry admission and cancellation with a deterministic runtime fixture."""

import asyncio
import json
from uuid import uuid4

import httpx

from violett.prime_app import create_app
from violett.prime_runtime import LiveTurn


ORIGIN = "http://127.0.0.1:8765"


def stream_events(response):
    return {
        event.removeprefix("event: "): json.loads(payload.removeprefix("data: "))
        for event, payload in (frame.splitlines() for frame in response.text.strip().split("\n\n"))
    }


def test_retry_reuses_durable_messages_and_rejects_stale_cancel(tmp_path, monkeypatch):
    app = create_app(port=8765, state_dir=tmp_path)
    runtime = app.state.prime
    history = runtime.history
    history.initialize()
    runtime.ready["inference_ready"] = True
    conversation = history.create()["id"]
    request_id, earlier_id = str(uuid4()), str(uuid4())
    for identity in (earlier_id, request_id):
        history.begin(conversation, identity, "Test prompt")
        history.finish(conversation, identity, "failed", "Partial output", private=False)
    original = history.turn(conversation, request_id)
    routes = f"/api/prime/conversations/{conversation}"
    payload = {"request_id": request_id, "text": original["user_text"]}

    async def exercise():
        accepted = asyncio.Event()
        deliver = asyncio.Event()
        admissions = []

        def fixture_accept(row, caller, allow_cloud):
            admissions.append(row["attempt"])
            assert not allow_cloud
            turn = LiveTurn(row, caller)
            turn.emit("accepted", turn.accepted())
            runtime.active[conversation] = turn

            async def finish():
                await asyncio.wait_for(deliver.wait(), timeout=3)
                reply = "Retry response"
                history.finish(conversation, request_id, "complete", reply, private=False, attempt=row["attempt"])
                turn.emit("delta", {"text": reply})
                turn.emit("done", {"status": "complete", "attempt": row["attempt"]})
                turn.finished = True
                runtime.active.pop(conversation)

            turn.task = asyncio.create_task(finish())
            accepted.set()
            return turn

        monkeypatch.setattr(runtime, "accept", fixture_accept)
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(transport=transport, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
            login = await client.post("/api/prime/local-session", json={"name": "Retry test"})
            assert login.status_code == 200
            detail = (await client.get(routes)).json()
            assert [message["retryable"] for message in detail["messages"] if message["role"] == "assistant"] == [False, True]
            rejected = await client.post(f"{routes}/stream", json={**payload, "request_id": earlier_id, "attempt": 2})
            assert rejected.status_code == 409
            replay = await client.post(f"{routes}/stream", json=payload)
            assert stream_events(replay)["done"] == {"status": "failed", "attempt": 1}
            rejected = await client.post(f"{routes}/stream", json={**payload, "attempt": 2, "allow_cloud": True})
            assert rejected.status_code == 409
            assert admissions == []

            retry = asyncio.create_task(client.post(f"{routes}/stream", json={**payload, "attempt": 2}))
            try:
                await asyncio.wait_for(accepted.wait(), timeout=3)
                old_cancel = await client.post(f"{routes}/cancel", json={"request_id": request_id, "attempt": 1})
                assert old_cancel.status_code == 409
                assert not runtime.active[conversation].stop
                detail = (await client.get(routes)).json()
                assert detail["active_request_id"] == request_id
                assert detail["active_attempt"] == 2
            finally:
                deliver.set()
                retried = await asyncio.wait_for(retry, timeout=3)
            replay = await client.post(f"{routes}/stream", json={**payload, "attempt": 2})
            old_replay = await client.post(f"{routes}/stream", json=payload)
            for response in (retried, replay, old_replay):
                events = stream_events(response)
                assert events["accepted"] == {key: original[key] for key in ("request_id", "user_id", "assistant_id")} | {"attempt": 2}
                assert events["done"] == {"status": "complete", "attempt": 2}
            assert len((await client.get(routes)).json()["messages"]) == 4
            assert admissions == [2]

    asyncio.run(exercise())
