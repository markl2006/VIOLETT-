"""
test_lily_local_f5.py - Live WebSocket E2E test for Lily Local F5-TTS Clone on RTX 5080
"""
import asyncio
import json
import base64
import numpy as np
import websockets
import time
import wave
import urllib.parse

async def test_lily_local_f5():
    voice_param = urllib.parse.quote('Lily (Local F5-TTS Clone)')
    uri = f'ws://localhost:8765/ws/audio?engine=local&voice={voice_param}'
    print(f'Connecting to {uri}...')
    async with websockets.connect(uri) as ws:
        ready_msg = await ws.recv()
        print(f'Received ready message: {ready_msg}')

        # Read speech from reference wav
        wf = wave.open("experiments/voice/samples/leda_reference.wav", "rb")
        sr_orig = wf.getframerate()
        raw = wf.readframes(int(sr_orig * 2.5))
        wf.close()

        audio_orig = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
        n_target = int(len(audio_orig) * 16000 / sr_orig)
        audio_16k = np.interp(
            np.linspace(0, len(audio_orig), n_target, endpoint=False),
            np.arange(len(audio_orig)),
            audio_orig
        ).astype(np.int16).tobytes()

        chunk_size = 640  # 20ms at 16kHz
        print(f'Streaming {len(audio_16k)} bytes of speech into WebSocket...')
        for i in range(0, len(audio_16k), chunk_size):
            chunk = audio_16k[i:i+chunk_size]
            await ws.send(chunk)
            await asyncio.sleep(0.02)

        # Stream 0.4s silence to trigger end-of-speech VAD
        silence = (np.zeros(int(16000 * 0.4), dtype=np.int16)).tobytes()
        for i in range(0, len(silence), chunk_size):
            chunk = silence[i:i+chunk_size]
            await ws.send(chunk)
            await asyncio.sleep(0.02)

        print('Speech stream complete. Waiting for Lily Local F5-TTS response...')
        total_audio_bytes = 0
        first_audio_time = None
        start_wait = time.perf_counter()
        odd_chunk_count = 0
        all_audio_bytes = bytearray()
        received_chunks = 0

        while True:
            try:
                raw_msg = await asyncio.wait_for(ws.recv(), timeout=12.0)
                msg = json.loads(raw_msg)
                msg_type = msg.get("type")
                if msg_type == "text":
                    print(f"[{msg.get('role', 'speaker').upper()}]: {msg.get('content')}")
                elif msg_type == "audio":
                    if first_audio_time is None:
                        first_audio_time = time.perf_counter()
                        print(f"*** First audio chunk received in {(first_audio_time - start_wait)*1000:.1f}ms ***")
                    pcm = base64.b64decode(msg["data"])
                    received_chunks += 1
                    total_audio_bytes += len(pcm)
                    all_audio_bytes.extend(pcm)
                    if len(pcm) % 2 != 0:
                        odd_chunk_count += 1
                elif msg_type == "status":
                    print(f"[STATUS]: {msg.get('state')} - {msg.get('message')}")
                    if msg.get("state") == "listening" and total_audio_bytes > 0:
                        print("Turn finished, VIOLETT back to listening.")
                        break
            except asyncio.TimeoutError:
                print("Wait timeout reached.")
                break

        print("\n" + "=" * 60)
        print("⭐ LILY LOCAL F5-TTS CLONE VERIFICATION REPORT")
        print(f"Total Audio Chunks Received: {received_chunks}")
        print(f"Total Streamed Audio Bytes: {total_audio_bytes}")
        duration_s = (total_audio_bytes / 2) / 24000
        print(f"Total Spoken Audio Duration: {duration_s:.2f}s")
        print(f"Odd-byte / misaligned chunks: {odd_chunk_count}")
        print("=" * 60)

        if total_audio_bytes > 0:
            wf_out = wave.open("experiments/voice/samples/lily_local_f5_live_verified.wav", "wb")
            wf_out.setnchannels(1)
            wf_out.setsampwidth(2)
            wf_out.setframerate(24000)
            wf_out.writeframes(all_audio_bytes)
            wf_out.close()
            print("Successfully saved live verified audio to experiments/voice/samples/lily_local_f5_live_verified.wav")

if __name__ == "__main__":
    asyncio.run(test_lily_local_f5())
