"""A local LFM3 audio session backed by llama.cpp's Realtime WebSocket."""

import asyncio
import base64
from collections import deque
from dataclasses import dataclass, field
import inspect
import logging
import os
import time

import aiohttp
import numpy as np


NATIVE_VOICE = "Violett (LFM3)"
SAMPLE_RATE_IN = 16_000
SAMPLE_RATE_OUT = 24_000
VAD_FRAME_BYTES = 1024  # 512 PCM16 samples at 16 kHz, or 32 ms.
DEFAULT_END_SILENCE_MS = 416
MAX_TURN_FRAMES = 750
INSTRUCTIONS = (
    "Respond with interleaved text and audio. You are Violett, a calm, warm assistant. "
    "Answer the user's request directly in one or two natural sentences. Speak clearly and gently. "
    "You have no tools. Reply in plain language."
)

logger = logging.getLogger("violett.native_s2s")


def _load_vad():
    from silero_vad import load_silero_vad

    return load_silero_vad(onnx=True)


@dataclass
class _Response:
    generation: int
    done: asyncio.Future
    started_at: float
    mute_speech: bool
    provider_id: str | None = None
    text: list[str] = field(default_factory=list)
    sent_audio: bool = False


class NativeS2SSession:
    """Stream confirmed speech to a local model, then request a spoken reply."""

    def __init__(
        self, session_id, *, on_text=None, on_audio=None, on_status=None,
        on_interrupt=None, on_mic_level=None,
    ):
        self.session_id = session_id
        self.on_text = on_text
        self.on_audio = on_audio
        self.on_status = on_status
        self.on_interrupt = on_interrupt
        self.on_mic_level = on_mic_level
        self._client = None
        self._ws = None
        self._reader = None
        self._interrupt = None
        self._response = None
        self._generation_id = 0
        self._closed = False
        self._input_lock = asyncio.Lock()
        self._vad = None
        self._audio = bytearray()
        self._preroll = deque(maxlen=6)
        self._speech_run = 0
        self._turn_frames = 0
        self._silent_frames = 0
        self._turn_end_frames = DEFAULT_END_SILENCE_MS // 32
        self._playing = False

    async def start(self):
        try:
            port = int(os.environ.get("VIOLETT_NATIVE_PORT", "8081"))
            if not 1 <= port <= 65535:
                raise ValueError("port out of range")
        except ValueError as exc:
            raise RuntimeError("VIOLETT_NATIVE_PORT must be an integer from 1 to 65535.") from exc
        try:
            silence_ms = int(os.environ.get("VIOLETT_NATIVE_END_SILENCE_MS", str(DEFAULT_END_SILENCE_MS)))
            if not 160 <= silence_ms <= 800:
                raise ValueError("endpoint silence out of range")
            self._turn_end_frames = (silence_ms + 31) // 32
        except ValueError as exc:
            raise RuntimeError("VIOLETT_NATIVE_END_SILENCE_MS must be an integer from 160 to 800.") from exc

        self._client = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=5), trust_env=False,
        )
        try:
            async with asyncio.timeout(8):
                self._ws = await self._client.ws_connect(f"ws://127.0.0.1:{port}/v1/realtime")
                event = await self._ws.receive_json()
                if event.get("type") != "session.created":
                    raise RuntimeError(self._error(event, "No realtime session was created"))
                audio = event.get("session", {}).get("audio", {})
                rates = tuple(audio.get(side, {}).get("format", {}).get("rate") for side in ("input", "output"))
                if rates != (SAMPLE_RATE_IN, SAMPLE_RATE_OUT):
                    raise RuntimeError("The model must accept 16 kHz PCM and produce 24 kHz PCM")
                await self._send("session.update", session={
                    "instructions": INSTRUCTIONS,
                    "output_modalities": ["text", "audio"],
                    "max_output_tokens": 256,
                    "tool_choice": "none",
                })
                event = await self._ws.receive_json()
                if event.get("type") != "session.updated":
                    raise RuntimeError(self._error(event, "Could not configure the realtime model"))
            self._vad = await asyncio.to_thread(_load_vad)
        except asyncio.CancelledError:
            await self.close()
            raise
        except Exception as exc:
            await self.close()
            raise RuntimeError(f"Could not start local LFM3 on port {port}. {exc}") from exc

        self._reader = asyncio.create_task(self._read_responses())
        await self._emit(self.on_status, "listening", "VIOLETT native audio ready on this PC.")

    async def close(self):
        self._closed = True
        self._settle_response("")
        tasks = [task for task in (self._reader, self._interrupt)
                 if task is not None and task is not asyncio.current_task()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self._client is not None:
            await self._client.close()

    @staticmethod
    async def _emit(callback, *args):
        if callback is not None:
            result = callback(*args)
            if inspect.isawaitable(result):
                await result

    @staticmethod
    def _error(event, default):
        return (event.get("error") or {}).get("message", default)

    async def _send(self, kind, **fields):
        await self._ws.send_json({"type": kind, **fields})

    def set_playback_state(self, is_playing):
        is_playing = bool(is_playing)
        if self._playing != is_playing:
            self._audio.clear()
            self._preroll.clear()
            self._speech_run = 0
            if self._vad is not None:
                self._vad.reset_states()
        self._playing = is_playing

    def handle_barge_in(self):
        """Invalidate queued output immediately and cancel any pending decode."""
        response = self._response
        if self._closed or (self._interrupt and not self._interrupt.done()):
            return
        self._generation_id += 1
        self.set_playback_state(False)
        self._interrupt = asyncio.create_task(self._interrupt_response(response))

    async def _interrupt_response(self, response):
        try:
            await self._emit(self.on_interrupt)
            if response is not None and not response.done.done():
                await self._send("response.cancel")
                await asyncio.wait_for(asyncio.shield(response.done), timeout=3)
            await self._emit(self.on_status, "interrupted", "Reply interrupted.")
        except (aiohttp.ClientError, ConnectionError, TimeoutError) as exc:
            await self._report_disconnect(exc)

    async def _wait_for_interrupt(self):
        if self._interrupt is not None:
            try:
                await asyncio.shield(self._interrupt)
            except asyncio.CancelledError:
                if not self._closed or not self._interrupt.cancelled():
                    raise

    async def handle_input_audio_chunk(self, pcm_16k_bytes):
        if self._closed or self._ws is None or self._playing or not pcm_16k_bytes:
            return
        async with self._input_lock:
            if self._closed or self._playing:
                return
            self._audio.extend(pcm_16k_bytes)
            try:
                while len(self._audio) >= VAD_FRAME_BYTES and not self._closed and not self._playing:
                    frame = bytes(self._audio[:VAD_FRAME_BYTES])
                    del self._audio[:VAD_FRAME_BYTES]
                    await self._process_frame(frame)
            except (aiohttp.ClientError, ConnectionError) as exc:
                await self._report_disconnect(exc)

    async def _process_frame(self, frame):
        import torch

        samples = np.frombuffer(frame, dtype="<i2").astype(np.float32) / 32768.0
        probability = float(self._vad(torch.from_numpy(samples), SAMPLE_RATE_IN).item())
        if self.on_mic_level:
            rms = float(np.sqrt(np.mean(samples ** 2)))
            await self._emit(self.on_mic_level, rms, probability >= 0.38)

        if self._turn_frames == 0:
            self._preroll.append(frame)
            generation_pending = self._response is not None
            threshold = 0.65 if generation_pending else 0.38
            self._speech_run = self._speech_run + 1 if probability >= threshold else 0
            if self._speech_run < (4 if generation_pending else 3):
                return
            preroll = b"".join(self._preroll)
            if generation_pending:
                self.handle_barge_in()
            await self._wait_for_interrupt()
            if self._closed or self._playing:
                return
            self._turn_frames = len(preroll) // VAD_FRAME_BYTES
            self._preroll.clear()
            self._speech_run = 0
            await self._append_audio(preroll)
            return

        self._turn_frames += 1
        self._silent_frames = self._silent_frames + 1 if probability < 0.25 else 0
        if self._silent_frames < self._turn_end_frames:
            await self._append_audio(frame)
            if self._turn_frames < MAX_TURN_FRAMES:
                return

        self._turn_frames = 0
        self._silent_frames = 0
        await self._send("input_audio_buffer.commit")
        await self._request_response(mute_speech=False)

    async def _append_audio(self, data):
        await self._send("input_audio_buffer.append", audio=base64.b64encode(data).decode("ascii"))

    async def handle_text_prompt(self, user_text, mute_speech=False):
        user_text = user_text.strip()
        if not user_text or self._closed or self._ws is None:
            return ""
        try:
            async with self._input_lock:
                if self._closed:
                    return ""
                if self._turn_frames:
                    await self._emit(self.on_status, "listening", "Finish speaking before sending text.")
                    return ""
                if self._response is not None or self._playing:
                    self.handle_barge_in()
                await self._wait_for_interrupt()
                if self._closed:
                    return ""
                await self._send("conversation.item.create", item={
                    "type": "message", "role": "user",
                    "content": [{"type": "input_text", "text": user_text}],
                })
                await self._emit(self.on_text, "Mark", user_text)
                response = await self._request_response(mute_speech)
            return await asyncio.wait_for(asyncio.shield(response.done), timeout=30)
        except (aiohttp.ClientError, ConnectionError, TimeoutError) as exc:
            await self._report_disconnect(exc)
            return ""

    async def _request_response(self, mute_speech):
        self._generation_id += 1
        response = self._response = _Response(
            self._generation_id, asyncio.get_running_loop().create_future(), time.perf_counter(),
            mute_speech,
        )
        # Keep the model in its conversational mode even when playback is muted.
        await self._send("response.create", response={
            "output_modalities": ["text", "audio"],
            "max_output_tokens": 256,
            "tool_choice": "none",
        })
        await self._emit(self.on_status, "thinking", "LFM3 is responding locally.")
        return response

    def _settle_response(self, text):
        if self._response is not None:
            self._response.done.set_result(text)
            self._response = None

    async def _read_responses(self):
        try:
            async for message in self._ws:
                if message.type == aiohttp.WSMsgType.TEXT:
                    await self._handle_event(message.json())
                elif message.type == aiohttp.WSMsgType.ERROR:
                    raise ConnectionError(self._ws.exception())
            if not self._closed:
                raise ConnectionError("Local LFM3 WebSocket closed")
        except Exception as exc:
            await self._report_disconnect(exc)

    async def _handle_event(self, event):
        kind = event.get("type")
        response = self._response
        if kind == "error":
            error = event.get("error") or {}
            if error.get("code") != "response_cancel_not_active":
                raise RuntimeError(self._error(event, "Unknown realtime model error"))
        if response is None:
            return
        if kind == "response.created":
            response.provider_id = event["response"]["id"]
            return
        current = response.generation == self._generation_id
        if kind == "response.done" and event["response"]["id"] == response.provider_id:
            details = event["response"]
            completed = details.get("status") == "completed"
            text = "".join(response.text).strip() if current and completed else ""
            self._settle_response(text)
            if text:
                await self._emit(self.on_text, "Violett", text)
            if response.generation == self._generation_id:
                if completed:
                    await self._emit(self.on_status, "listening", "Ready for the next turn.")
                else:
                    await self._emit(self.on_status, "error", "LFM3 could not complete the reply.")
        elif current and response.provider_id and event.get("response_id") == response.provider_id:
            if kind == "response.output_text.delta":
                response.text.append(event["delta"])
            elif kind == "response.output_audio.delta" and event.get("delta") and not response.mute_speech:
                await self._emit(self.on_audio, base64.b64decode(event["delta"], validate=True), response.generation)
                if not response.sent_audio:
                    response.sent_audio = True
                    logger.info("Native response request to first PCM packet: %.1f ms", (time.perf_counter() - response.started_at) * 1000)

    async def _report_disconnect(self, exc):
        if not self._closed:
            logger.warning("Native LFM3 session failed: %s", exc)
            await self.close()
            await self._emit(self.on_status, "error", "Local LFM3 disconnected. Reconnect to start a new session.")
