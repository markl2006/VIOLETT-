"""
run_voice.py — Direct Desktop Voice Conduit for VIOLETT
========================================================
Connects Mark's HyperX QuadCast 2 microphone and Edifier M60 speakers
directly to the Gemini 2.5 Flash Multimodal Live duplex stream on the PC.
"""

import sys
import os
import json
import time
import asyncio
import base64
import websockets
import sounddevice as sd
import numpy as np

WS_URI = "ws://127.0.0.1:8765/ws/audio"
SAMPLE_RATE_IN = 16000
SAMPLE_RATE_OUT = 24000
BLOCK_SIZE_IN = 480    # 30ms @ 16kHz
BLOCK_SIZE_OUT = 720   # 30ms @ 24kHz


async def voice_client():
    print("=" * 68)
    print("  PROJECT VIOLETT — GEMINI MULTIMODAL LIVE AUDIO CONDUIT")
    print(f"  Connecting to Neural Hub at {WS_URI}...")
    print("  Hardware: HyperX QuadCast 2 Mic -> Edifier M60 Speakers")
    print("  (Speak naturally. True full-duplex conversational voice, sub-300ms)")
    print("  Say 'goodbye' or press Ctrl+C to disconnect.")
    print("=" * 68)

    try:
        async with websockets.connect(WS_URI) as ws:
            ready_msg = await ws.recv()
            ready_data = json.loads(ready_msg)
            print(f"  [Connected] Session: {ready_data.get('session_id')} | Mode: {ready_data.get('mode')}\n")

            loop = asyncio.get_running_loop()
            input_queue = asyncio.Queue()
            output_queue = asyncio.Queue()

            def mic_callback(indata, frames, time_info, status):
                if status:
                    pass
                raw_bytes = indata.tobytes()
                loop.call_soon_threadsafe(input_queue.put_nowait, raw_bytes)

            def speaker_callback(outdata, frames, time_info, status):
                if status:
                    pass
                try:
                    data = output_queue.get_nowait()
                    if len(data) >= len(outdata):
                        outdata[:] = data[:len(outdata)]
                        if len(data) > len(outdata):
                            output_queue.put_nowait(data[len(outdata):])
                    else:
                        outdata[:len(data)] = data
                        outdata[len(data):].fill(0)
                except (asyncio.QueueEmpty, ValueError):
                    outdata.fill(0)

            # Open 16kHz input stream & 24kHz output stream
            input_stream = sd.InputStream(
                samplerate=SAMPLE_RATE_IN,
                channels=1,
                dtype="int16",
                blocksize=BLOCK_SIZE_IN,
                callback=mic_callback,
            )
            output_stream = sd.OutputStream(
                samplerate=SAMPLE_RATE_OUT,
                channels=1,
                dtype="int16",
                blocksize=BLOCK_SIZE_OUT,
                callback=speaker_callback,
            )

            async def send_mic_loop():
                with input_stream:
                    while True:
                        pcm_bytes = await input_queue.get()
                        await ws.send(pcm_bytes)

            async def recv_speaker_loop():
                with output_stream:
                    while True:
                        msg_str = await ws.recv()
                        if isinstance(msg_str, bytes):
                            continue

                        msg = json.loads(msg_str)
                        mtype = msg.get("type")

                        if mtype == "audio":
                            raw_b64 = msg.get("data", "")
                            if raw_b64:
                                pcm_24k_bytes = base64.b64decode(raw_b64)
                                pcm_array = np.frombuffer(pcm_24k_bytes, dtype=np.int16).reshape(-1, 1)
                                if len(pcm_array) > 0:
                                    for i in range(0, len(pcm_array), BLOCK_SIZE_OUT):
                                        chunk = pcm_array[i:i + BLOCK_SIZE_OUT]
                                        await output_queue.put(chunk)

                        elif mtype == "interrupted":
                            while not output_queue.empty():
                                try:
                                    output_queue.get_nowait()
                                except asyncio.QueueEmpty:
                                    break
                            print("\n  [⚡ Barge-In] VIOLETT stopped speaking immediately.")

                        elif mtype == "text":
                            role = msg.get("role", "system")
                            content = msg.get("content", "")
                            print(f"  [{role.upper()}]: {content}")

                        elif mtype == "status":
                            print(f"  -> {msg.get('message')}")

                        elif mtype == "tool_call":
                            tool = msg.get("tool", "")
                            args = msg.get("args", {})
                            print(f"\n  [⚙️ Live Tool Invocation] {tool}({args})")

            await asyncio.gather(send_mic_loop(), recv_speaker_loop())

    except (KeyboardInterrupt, asyncio.CancelledError):
        print("\n[Disconnected] Going offline.")
    except Exception as e:
        print(f"\n[Connection Error] Could not connect to {WS_URI}: {e}")
        print("Ensure violett_server.py is running on your PC.")


if __name__ == "__main__":
    try:
        asyncio.run(voice_client())
    except KeyboardInterrupt:
        pass
