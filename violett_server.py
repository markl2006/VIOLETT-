"""
violett_server.py — 24/7 Neural Hub & Multimodal Live Server for VIOLETT
========================================================================
Runs on Mark's PC, powered by Gemini 2.5 Flash Native Audio & NVIDIA RTX 5080.
Exposes REST and WebSockets for local and multi-device portal clients (Mac, iPhone, G2 Glasses).
"""

import os
import sys
import json
import time
import base64
import asyncio
import logging
import math
import secrets
from functools import partial
from contextlib import asynccontextmanager
from typing import Dict, Any, Optional
from datetime import datetime
from dotenv import load_dotenv

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(CURRENT_DIR, ".env"))

if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

import main
from violett import memory_engine
from violett.evolution_store import LAB_DB, LabStore
from violett.feature_lab import feature_lab_detail
from violett.feature_lab_store import feature_lab_page
from violett.hardware import get_gpu_telemetry
from violett.genesis.api import GenesisService, local_request
from violett.genesis.inference import scheduler
from violett.paths import STATE_DIR
import numpy as np
import torch
torch.backends.cudnn.enabled = False
from violett.s2s_engine import S2SEngine, SAMPLE_RATE_IN, SAMPLE_RATE_OUT, DEFAULT_VOICE
from violett.local_lily_converter import (
    DEFAULT_LOCAL_SPEED, DEFAULT_LOCAL_VOICE, DEFAULT_PITCH, HEART_NICOLE_VOICE, KOKORO_VOICE,
    conversation_delivery, spoken_sentences, synthesize_local_voice, voice_tuning,
)

from fastapi import Body, FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
import uvicorn

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler()],
)
logger = logging.getLogger("violett.server")
lab_store = LabStore(LAB_DB)
foreground_clients = set()
foreground_requests = set()


def foreground_status():
    return {"idle": not (foreground_clients or foreground_requests),
            "foreground_sessions": len(foreground_clients), "active_requests": len(foreground_requests)}


genesis = GenesisService(STATE_DIR / "genesis", idle=foreground_status, gpu=get_gpu_telemetry)


@asynccontextmanager
async def hub_lifespan(app):
    main.configure_repository_state()
    lab_store.initialize()
    try:
        await genesis.start()
    except Exception:
        logger.exception("Genesis could not start. The Neural Hub is available.")
    try:
        yield
    finally:
        try:
            await genesis.close()
        except Exception:
            logger.exception("Genesis shutdown failed")


app = FastAPI(
    title="Project VIOLETT Neural Hub",
    description="24/7 Cognitive OS & Multimodal Live Audio Core for Mark",
    version="2.2.0",
    lifespan=hub_lifespan,
)

app.include_router(genesis.router)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Static Assets Mount (SVG Logo, PWA Manifest)
assets_path = os.path.join(CURRENT_DIR, "assets")
if os.path.exists(assets_path):
    app.mount("/assets", StaticFiles(directory=assets_path), name="assets")

engine = S2SEngine()

@app.middleware("http")
async def count_prime_requests(request: Request, call_next):
    path = request.url.path
    # Passive dashboard/watchdog polls are frequent. Only foreground work
    # should preempt a research generation and consume its pending reservation.
    interactive = request.method not in {"GET", "HEAD", "OPTIONS"} or path in {
        "/api/preview_local_lily", "/api/test_speed", "/api/search",
    }
    if not interactive or path.startswith(("/api/genesis", "/api/sandbox")):
        return await call_next(request)
    foreground_requests.add(id(request))
    try:
        return await call_next(request)
    finally:
        foreground_requests.discard(id(request))

@app.get("/health")
async def health_check():
    """Health and hardware status endpoint."""
    gpu = await asyncio.to_thread(get_gpu_telemetry)
    vault_path = main.get_vault_path()
    subfolder = main.get_vault_notes_subfolder(vault_path)
    facts = memory_engine.load_facts()
    vault_status = {
        "configured": bool(vault_path),
        "path": vault_path,
        "subfolder": subfolder,
        "exists": os.path.isdir(os.path.join(vault_path or "", subfolder)),
        "memory_facts_count": len(facts),
    }
    return {
        "status": "online",
        "agent": "VIOLETT",
        "default_voice": DEFAULT_LOCAL_VOICE,
        "engine": "On-device Whisper, Llama and Kokoro",
        "timestamp": datetime.now().isoformat(),
        "gpu": gpu,
        "vault": vault_status,
        "active_s2s_sessions": len(engine.active_sessions),
    }


@app.get("/status")
async def get_system_status():
    """Returns cognitive memory, playbook, and active project state."""
    vault_notes = main.load_vault_notes()
    playbook = main.load_playbook()
    facts = memory_engine.load_facts()
    proposals = main.load_proposals()

    active_proposals = [p for p in proposals if p.get("status") == "open"]

    return {
        "name": "VIOLETT",
        "host": "Mark's 24/7 PC (RTX 5080)",
        "default_voice": DEFAULT_VOICE,
        "memory": {
            "vault_notes_bytes": len(vault_notes),
            "playbook_rules_count": len(playbook),
            "permanent_facts_count": len(facts),
            "open_proposals_count": len(active_proposals),
        },
        "facts_sample": [f["fact"] for f in facts[:4]],
    }


@app.get("/g2", response_class=HTMLResponse)
async def serve_g2_mobile_app():
    """Serves the Even Realities G2 Smart Glasses Mobile PWA Bridge."""
    g2_html_path = os.path.join(CURRENT_DIR, "g2_bridge", "mobile_app.html")
    if os.path.exists(g2_html_path):
        with open(g2_html_path, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read())
    return HTMLResponse("<h3>G2 Bridge HTML not found.</h3>", status_code=404)


@app.get("/api/search")
async def api_web_search(q: str):
    """Executes live web search and returns extracted summary & links."""
    from tools.web_search import search_web, web_enabled
    if not web_enabled():
        raise HTTPException(status_code=503, detail="Public web access is off.")
    results = await search_web(q, max_results=4)
    return {"query": q, "count": len(results), "results": results}


@app.get("/g2/sdk.js", include_in_schema=False)
async def evenhub_sdk():
    app_data = os.environ.get("LOCALAPPDATA")
    path = os.path.join(app_data, "Violett", "evenhub", "index.js") if app_data else ""
    if not os.path.isfile(path):
        raise HTTPException(404, "Even Hub SDK is unavailable on this host.")
    return FileResponse(path, media_type="text/javascript")


@app.get("/api/vault/stats")
async def api_vault_stats():
    """Returns memory vault storage and compression statistics."""
    import sqlite3
    db_file = os.path.join(os.path.join(memory_engine.VAULT_PATH, "Violet", "Memory"), "violett_memory_vault.db")
    if not os.path.exists(db_file):
        return {"status": "not_created"}
    try:
        conn = sqlite3.connect(db_file)
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*), SUM(raw_bytes), SUM(compressed_bytes) FROM archived_sessions;")
        row = cur.fetchone()
        s_count = row[0] or 0
        s_raw = row[1] or 0
        s_comp = row[2] or 0
        cur.execute("SELECT COUNT(*) FROM semantic_facts;")
        f_count = cur.fetchone()[0] or 0
        conn.close()
        savings = (1.0 - (s_comp / max(s_raw, 1))) * 100 if s_raw > 0 else 0.0
        return {
            "status": "active",
            "archived_sessions": s_count,
            "raw_bytes": s_raw,
            "compressed_bytes": s_comp,
            "space_savings_pct": round(savings, 1),
            "semantic_facts": f_count,
        }
    except Exception as e:
        return {"error": str(e)}


@app.websocket("/ws/audio")
async def websocket_audio_endpoint(websocket: WebSocket):
    foreground_clients.add(id(websocket))
    try:
        await _handle_websocket_audio(websocket)
    finally:
        foreground_clients.discard(id(websocket))


async def _handle_websocket_audio(websocket: WebSocket):
    """Full-duplex Speech-to-Speech WebSocket streaming endpoint."""
    await websocket.accept()
    session_id = f"s2s_{int(time.time() * 1000)}_{secrets.token_hex(6)}"

    # Parse requested engine and voice
    engine_mode = websocket.query_params.get("engine", "local")
    probe = websocket.query_params.get("genesis_probe") == "1"
    if probe and (engine_mode != "local" or not genesis.authorized_probe(websocket)):
        await websocket.close(code=1008, reason="Local operator authorization required")
        return
    if engine_mode not in {"local", "native", "hybrid", "gemini", "cloud"}:
        await websocket.close(code=1008, reason="Unknown voice engine")
        return
    uses_local_pipeline = engine_mode in {"local", "hybrid"}
    uses_native_audio = engine_mode == "native"
    voice = websocket.query_params.get(
        "voice", DEFAULT_LOCAL_VOICE if uses_local_pipeline else DEFAULT_VOICE
    )
    try:
        speech_speed = float(websocket.query_params.get("speed", DEFAULT_LOCAL_SPEED))
    except (ValueError, TypeError):
        speech_speed = DEFAULT_LOCAL_SPEED
    if probe:
        voice, speech_speed = DEFAULT_LOCAL_VOICE, DEFAULT_LOCAL_SPEED

    if uses_local_pipeline:
        from violett.local_s2s_engine import local_engine
        active_engine = local_engine
        engine_label = "on_device_cascade" if engine_mode == "local" else "hybrid_cascade"
    elif uses_native_audio:
        from violett.native_s2s_engine import NATIVE_VOICE, NativeS2SSession
        voice = NATIVE_VOICE
        engine_label = "on_device_native_audio"
    else:
        active_engine = engine
        engine_label = "gemini_multimodal_live_s2s"
        valid_cloud_voices = {
            "Aoede", "Charon", "Fenrir", "Kore", "Puck", "Leda", 
            "Callirrhoe", "Despina", "Erinome", "Autonoe", "Laomedeia", 
            "Schedar", "Umbriel", "Zephyr"
        }
        if voice not in valid_cloud_voices:
            voice = "Leda"

    ws_lock = asyncio.Lock()
    timing_enabled = engine_mode == "local" and local_request(websocket)
    acoustic_turn = {}

    def recognized_voice_turn(generation):
        if timing_enabled:
            acoustic_turn.clear()
            acoustic_turn.update(id=secrets.token_hex(12), generation=generation, started=time.monotonic(),
                                 audible=False)

    async def safe_send_json(payload: dict):
        try:
            async with ws_lock:
                await websocket.send_json(payload)
        except Exception:
            pass

    async def send_text_to_client(role: str, text: str):
        fields = {}
        if role == "Mark" and acoustic_turn and acoustic_turn["generation"] == getattr(session, "_generation_id", None):
            fields["turn_id"] = acoustic_turn.get("id")
        await safe_send_json({"type": "text", "role": role, "content": text, **fields})

    async def send_audio_to_client(pcm_24k_bytes: bytes, gen_id: int = 0):
        b64_audio = base64.b64encode(pcm_24k_bytes).decode("utf-8")
        turn_id = None
        if acoustic_turn.get("generation") == gen_id and not acoustic_turn.get("consumed"):
            turn_id = acoustic_turn["id"]
            if not acoustic_turn["audible"] and len(pcm_24k_bytes) >= 2:
                samples = np.frombuffer(pcm_24k_bytes, dtype="<i2", count=len(pcm_24k_bytes) // 2)
                acoustic_turn["audible"] = bool(samples.min() < -128 or samples.max() > 128)
        await safe_send_json({
            "type": "audio",
            "data": b64_audio,
            "gen_id": gen_id,
            "sample_rate": SAMPLE_RATE_OUT,
            "format": "pcm24k",
            "turn_id": turn_id,
        })

    async def send_interrupt_to_client():
        acoustic_turn.clear()
        gen_id = getattr(session, "_generation_id", 0)
        await safe_send_json({"type": "interrupted", "gen_id": gen_id})

    async def send_tool_event(tool_name: str, args: Dict[str, Any]):
        await safe_send_json({"type": "tool_call", "tool": tool_name, "args": args})

    async def send_status(state: str, message: str):
        await safe_send_json({"type": "status", "state": state, "message": message})

    session_kwargs = {
        "session_id": session_id,
        "voice": voice,
        "on_text": lambda r, t: asyncio.create_task(send_text_to_client(r, t)),
        "on_audio": lambda b, g=0: asyncio.create_task(send_audio_to_client(b, g)),
        "on_tool": lambda t, a: asyncio.create_task(send_tool_event(t, a)),
        "on_mic_level": None,  # Browser measures VU level locally, avoiding 30Hz network congestion
        "on_status": lambda st, msg: asyncio.create_task(send_status(st, msg)),
    }
    if uses_local_pipeline:
        session_kwargs.update(
            speed=speech_speed,
            allow_cloud=(engine_mode == "hybrid"),
            on_interrupt=send_interrupt_to_client,
            genesis_probe=probe,
            personal_history=not probe and local_request(websocket),
        )

    if uses_native_audio:
        session_kwargs.pop("voice")
        session_kwargs.pop("on_tool")
        session = NativeS2SSession(**session_kwargs, on_interrupt=send_interrupt_to_client)
    else:
        session = active_engine.create_session(**session_kwargs)
    if uses_local_pipeline:
        session.on_voice_turn = recognized_voice_turn
        session.feedback_enqueue = None if probe else partial(lab_store.enqueue_learning, wake=False)
        session.hud_only = not probe and websocket.query_params.get("view") == "hud"
        session.set_voice_tuning(
            KOKORO_VOICE if probe else websocket.query_params.get("kokoro_voice", KOKORO_VOICE),
            DEFAULT_PITCH if probe else websocket.query_params.get("pitch", DEFAULT_PITCH),
        )
        if engine_mode == "local":
            session.allow_claude = not probe and websocket.query_params.get("claude") == "1"
    try:
        await session.start()
    except Exception as exc:
        logger.warning("Failed to start %s audio session: %s", engine_mode, exc)
        if uses_local_pipeline or uses_native_audio:
            await session.close()
        else:
            await engine.remove_session(session_id)
        message = (
            "Native audio is unavailable. Start the native voice runtime and try again."
            if uses_native_audio else "Voice engine failed to start. Check the server log."
        )
        await send_status("error", message)
        await websocket.close(code=1013, reason="Voice engine unavailable")
        return

    await safe_send_json({
        "type": "ready",
        "genesis_probe": probe,
        "session_id": session_id,
        "sample_rate_in": SAMPLE_RATE_IN,
        "sample_rate_out": SAMPLE_RATE_OUT,
        "agent": "VIOLETT",
        "voice": voice,
        "engine": engine_mode,
        "mode": engine_label,
    })

    try:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break
            try:
                if "bytes" in message and message["bytes"]:
                    await session.handle_input_audio_chunk(message["bytes"])
                elif "text" in message and message["text"]:
                    msg = json.loads(message["text"])
                    msg_type = msg.get("type")
                    if probe and msg_type not in {"ping", "playback_state", "voice_latency", "stop_speaking"}:
                        await websocket.close(code=1008, reason="Probe accepts only synthetic PCM and playback receipts")
                        break

                    if msg_type == "voice_latency":
                        elapsed = msg.get("elapsed_ms")
                        accepted = bool(
                            timing_enabled and acoustic_turn.get("audible") and not acoustic_turn.get("consumed")
                            and msg.get("turn_id") == acoustic_turn["id"]
                            and msg.get("method") == "browser_output_clock"
                            and type(elapsed) in (int, float) and 0 < elapsed <= 60000 and math.isfinite(elapsed)
                            and time.monotonic() - acoustic_turn["started"] <= 60
                        )
                        if accepted:
                            scheduler.voice.append(round(elapsed, 2))
                            acoustic_turn["audible"] = False
                            acoustic_turn["consumed"] = True
                        await safe_send_json({"type": "voice_latency_ack", "turn_id": msg.get("turn_id"),
                                              "accepted": accepted})
                    elif msg_type == "audio_chunk":
                        raw_b64 = msg.get("data", "")
                        if raw_b64:
                            pcm_bytes = base64.b64decode(raw_b64)
                            await session.handle_input_audio_chunk(pcm_bytes)

                    elif msg_type == "ping":
                        await safe_send_json({"type": "pong"})

                    elif msg_type == "set_speed":
                        new_speed = msg.get("speed")
                        if new_speed is not None and hasattr(session, "set_speech_speed"):
                            session.set_speech_speed(float(new_speed))
                            await safe_send_json({"type": "status", "state": "speed", "message": f"Speech pace set to {float(new_speed):.2f}x"})

                    elif msg_type == "set_voice_tuning" and uses_local_pipeline:
                        session.set_voice_tuning(msg.get("voice", KOKORO_VOICE), msg.get("pitch", DEFAULT_PITCH))
                        session.set_speech_speed(msg.get("speed", DEFAULT_LOCAL_SPEED))

                    elif msg_type == "playback_state":
                        if hasattr(session, "set_playback_state"):
                            session.set_playback_state(msg.get("is_playing", False))

                    elif msg_type == "barge_in":
                        if hasattr(session, "handle_barge_in"):
                            session.handle_barge_in()

                    elif msg_type == "stop_speaking" and uses_local_pipeline:
                        session.stop_speaking()

                    elif msg_type == "prepare_reply_flag" and uses_local_pipeline:
                        snapshot = session.prepare_feedback()
                        if snapshot:
                            await safe_send_json({"type": "reply_flag", **snapshot})

                    elif msg_type == "flag_voice_issue" and uses_local_pipeline:
                        note = msg.get("reason")
                        await session.flag_voice_issue(note if isinstance(note, str) else "", msg.get("id"))

                    elif msg_type == "set_claude_assistance" and engine_mode == "local":
                        session.allow_claude = msg.get("enabled") is True
                    elif msg_type == "action_decision" and uses_local_pipeline:
                        await session.resolve_action(str(msg.get("id", "")), msg.get("approved") is True)

                    elif msg_type == "text_prompt":
                        prompt_text = msg.get("text", "").strip()
                        mute_speech = msg.get("mute_speech", False)
                        if prompt_text and hasattr(session, "handle_text_prompt"):
                            asyncio.create_task(session.handle_text_prompt(
                                prompt_text, mute_speech=mute_speech or getattr(session, "hud_only", False)
                            ))
            except Exception as loop_err:
                logger.warning(f"Error handling websocket frame: {loop_err}")

    except (WebSocketDisconnect, Exception) as e:
        logger.info(f"Client disconnected from S2S session {session_id}: {e}")
    finally:
        if uses_local_pipeline or uses_native_audio:
            await session.close()
        else:
            await engine.remove_session(session_id)


@app.get("/api/voiceprint")
async def get_voiceprint_status():
    """Returns the primary speaker enrollment status and threshold."""
    from violett.speaker_verifier import SpeakerVerifier
    sv = SpeakerVerifier.get_instance()
    return {
        "enrolled": sv.is_enrolled(),
        "enabled": sv.enabled,
        "threshold": sv.threshold,
    }


@app.post("/api/voiceprint/enroll")
async def enroll_voiceprint(request: Request):
    """Enrolls Mark's voiceprint from 16kHz audio."""
    from violett.speaker_verifier import SpeakerVerifier
    sv = SpeakerVerifier.get_instance()
    try:
        body = await request.json()
        audio_b64 = body.get("audio_b64", "")
        if not audio_b64:
            return {"status": "error", "message": "Missing audio_b64 in payload."}
        raw_pcm = base64.b64decode(audio_b64)
        audio_int16 = np.frombuffer(raw_pcm, dtype=np.int16)
        audio_float = audio_int16.astype(np.float32) / 32768.0
        success, msg = sv.enroll(audio_float, sample_rate=16000)
        return {"status": "ok" if success else "error", "enrolled": sv.is_enrolled(), "message": msg}
    except Exception as e:
        return {"status": "error", "message": str(e)}


@app.post("/api/voiceprint/reset")
async def reset_voiceprint():
    """Resets Mark's voiceprint, returning voice isolation to standby."""
    from violett.speaker_verifier import SpeakerVerifier
    sv = SpeakerVerifier.get_instance()
    sv.reset_voiceprint()
    return {"status": "ok", "enrolled": False, "message": "Voiceprint reset. Voice isolation standby."}


@app.get("/api/preview_local_lily")
@app.get("/api/test_speed")
async def preview_local_voice(
    speed: float = DEFAULT_LOCAL_SPEED, voice: str = KOKORO_VOICE,
    pitch: float = DEFAULT_PITCH, text: str = "", context: str = "",
):
    """Preview the same stock voice used in an on-device conversation."""
    try:
        target_speed = max(0.8, min(2.0, float(speed)))
        voice, pitch = voice_tuning(voice, pitch)
        preview_text = text.strip()[:200] or (
                "Take your time. We can walk through the countryside. "
                "I read about it yesterday, and I'd love to read more."
        )
        if voice == HEART_NICOLE_VOICE:
            delivery = conversation_delivery(context[:200])
            sentences = []
            end = 0
            for sentence, end in spoken_sentences(preview_text):
                sentences.append(sentence)
            if preview_text[end:].strip():
                sentences.append(preview_text[end:].strip())
            chunks = []
            for index, sentence in enumerate(sentences):
                chunk, sample_rate = await synthesize_local_voice(
                    sentence, speed=target_speed, voice=voice, pitch=pitch, sentence_index=index,
                    pause_ms=180 if index < len(sentences) - 1 else 0,
                    delivery=delivery,
                )
                chunks.append(chunk)
            pcm_bytes = b"".join(chunks)
        else:
            pcm_bytes, sample_rate = await synthesize_local_voice(
                preview_text, speed=target_speed, voice=voice, pitch=pitch,
            )
        return {
            "status": "ok", "source": f"kokoro_{voice}", "speed": target_speed, "pitch": pitch,
            "audio_b64": base64.b64encode(pcm_bytes).decode("utf-8"), "sample_rate": sample_rate,
        }
    except Exception as e:
        logger.exception("Local voice preview failed")
        return JSONResponse(status_code=500, content={"status": "error", "message": str(e)})


@app.get("/api/actions/recent")
async def api_recent_actions():
    from violett.voice_actions import recent_draft_actions

    try:
        return {"actions": await asyncio.to_thread(recent_draft_actions)}
    except OSError as exc:
        logger.exception("Could not read draft action history")
        raise HTTPException(status_code=500, detail="Could not read draft action history.") from exc


@app.get("/sandbox", include_in_schema=False)
@app.get("/genesis", include_in_schema=False)
async def sandbox_dashboard():
    return FileResponse(os.path.join(assets_path, "genesis", "index.html"), media_type="text/html",
                        headers={"Cache-Control": "no-cache"})


@app.get("/sandbox/history", include_in_schema=False)
async def sandbox_history():
    return FileResponse(os.path.join(assets_path, "sandbox", "index.html"), media_type="text/html",
                        headers={"Cache-Control": "no-cache"})


def _require_sandbox_origin(request: Request):
    host = request.headers.get("host")
    origin = request.headers.get("origin")
    if request.headers.get("sec-fetch-site") not in (None, "same-origin", "none") or (
        origin and origin not in (f"http://{host}", f"https://{host}")
    ):
        raise HTTPException(status_code=403, detail="Open the Violett sandbox page directly.")


def _require_local_lab_control(request: Request):
    _require_sandbox_origin(request)
    if not request.client or request.client.host not in {"127.0.0.1", "::1"} or request.url.hostname not in {
        "localhost", "127.0.0.1", "::1",
    }:
        raise HTTPException(status_code=403, detail="Use the Sandbox on the Violett PC to change experiment settings.")


@app.get("/api/sandbox/evolution")
async def evolution_status(request: Request):
    _require_sandbox_origin(request)
    status, gpu = await asyncio.gather(
        asyncio.to_thread(lab_store.feature_status), asyncio.to_thread(get_gpu_telemetry)
    )
    return {**status, "gpu": gpu, "archived": True, "enabled": False}


@app.post("/api/sandbox/evolution/control")
async def evolution_control(request: Request, enabled: bool = Body(embed=True)):
    _require_local_lab_control(request)
    raise HTTPException(409, "This sandbox is archived. Open Genesis for current experiments.")


@app.get("/api/sandbox/variants")
async def feature_variants(request: Request, before: int | None = Query(None, ge=1), limit: int = Query(12, ge=1, le=50)):
    _require_sandbox_origin(request)
    return await asyncio.to_thread(feature_lab_page, lab_store, before, limit)


@app.get("/api/sandbox/variants/{variant_id}")
async def feature_variant(request: Request, variant_id: int):
    _require_local_lab_control(request)
    record = await asyncio.to_thread(feature_lab_detail, lab_store, variant_id)
    if record is None:
        raise HTTPException(status_code=404, detail="This variant has no saved experiment.")
    return record


@app.post("/api/prompt")
async def api_text_prompt(request: Request):
    """Direct REST prompt endpoint for typing text to VIOLETT (works 24/7 without active voice session)."""
    try:
        body = await request.json()
        prompt_text = body.get("prompt", "").strip()
        mute = body.get("mute_speech", False)
        if not prompt_text:
            raise HTTPException(status_code=400, detail="Prompt text cannot be empty.")

        from violett.local_s2s_engine import local_engine
        return await local_engine.process_text_prompt(prompt_text, mute_speech=mute, personal_history=local_request(request))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error handling /api/prompt: {e}", exc_info=True)
        return JSONResponse(status_code=500, content={"status": "error", "message": str(e)})


@app.get("/", response_class=HTMLResponse)
@app.get("/phone", response_class=HTMLResponse)
async def serve_control_dashboard():
    """Serves the interactive VIOLETT Multimodal Live Test Harness & UI."""
    return """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>VIOLETT Neural Hub — 24/7 Command Central</title>
    <style>
        :root {
            --bg: #0d0f12;
            --card-bg: #161a22;
            --border: #2a313d;
            --accent: #8b5cf6;
            --accent-glow: rgba(139, 92, 246, 0.45);
            --green: #10b981;
            --amber: #f59e0b;
            --red: #ef4444;
            --text: #f3f4f6;
            --muted: #9ca3af;
        }
        * { box-sizing: border-box; margin: 0; padding: 0; }
        body {
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
            background: var(--bg);
            color: var(--text);
            padding: 24px;
            display: flex;
            justify-content: center;
        }
        .container {
            width: 100%;
            max-width: 900px;
            display: flex;
            flex-direction: column;
            gap: 20px;
        }
        .header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            border-bottom: 1px solid var(--border);
            padding-bottom: 16px;
        }
        .title-group h1 {
            font-size: 26px;
            font-weight: 700;
            letter-spacing: -0.5px;
            display: flex;
            align-items: center;
            gap: 10px;
        }
        .pulse {
            width: 12px;
            height: 12px;
            border-radius: 50%;
            background: var(--green);
            box-shadow: 0 0 10px var(--green);
            animation: pulse-animation 2s infinite;
        }
        @keyframes pulse-animation {
            0% { transform: scale(0.95); opacity: 0.8; }
            50% { transform: scale(1.15); opacity: 1; }
            100% { transform: scale(0.95); opacity: 0.8; }
        }
        .grid {
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 16px;
        }
        .card {
            background: var(--card-bg);
            border: 1px solid var(--border);
            border-radius: 12px;
            padding: 18px;
        }
        .card h2 {
            font-size: 13px;
            text-transform: uppercase;
            letter-spacing: 0.8px;
            color: var(--muted);
            margin-bottom: 10px;
        }
        .stat-val {
            font-size: 22px;
            font-weight: 600;
            color: var(--text);
        }
        .stat-sub {
            font-size: 13px;
            color: var(--muted);
            margin-top: 4px;
        }
        .voice-box {
            background: var(--card-bg);
            border: 1px solid var(--border);
            border-radius: 14px;
            padding: 26px;
            display: flex;
            flex-direction: column;
            align-items: center;
            text-align: center;
            gap: 16px;
        }
        .orb {
            width: 100px;
            height: 100px;
            border-radius: 50%;
            background: radial-gradient(circle at 30% 30%, #a78bfa, var(--accent), #4c1d95);
            box-shadow: 0 0 35px var(--accent-glow);
            transition: transform 0.08s ease, box-shadow 0.2s ease, background 0.3s ease;
            cursor: pointer;
        }
        .orb.speaking {
            box-shadow: 0 0 60px rgba(139, 92, 246, 0.95);
            animation: orb-speaking 1.0s infinite alternate;
        }
        .orb.hearing {
            box-shadow: 0 0 60px rgba(16, 185, 129, 0.9);
            background: radial-gradient(circle at 30% 30%, #6ee7b7, #10b981, #065f46);
        }
        @keyframes orb-speaking {
            from { transform: scale(1.0); }
            to { transform: scale(1.15); }
        }
        .meter-container {
            width: 300px;
            height: 8px;
            background: #1e2430;
            border-radius: 4px;
            overflow: hidden;
            border: 1px solid var(--border);
        }
        .meter-bar {
            height: 100%;
            width: 0%;
            background: linear-gradient(90deg, #10b981, #8b5cf6, #ec4899);
            transition: width 0.05s ease;
        }
        .btn-group {
            display: flex;
            align-items: center;
            gap: 12px;
        }
        .btn {
            background: var(--accent);
            color: #fff;
            border: none;
            border-radius: 8px;
            padding: 11px 24px;
            font-size: 14px;
            font-weight: 600;
            cursor: pointer;
            transition: all 0.2s;
        }
        .btn:hover { opacity: 0.9; }
        .btn-stop { background: var(--red); }
        .status-badge {
            display: inline-flex;
            align-items: center;
            gap: 8px;
            background: rgba(16, 185, 129, 0.12);
            border: 1px solid rgba(16, 185, 129, 0.35);
            border-radius: 8px;
            padding: 10px 18px;
            font-size: 13px;
            font-weight: 600;
            color: #34d399;
            user-select: none;
        }
        .badge-dot {
            width: 8px;
            height: 8px;
            border-radius: 50%;
            background: #10b981;
            box-shadow: 0 0 8px #10b981;
            animation: pulse-dot 2s infinite ease-in-out;
        }
        @keyframes pulse-dot {
            0%, 100% { opacity: 0.6; transform: scale(0.9); }
            50% { opacity: 1.0; transform: scale(1.1); }
        }
        .test-speed-btn {
            background: rgba(16, 185, 129, 0.15);
            color: #34d399;
            border: 1px solid rgba(16, 185, 129, 0.35);
            border-radius: 6px;
            padding: 7px 16px;
            font-size: 12px;
            font-weight: 600;
            cursor: pointer;
            transition: all 0.2s ease;
            white-space: nowrap;
        }
        .test-speed-btn:hover {
            background: rgba(16, 185, 129, 0.3);
        }
        .test-speed-btn:disabled {
            opacity: 0.5;
            cursor: wait;
        }
        .log-box {
            background: #000;
            border: 1px solid var(--border);
            border-radius: 8px;
            height: 220px;
            overflow-y: auto;
            padding: 14px;
            font-family: "JetBrains Mono", Consolas, monospace;
            font-size: 13px;
            line-height: 1.5;
            text-align: left;
            width: 100%;
        }
        .log-line.user, .log-line.mark { color: #60a5fa; font-weight: 600; }
        .log-line.assistant, .log-line.violett { color: #c084fc; font-weight: 600; }
        .log-line.system { color: #34d399; }
        .log-line.interrupt { color: #f87171; font-weight: bold; }

        .text-prompt-container {
            display: flex;
            align-items: center;
            gap: 10px;
            width: 100%;
            background: #11141a;
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 8px 12px;
            margin-top: 12px;
            box-shadow: 0 4px 12px rgba(0, 0, 0, 0.25);
            transition: all 0.2s ease;
        }
        .text-prompt-container:focus-within {
            border-color: var(--accent);
            box-shadow: 0 0 12px var(--accent-glow);
        }
        #text-prompt-input {
            flex: 1;
            background: transparent;
            border: none;
            outline: none;
            color: var(--text);
            font-size: 14px;
            font-family: inherit;
        }
        #text-prompt-input::placeholder {
            color: #6b7280;
            font-size: 13px;
        }
        .mute-speech-label {
            display: flex;
            align-items: center;
            gap: 6px;
            font-size: 12px;
            color: var(--muted);
            cursor: pointer;
            user-select: none;
            white-space: nowrap;
            padding: 0 8px;
            border-left: 1px solid #2a313d;
        }
        .mute-speech-label input[type="checkbox"] {
            accent-color: var(--accent);
            cursor: pointer;
        }
        .send-prompt-btn {
            background: var(--accent);
            color: #fff;
            border: none;
            border-radius: 6px;
            padding: 8px 16px;
            font-size: 13px;
            font-weight: 600;
            cursor: pointer;
            transition: all 0.2s ease;
            white-space: nowrap;
            display: flex;
            align-items: center;
            gap: 4px;
        }
        .send-prompt-btn:hover {
            background: #9d71fa;
            box-shadow: 0 0 10px var(--accent-glow);
        }
        .send-prompt-btn:disabled {
            opacity: 0.5;
            cursor: wait;
        }
        .action-preview {
            border: 1px solid var(--border);
            padding: 12px;
            border-radius: 8px;
            text-align: left;
        }
        .action-preview pre { white-space: pre-wrap; overflow-wrap: anywhere; }
        @media (max-width: 600px) {
            .header { flex-wrap: wrap; gap: 12px; }
            .grid { grid-template-columns: 1fr; }
            .voice-box { padding: 14px; }
            .text-prompt-container { flex-wrap: wrap; }
            #text-prompt-input { flex: 1 1 100%; }
            .log-box { height: 32vh; }
        }
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <div class="title-group">
                <img src="/assets/violett_logo.svg" alt="VIOLETT" style="width: 36px; height: 36px; filter: drop-shadow(0 0 10px rgba(139,92,246,0.6));">
                <div class="pulse"></div>
                <h1>VIOLETT Neural Hub</h1>
            </div>
            <div style="display: flex; align-items: center; gap: 12px;">
                <a href="/genesis" class="test-speed-btn" style="text-decoration: none;">Genesis</a>
                <a href="/g2" target="_blank" style="background: rgba(16,185,129,0.15); border: 1px solid rgba(16,185,129,0.4); color: #34d399; text-decoration: none; padding: 7px 15px; border-radius: 8px; font-size: 13px; font-weight: 600; display: flex; align-items: center; gap: 6px; transition: all 0.2s ease;">🕶️ G2 Glasses HUD</a>
                <div style="font-size: 13px; color: var(--muted);" id="uptime-tag">RTX 5080 · Personal AI</div>
            </div>
        </div>

        <div class="grid">
            <div class="card">
                <h2>Hardware Telemetry</h2>
                <div class="stat-val" id="gpu-name">NVIDIA GeForce RTX 5080</div>
                <div class="stat-sub" id="gpu-vram">VRAM: Calculating...</div>
                <div class="stat-sub" id="gpu-temp">Temp: --°C</div>
            </div>
            <div class="card">
                <h2>Voice engine</h2>
                <div class="stat-val" id="active-brain-card">Local Kokoro</div>
                <div class="stat-sub" id="active-brain-tag">Local conversation</div>
                <label class="stat-sub">
                    <input type="checkbox" id="claude-assistance" onchange="setClaudeAssistance()">
                    Claude for harder tasks (uses API credits)
                </label>
            </div>
            <div class="card">
                <h2>Autonomous Compressed Vault</h2>
                <div class="stat-val" id="vault-compression">SQLite + zlib (90%+ Savings)</div>
                <div class="stat-sub" id="vault-facts-count">89 Unified Knowledge Facts</div>
                <div class="stat-sub" id="vault-notes">Configured vault / Violet Synced</div>
            </div>
            <div class="card">
                <h2>Neural Voice Isolation & Tool Projector</h2>
                <div class="stat-val" id="isolation-status-card">Standby / Open</div>
                <div class="stat-sub" id="isolation-vad-info">Silero Neural VAD: Active</div>
                <div class="stat-sub" id="tool-projector">Active Tool: Ready</div>
            </div>
        </div>

        <div class="voice-box">
            <div class="orb" id="voice-orb" onclick="toggleAudioSession()"></div>
            
            <div class="meter-container">
                <div class="meter-bar" id="mic-meter"></div>
            </div>

            <div style="font-size: 15px; font-weight: 500;" id="session-status">Voice inactive</div>
            <div style="font-size: 12px; color: var(--muted);">Local conversation with interruption</div>

            <div class="btn-group">
                <button class="btn" id="session-btn" onclick="toggleAudioSession()">Start Voice Conversation</button>
                <button class="btn" id="enroll-btn" onclick="handleVoiceprintAction()" style="background: #1e293b; color: #a78bfa; border: 1px solid #334155;">🎙️ Enroll Mark's Voice</button>
                <button class="test-speed-btn" id="interrupt-btn" onclick="interruptVoice()">Stop speaking</button>
                <button class="test-speed-btn" onclick="flagLastReply()">Flag last reply</button>
                <button class="test-speed-btn" onclick="showRecentActions()">Recent actions</button>
                <div class="status-badge" id="isolation-badge">
                    <span class="badge-dot" id="isolation-dot" style="background: #f59e0b;"></span>
                    <span id="isolation-text">Voice Isolation: Standby</span>
                </div>
            </div>

            <div class="log-box" id="transcript-log">
                <div class="log-line system">[VIOLETT] On-device voice · No API charges</div>
            </div>
            <dialog id="reply-flag-dialog" aria-labelledby="reply-flag-heading"
                    style="color:#f5f1ff;background:#1c1923;border:1px solid #474052;border-radius:12px;width:min(480px,90vw);padding:20px">
                <form id="reply-flag-form" onsubmit="submitReplyFlag(event)">
                    <h2 id="reply-flag-heading" style="font-size:18px;margin:0">Flag last reply</h2>
                    <p id="reply-flag-preview" style="color:#b7b0c3;line-height:1.4;margin:10px 0"></p>
                    <label for="reply-flag-reason">Reason (optional)</label>
                    <input id="reply-flag-reason" maxlength="500" autofocus placeholder="Press Enter to save" autocomplete="off"
                           style="width:100%;margin:7px 0 13px;padding:9px;border:1px solid #474052;border-radius:6px;color:inherit;background:#16141d">
                    <div style="display:flex;gap:8px;justify-content:flex-end">
                        <button class="test-speed-btn" type="button" onclick="document.getElementById('reply-flag-dialog').close()">Cancel</button>
                        <button class="test-speed-btn" type="submit">Save for Learning</button>
                    </div>
                </form>
            </dialog>
            <section class="action-preview" id="action-preview" hidden aria-label="Pending action">
                <strong id="action-description"></strong>
                <pre id="action-content"></pre>
                <button class="test-speed-btn" onclick="decideAction(true)">Approve</button>
                <button class="test-speed-btn" onclick="decideAction(false)">Cancel</button>
            </section>
            <section class="action-preview" id="action-history" hidden aria-label="Recent draft actions">
                <strong>Recent draft actions</strong>
                <ul id="action-history-list"></ul>
            </section>

            <!-- Interactive Text Prompt Bar -->
            <div class="text-prompt-container">
                <input type="text" id="text-prompt-input" placeholder="Type a message to VIOLETT (press Enter to send)..." onkeydown="handleTextKey(event)" autocomplete="off">
                <label class="mute-speech-label" title="When checked, VIOLETT responds only with text without playing audio">
                    <input type="checkbox" id="mute-speech-checkbox">
                    <span>Mute Voice</span>
                </label>
                <button class="send-prompt-btn" id="send-prompt-btn" onclick="sendTextMessage()">
                    <span>Send ➤</span>
                </button>
            </div>
        </div>
    </div>

    <script>
        let ws = null;
        let socketReady = false;
        let pendingActionId = null;

        function clearAction() {
            pendingActionId = null;
            document.getElementById('action-preview').hidden = true;
        }

        function decideAction(approved) {
            if (socketReady && pendingActionId) {
                ws.send(JSON.stringify({ type: 'action_decision', id: pendingActionId, approved }));
                clearAction();
            }
        }

        async function showRecentActions() {
            try {
                const response = await fetch('/api/actions/recent', {cache: 'no-store'});
                if (!response.ok) throw new Error('Could not read draft action history.');
                const {actions} = await response.json();
                renderActionHistory(actions);
            } catch (error) {
                appendLog('system', error.message);
            }
        }

        function renderActionHistory(actions) {
            const panel = document.getElementById('action-history');
            const list = document.getElementById('action-history-list');
            list.replaceChildren();
            for (const action of actions) {
                const row = document.createElement('li');
                const time = new Date(action.timestamp);
                const date = Number.isNaN(time.getTime()) ? '' : time.toLocaleString() + ' · ';
                row.textContent = date + action.operation + ' · ' + action.path + ' · ' + action.outcome;
                if (action.result) row.title = action.result;
                list.appendChild(row);
            }
            if (!actions.length) {
                const row = document.createElement('li');
                row.textContent = 'No draft decisions recorded yet.';
                list.appendChild(row);
            }
            panel.hidden = false;
        }
        const claudeAssistance = document.getElementById('claude-assistance');
        claudeAssistance.checked = localStorage.getItem('violett_claude_assistance') === '1';

        function setClaudeAssistance() {
            localStorage.setItem('violett_claude_assistance', claudeAssistance.checked ? '1' : '0');
            if (socketReady) ws.send(JSON.stringify({
                type: 'set_claude_assistance', enabled: claudeAssistance.checked
            }));
        }
        let isRecording = false;
        let audioCtx = null;
        let micStream = null;
        let processor = null;
        
        let playbackCtx = null;
        let nextPlayTime = 0;
        let activeSources = [];
        let audioAccumulator = [];
        let pcmRemainder = null;
        let lastInputSpeechEnd = null;
        let voiceReceipt = null;
        let isTurnStart = true;
        let heartbeatInterval = null;

        function closeVoiceSocket() {
            clearAction();
            stopPlayback();
            currentGenId = 0;
            lastInputSpeechEnd = null;
            socketReady = false;
            if (ws) {
                ws.onclose = null;
                ws.onmessage = null;
                ws.close();
                ws = null;
            }
            clearInterval(heartbeatInterval);
        }

        function interruptVoice() {
            stopPlayback();
            if (socketReady) ws.send(JSON.stringify({ type: 'stop_speaking' }));
        }

        function flagLastReply() {
            if (socketReady) ws.send(JSON.stringify({ type: 'prepare_reply_flag' }));
            else appendLog('system', 'Open a conversation to flag a reply.');
        }

        function submitReplyFlag(event) {
            event.preventDefault();
            const dialog = document.getElementById('reply-flag-dialog');
            if (!socketReady) {
                appendLog('system', 'The conversation closed before the flag was sent.');
                dialog.close();
                return;
            }
            ws.send(JSON.stringify({
                type: 'flag_voice_issue',
                id: dialog.dataset.flagId,
                reason: document.getElementById('reply-flag-reason').value.trim(),
            }));
            dialog.close();
        }

        async function fetchTelemetry() {
            try {
                const res = await fetch('/health');
                const data = await res.json();
                if (data.gpu && !data.gpu.error) {
                    document.getElementById('gpu-name').innerText = data.gpu.name;
                    document.getElementById('gpu-vram').innerText = `VRAM: ${data.gpu.used_vram_mb}MB / ${data.gpu.total_vram_mb}MB (${data.gpu.free_vram_mb}MB Free)`;
                    document.getElementById('gpu-temp').innerText = `Temp: ${data.gpu.temp_c}°C | Load: ${data.gpu.gpu_util_pct}%`;
                }
                const statRes = await fetch('/status');
                const statData = await statRes.json();
                if (statData.memory) {
                    document.getElementById('vault-rules').innerText = `Permanent Facts: ${statData.memory.permanent_facts_count} | Playbook: ${statData.memory.playbook_rules_count}`;
                    document.getElementById('vault-notes').innerText = `Loaded Context: ${(statData.memory.vault_notes_bytes / 1024).toFixed(1)} KB (Uncut Notes)`;
                }
            } catch (err) {
                console.error("Telemetry error", err);
            }
        }
        setInterval(fetchTelemetry, 3000);
        setInterval(fetchVoiceprintStatus, 4000);
        fetchTelemetry();
        fetchVoiceprintStatus();


        let isEnrolling = false;

        async function fetchVoiceprintStatus() {
            try {
                const res = await fetch('/api/voiceprint');
                const data = await res.json();
                const dot = document.getElementById('isolation-dot');
                const text = document.getElementById('isolation-text');
                const enrollBtn = document.getElementById('enroll-btn');
                const cardStatus = document.getElementById('isolation-status-card');
                const cardSpeaker = document.getElementById('isolation-speaker-info');

                if (data.enrolled) {
                    if (dot) dot.style.background = 'var(--green)';
                    if (text) text.innerText = 'Voice Isolated: Mark Active';
                    if (enrollBtn) {
                        enrollBtn.innerText = 'Reset Voiceprint';
                        enrollBtn.style.color = '#ef4444';
                    }
                    if (cardStatus) cardStatus.innerText = 'Active (Mark Verified)';
                    if (cardSpeaker) cardSpeaker.innerText = `Target: Mark (Cosine Sim >= ${data.threshold} | Secondary Muted)`;
                } else {
                    if (dot) dot.style.background = 'var(--amber)';
                    if (text) text.innerText = 'Voice Isolation: Standby';
                    if (enrollBtn) {
                        enrollBtn.innerText = "🎙️ Enroll Mark's Voice";
                        enrollBtn.style.color = '#a78bfa';
                    }
                    if (cardStatus) cardStatus.innerText = 'Standby (Open)';
                    if (cardSpeaker) cardSpeaker.innerText = "Click 'Enroll Mark Voice' to isolate Mark";
                }
            } catch(e) {
                console.error('Failed to fetch voiceprint status', e);
            }
        }

        async function handleVoiceprintAction() {
            const enrollBtn = document.getElementById('enroll-btn');
            if (enrollBtn.innerText.includes('Reset')) {
                if (confirm("Reset Mark's voiceprint? Voice isolation will return to standby.")) {
                    await fetch('/api/voiceprint/reset', { method: 'POST' });
                    appendLog('system', 'Voiceprint reset. Voice isolation in standby mode.');
                    await fetchVoiceprintStatus();
                }
                return;
            }

            if (isEnrolling) return;

            if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
                appendLog('system', "❌ Navigator mediaDevices is not available. Please access http://localhost:8765 directly in Chrome or Edge.");
                alert("Microphone not available. Please access http://localhost:8765 directly in Chrome or Edge.");
                return;
            }

            isEnrolling = true;
            enrollBtn.innerText = '🎙️ Requesting Mic...';
            appendLog('system', "🎙️ Requesting microphone access for voiceprint calibration...");

            try {
                let localStream = micStream;
                if (!localStream) {
                    localStream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
                }
                const sampleCtx = new (window.AudioContext || window.webkitAudioContext)();
                await sampleCtx.resume();
                const sourceRate = sampleCtx.sampleRate;
                const source = sampleCtx.createMediaStreamSource(localStream);
                const recProcessor = sampleCtx.createScriptProcessor(2048, 1, 1);
                const recordedSamples = [];

                enrollBtn.innerText = '🎙️ Recording Mark... (Speak for 3 seconds)';
                enrollBtn.style.borderColor = '#10b981';
                enrollBtn.style.color = '#10b981';
                appendLog('system', "🎙️ Enrollment active: Speak clearly into your mic: 'Hey Violett, this is Mark.'");

                recProcessor.onaudioprocess = (e) => {
                    const input = e.inputBuffer.getChannelData(0);
                    const down = downsample(input, sourceRate, 16000);
                    for (let i = 0; i < down.length; i++) recordedSamples.push(down[i]);
                };

                source.connect(recProcessor);
                const dummyGain = sampleCtx.createGain();
                dummyGain.gain.value = 0;
                recProcessor.connect(dummyGain);
                dummyGain.connect(sampleCtx.destination);

                await new Promise(r => setTimeout(r, 3500));

                recProcessor.disconnect();
                source.disconnect();
                if (!micStream) sampleCtx.close();

                enrollBtn.innerText = '⚙️ Computing neural voiceprint...';

                const pcm16 = new Int16Array(recordedSamples.length);
                for (let i = 0; i < recordedSamples.length; i++) {
                    let s = Math.max(-1, Math.min(1, recordedSamples[i]));
                    pcm16[i] = s < 0 ? s * 0x8000 : s * 0x7FFF;
                }

                let binary = '';
                const bytes = new Uint8Array(pcm16.buffer);
                const chunkLen = 8192;
                for (let i = 0; i < bytes.length; i += chunkLen) {
                    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunkLen));
                }
                const b64 = btoa(binary);

                const res = await fetch('/api/voiceprint/enroll', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ audio_b64: b64 })
                });
                const resData = await res.json();
                if (resData.status === 'ok') {
                    appendLog('system', '✅ Voiceprint enrolled successfully for Mark! Secondary talkers and background voices will now be filtered out.');
                } else {
                    appendLog('system', `⚠️ Enrollment issue: ${resData.message}`);
                }
                await fetchVoiceprintStatus();
            } catch(e) {
                appendLog('system', `❌ Enrollment failed: ${e.message}`);
                alert("Enrollment failed: " + e.message + ". Please allow microphone access.");
            } finally {
                isEnrolling = false;
            }
        }

        function appendLog(role, text) {
            const logBox = document.getElementById('transcript-log');
            const div = document.createElement('div');
            const r = (role || '').toLowerCase();
            let displayRole = role.toUpperCase();
            if (r === 'user' || r === 'mark') {
                displayRole = 'MARK';
                div.className = 'log-line user mark';
            } else if (r === 'assistant' || r === 'violett') {
                displayRole = 'VIOLETT';
                div.className = 'log-line assistant violett';
            } else {
                div.className = `log-line ${role}`;
            }
            const timeStr = new Date().toLocaleTimeString();
            div.innerText = `[${timeStr}] [${displayRole}] ${text}`;
            logBox.appendChild(div);
            logBox.scrollTop = logBox.scrollHeight;
        }

        function downsample(buffer, fromRate, toRate = 16000) {
            if (fromRate === toRate) return buffer;
            const ratio = fromRate / toRate;
            const newLength = Math.round(buffer.length / ratio);
            const result = new Float32Array(newLength);
            let offsetResult = 0;
            let offsetBuffer = 0;
            while (offsetResult < result.length) {
                const nextOffsetBuffer = Math.round((offsetResult + 1) * ratio);
                let accum = 0, count = 0;
                for (let i = offsetBuffer; i < nextOffsetBuffer && i < buffer.length; i++) {
                    accum += buffer[i];
                    count++;
                }
                result[offsetResult] = count > 0 ? accum / count : 0;
                offsetResult++;
                offsetBuffer = nextOffsetBuffer;
            }
            return result;
        }

        let currentGenId = 0;
        let activeGenerationId = -1;

        function play24kPcmChunk(base64Data, genId, receipt) {
            // Drop stale chunks from interrupted turns to eliminate double-talking
            if (genId !== undefined && genId < currentGenId) {
                return;
            }
            if (!playbackCtx) {
                try {
                    playbackCtx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 24000 });
                } catch(e) {
                    playbackCtx = new (window.AudioContext || window.webkitAudioContext)();
                }
            }
            if (playbackCtx.state === 'suspended') {
                playbackCtx.resume();
            }
            const curTime = playbackCtx.currentTime;

            // Allow a short scheduling cushion at the start of a voice turn.
            if (genId !== undefined && genId !== activeGenerationId) {
                activeGenerationId = genId;
                nextPlayTime = Math.max(nextPlayTime, curTime + 0.040);
            }

            const binaryStr = atob(base64Data);
            let rawBytes = new Uint8Array(binaryStr.length);
            for (let i = 0; i < binaryStr.length; i++) rawBytes[i] = binaryStr.charCodeAt(i);

            // Prepend any leftover byte from a previous split chunk
            if (pcmRemainder && pcmRemainder.length > 0) {
                const combined = new Uint8Array(pcmRemainder.length + rawBytes.length);
                combined.set(pcmRemainder);
                combined.set(rawBytes, pcmRemainder.length);
                rawBytes = combined;
                pcmRemainder = null;
            }

            // Defensively guard against odd byte length (ensures strict 16-bit alignment)
            const odd = rawBytes.length % 2;
            if (odd !== 0) {
                pcmRemainder = rawBytes.slice(rawBytes.length - odd);
                rawBytes = rawBytes.slice(0, rawBytes.length - odd);
            }

            if (rawBytes.length === 0) return;

            // Aligned 16-bit integer view
            const int16 = new Int16Array(rawBytes.buffer, rawBytes.byteOffset, rawBytes.length / 2);
            const float32 = new Float32Array(int16.length);
            for (let i = 0; i < int16.length; i++) {
                float32[i] = int16[i] / 32768.0;
            }

            const audioBuffer = playbackCtx.createBuffer(1, float32.length, 24000);
            audioBuffer.copyToChannel(float32, 0);

            const sourceNode = playbackCtx.createBufferSource();
            sourceNode.buffer = audioBuffer;
            sourceNode.connect(playbackCtx.destination);

            // Sequential scheduling: MUST start at nextPlayTime (or curTime if nextPlayTime fell behind)
            // NEVER start earlier than nextPlayTime, which prevents chunks from ever overlapping!
            const startTime = Math.max(curTime + 0.005, nextPlayTime);
            sourceNode.start(startTime);
            if (receipt && !receipt.pending && typeof playbackCtx.getOutputTimestamp === 'function') {
                const voiced = int16.findIndex(sample => Math.abs(sample) > 128);
                if (voiced >= 0) {
                    receipt.pending = true;
                    const firstSample = startTime + voiced / 24000;
                    const reportPlayback = () => {
                        if (voiceReceipt !== receipt || !socketReady || playbackCtx.state !== 'running'
                                || performance.now() - receipt.speechEnd > 60000) return;
                        const stamp = playbackCtx.getOutputTimestamp();
                        if (stamp.contextTime < firstSample || stamp.performanceTime <= 0) {
                            setTimeout(reportPlayback, 12);
                            return;
                        }
                        const outputAt = stamp.performanceTime - (stamp.contextTime - firstSample) * 1000;
                        const elapsed = outputAt - receipt.speechEnd;
                        if (elapsed > 0 && elapsed <= 60000) ws.send(JSON.stringify({
                            type: 'voice_latency', turn_id: receipt.id, elapsed_ms: elapsed,
                            method: 'browser_output_clock'
                        }));
                        voiceReceipt = null;
                    };
                    setTimeout(reportPlayback, Math.max(0, (firstSample - curTime) * 1000));
                }
            }
            nextPlayTime = startTime + audioBuffer.duration;

            activeSources.push(sourceNode);
            sourceNode.onended = () => {
                const idx = activeSources.indexOf(sourceNode);
                if (idx > -1) activeSources.splice(idx, 1);
            };
        }

        function stopPlayback() {
            voiceReceipt = null;
            for (const s of activeSources) {
                try {
                    s.onended = null;
                    s.stop(0);
                    s.disconnect();
                } catch(e) {}
            }
            activeSources = [];
            pcmRemainder = null;
            nextPlayTime = 0;
            activeGenerationId = -1;
        }

        async function toggleAudioSession() {
            if (isRecording) {
                stopVoiceCapture();
                closeVoiceSocket();
            } else {
                startVoiceCapture();
            }
        }

        function ensureWebSocketConnected() {
            if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
                return;
            }
            try {
                const protocol = location.protocol === "https:" ? "wss:" : "ws:";
                ws = new WebSocket(`${protocol}//${window.location.host}/ws/audio?engine=local&claude=${claudeAssistance.checked ? '1' : '0'}`);
                socketReady = false;
                ws.binaryType = "arraybuffer";

                ws.onopen = () => {
                    console.log("WebSocket connected to VIOLETT Neural Hub");
                    const status = document.getElementById('session-status');
                    if (!isRecording && status) {
                        status.innerText = "Connecting to voice engine…";
                    }
                    if (heartbeatInterval) clearInterval(heartbeatInterval);
                    heartbeatInterval = setInterval(() => {
                        if (ws && ws.readyState === WebSocket.OPEN) {
                            ws.send(JSON.stringify({ type: "ping" }));
                        }
                    }, 10000);
                };

                ws.onmessage = (event) => {
                    if (typeof event.data === "string") {
                        const msg = JSON.parse(event.data);
                        if (msg.type === "ready") {
                            socketReady = true;
                            setClaudeAssistance();
                            document.getElementById('session-status').innerText = isRecording ? 'Listening' : 'Voice ready';
                        } else if (msg.type === "pong") {
                            return;
                        } else if (msg.type === "text") {
                            if (msg.role === 'Mark') {
                                voiceReceipt = msg.turn_id && isRecording && lastInputSpeechEnd !== null
                                    ? {id: msg.turn_id, speechEnd: lastInputSpeechEnd, pending: false} : null;
                                lastInputSpeechEnd = null;
                            }
                            appendLog(msg.role || 'violett', msg.content);
                        } else if (msg.type === "reply_flag") {
                            const dialog = document.getElementById('reply-flag-dialog');
                            dialog.dataset.flagId = msg.id;
                            document.getElementById('reply-flag-preview').textContent =
                                msg.reply.length > 260 ? msg.reply.slice(0, 260) + '…' : msg.reply;
                            document.getElementById('reply-flag-reason').value = '';
                            if (!dialog.open) dialog.showModal();
                        } else if (msg.type === "status") {
                            const status = document.getElementById('session-status');
                            if (status && isRecording) status.innerText = msg.message;
                            if (msg.state === "error") {
                                if (status) status.innerText = msg.message;
                                appendLog('system', msg.message);
                            } else if (msg.state === "feedback" || msg.state === "continuation") {
                                appendLog('system', msg.message);
                            } else if (msg.state === "brain") {
                                const brainTag = document.getElementById("active-brain-tag");
                                if (brainTag) brainTag.innerText = msg.message;
                                appendLog('system', msg.message);
                            } else if (msg.state === "tool") {
                                const proj = document.getElementById("tool-projector");
                                if (proj) proj.innerText = msg.message;
                                appendLog('system', msg.message);
                            } else if (msg.state === "hearing") {
                                const orb = document.getElementById('voice-orb');
                                if (orb) orb.className = "orb hearing";
                            } else if (msg.state === "speaking") {
                                const orb = document.getElementById('voice-orb');
                                if (orb) orb.className = "orb speaking";
                            } else if (msg.state === "ignored") {
                                appendLog('system', '🛡️ Voice Isolation: ' + msg.message);
                                const orb = document.getElementById('voice-orb');
                                if (orb) orb.className = "orb";
                            } else {
                                const orb = document.getElementById('voice-orb');
                                if (orb && !isRecording) orb.className = "orb";
                            }
                        } else if (msg.type === "audio") {
                            if (!playbackCtx) {
                                try {
                                    playbackCtx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 24000 });
                                } catch(e) {}
                            }
                            if (playbackCtx && playbackCtx.state === 'suspended') {
                                playbackCtx.resume();
                            }
                            const receipt = msg.turn_id && msg.turn_id === voiceReceipt?.id ? voiceReceipt : null;
                            play24kPcmChunk(msg.data, msg.gen_id, receipt);
                        } else if (msg.type === "interrupted") {
                            if (msg.gen_id) currentGenId = Math.max(currentGenId, msg.gen_id);
                            else currentGenId++;
                            stopPlayback();
                            appendLog('interrupt', 'Playback interrupted.');
                            const orb = document.getElementById('voice-orb');
                            if (orb) orb.className = "orb";
                        } else if (msg.type === "tool_call") {
                            if (msg.tool === "web_sources") {
                                const entry = document.createElement('div');
                                entry.className = 'log-line system';
                                entry.append('Web sources: ');
                                for (const source of msg.args.sources || []) {
                                    try {
                                        const url = new URL(source.url);
                                        if (url.protocol !== 'https:' && url.protocol !== 'http:') continue;
                                        const link = document.createElement('a');
                                        link.href = url.href;
                                        link.textContent = source.title;
                                        link.target = '_blank';
                                        link.rel = 'noopener noreferrer';
                                        entry.append(link, ' · ');
                                    } catch (err) {}
                                }
                                const log = document.getElementById('transcript-log');
                                log.appendChild(entry);
                                log.scrollTop = log.scrollHeight;
                                return;
                            }
                            if (msg.tool === "action_preview") {
                                pendingActionId = msg.args.id;
                                document.getElementById('action-description').textContent = msg.args.description;
                                document.getElementById('action-content').textContent = msg.args.content;
                                document.getElementById('action-preview').hidden = false;
                                return;
                            }
                            if (msg.tool === "action_result") {
                                appendLog('system', msg.args.message);
                                return;
                            }
                            if (msg.tool === "action_history") {
                                renderActionHistory(msg.args.actions || []);
                                return;
                            }
                            const proj = document.getElementById("tool-projector");
                            if (proj) proj.innerText = `⚙️ ${msg.tool}: ${JSON.stringify(msg.args)}`;
                            appendLog('system', `⚙️ Live Tool Invoked: ${msg.tool}(${JSON.stringify(msg.args)})`);
                        }
                    }
                };

                ws.onclose = (event) => {
                    clearAction();
                    socketReady = false;
                    clearInterval(heartbeatInterval);
                    stopPlayback();
                    currentGenId = 0;
                    if (event.code === 1013) {
                        const status = document.getElementById('session-status');
                        const message = status.innerText;
                        stopVoiceCapture();
                        status.innerText = message;
                    } else if (isRecording) {
                        setTimeout(() => { if (isRecording) ensureWebSocketConnected(); }, 2500);
                    }
                };

                ws.onerror = (err) => {
                    console.warn("WebSocket notice:", err);
                };
            } catch(e) {
                console.warn("WebSocket init error:", e);
            }
        }

        async function startVoiceCapture() {
            const btn = document.getElementById('session-btn');
            const orb = document.getElementById('voice-orb');
            const status = document.getElementById('session-status');

            if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
                status.innerText = "⚠️ Microphone API unavailable. Please open http://localhost:8765 in Chrome or Edge.";
                appendLog('system', "❌ MediaDevices API not found. Please access http://localhost:8765 directly in Chrome or Edge.");
                alert("Microphone not available. Please access http://localhost:8765 directly in Chrome or Edge.");
                return;
            }

            btn.innerText = "Requesting Mic...";
            status.innerText = "Please click 'Allow' on the browser microphone prompt...";
            appendLog('system', "Requesting microphone permission in browser...");

            try {
                micStream = await navigator.mediaDevices.getUserMedia({
                    audio: {
                        echoCancellation: true,
                        noiseSuppression: true,
                        autoGainControl: true,
                    }
                });

                if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
                if (audioCtx.state === 'suspended') await audioCtx.resume();
                const sourceRate = audioCtx.sampleRate;

                if (!playbackCtx) {
                    try {
                        playbackCtx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 24000 });
                    } catch(e) {
                        playbackCtx = new (window.AudioContext || window.webkitAudioContext)();
                    }
                }
                if (playbackCtx.state === 'suspended') await playbackCtx.resume();
                nextPlayTime = playbackCtx.currentTime;
                isTurnStart = true;
                currentGenId = 0;

                ensureWebSocketConnected();

                isRecording = true;
                btn.innerText = "Disconnect Voice";
                btn.className = "btn btn-stop";
                orb.className = "orb";
                status.innerText = socketReady ? 'Listening' : 'Connecting to voice engine…';

                const source = audioCtx.createMediaStreamSource(micStream);
                processor = audioCtx.createScriptProcessor(1024, 1, 1);
                audioAccumulator = [];
                let lastPlayingState = false;

                processor.onaudioprocess = (e) => {
                    if (!isRecording || !socketReady || !ws || ws.readyState !== WebSocket.OPEN) return;
                    if (audioCtx && audioCtx.state === 'suspended') audioCtx.resume();
                    if (playbackCtx && playbackCtx.state === 'suspended') playbackCtx.resume();

                    const inputFloat32 = e.inputBuffer.getChannelData(0);

                    let sum = 0;
                    for (let i = 0; i < inputFloat32.length; i++) sum += inputFloat32[i] * inputFloat32[i];
                    const rms = Math.sqrt(sum / inputFloat32.length);

                    const isPlayingAudio = playbackCtx && (playbackCtx.currentTime < nextPlayTime || activeSources.length > 0);
                    if (!isPlayingAudio && rms >= 0.012) {
                        let i = inputFloat32.length - 1;
                        while (i >= 0 && Math.abs(inputFloat32[i]) < 0.012) i--;
                        if (i >= 0) lastInputSpeechEnd = performance.now() - (inputFloat32.length - 1 - i) * 1000 / sourceRate;
                    }
                    if (isPlayingAudio !== lastPlayingState) {
                        lastPlayingState = isPlayingAudio;
                        try { ws.send(JSON.stringify({ type: "playback_state", is_playing: isPlayingAudio })); } catch(err){}
                    }

                    const meter = document.getElementById('mic-meter');
                    if (meter) {
                        const pct = Math.min(100, Math.round(rms * 2500));
                        meter.style.width = `${pct}%`;
                    }
                    if (orb) {
                        const scale = 1.0 + Math.min(0.25, rms * 10);
                        orb.style.transform = `scale(${scale})`;
                    }

                    const downsampled = downsample(inputFloat32, sourceRate, 16000);
                    for (let i = 0; i < downsampled.length; i++) {
                        audioAccumulator.push(downsampled[i]);
                    }

                    while (audioAccumulator.length >= 320) {
                        const slice = audioAccumulator.splice(0, 320);
                        const pcm16 = new Int16Array(slice.length);
                        for (let i = 0; i < slice.length; i++) {
                            let s = Math.max(-1, Math.min(1, slice[i]));
                            pcm16[i] = s < 0 ? s * 0x8000 : s * 0x7FFF;
                        }
                        if (ws && ws.readyState === WebSocket.OPEN) {
                            ws.send(pcm16.buffer);
                        }
                    }
                };

                source.connect(processor);
                const muteGain = audioCtx.createGain();
                muteGain.gain.value = 0.0;
                processor.connect(muteGain);
                muteGain.connect(audioCtx.destination);

            } catch (err) {
                console.error("Microphone error", err);
                const btn = document.getElementById('session-btn');
                const status = document.getElementById('session-status');
                if (btn) { btn.innerText = "Start Voice Conversation"; btn.className = "btn"; }
                if (status) status.innerText = "⚠️ Mic Access Failed: " + err.message + ". Check URL bar permission!";
                appendLog('system', "❌ Microphone error: " + err.message + ". Please click the microphone icon in your browser URL bar to allow access.");
                stopVoiceCapture();
            }
        }

        function stopVoiceCapture() {
            isRecording = false;
            const btn = document.getElementById('session-btn');
            const orb = document.getElementById('voice-orb');
            const status = document.getElementById('session-status');
            const meter = document.getElementById('mic-meter');

            audioAccumulator = [];
            if (processor) { processor.disconnect(); processor = null; }
            if (micStream) { micStream.getTracks().forEach(t => t.stop()); micStream = null; }

            if (btn) { btn.innerText = "Start Voice Conversation"; btn.className = "btn"; }
            if (orb) { orb.className = "orb"; orb.style.transform = "scale(1.0)"; }
            if (meter) meter.style.width = "0%";
            if (status) status.innerText = "Voice Inactive — WebSocket Ready for Text & Audio Streaming";
        }

        function handleTextKey(e) {
            if (e.key === 'Enter') {
                e.preventDefault();
                sendTextMessage();
            }
        }

        function waitForVoiceReady() {
            if (socketReady) return Promise.resolve();
            if (!ws) return Promise.reject(new Error('Unable to connect to voice engine.'));
            const socket = ws;
            return new Promise((resolve, reject) => {
                function finish(error) {
                    clearTimeout(timeout);
                    socket.removeEventListener('message', onMessage);
                    socket.removeEventListener('close', onClose);
                    if (error) reject(error);
                    else resolve();
                }
                function onMessage(event) {
                    if (typeof event.data === 'string' && JSON.parse(event.data).type === 'ready') {
                        finish();
                    }
                }
                function onClose() {
                    finish(new Error('Voice engine unavailable.'));
                }
                const timeout = setTimeout(() => finish(new Error('Voice engine did not become ready.')), 20000);
                socket.addEventListener('message', onMessage);
                socket.addEventListener('close', onClose);
            });
        }

        async function sendTextMessage() {
            const input = document.getElementById('text-prompt-input');
            const sendBtn = document.getElementById('send-prompt-btn');
            const isMuted = document.getElementById('mute-speech-checkbox').checked;
            const promptText = input.value.trim();
            if (!promptText) return;
            sendBtn.disabled = true;
            try {
                if (!isMuted) {
                    if (!playbackCtx) {
                        playbackCtx = new (window.AudioContext || window.webkitAudioContext)();
                    }
                    if (playbackCtx.state === 'suspended') await playbackCtx.resume();
                }
                ensureWebSocketConnected();
                await waitForVoiceReady();
                if (!socketReady) throw new Error('Voice engine changed.');
                ws.send(JSON.stringify({ type: 'text_prompt', text: promptText, mute_speech: isMuted }));
                input.value = '';
            } catch (err) {
                appendLog('system', err.message);
            } finally {
                sendBtn.disabled = false;
                input.focus();
            }
        }
    </script>
</body>
</html>
"""


def run():
    uvicorn.run(app, host="0.0.0.0", port=8765, log_level="info")


if __name__ == "__main__":
    run()
