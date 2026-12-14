"""Loopback-only production web entry point for VIOLETT Prime."""

import asyncio
from contextlib import asynccontextmanager, contextmanager
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import socket
import time
from typing import Annotated
from uuid import UUID

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictBool, StringConstraints
from starlette.requests import ClientDisconnect
import uvicorn

from violett.paths import PROJECT_ROOT, STATE_DIR
from violett.prime_access import install_prime_access
from violett.prime_runtime import MAX_ACTIVE_TURNS, SPEECH_INPUT_RATE, PrimeRuntime


ASSETS = PROJECT_ROOT / "assets" / "prime"
MAX_PCM = 60 * SPEECH_INPUT_RATE * 2
MAX_JSON = 64 * 1024
Attempt = Annotated[int, Field(strict=True, ge=1, le=2_147_483_647)]


def windows_host_directory():
    return Path(os.environ["LOCALAPPDATA"]) / "Violett" / "PrimeHost"


class Prompt(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12000)]
    request_id: UUID
    allow_cloud: StrictBool = False
    attempt: Attempt = 1


class StopPrompt(BaseModel):
    request_id: UUID
    attempt: Attempt = 1


class DraftDecision(BaseModel):
    approved: StrictBool


class GPUControl(BaseModel):
    paused: StrictBool


class SpeechRequest(BaseModel):
    conversation_id: UUID
    message_id: UUID


def event(name, data):
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False, separators=(',', ':'))}\n\n"


def stream_response(iterator):
    return StreamingResponse(iterator, media_type="text/event-stream", headers={
        "Cache-Control": "no-store", "X-Accel-Buffering": "no",
    })


async def limited_body(request, max_bytes):
    raw = bytearray()
    try:
        async with asyncio.timeout(20):
            async for chunk in request.stream():
                if len(raw) + len(chunk) > max_bytes:
                    raise HTTPException(413, "Request is too large.")
                raw.extend(chunk)
    except TimeoutError as exc:
        raise HTTPException(408, "Request took too long.") from exc
    except ClientDisconnect as exc:
        raise HTTPException(400, "Request was disconnected.") from exc
    return raw


async def payload(request, model):
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise HTTPException(415, "Expected JSON.")
    raw = await limited_body(request, MAX_JSON)
    try:
        return model.model_validate_json(raw)
    except ValueError as exc:
        raise HTTPException(422, "Invalid request fields.") from exc


def create_app(*, port, state_dir, remote_origin="", remote_login="", run_id=""):
    runtime = None

    @asynccontextmanager
    async def lifespan(app):
        import main

        main.configure_repository_state()
        runtime.start()
        try:
            yield
        finally:
            await runtime.close()

    app = FastAPI(
        title="VIOLETT Prime", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
        redirect_slashes=False,
    )
    access = install_prime_access(app, state_dir, port=port, remote_origin=remote_origin, remote_login=remote_login)
    runtime = PrimeRuntime(state_dir, access)
    app.state.prime = runtime
    app.mount("/prime-assets", StaticFiles(directory=ASSETS, check_dir=False), name="prime-assets")

    def cloud_available(request):
        return bool(
            request.state.prime_local and os.getenv("VIOLETT_PRIME_ALLOW_CLOUD") == "1" and
            (os.getenv("ANTHROPIC_API_KEY") or os.getenv("CLAUDE_API_KEY"))
        )

    def conversation_or_404(conversation_id):
        conversation = runtime.history.get(conversation_id)
        if not conversation:
            raise HTTPException(404, "Conversation not found.")
        return conversation

    def require_active_device(request):
        device_id = request.state.prime_device["id"]
        if not access.device_is_active(device_id):
            raise HTTPException(401, "Sign in to VIOLETT.")
        return device_id

    def ui_runtime_status(request):
        return {
            **runtime.status(), "local": request.state.prime_local,
            "cloud_available": cloud_available(request), "gpu_control": request.state.prime_local,
        }

    def require_gpu_work():
        if runtime.gpu_state == "resuming":
            raise HTTPException(503, "Prime is warming up the GPU. Try again shortly.")
        if runtime.gpu_state != "active":
            raise HTTPException(503, "Prime GPU work is paused. Use Resume GPU on the Windows host.")

    @app.get("/")
    @app.get("/phone")
    async def conversation_ui():
        if not (ASSETS / "index.html").is_file():
            return Response("Prime UI assets are not installed.", status_code=503)
        return FileResponse(ASSETS / "index.html")

    @app.get("/health/live")
    async def live():
        return {"status": "online", "process_alive": True, "pid": os.getpid(), "run_id": run_id}

    @app.get("/health/ready")
    async def readiness():
        body = runtime.status()
        ready = body["inference_ready"] and body["memory_ready"] and body["accepting_requests"]
        return JSONResponse({"ready": ready, **body}, status_code=200 if ready else 503)

    @app.get("/api/prime/status")
    async def ui_status(request: Request):
        return ui_runtime_status(request)

    @app.post("/api/prime/gpu", status_code=202)
    async def gpu_control(request: Request):
        if not request.state.prime_local:
            raise HTTPException(403, "Manage GPU use from the Windows host.")
        data = await payload(request, GPUControl)
        require_active_device(request)
        try:
            runtime.set_gpu_paused(data.paused)
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(500, "Prime could not save the GPU setting.") from exc
        return ui_runtime_status(request)

    @app.get("/api/prime/conversations")
    async def conversations():
        return {"conversations": runtime.history.list()}

    @app.post("/api/prime/conversations", status_code=201)
    async def new_conversation():
        return runtime.history.create()

    @app.get("/api/prime/conversations/{conversation_id}")
    async def history(conversation_id: str):
        return runtime.get_conversation(conversation_or_404(conversation_id))

    @app.post("/api/prime/conversations/{conversation_id}/stream")
    async def prompt(conversation_id: str, request: Request):
        conversation_or_404(conversation_id)
        incoming = await payload(request, Prompt)
        caller = require_active_device(request)
        request_id = str(incoming.request_id)
        # These reads and the acceptance write are synchronous on one event loop.
        active = runtime.active.get(conversation_id)
        prior = runtime.history.turn(conversation_id, request_id)
        if prior and prior["user_text"] != incoming.text:
            raise HTTPException(409, "That request ID is already in use.")
        replaying = prior is not None and incoming.attempt <= prior["attempt"]
        if replaying and active and active.row["request_id"] == request_id:
            turn = active
        elif replaying:
            async def replay():
                if not access.device_is_active(caller):
                    return
                yield event("accepted", {key: prior[key] for key in ("request_id", "user_id", "assistant_id", "attempt")})
                if prior["assistant_text"]:
                    yield event("delta", {"text": prior["assistant_text"]})
                if prior["status"] == "failed":
                    yield event("error", {"message": "The previous reply did not finish."})
                yield event("done", {"status": prior["status"], "attempt": prior["attempt"]})

            return stream_response(replay())
        else:
            if active or conversation_id in runtime.action_in_progress:
                raise HTTPException(409, "This conversation already has an active request.")
            if prior and (prior["status"] != "failed" or incoming.attempt != prior["attempt"] + 1):
                raise HTTPException(409, "Only the next attempt of a failed reply can be retried.")
            if not prior and incoming.attempt != 1:
                raise HTTPException(409, "The original request is missing.")
            if prior and incoming.allow_cloud:
                raise HTTPException(409, "A reply retry uses the Windows model.")
            session = runtime.sessions.get(conversation_id)
            if prior and session and session.pending_action_preview():
                raise HTTPException(409, "Resolve the pending action before retrying the reply.")
            require_gpu_work()
            if runtime.stopping or not runtime.ready["inference_ready"]:
                raise HTTPException(503, "Prime is getting ready. Try again shortly.")
            if len(runtime.active) >= MAX_ACTIVE_TURNS:
                raise HTTPException(429, "Prime is busy. Try again shortly.")
            if incoming.allow_cloud and not cloud_available(request):
                raise HTTPException(403, "Claude assistance is unavailable for this device.")
            if prior:
                row = runtime.history.retry_failed(conversation_id, request_id, incoming.attempt)
                if row is None:
                    raise HTTPException(409, "Only the latest failed reply can be retried.")
            else:
                row = runtime.history.begin(conversation_id, request_id, incoming.text)
            turn = runtime.accept(row, caller, incoming.allow_cloud)

        async def updates():
            index = 0
            check_at = 0
            clock = asyncio.get_running_loop().time
            while True:
                if clock() >= check_at:
                    if not access.device_is_active(caller):
                        return
                    check_at = clock() + 1
                pending = turn.events[index:]
                index += len(pending)
                for name, data in pending:
                    yield event(name, data)
                if turn.finished and index == len(turn.events):
                    break
                try:
                    if index == len(turn.events):
                        await asyncio.wait_for(turn.changed.wait(), 1)
                except TimeoutError:
                    yield ": keep-alive\n\n"

        return stream_response(updates())

    @app.post("/api/prime/conversations/{conversation_id}/cancel")
    async def cancel(conversation_id: str, request: Request):
        conversation_or_404(conversation_id)
        data = await payload(request, StopPrompt)
        require_active_device(request)
        active = runtime.active.get(conversation_id)
        request_id = str(data.request_id)
        prior = runtime.history.turn(conversation_id, request_id)
        if not prior:
            raise HTTPException(404, "Response not found.")
        if data.attempt != prior["attempt"]:
            raise HTTPException(409, "This reply is now on a different attempt. Refresh the conversation.")
        if active and active.row["request_id"] == request_id:
            runtime.stop_turn(active)
            return {"status": "cancelling"}
        return {"status": prior["status"]}

    @app.post("/api/prime/conversations/{conversation_id}/actions/{action_id}")
    async def draft_action(conversation_id: str, action_id: str, request: Request):
        conversation_or_404(conversation_id)
        data = await payload(request, DraftDecision)
        require_active_device(request)
        if runtime.stopping or conversation_id in runtime.active or conversation_id in runtime.action_in_progress:
            raise HTTPException(409, "Wait for the current response to finish.")
        session = runtime.sessions.get(conversation_id)
        if not session:
            raise HTTPException(404, "This approval is no longer available.")
        runtime.action_in_progress.add(conversation_id)
        try:
            message = await session.resolve_action(action_id, data.approved)
        finally:
            runtime.action_in_progress.discard(conversation_id)
        if message is None:
            raise HTTPException(404, "This approval is no longer available.")
        return {"message": message}

    @app.post("/api/prime/transcribe")
    async def transcribe(request: Request):
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/octet-stream":
            raise HTTPException(415, "Expected mono 16 kHz PCM16 audio.")
        require_gpu_work()
        if runtime.stopping or not runtime.ready["asr_ready"]:
            raise HTTPException(503, "Speech recognition is unavailable.")
        if runtime.asr_lock.locked():
            raise HTTPException(429, "Speech recognition is busy. Try again.")
        raw = await limited_body(request, MAX_PCM)
        require_active_device(request)
        require_gpu_work()
        if runtime.stopping:
            raise HTTPException(503, "Speech recognition is unavailable.")
        if len(raw) < 3200 or len(raw) % 2:
            raise HTTPException(422, "Record at least a moment of speech before sending.")
        if runtime.asr_lock.locked():
            raise HTTPException(429, "Speech recognition is busy. Try again.")
        return {"text": await runtime.transcribe(raw)}

    @app.post("/api/prime/speech")
    async def speech(request: Request):
        if runtime.stopping or not runtime.ready["tts_ready"]:
            raise HTTPException(503, "Speech playback is unavailable.")
        data = await payload(request, SpeechRequest)
        require_active_device(request)
        row = runtime.history.speech_turn(data.conversation_id.hex, data.message_id.hex)
        if not row or not row["assistant_text"]:
            raise HTTPException(404, "There is no completed message to read.")
        if runtime.speech_lock.locked():
            raise HTTPException(429, "Voice playback is busy. Try again.")
        audio = await runtime.speech(row["assistant_text"], row["user_text"])
        return Response(audio, media_type="audio/wav")

    return app


async def serve(app, port, stop_file):
    config = uvicorn.Config(
        app, host="127.0.0.1", port=port, proxy_headers=False, access_log=False, ws="none",
        log_level="warning", timeout_graceful_shutdown=15, timeout_keep_alive=10,
    )
    server = uvicorn.Server(config)
    # Claim the port before startup can initialize an additional GPU model.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if os.name == "nt":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", port))

        async def watch_stop():
            while True:
                if stop_file and stop_file.is_file():
                    app.state.prime.stopping = True
                    for turn in tuple(app.state.prime.active.values()):
                        app.state.prime.stop_turn(turn)
                    server.should_exit = True
                    return
                await asyncio.sleep(0.25)

        watcher = asyncio.create_task(watch_stop())
        try:
            await server.serve(sockets=[listener])
        finally:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)


@contextmanager
def windows_model_lease():
    """Keep the desktop model single-instance if another Prime port is requested."""
    if os.name != "nt":
        yield
        return

    import msvcrt

    lock_path = windows_host_directory() / "server.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError("The Windows Prime model host is already running.") from exc
        yield


def run():
    load_dotenv(PROJECT_ROOT / ".env")
    log_path = os.getenv("VIOLETT_PRIME_LOG_PATH")
    if log_path:
        host_logger = logging.getLogger("violett.prime")
        handler = RotatingFileHandler(log_path, maxBytes=1_048_576, backupCount=4, encoding="utf-8")
        formatter = logging.Formatter("%(asctime)sZ [%(levelname)s] %(message)s")
        formatter.converter = time.gmtime
        handler.setFormatter(formatter)
        host_logger.addHandler(handler)
        host_logger.setLevel(logging.INFO)
        host_logger.propagate = False
    port = int(os.getenv("VIOLETT_PRIME_PORT", "8765"))
    if not 1024 <= port <= 65535:
        raise ValueError("Choose a Prime port between 1024 and 65535.")
    configured_state = os.getenv("VIOLETT_PRIME_STATE_DIR")
    default_state = windows_host_directory() / "data" if os.name == "nt" else STATE_DIR / "prime-host"
    state_dir = Path(configured_state).resolve() if configured_state else default_state
    stop_path = os.getenv("VIOLETT_PRIME_STOP_FILE")
    with windows_model_lease():
        app = create_app(
            port=port, state_dir=state_dir, remote_origin=os.getenv("VIOLETT_PRIME_REMOTE_ORIGIN", ""),
            remote_login=os.getenv("VIOLETT_PRIME_REMOTE_LOGIN", ""),
            run_id=os.getenv("VIOLETT_PRIME_RUN_ID", ""),
        )
        asyncio.run(serve(app, port, Path(stop_path) if stop_path else None))


if __name__ == "__main__":
    run()
