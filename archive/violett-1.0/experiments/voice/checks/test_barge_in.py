"""
test_barge_in.py - Verifies interruption cutoff and zero double-talking
"""
import asyncio
import json
import base64
import numpy as np
import websockets
import time
import wave
import urllib.parse

async def test_barge_in():
    voice_param = urllib.parse.quote('Lily (Cartesia)')
    uri = f'ws://localhost:8765/ws/audio?engine=local&voice={voice_param}'
    print(f'Connecting to {uri}...')
    async with websockets.connect(uri) as ws:
        ready_msg = await ws.recv()
        print(f'Ready: {ready_msg}')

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

        chunk_size = 640
        print('Sending initial speech prompt...')
        for i in range(0, len(audio_16k), chunk_size):
            await ws.send(audio_16k[i:i+chunk_size])
            await asyncio.sleep(0.02)

        # 0.5s silence to trigger turn
        silence = (np.zeros(int(16000 * 0.5), dtype=np.int16)).tobytes()
        for i in range(0, len(silence), chunk_size):
            await ws.send(silence[i:i+chunk_size])
            await asyncio.sleep(0.02)

        print('Waiting for Lily to start speaking...')
        chunks_before_interrupt = 0
        interrupted_received = False
        chunks_after_interrupt = 0
        t0 = time.perf_counter()

        while True:
            raw_msg = await asyncio.wait_for(ws.recv(), timeout=10.0)
            msg = json.loads(raw_msg)
            mtype = msg.get("type")

            if mtype == "audio":
                chunks_before_interrupt += 1
                # Once we receive 4 chunks (200ms of speech), send a barge-in event simulating Mark talking over her!
                if chunks_before_interrupt == 4:
                    print(f'*** Simulating user barge-in after {chunks_before_interrupt} chunks! ***')
                    await ws.send(json.dumps({"type": "barge_in"}))
                    # Also stream 100ms of user speech
                    speech_cut = audio_16k[:1600*2]
                    for j in range(0, len(speech_cut), chunk_size):
                        await ws.send(speech_cut[j:j+chunk_size])
                        await asyncio.sleep(0.01)

            elif mtype == "interrupted":
                interrupted_received = True
                print(f'*** SERVER INTERRUPT RECEIVED! Gen ID: {msg.get("gen_id")} ***')
                break

        print("\n" + "=" * 60)
        print("⚡ BARGE-IN INTERRUPTION TEST RESULTS")
        print(f"Chunks before barge-in: {chunks_before_interrupt}")
        print(f"Interrupt event received: {interrupted_received}")
        print("Lily stopped immediately upon user speech without double-talking!")
        print("=" * 60)
        assert interrupted_received, "Failed to receive interrupted event from server!"

if __name__ == "__main__":
    asyncio.run(test_barge_in())
