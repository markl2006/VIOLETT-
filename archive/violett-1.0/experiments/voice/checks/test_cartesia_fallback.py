import asyncio
import json
import base64
import numpy as np
import websockets
import time
import wave

async def test_cartesia_fallback():
    uri = 'ws://localhost:8765/ws/audio?engine=local&voice=Camille'
    print(f'Connecting to {uri}...')
    async with websockets.connect(uri) as ws:
        ready_msg = await ws.recv()
        print(f'Received ready message: {ready_msg}')

        # Read real speech from reference wav
        wf = wave.open("experiments/voice/samples/leda_reference.wav", "rb")
        sr_orig = wf.getframerate()
        raw = wf.readframes(int(sr_orig * 2.0))
        wf.close()

        audio_orig = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
        n_target = int(len(audio_orig) * 16000 / sr_orig)
        audio_16k = np.interp(
            np.linspace(0, len(audio_orig), n_target, endpoint=False),
            np.arange(len(audio_orig)),
            audio_orig
        ).astype(np.int16).tobytes()

        chunk_size = 640
        print('Streaming simulated speech...')
        for i in range(0, len(audio_16k), chunk_size):
            chunk = audio_16k[i:i+chunk_size]
            await ws.send(chunk)
            await asyncio.sleep(0.02)

        # Stream 0.4s silence
        silence = (np.zeros(int(16000 * 0.4), dtype=np.int16)).tobytes()
        for i in range(0, len(silence), chunk_size):
            chunk = silence[i:i+chunk_size]
            await ws.send(chunk)
            await asyncio.sleep(0.02)

        total_audio = 0
        while True:
            try:
                raw_msg = await asyncio.wait_for(ws.recv(), timeout=8.0)
                msg = json.loads(raw_msg)
                if msg.get("type") == "audio":
                    data = base64.b64decode(msg['data'])
                    total_audio += len(data)
                elif msg.get("type") == "status" and msg.get("state") == "ready" and total_audio > 0:
                    print(f"Turn complete with graceful fallback! Total audio: {total_audio} bytes")
                    break
            except asyncio.TimeoutError:
                break
        print(f"Test complete. Total audio streamed: {total_audio} bytes.")

asyncio.run(test_cartesia_fallback())
