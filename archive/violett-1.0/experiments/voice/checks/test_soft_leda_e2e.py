import asyncio
import json
import base64
import numpy as np
import websockets
import time
import wave
import urllib.parse

async def test_soft_leda():
    voice_name = urllib.parse.quote('Leda (Soft & Intimate)')
    uri = f'ws://localhost:8765/ws/audio?engine=local&voice={voice_name}'
    print(f'Connecting to {uri}...')
    async with websockets.connect(uri) as ws:
        ready_msg = await ws.recv()
        print(f'Received ready message: {ready_msg}')

        # Read real speech from reference wav
        wf = wave.open("experiments/voice/samples/leda_reference.wav", "rb")
        sr_orig = wf.getframerate()
        raw = wf.readframes(int(sr_orig * 2.0))
        wf.close()

        # Resample to 16kHz
        audio_orig = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
        n_target = int(len(audio_orig) * 16000 / sr_orig)
        audio_16k = np.interp(
            np.linspace(0, len(audio_orig), n_target, endpoint=False),
            np.arange(len(audio_orig)),
            audio_orig
        ).astype(np.int16).tobytes()

        chunk_size = 640  # 20ms at 16kHz
        print(f'Streaming {len(audio_16k)} bytes of real speech into WebSocket as binary...')
        for i in range(0, len(audio_16k), chunk_size):
            chunk = audio_16k[i:i+chunk_size]
            await ws.send(chunk)
            await asyncio.sleep(0.02)

        # Stream 0.4s silence to trigger VAD end-of-turn
        silence = (np.zeros(int(16000 * 0.4), dtype=np.int16)).tobytes()
        for i in range(0, len(silence), chunk_size):
            chunk = silence[i:i+chunk_size]
            await ws.send(chunk)
            await asyncio.sleep(0.02)

        print('Speech stream complete. Waiting for server response...')
        total_audio_bytes = 0
        first_audio_time = None
        start_wait = time.perf_counter()
        odd_chunk_count = 0
        all_audio_bytes = bytearray()

        while True:
            try:
                raw_msg = await asyncio.wait_for(ws.recv(), timeout=10.0)
                msg = json.loads(raw_msg)
                msg_type = msg.get("type")
                if msg_type == "text":
                    print(f"[{msg.get('role', 'speaker').upper()}]: {msg.get('content')}")
                elif msg_type == "audio":
                    if first_audio_time is None:
                        first_audio_time = time.perf_counter()
                        print(f"First audio chunk received in {(first_audio_time - start_wait)*1000:.1f}ms!")
                    data = base64.b64decode(msg['data'])
                    if len(data) % 2 != 0:
                        odd_chunk_count += 1
                    total_audio_bytes += len(data)
                    all_audio_bytes.extend(data)
                elif msg_type == "status":
                    print(f"[STATUS]: {msg.get('state')} - {msg.get('message')}")
                    if msg.get('state') == 'ready' and total_audio_bytes > 0:
                        print("Turn complete (state returned to ready)!")
                        break
            except asyncio.TimeoutError:
                print('Timeout waiting for response.')
                break

        print(f"\nResults: Total audio received: {total_audio_bytes} bytes. Odd chunks: {odd_chunk_count}")
        if len(all_audio_bytes) > 0:
            samples = np.frombuffer(all_audio_bytes, dtype=np.int16)
            rms = np.sqrt(np.mean(samples.astype(np.float32)**2))
            print(f"Audio verification: RMS level = {rms:.1f} (Normal clean range: 300 - 4000). Static: {rms > 15000}")
            with wave.open("experiments/voice/samples/soft_leda_e2e_verified.wav", "wb") as out_wf:
                out_wf.setnchannels(1)
                out_wf.setsampwidth(2)
                out_wf.setframerate(24000)
                out_wf.writeframes(all_audio_bytes)
            print("Saved verification sample to experiments/voice/samples/soft_leda_e2e_verified.wav")

asyncio.run(test_soft_leda())
