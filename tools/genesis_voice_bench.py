"""Measure a synthetic spoken turn through the real local Prime voice websocket.

Run from the project root with python -m tools.genesis_voice_bench --help.
Only the fixed offline speech fixture may be transmitted. No microphone is opened.
"""

import argparse
import asyncio
from array import array
import base64
from contextlib import suppress
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave


PHRASE = "What color is the sky?"
INPUT_RATE = 16000
OUTPUT_RATE = 24000
FRAME_SAMPLES = 320
VOICE_THRESHOLD = 160  # near -46 dBFS
PROJECT = Path(__file__).resolve().parents[1]


class ProbeError(Exception):
    """An error message safe to include in a content-free benchmark receipt."""


def samples(pcm):
    if len(pcm) % 2:
        raise ProbeError("Misaligned PCM.")
    values = array("h")
    values.frombytes(pcm)
    if sys.byteorder != "little":
        values.byteswap()
    return values


def speech_frames(pcm):
    raw = samples(pcm)
    if not raw or len(raw) > 10 * INPUT_RATE:
        raise ProbeError("Invalid speech fixture duration.")
    active = [i for i, value in enumerate(raw) if abs(value) >= VOICE_THRESHOLD]
    if not active:
        raise ProbeError("The offline speech fixture contains no voiced samples.")
    # Keep the waveform through its last detectable voiced sample. Silence appended
    # below lets the real VAD decide when the turn ends.
    lead = 8 * FRAME_SAMPLES
    voiced = bytes(2 * lead) + pcm[:2 * (active[-1] + 1)]
    frames = [voiced[i:i+2*FRAME_SAMPLES].ljust(2*FRAME_SAMPLES, b"\0")
              for i in range(0, len(voiced), 2*FRAME_SAMPLES)]
    last = len(frames) - 1
    residual = (len(frames) * FRAME_SAMPLES - lead - active[-1] - 1) / INPUT_RATE
    return frames + [bytes(2 * FRAME_SAMPLES)] * 85, last, residual


def generate_speech():
    with tempfile.TemporaryDirectory(prefix="violett-voice-fixture-") as folder:
        target = Path(folder) / "sky.wav"
        engine = "Windows SAPI"
        if os.name == "nt":
            script = """$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Speech
$fmt = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$speaker = [System.Speech.Synthesis.SpeechSynthesizer]::new()
try {
  $speaker.SetOutputToWaveFile($env:VIOLETT_BENCH_WAVE, $fmt)
  $speaker.Speak('What color is the sky?')
} finally { $speaker.Dispose() }
"""
            cmd = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script]
            env = dict(os.environ, VIOLETT_BENCH_WAVE=str(target))
        else:
            binary = shutil.which("espeak-ng") or shutil.which("espeak")
            if not binary:
                raise ProbeError("An offline speech synthesizer is unavailable.")
            engine = "eSpeak"
            cmd, env = [binary, "-v", "en-us", "-w", str(target), PHRASE], None
        generated = subprocess.run(cmd, capture_output=True, env=env, timeout=20,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if generated.returncode or not target.is_file():
            raise ProbeError("The offline speech synthesizer could not produce the fixture.")
        with wave.open(str(target), "rb") as wav:
            if wav.getnchannels() != 1 or wav.getsampwidth() != 2 or wav.getcomptype() != "NONE":
                raise ProbeError("Unsupported offline speech encoding.")
            rate = wav.getframerate()
            if not 8000 <= rate <= 48000 or wav.getnframes() > rate*10:
                raise ProbeError("Invalid offline speech format.")
            pcm = wav.readframes(wav.getnframes())
        if rate != INPUT_RATE:
            from scipy.signal import resample_poly
            import numpy as np
            common = math.gcd(INPUT_RATE, rate)
            pcm = np.clip(np.rint(resample_poly(np.array(samples(pcm), dtype=float),
                          INPUT_RATE // common, rate // common)), -32768, 32767).astype("<i2").tobytes()
        speech_frames(pcm)
        return pcm, engine


def normalized(text):
    return " ".join(re.findall(r"[a-z]+", str(text).lower())).replace("colour", "color")


async def _trial(ws, fixture, browser=None):
    wall_offset = time.time()-time.perf_counter()
    ready = await ws.receive_json()
    while ready.get("type") == "status":
        if ready.get("state") == "error":
            raise ProbeError("Prime could not initialize the local probe.")
        ready = await ws.receive_json()
    if (ready.get("type") != "ready" or ready.get("genesis_probe") is not True
            or ready.get("engine") != "local" or ready.get("sample_rate_in") != INPUT_RATE
            or ready.get("sample_rate_out") != OUTPUT_RATE):
        raise ProbeError("Prime did not acknowledge the protected local probe. No audio was sent.")
    frames, last, residual = speech_frames(fixture)
    if browser:
        await browser.begin_turn()
    speech_end = first_frame = None
    async def feed():
        nonlocal first_frame, speech_end
        start = time.perf_counter()
        for i, frame in enumerate(frames):
            await asyncio.sleep(max(0, start + (i+1) * FRAME_SAMPLES / INPUT_RATE - time.perf_counter()))
            await ws.send_bytes(frame)
            if i == 0:
                first_frame = time.perf_counter()
            if i == last:
                speech_end = time.perf_counter() - residual
    sender = asyncio.create_task(feed())
    known = blue = accepted = False
    text_turn = audio_turn = None
    recognized_at = text_at = pcm_at = voiced_at = render_at = None
    try:
        while not (known and text_at and voiced_at):
            if sender.done():
                sender.result()
            message = await ws.receive_json()
            arrival = time.perf_counter()
            kind = message.get("type")
            if kind == "status" and message.get("state") == "error":
                raise ProbeError("Prime reported a voice probe error.")
            if kind == "text":
                role = str(message.get("role", "")).lower()
                if role in ("mark", "user"):
                    if normalized(message.get("content", "")) != normalized(PHRASE):
                        raise ProbeError("Recognition did not match the synthetic question.")
                    text_turn = message.get("turn_id")
                    if not isinstance(text_turn, str) or not 1 <= len(text_turn) <= 100:
                        raise ProbeError("Prime did not bind the transcript to an acoustic turn.")
                    known = True
                    recognized_at = arrival
                elif role in ("violett", "assistant") and message.get("content"):
                    text_at = text_at or arrival
                    blue |= "blue" in normalized(message["content"]).split()
            elif kind == "audio":
                if message.get("sample_rate") != OUTPUT_RATE or message.get("format") != "pcm24k":
                    raise ProbeError("Prime returned an unexpected audio format.")
                pcm = base64.b64decode(message["data"], validate=True)
                raw = samples(pcm)
                if not raw:
                    continue
                if speech_end is None:
                    raise ProbeError("The reply began before the synthetic question finished.")
                if audio_turn is not None and audio_turn != message.get("turn_id"):
                    raise ProbeError("PCM changed turn identifiers.")
                audio_turn = message.get("turn_id")
                pcm_at = pcm_at or arrival
                if not voiced_at:
                    voiced = any(abs(x) >= VOICE_THRESHOLD for x in raw)
                    if voiced:
                        voiced_at = arrival
                    if browser:
                        await browser.enqueue(message["data"], int(message.get("gen_id", 0)))
        if text_turn != audio_turn:
            raise ProbeError("The reply does not match the recognized turn.")
        if browser:
            render_at = await browser.first_output()
            if render_at <= speech_end:
                raise ProbeError("The browser output clock preceded the synthetic speech endpoint.")
            await ws.send_json({"type":"voice_latency", "turn_id":text_turn, "method":"browser_output_clock",
                                "elapsed_ms":round((render_at-speech_end)*1000,2)})
            while True:
                ack = await ws.receive_json()
                if ack.get("type") == "voice_latency_ack":
                    accepted = ack.get("accepted") is True and ack.get("turn_id") == text_turn
                    break
            if not accepted:
                raise ProbeError("The supervisor rejected the output-clock measurement.")
    finally:
        sender.cancel()
        with suppress(asyncio.CancelledError):
            await sender
    def elapsed(stamp):
        return round(1000*(stamp-speech_end), 2) if stamp is not None else None
    if not speech_end or any(value < speech_end for value in (text_at, pcm_at, voiced_at)):
        raise ProbeError("Turn timing could not be attributed to the synthetic question.")
    return {"recognized":known, "reply_mentioned_blue":blue, "first_text_ms":elapsed(text_at),
            "first_pcm_arrival_ms":elapsed(pcm_at), "first_voiced_pcm_arrival_ms":elapsed(voiced_at),
            "first_browser_output_ms":elapsed(render_at), "browser_receipt_accepted":accepted,
            "browser_clock_sync_error_ms":round(browser.clock_error, 2) if browser else None,
            "first_frame_sent_unix":first_frame+wall_offset, "speech_end_unix":speech_end+wall_offset,
            "recognized_unix":recognized_at+wall_offset, "first_voiced_pcm_unix":voiced_at+wall_offset,
            "first_browser_output_unix":render_at+wall_offset if render_at is not None else None}


def summarize(trials):
    successful = [t for t in trials if t.get("recognized")]
    def percentile(key, fraction):
        vals = sorted(t[key] for t in successful if t.get(key) is not None)
        return vals[math.ceil(len(vals)*fraction)-1] if vals else None
    return {"trials":len(trials), "successful":len(successful),
            **{metric+"_"+name: percentile(metric, quantile)
               for metric in ("first_pcm_arrival_ms", "first_voiced_pcm_arrival_ms", "first_browser_output_ms")
               for name, quantile in (("p50",.5), ("p95",.95))}}


class BrowserSink:
    """Ephemeral, muted Edge tab rendering through the checked-out Prime dashboard function."""

    def __init__(self, http):
        self.http = http
        self.ws = self.proc = self.temp = None
        self.serial = 0
        self.clock_offset = self.clock_error = 0.0

    async def open(self):
        executable = shutil.which("msedge") or shutil.which("microsoft-edge")
        if not executable:
            for var in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
                root = os.environ.get(var)
                if root and (path := Path(root)/"Microsoft/Edge/Application/msedge.exe").is_file():
                    executable = str(path)
                    break
        if not executable:
            raise ProbeError("Microsoft Edge is unavailable for the browser timing measurement.")
        self.temp = tempfile.TemporaryDirectory(prefix="genesis-voice-browser-", ignore_cleanup_errors=True)
        flags = ["--headless=new", "--disable-gpu", "--disable-background-networking", "--disable-sync",
                 "--disable-extensions", "--no-first-run", "--mute-audio", "--autoplay-policy=no-user-gesture-required",
                 "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=0",
                 "--user-data-dir="+self.temp.name, "about:blank"]
        self.proc = subprocess.Popen([executable, *flags], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        port_file = Path(self.temp.name)/"DevToolsActivePort"
        for _ in range(100):
            if port_file.exists() and port_file.read_text().splitlines():
                break
            if self.proc.poll() not in (None, 0):
                raise ProbeError("The isolated browser exited.")
            await asyncio.sleep(.05)
        else:
            raise ProbeError("The isolated browser failed to start.")
        port = int(port_file.read_text().splitlines()[0])
        async with self.http.get(f"http://127.0.0.1:{port}/json/list") as response:
            pages = await response.json()
        page = next(p for p in pages if p["type"] == "page" and p["url"] == "about:blank")
        if not re.fullmatch(r"[A-Za-z0-9-]+", page["id"]):
            raise ProbeError("Unexpected browser target.")
        self.ws = await self.http.ws_connect(f"ws://127.0.0.1:{port}/devtools/page/{page['id']}")
        source = (PROJECT/"violett_server.py").read_text(encoding="utf8")
        start = source.index("function play24kPcmChunk(")
        playback = source[start:source.index("function stopPlayback()", start)]
        self.renderer_sha256 = hashlib.sha256(playback.encode()).hexdigest()
        # Keep the exact production renderer, including its startup buffer. The browser stays on
        # about:blank and receives only fixture reply PCM. No operator token enters this process.
        await self.javascript("""
          let playbackCtx=null, nextPlayTime=0, activeSources=[], pcmRemainder=null;
          let currentGenId=0, activeGenerationId=-1, firstTarget=null;
          const originalStart = AudioBufferSourceNode.prototype.start;
          AudioBufferSourceNode.prototype.start = function(when, ...rest) {
            if (firstTarget === null && this.buffer) {
              const data = this.buffer.getChannelData(0);
              const offset = data.findIndex(value => Math.abs(value) * 32768 >= 160);
              if (offset >= 0) firstTarget = when + offset / this.buffer.sampleRate;
            }
            return originalStart.call(this,when,...rest);
          };
        """ + playback)
        await self.javascript("""(async()=>{
            playbackCtx = new AudioContext({sampleRate:24000});
            await playbackCtx.resume();
            if (!playbackCtx.getOutputTimestamp) throw Error('missing output clock');
            return playbackCtx.state;
        })()""")
        return self

    async def javascript(self, expression):
        self.serial += 1
        await self.ws.send_json({"id":self.serial, "method":"Runtime.evaluate", "params":{
            "expression":expression, "awaitPromise":True, "returnByValue":True}})
        while True:
            reply = await asyncio.wait_for(self.ws.receive_json(), 5)
            if reply.get("id") == self.serial:
                break
        if "error" in reply or "exceptionDetails" in reply.get("result", {}):
            raise ProbeError("The browser did not execute the dashboard audio renderer.")
        return reply["result"]["result"].get("value")

    async def begin_turn(self):
        await self.javascript("""activeSources.forEach(s=>{ try{s.stop();}catch{} });
            activeSources=[]; pcmRemainder=null; nextPlayTime=playbackCtx.currentTime;
            activeGenerationId=-1; firstTarget=null;""")
        observations = []
        for _ in range(5):
            before = time.perf_counter()*1000
            browser_time = await self.javascript("performance.now()")
            after = time.perf_counter()*1000
            observations.append(((after-before)/2, (after+before)/2-browser_time))
        self.clock_error, self.clock_offset = min(observations)

    async def enqueue(self, data, generation):
        await self.javascript("play24kPcmChunk(" + json.dumps(data) + "," + str(generation) + ")")

    async def first_output(self):
        stamp = await self.javascript("""(async()=>{
            const limit=performance.now()+3500;
            while (performance.now() < limit) {
                const stamp = playbackCtx.getOutputTimestamp();
                if (firstTarget !== null && stamp.performanceTime > 0 && stamp.contextTime >= firstTarget)
                    return stamp.performanceTime+(firstTarget-stamp.contextTime)*1000;
                await new Promise(resolve=>setTimeout(resolve,5));
            }
            return null;
        })()""")
        if stamp is None:
            raise ProbeError("The browser output clock did not reach the first voiced sample.")
        return (self.clock_offset+stamp)/1000

    async def close(self):
        if self.ws is not None:
            with suppress(Exception):
                await self.ws.send_json({"id":self.serial+1,"method":"Browser.close"})
                await self.ws.close()
        if self.proc:
            try:
                await asyncio.to_thread(self.proc.wait, 2)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                await asyncio.to_thread(self.proc.wait, 3)
        if self.temp:
            self.temp.cleanup()


async def _await_start(*, ready, start, ready_file, start_file, gate_timeout):
    """Publish readiness before opening a foreground websocket, then wait for the watchdog."""
    if (ready_file is None) != (start_file is None) or (ready is None) != (start is None):
        raise ValueError("Provide both readiness and start signals.")
    if ready is not None and ready_file is not None:
        raise ValueError("Select one start signal mechanism.")
    if not 1 <= gate_timeout <= 600:
        raise ValueError("The start signal timeout must be between 1 and 600 seconds.")
    if ready_file is not None:
        ready_path, start_path = Path(ready_file).absolute(), Path(start_file).absolute()
        if ready_path == start_path or ready_path.parent != start_path.parent or start_path.exists():
            raise ValueError("Use two fresh marker paths in the same operator directory.")
        with ready_path.open("x", encoding="ascii") as marker:
            marker.write(str(time.time()))
        async def wait_file():
            while not start_path.is_file():
                await asyncio.sleep(.015)
        await asyncio.wait_for(wait_file(), gate_timeout)
    elif ready is not None:
        ready.set()
        await asyncio.wait_for(start.wait(), gate_timeout)
    return time.time()


async def run_benchmark(directory, *, port=8765, repeats=3, timeout=35, label="prime-only", browser="edge",
                        ready=None, start=None, ready_file=None, start_file=None, gate_timeout=120):
    import aiohttp
    from violett.genesis.api import operator_token
    if (not 1 <= port <= 65535 or not 1 <= repeats <= 30 or not 5 <= timeout <= 120 or
            browser not in ("edge","none") or not re.fullmatch(r"[\w -]{1,50}", label)):
        raise ValueError("Invalid local benchmark options.")
    pcm, engine = await asyncio.to_thread(generate_speech)
    headers = {"X-Genesis-Token":operator_token(Path(directory))}
    url = f"ws://127.0.0.1:{port}/ws/audio?engine=local&genesis_probe=1"
    trials, sink = [], None
    report = {"label":label, "fixture_sha256":hashlib.sha256(pcm).hexdigest(),
              "fixture":PHRASE, "source":engine, "started_unix":time.time(),
              "measurement":"Last threshold-crossing input sample to first voiced PCM arrival and muted browser output clock.",
              "browser":browser, "hardware_speaker_capture":False}
    trace = aiohttp.TraceConfig()
    async def refuse_redirect(session, context, params):
        raise ProbeError("The loopback benchmark does not follow redirects.")
    trace.on_request_redirect.append(refuse_redirect)
    async with aiohttp.ClientSession(trust_env=False, trace_configs=[trace]) as http:
        try:
            if browser == "edge":
                sink = BrowserSink(http)
                await sink.open()
                report["dashboard_renderer_sha256"] = sink.renderer_sha256
            report["ready_unix"] = time.time()
            report["start_signal_unix"] = await _await_start(ready=ready, start=start, ready_file=ready_file,
                                                            start_file=start_file, gate_timeout=gate_timeout)
            for _ in range(repeats):
                started = time.time()
                try:
                    async with http.ws_connect(url, headers=headers, max_msg_size=4*1024*1024,
                                               origin=f"http://127.0.0.1:{port}") as ws:
                        trial = await asyncio.wait_for(_trial(ws, pcm, sink), timeout)
                except ProbeError as err:
                    trial = {"error":str(err)}
                except (asyncio.TimeoutError, ValueError, KeyError, TypeError, aiohttp.ClientError, ConnectionError) as err:
                    trial = {"error":"Voice probe failed ("+type(err).__name__+")."}
                trials.append({**trial, "started_unix":started, "finished_unix":time.time()})
        finally:
            if sink:
                await sink.close()
    return {**report, "finished_unix":time.time(), "trials":trials, "summary":summarize(trials)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=PROJECT/"state/genesis", help="Genesis operator-token directory")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--timeout", type=float, default=35)
    parser.add_argument("--label", default="prime-only")
    parser.add_argument("--browser", choices=["edge","none"], default="edge")
    parser.add_argument("--ready-file", type=Path, help="Create this fresh file when speech, auth and browser are ready.")
    parser.add_argument("--start-file", type=Path, help="The watchdog creates this file to admit the first voice turn.")
    parser.add_argument("--gate-timeout", type=float, default=120, help="Seconds to await the start signal after readiness.")
    parser.add_argument("--output", type=Path)
    opts = vars(parser.parse_args())
    output = opts.pop("output")
    result = asyncio.run(run_benchmark(**opts))
    rendered = json.dumps(result, indent=2, allow_nan=False)
    if output:
        from violett.genesis.baseline import atomic_file
        atomic_file(output, (rendered+"\n").encode())
    print(rendered)
    return int(result["summary"]["successful"] != result["summary"]["trials"])


if __name__ == "__main__":
    sys.exit(main())
