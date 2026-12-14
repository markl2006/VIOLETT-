import asyncio
import base64
import time

import pytest

from tools import genesis_voice_bench as bench


def pcm(values):
    return b"".join(n.to_bytes(2, "little", signed=True) for n in values)


class FixtureWS:
    def __init__(self, *, protected=True, transcript=bench.PHRASE, audio_turn="a"):
        self.sent = 0
        self.got_voice = asyncio.Event()
        self.messages = [
            {"type":"ready", "engine":"local", "genesis_probe":protected,
             "sample_rate_in":16000, "sample_rate_out":24000},
            {"type":"text","role":"Mark","turn_id":"a","content":transcript},
            {"type":"text","role":"Violett","content":"The sky is blue."},
            {"type":"audio","turn_id":audio_turn,"sample_rate":24000,"format":"pcm24k",
             "data":base64.b64encode(pcm([0]*16)).decode()},
            {"type":"audio","turn_id":audio_turn,"sample_rate":24000,"format":"pcm24k",
             "data":base64.b64encode(pcm([0,0,900,1800])).decode()},
            {"type":"voice_latency_ack","turn_id":"a","accepted":True},
        ]
        self.ack = None

    async def receive_json(self):
        if len(self.messages) < 6:
            await self.got_voice.wait()
        return self.messages.pop(0)

    async def send_bytes(self, data):
        assert len(data) == 640
        self.sent += 1
        if self.sent >= 10:
            self.got_voice.set()

    async def send_json(self, obj):
        self.ack = obj


def test_refuses_unprotected_hub_before_transmitting_any_audio():
    async def run():
        ws = FixtureWS(protected=False)
        with pytest.raises(bench.ProbeError, match="No audio was sent"):
            await bench._trial(ws, pcm([1200]*80))
        assert ws.sent == 0
    asyncio.run(run())


def test_offline_pcm_fixture_preserves_end_and_rejects_silence():
    frames, last, residual = bench.speech_frames(pcm([1000]+[0]*9000))
    assert last == 8 and residual == 319/16000 and all(len(frame)==640 for frame in frames)
    assert all(not any(frame) for frame in frames[last+1:])
    with pytest.raises(bench.ProbeError):
        bench.speech_frames(pcm([0,80,-42]))
    with pytest.raises(bench.ProbeError):
        bench.samples(b"x")


def test_real_time_trial_requires_matched_transcript_and_first_voiced_pcm():
    async def run():
        class RecordingSink:
            clock_error = 0.8
            def __init__(self):
                self.n = 0
            async def begin_turn(self):
                pass
            async def enqueue(self, data, gen):
                self.n += 1
            async def first_output(self):
                return time.perf_counter()
        sink = RecordingSink()
        ws = FixtureWS()
        result = await bench._trial(ws, pcm([1200]*80), sink)
        assert result["recognized"] and result["reply_mentioned_blue"] and sink.n == 2
        assert result["first_browser_output_ms"] >= result["first_voiced_pcm_arrival_ms"] >= result["first_pcm_arrival_ms"] > 0
        assert result["first_frame_sent_unix"] < result["speech_end_unix"] < result["first_voiced_pcm_unix"] <= result["first_browser_output_unix"]
        assert ws.ack["turn_id"] == "a" and ws.ack["method"] == "browser_output_clock" and result["browser_receipt_accepted"]
        results = bench.summarize([result, {"error":"timeout"}])
        assert results["trials"]==2 and results["successful"]==1
        assert results["first_browser_output_ms_p95"] == result["first_browser_output_ms"]
        for ws in (FixtureWS(transcript="private"), FixtureWS(audio_turn="different")):
            with pytest.raises(bench.ProbeError):
                await bench._trial(ws, pcm([1200]*80))
            assert not ws.ack
    asyncio.run(run())


def test_start_barrier_signals_readiness_before_admitting_the_probe(tmp_path):
    async def run():
        ready, start = asyncio.Event(), asyncio.Event()
        common = {"ready_file":None, "start_file":None, "gate_timeout":2}
        task = asyncio.create_task(bench._await_start(ready=ready, start=start, **common))
        await ready.wait()
        assert not task.done()
        start.set()
        assert await task > 0
        ready_path, start_path = tmp_path/"fixture.ready", tmp_path/"fixture.start"
        task = asyncio.create_task(bench._await_start(ready=None, start=None, ready_file=ready_path, start_file=start_path, gate_timeout=2))
        await asyncio.sleep(.03)
        assert ready_path.is_file() and not start_path.exists() and not task.done()
        start_path.touch()
        assert await task >= float(ready_path.read_text())
        with pytest.raises(ValueError, match="fresh"):
            await bench._await_start(ready=None, start=None, ready_file=ready_path, start_file=start_path, gate_timeout=2)
    asyncio.run(run())
