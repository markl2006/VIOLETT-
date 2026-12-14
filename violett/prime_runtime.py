"""Prime host orchestration around the existing local cognitive and voice pipeline."""

import asyncio
from collections import OrderedDict
from contextlib import closing
from dataclasses import dataclass, field
from functools import partial
import io
import logging
from pathlib import Path
import re
import sqlite3
import time
import wave

from violett.prime_history import ConversationHistory


logger = logging.getLogger("violett.prime")
MAX_ACTIVE_TURNS = 8
MAX_CACHED_CONVERSATIONS = 24
SPEECH_INPUT_RATE = 16000
TURN_SECONDS = 120
WARMUP_RETRY_DELAYS = (0, 2, 6, 15)


@dataclass
class LiveTurn:
    row: object
    device_id: str
    events: list = field(default_factory=list)
    deltas: list = field(default_factory=list)
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task | None = None
    stop: bool = False
    finished: bool = False

    def emit(self, name, data):
        if name == "delta":
            self.deltas.append(data["text"])
        self.events.append((name, data))
        self.changed.set()
        self.changed = asyncio.Event()

    def accepted(self):
        return {key: self.row[key] for key in ("request_id", "user_id", "assistant_id", "attempt")}


class PrimeRuntime:
    def __init__(self, state_dir, access):
        self.access = access
        self.history = ConversationHistory(state_dir / "conversations.sqlite3")
        self.sessions = OrderedDict()
        self.active = {}
        self.action_in_progress = set()
        self.warmup = None
        self.gpu_transition = None
        self.guard = None
        self.stopping = False
        self.engine = None
        self._gpu_pause_file = state_dir / "gpu-paused"
        self._gpu_pause_requested = asyncio.Event()
        self.gpu_state = "paused" if self._gpu_pause_file.is_file() else "active"
        self.ready = {
            "model": None, "model_loaded": False, "gpu_available": None, "gpu": None,
            "inference_ready": False, "memory_ready": False, "asr_ready": False,
            "tts_ready": False, "stage": "gpu_paused" if self.gpu_state == "paused" else "starting",
        }
        self.speech_lock = asyncio.Lock()
        self.asr_lock = asyncio.Lock()

    def start(self):
        self.history.initialize()
        self.warmup = asyncio.create_task(self._warm())
        self.guard = asyncio.create_task(self._check_device_sessions())

    def status(self):
        gpu_enabled = self.gpu_state == "active"
        asr_ready = gpu_enabled and self.ready["asr_ready"]
        return {
            **self.ready, "process_alive": True, "accepting_requests": not self.stopping,
            "gpu_state": self.gpu_state,
            "inference_ready": gpu_enabled and self.ready["inference_ready"],
            "asr_ready": asr_ready, "voice_ready": asr_ready and self.ready["tts_ready"],
            "active_turns": len(self.active),
            "inference_samples": self.engine.inference_scheduler.calls["prime"] if self.engine else 0,
        }

    def set_gpu_paused(self, paused):
        if self.stopping:
            raise RuntimeError("Prime is shutting down.")
        if paused:
            if self.gpu_state in {"pausing", "paused"}:
                return
            self._gpu_pause_file.touch()
            self.gpu_state = "pausing"
            self._gpu_pause_requested.set()
            turns = tuple(self.active.values())
            for turn in turns:
                self.stop_turn(turn)
            self.gpu_transition = asyncio.create_task(self._pause_gpu(turns, self.warmup))
        else:
            if self.gpu_state in {"active", "resuming"}:
                return
            if self.gpu_state != "paused":
                raise RuntimeError("Finish pausing the GPU before resuming it.")
            self._gpu_pause_file.unlink(missing_ok=True)
            self._gpu_pause_requested.clear()
            self.gpu_state = "resuming"
            self.ready["stage"] = "starting"
            self.warmup = asyncio.create_task(self._resume_gpu(self.warmup))

    async def _pause_gpu(self, turns, warmup):
        tasks = [turn.task for turn in turns]
        if warmup is not None:
            tasks.append(warmup)
        await asyncio.gather(*tasks, return_exceptions=True)
        try:
            async with self.asr_lock:
                for session in self.sessions.values():
                    session.llm = None
                if self.engine is not None:
                    await asyncio.to_thread(self.engine.release_prime_gpu_models)
        except Exception as exc:
            self.ready.update(model_loaded=None, inference_ready=False, asr_ready=False, stage="gpu_pause_failed")
            self.gpu_state = "pause_failed"
            logger.warning("Prime GPU pause failed (%s)", type(exc).__name__)
        else:
            self.ready.update(model_loaded=False, inference_ready=False, asr_ready=False, stage="gpu_paused")
            self.gpu_state = "paused"
            logger.info("Prime GPU paused")

    async def _resume_gpu(self, warmup):
        if warmup is not None:
            await asyncio.gather(warmup, return_exceptions=True)
        if self.gpu_state == "resuming":
            await self._warm()
        if self.gpu_state == "resuming":
            self.gpu_state = "active"
            logger.info("Prime GPU resumed (inference=%s)", self.ready["inference_ready"])

    def _load_qwen(self):
        from violett import local_s2s_engine
        from violett.hardware import get_gpu_telemetry
        # The engine registers its CUDA DLL directories before llama.cpp imports.
        from llama_cpp import llama_supports_gpu_offload
        import torch

        gpu = get_gpu_telemetry()
        self.ready["gpu"] = None if "error" in gpu else gpu["name"]
        self.ready["gpu_available"] = bool(torch.cuda.is_available() and llama_supports_gpu_offload())
        self.engine = local_s2s_engine
        model = self.engine.get_llama()
        self.ready["model"] = Path(model.model_path).name
        self.ready["model_loaded"] = True
        # Execute a native decode promptly so readiness covers more than file loading.
        probe = model.create_completion("One plus one is", max_tokens=1, temperature=0)
        if probe["usage"]["completion_tokens"] < 1:
            raise RuntimeError("Model produced no readiness token.")

    @staticmethod
    def _check_memory():
        from memory import unified_memory

        with closing(unified_memory.get_db_connection()) as db:
            db.execute("SELECT 1 FROM archived_sessions LIMIT 1").fetchone()

    @staticmethod
    async def _warm_speech():
        from violett.local_lily_converter import synthesize_local_voice

        audio, _ = await synthesize_local_voice("Violett is ready.")
        if not audio:
            raise RuntimeError("Speech warmup produced no samples.")

    async def _warm_component(self, flag, name, load):
        if self.ready[flag]:
            return
        try:
            await load()
        except Exception as exc:
            logger.warning("Prime %s warmup failed (%s)", name, type(exc).__name__)
        else:
            self.ready[flag] = True

    async def _warm(self):
        for attempt, delay in enumerate(WARMUP_RETRY_DELAYS, start=1):
            if delay:
                try:
                    await asyncio.wait_for(self._gpu_pause_requested.wait(), timeout=delay)
                except TimeoutError:
                    pass
            if self.stopping:
                return
            if self.gpu_state in {"active", "resuming"} and not self.ready["inference_ready"]:
                self.ready["stage"] = "starting"
                await self._warm_component("inference_ready", "model", partial(asyncio.to_thread, self._load_qwen))
                self.ready["stage"] = "ready" if self.ready["inference_ready"] else "inference_unavailable"
            await self._warm_component("memory_ready", "memory", partial(asyncio.to_thread, self._check_memory))
            if self.gpu_state in {"active", "resuming"} and self.engine is not None:
                await self._warm_component(
                    "asr_ready", "speech recognition", partial(asyncio.to_thread, self.engine.get_whisper),
                )
            await self._warm_component("tts_ready", "speech synthesis", self._warm_speech)
            if self.gpu_state == "pausing":
                break
            required = ("memory_ready", "tts_ready")
            if self.gpu_state in {"active", "resuming"}:
                required += ("inference_ready", "asr_ready")
            if all(self.ready[key] for key in required):
                break
        logger.info("Prime warmup: inference=%s GPU=%s memory=%s ASR=%s TTS=%s rounds=%d",
                    self.ready["inference_ready"], self.ready["gpu_available"], self.ready["memory_ready"],
                    self.ready["asr_ready"], self.ready["tts_ready"], attempt)

    async def _check_device_sessions(self):
        while True:
            await asyncio.sleep(2)
            for turn in tuple(self.active.values()):
                try:
                    if not self.access.device_is_active(turn.device_id):
                        self.stop_turn(turn)
                except (OSError, sqlite3.Error) as exc:
                    logger.warning("Could not refresh device status (%s)", type(exc).__name__)

    def get_conversation(self, conversation):
        conversation_id = conversation["id"]
        active = self.active.get(conversation_id)
        messages = []
        rows = self.history.turns(conversation_id)
        for row in rows:
            request_id = row["request_id"]
            current = active is not None and active.row["request_id"] == request_id
            reply = "".join(active.deltas) if current else row["assistant_text"]
            messages.extend((
                {"id": row["user_id"], "request_id": request_id, "role": "user",
                 "text": row["user_text"], "status": "complete", "attempt": row["attempt"]},
                {"id": row["assistant_id"], "request_id": request_id, "role": "assistant",
                 "text": reply, "status": row["status"], "attempt": row["attempt"],
                 "retryable": row["status"] == "failed" and row["seq"] == rows[-1]["seq"]},
            ))
        session = self.sessions.get(conversation_id)
        return {
            **conversation, "messages": messages,
            "active_request_id": active.row["request_id"] if active else None,
            "active_attempt": active.row["attempt"] if active else None,
            "pending_action": session.pending_action_preview() if session else None,
        }

    def _session(self, conversation_id):
        if conversation_id not in self.sessions:
            session = self.engine.LocalS2SSession(
                f"prime-web-{conversation_id}", personal_history=True, text_only=True,
            )
            session.restore_text_history([
                (row["user_text"], row["assistant_text"], bool(row["private"]))
                for row in self.history.turns(conversation_id)
                if row["status"] == "complete" and row["assistant_text"]
            ])
            self.sessions[conversation_id] = session
        self.sessions.move_to_end(conversation_id)
        if len(self.sessions) > MAX_CACHED_CONVERSATIONS:
            for key in self.sessions:
                if key not in self.active and key not in self.action_in_progress:
                    del self.sessions[key]
                    break
        session = self.sessions[conversation_id]
        if session.llm is None:
            session.llm = self.engine.get_llama()
        return session

    def accept(self, row, device_id, allow_cloud):
        turn = LiveTurn(row, device_id)
        turn.emit("accepted", turn.accepted())
        self.active[row["conversation_id"]] = turn
        turn.task = asyncio.create_task(self._generate(turn, allow_cloud))
        return turn

    async def _generate(self, turn, allow_cloud):
        row = turn.row
        conversation_id = row["conversation_id"]
        started = time.perf_counter()
        first_delta_ms = None
        status, reply, private = "failed", "", False
        session = None

        def on_delta(append, text):
            nonlocal first_delta_ms
            append(text)
            if first_delta_ms is None:
                first_delta_ms = round((time.perf_counter() - started) * 1000)
            turn.emit("delta", {"text": text})

        def on_tool(name, details):
            if name == "action_preview":
                turn.emit("action", details)
            elif name in {"open_vault_note", "search_vault", "web_sources", "action_history"}:
                turn.emit("source", {"kind": name, **details})

        def on_status(kind, message):
            if kind == "error":
                turn.emit("warning", {"message": message})

        try:
            if not turn.stop:
                session = self._session(conversation_id)
                session.on_tool = on_tool
                session.on_status = on_status
                session.allow_claude = allow_cloud
                with self.history.stream_writer(conversation_id, row["request_id"], row["attempt"]) as append:
                    session.on_delta = partial(on_delta, append)
                    async with asyncio.timeout(TURN_SECONDS):
                        reply = await session.handle_text_prompt(row["user_text"], mute_speech=True)
                private = session.reply_is_private(reply)
            # A stop can arrive while the completed reply is being checkpointed.
            status = "cancelled" if turn.stop and not reply else "complete"
        except TimeoutError:
            turn.emit("error", {"message": "The response took too long. Try a shorter request."})
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        except Exception as exc:
            logger.warning("Prime request failed (%s)", type(exc).__name__)
            turn.emit("error", {"message": "Prime could not finish this response. Try again."})
        finally:
            if session:
                session.on_delta = session.on_tool = session.on_status = None
                session.allow_claude = False
            if status != "complete":
                reply = "".join(turn.deltas).strip()
            try:
                self.history.finish(conversation_id, row["request_id"], status, reply, private, attempt=row["attempt"])
            except Exception as exc:
                status = "failed"
                logger.error("Could not persist browser turn (%s)", type(exc).__name__)
                turn.emit("error", {"message": "Prime could not save this response."})
            turn.emit("done", {"status": status, "attempt": row["attempt"], "first_delta_ms": first_delta_ms,
                               "elapsed_ms": round((time.perf_counter() - started) * 1000)})
            turn.finished = True
            self.active.pop(conversation_id, None)

    def stop_turn(self, turn):
        turn.stop = True
        session = self.sessions.get(turn.row["conversation_id"])
        if session:
            session.stop_speaking()

    async def close(self):
        self.stopping = True
        self._gpu_pause_requested.set()
        if self.guard:
            self.guard.cancel()
        turns = tuple(self.active.values())
        for turn in turns:
            self.stop_turn(turn)
        tasks = [turn.task for turn in turns]
        if self.gpu_transition is not None and not self.gpu_transition.done():
            tasks.append(self.gpu_transition)
        if tasks:
            await asyncio.wait(tasks, timeout=12)
        # A pending pause shares the startup task and releases GPU resources after it returns.
        if self.gpu_state != "pausing" and self.warmup and not self.warmup.done():
            self.warmup.cancel()

    async def transcribe(self, raw):
        import numpy as np

        def recognize():
            audio = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
            text, no_speech = self.engine.transcribe_local_audio(self.engine.get_whisper(), audio)
            cleaned = re.sub(r"[^\w\s]", "", text).lower().strip()
            if (no_speech > 0.60 or len(cleaned) < 2 or cleaned in {
                "thanks for watching", "subtitles by", "translated by", "mbc", "amaraorg",
                "silence", "music", "laughter", "applause",
            }):
                return ""
            verifier = self.engine.SpeakerVerifier.get_instance()
            if verifier.is_enrolled() and not verifier.verify(audio)[0]:
                return ""
            return text

        async with self.asr_lock:
            return await self.engine._model_call(recognize)

    async def speech(self, text, prompt):
        from violett.local_lily_converter import conversation_delivery, spoken_sentences, synthesize_local_voice

        output = io.BytesIO()
        text = re.sub(r"(?s)```.*?```", " ", text[:6000])
        delivery = conversation_delivery(prompt)
        async with self.speech_lock:
            with wave.open(output, "wb") as wav:
                wav.setparams((1, 2, 24000, 0, "NONE", ""))
                start = 0
                sentences = []
                for sentence, start in spoken_sentences(text):
                    sentences.append(sentence)
                if text[start:].strip():
                    sentences.append(text[start:].strip())
                for index, sentence in enumerate(sentences):
                    pcm, rate = await synthesize_local_voice(
                        sentence, sentence_index=index, delivery=delivery,
                        pause_ms=180 if index < len(sentences) - 1 else 0,
                    )
                    if rate != 24000:
                        raise RuntimeError("Unexpected voice sample rate.")
                    wav.writeframes(pcm)
        return output.getvalue()
