"""Run commissioning checks against the real, running Windows Prime host."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from http.client import HTTPException
import io
import json
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPCookieProcessor, Request, build_opener
from uuid import uuid4
import wave

from scipy.signal import resample_poly
import numpy as np


def report(check, **results):
    print(json.dumps({"check": check, **results}, ensure_ascii=False), flush=True)


class Client:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.opener = build_opener(HTTPCookieProcessor())
        self.api = "/api/prime"

    def fetch(self, path, *, data=None, method=None, origin=None, media="application/json", timeout=135):
        extra = {}
        if data is not None:
            extra["Content-Type"] = media
            if media == "application/json":
                data = json.dumps(data).encode("utf-8")
        if data is not None or method in ("POST", "DELETE"):
            extra["Origin"] = origin or self.base
        return self.opener.open(Request(self.base + path, data, extra, method=method), timeout=timeout)

    def json(self, path, **kwargs):
        with self.fetch(path, **kwargs) as response:
            if response.status == 204:
                return None
            return json.load(response)

    def new(self):
        return self.json(self.api + "/conversations", data={})["id"]

    def path(self, conversation_id):
        return f"{self.api}/conversations/{conversation_id}"

    def stream(self, conversation_id, text, request_id, *, attempt=None):
        data = {"text": text, "request_id": request_id}
        if attempt is not None:
            data["attempt"] = attempt
        with self.fetch(self.path(conversation_id) + "/stream", data=data) as response:
            assert response.headers.get_content_type() == "text/event-stream"
            name = None
            for raw in response:
                line = raw.decode("utf-8").strip()
                if line.startswith("event: "):
                    name = line[7:]
                elif line.startswith("data: "):
                    yield name, json.loads(line[6:])


def expect_error(codes, function, *args, **kwargs):
    try:
        with function(*args, **kwargs):
            raise AssertionError(f"Expected HTTP {codes}, request succeeded")
    except HTTPError as exc:
        assert exc.code in codes, f"Expected HTTP {codes}, got {exc.code}"
        exc.close()


def read_result(client, conversation_id, prompt, request_id, *, attempt=None):
    start = time.perf_counter()
    first_ms = None
    tokens = []
    done = None
    for kind, data in client.stream(conversation_id, prompt, request_id, attempt=attempt):
        if kind == "delta":
            if first_ms is None:
                first_ms = round((time.perf_counter() - start) * 1000)
            tokens.append(data["text"])
        elif kind == "done":
            done = data
        elif kind == "error":
            raise AssertionError(data["message"])
    assert done and done["status"] == "complete"
    return "".join(tokens).strip(), len(tokens), first_ms, round((time.perf_counter() - start) * 1000)


@contextmanager
def owned_windows_child(pid, executable):
    """Use one verified process handle throughout a commissioning crash probe."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
    )
    kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    kernel.TerminateProcess.restype = wintypes.BOOL
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL

    # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_TERMINATE
    handle = kernel.OpenProcess(0x00101001, False, pid)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        image = ctypes.create_unicode_buffer(32768)
        length = wintypes.DWORD(len(image))
        if not kernel.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(length)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not Path(image.value).samefile(executable):
            raise RuntimeError("The reported process is not the installed Prime child.")

        def kill():
            if not kernel.TerminateProcess(handle, 1):
                raise ctypes.WinError(ctypes.get_last_error())
            if kernel.WaitForSingleObject(handle, 5000) != 0:
                raise RuntimeError("The selected Prime child did not exit.")

        yield kill
    finally:
        kernel.CloseHandle(handle)


def supervisor_identity(client, directory):
    snapshot = json.loads((directory / "status.json").read_text(encoding="utf-8"))
    live = client.json("/health/live", timeout=2)
    if (not live["run_id"] or live["run_id"] != snapshot.get("run_id")
            or live["pid"] != snapshot.get("server_pid")):
        raise RuntimeError("The loopback listener does not match the installed Prime supervisor.")
    return live, snapshot["supervisor_pid"]


def wait_for_recovered_child(client, directory, previous, supervisor_pid, started):
    deadline = started + 80
    ready_ms = None
    while time.perf_counter() < deadline:
        try:
            live, owner = supervisor_identity(client, directory)
            if live["pid"] != previous["pid"] and live["run_id"] != previous["run_id"]:
                ready = client.json("/health/ready", timeout=2)
                if ready["inference_ready"] and ready["gpu_available"] and ready["memory_ready"]:
                    assert owner == supervisor_pid, "A different supervisor replaced the child."
                    ready_ms = round((time.perf_counter() - started) * 1000)
                    break
        except (URLError, TimeoutError, ConnectionError, RuntimeError):
            pass
        time.sleep(0.25)
    if ready_ms is None:
        raise RuntimeError("The supervised Prime child did not restore RTX inference after the crash.")
    return ready_ms


def check_inflight_crash(base):
    """Interrupt only a real, synthetic test turn and validate its in-place retry."""
    if os.name != "nt":
        raise RuntimeError("This probe requires the installed Windows host.")
    directory = Path(os.environ["LOCALAPPDATA"]) / "Violett" / "PrimeHost"
    configuration = json.loads((directory / "config.json").read_text(encoding="utf-8-sig"))
    client = Client(base)
    if client.base != f"http://127.0.0.1:{int(configuration['port'])}":
        raise RuntimeError("Use the installed Prime loopback URL for the crash probe.")
    executable = Path(configuration["python"]).with_name("pythonw.exe")
    previous, owner = supervisor_identity(client, directory)
    assert client.json("/health/ready", timeout=2)["gpu_available"]
    client.json(client.api + "/local-session", data={"name": "Commissioning crash recovery"})
    status_path = client.api + "/status"

    try:
        if client.json(status_path, timeout=2)["active_turns"]:
            raise RuntimeError("Prime is handling another response. Wait for it to finish.")
        conversation_id = client.new()
        path = client.path(conversation_id)
        read_result(client, conversation_id, "Why is snow white? Answer briefly.", str(uuid4()))
        prior = client.json(path)["messages"]
        prompt = "Write a numbered list of forty different garden plants, with one sentence about each."
        request_id = str(uuid4())
        accepted = None
        started = None
        deltas = []
        with owned_windows_child(previous["pid"], executable) as kill:
            try:
                for kind, data in client.stream(conversation_id, prompt, request_id):
                    if kind == "accepted":
                        accepted = data
                    elif kind == "delta":
                        deltas.append(data["text"])
                        if len(deltas) == 4:
                            live, live_owner = supervisor_identity(client, directory)
                            activity = client.json(status_path, timeout=2)
                            if (live != previous or live_owner != owner or activity["active_turns"] != 1
                                    or client.json(path, timeout=2)["active_request_id"] != request_id):
                                raise RuntimeError("Only the selected commissioning turn can be interrupted.")
                            started = time.perf_counter()
                            kill()
                    elif kind == "done":
                        raise AssertionError("The test turn finished before the intended process termination.")
            except (HTTPException, ConnectionError, URLError):
                if started is None:
                    raise
        assert started is not None and accepted and len(deltas) >= 4
        ready_ms = wait_for_recovered_child(client, directory, previous, owner, started)
        saved = client.json(path)
        assert saved["messages"][:2] == prior
        assert len(saved["messages"]) == 4 and saved["active_request_id"] is None
        user, assistant = saved["messages"][-2:]
        assert user["id"] == accepted["user_id"] and user["text"] == prompt
        assert assistant["id"] == accepted["assistant_id"] and assistant["status"] == "failed"
        assert assistant["text"].startswith("".join(deltas)), "The crash lost streamed text already delivered."
        same_attempt = list(client.stream(conversation_id, prompt, request_id, attempt=1))
        assert same_attempt[-1][0] == "done" and same_attempt[-1][1]["status"] == "failed"
        before = client.json(status_path)["inference_samples"]
        report("forced crash during real RTX streaming", deltas_before_disconnect=len(deltas), ready_ms=ready_ms,
               prior_messages_preserved=len(prior), saved_partial_characters=len(assistant["text"]),
               interrupted_turn_status=assistant["status"])

        reply, chunks, first_ms, total_ms = read_result(client, conversation_id, prompt, request_id, attempt=2)
        assert len(reply) > 30 and chunks > 4
        retried = client.json(path)["messages"]
        assert len(retried) == 4 and retried[:2] == prior
        assert retried[-2]["id"] == user["id"] and retried[-2]["text"] == user["text"]
        assert retried[-1]["id"] == assistant["id"] and retried[-1]["text"] == reply
        assert retried[-1]["status"] == "complete"
        after = client.json(status_path)["inference_samples"]
        assert after == before + 1
        assert read_result(client, conversation_id, prompt, request_id, attempt=2)[0] == reply
        assert client.json(status_path)["inference_samples"] == after
        assert client.json(path)["messages"] == retried
        report("recovered turn retried in place exactly once", chunks=chunks, first_delta_ms=first_ms,
               total_ms=total_ms, user_messages=2, assistant_messages=2)
    finally:
        try:
            client.json(client.api + "/sign-out", data={}, timeout=2)
        except (URLError, ConnectionError, TimeoutError):
            pass


def check(args):
    first, second = Client(args.base), Client(args.base)
    endpoint = "/api/prime"
    deadline = time.perf_counter() + 75
    while time.perf_counter() < deadline:
        try:
            ready = first.json("/health/ready", timeout=2)
            break
        except HTTPError as exc:
            if exc.code != 503:
                raise
            exc.close()
        except (URLError, TimeoutError, ConnectionError):
            pass
        time.sleep(0.5)
    else:
        raise AssertionError("Prime did not become ready.")
    assert ready["inference_ready"] and ready["model_loaded"] and ready["gpu_available"]
    assert ready["model"].startswith("Qwen3-4B")
    report("health", model=ready["model"], gpu=ready["gpu"], memory=ready["memory_ready"])
    expect_error({401}, first.fetch, endpoint + "/conversations")
    expect_error({403}, first.fetch, endpoint + "/local-session", data={"name": "Blocked test"},
                 origin="https://wrong.example")
    for client, name in ((first, "Commissioning probe A"), (second, "Commissioning probe B")):
        client.json(endpoint + "/local-session", data={"name": name})
        assert client.json(endpoint + "/session")["authenticated"]
    report("loopback authentication and cross-origin rejection", authenticated_clients=2)
    if args.resume:
        receipt = json.loads(args.resume.read_text(encoding="utf-8"))
        history = first.json(first.path(receipt["conversation_id"]))
        saved, expected = history["messages"], receipt["messages"]
        assert len(saved) == len(expected)
        assert all({key: actual[key] for key in before} == before for actual, before in zip(saved, expected))
        report("conversation survives host restart", messages=len(history["messages"]))
        return

    conv = first.new()
    before = first.json(endpoint + "/status")["inference_samples"]
    prompt = "Explain in two sentences why leaves change color in autumn."
    request = str(uuid4())
    reply, chunks, first_ms, total_ms = read_result(first, conv, prompt, request)
    assert len(reply) > 35 and chunks > 4
    assert first.json(endpoint + "/status")["inference_samples"] > before
    report("RTX Qwen real streamed response", chunks=chunks, first_delta_ms=first_ms, total_ms=total_ms)
    restored = second.json(second.path(conv))
    assert [m["text"] for m in restored["messages"]] == [prompt, reply]
    assert read_result(first, conv, prompt, request)[0] == reply
    assert len(first.json(first.path(conv))["messages"]) == 2
    expect_error({409}, first.fetch, first.path(conv) + "/stream", data={
        "text": "Different prompt", "request_id": request,
    })
    report("shared persistence and replay with no duplicate turn", messages=2)

    reconnect_chat = first.new()
    reconnect_prompt = "Describe twelve common garden plants in a numbered list."
    reconnect_request = str(uuid4())
    before = first.json(endpoint + "/status")["inference_samples"]
    earlier = []
    with closing(first.stream(reconnect_chat, reconnect_prompt, reconnect_request)) as stream:
        for kind, data in stream:
            if kind == "delta":
                earlier.append(data["text"])
                if len(earlier) == 5:
                    break
    assert len(earlier) == 5, "The response ended before its socket could disconnect."
    resumed, resumed_chunks, _, _ = read_result(first, reconnect_chat, reconnect_prompt, reconnect_request)
    assert resumed.startswith("".join(earlier).lstrip()) and resumed_chunks > len(earlier)
    assert first.json(endpoint + "/status")["inference_samples"] == before + 1
    assert len(first.json(first.path(reconnect_chat))["messages"]) == 2
    report("reattached after a real SSE socket disconnect without a duplicate turn",
           deltas_before_disconnect=len(earlier), total_deltas=resumed_chunks)

    request = str(uuid4())
    stopped = False
    for kind, data in first.stream(conv, "Write a long list of different trees and describe each one.", request):
        if kind == "delta" and not stopped:
            stop = second.json(second.path(conv) + "/cancel", data={"request_id": request})
            assert stop["status"] == "cancelling"
            stopped = True
        if kind == "done":
            assert data["status"] == "cancelled"
    assert stopped and first.json(first.path(conv))["messages"][-1]["status"] == "cancelled"
    report("stop cancels real in-flight generation from a separate session")

    a, b = first.new(), second.new()
    with ThreadPoolExecutor(2) as pool:
        requests = [
            pool.submit(read_result, first, a, "In one sentence, explain how an eclipse occurs.", str(uuid4())),
            pool.submit(read_result, second, b, "In one sentence, explain how a seed germinates.", str(uuid4())),
        ]
        results = [result.result() for result in requests]
    assert results[0][0] != results[1][0]
    for conversation_id, result in zip((a, b), results):
        assert second.json(second.path(conversation_id))["messages"][-1]["text"] == result[0]
    report("simultaneous device requests remain in separate conversations", deltas=[r[1] for r in results])

    if args.voice:
        for _ in range(90):
            if first.json(endpoint + "/status")["voice_ready"]:
                break
            time.sleep(1)
        else:
            raise AssertionError("Local speech models did not warm.")
        speech_conv = first.new()
        read_result(first, speech_conv, "Say the river is quiet.", str(uuid4()))
        message = first.json(first.path(speech_conv))["messages"][-1]
        start = time.perf_counter()
        with first.fetch(endpoint + "/speech", data={
            "conversation_id": speech_conv, "message_id": message["id"],
        }) as response:
            assert response.headers.get_content_type() == "audio/wav"
            encoded = response.read()
        tts_ms = round((time.perf_counter() - start) * 1000)
        with wave.open(io.BytesIO(encoded)) as wav:
            assert wav.getframerate() == 24000 and wav.getnchannels() == 1
            assert wav.getsampwidth() == 2 and wav.getnframes() > 2400
            frames = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").astype(np.float32)
        resampled = np.clip(np.rint(resample_poly(frames, 2, 3)), -32768, 32767).astype("<i2")
        # Genuine Kokoro and Whisper calls with a TTS-generated test utterance.
        # Device microphones, enrollment and speaker playback are separate tests.
        start = time.perf_counter()
        try:
            transcription = first.json(endpoint + "/transcribe", data=resampled.tobytes(),
                                       media="application/octet-stream")["text"]
            assert "the river is quiet" in re.sub(r"[^\w\s]", "", transcription.lower()), transcription
            report("real local Kokoro-to-Whisper test audio", tts_ms=tts_ms,
                   asr_ms=round((time.perf_counter() - start) * 1000), audio_ms=round(len(frames) / 24))
        except AssertionError as exc:
            report("voice round-trip did not produce the expected words", tts_ms=tts_ms)
            raise exc

    if args.receipt:
        args.receipt.write_text(json.dumps({
            "conversation_id": conv, "messages": first.json(first.path(conv))["messages"],
        }, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8765")
    parser.add_argument("--receipt", type=Path)
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--voice", action="store_true")
    parser.add_argument("--inflight-crash", action="store_true",
                        help="Interrupt your installed host once to test recovery of a synthetic turn.")
    options = parser.parse_args()
    if options.inflight_crash:
        check_inflight_crash(options.base)
    else:
        check(options)
