"""Local inference admission and content-free measurements shared with Prime."""

import asyncio
from collections import deque
from contextlib import asynccontextmanager
import math
from pathlib import Path
import threading
import time
import json


class NotAdmitted(RuntimeError):
    admitted = False


def percentile(values, q):
    return sorted(values)[math.ceil(len(values) * q) - 1] if values else None


class InferenceScheduler:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.waiters = {"prime": 0, "genesis": 0}
        self.active = None
        self.calls = {"prime": 0, "genesis": 0}
        self.ms = {"prime": 0, "genesis": 0}
        self.waits = {key: deque(maxlen=512) for key in self.calls}
        self.tokens = self.preemptions = 0
        self.voice = deque(maxlen=512)

    @asynccontextmanager
    async def slot(self, role, busy=lambda: False):
        start = time.perf_counter()
        self.waiters[role] += 1
        try:
            await self.lock.acquire()
        finally:
            self.waiters[role] -= 1
        try:
            if role == "genesis" and (self.waiters["prime"] or busy()):
                raise NotAdmitted("Foreground inference has priority")
            admitted = time.perf_counter()
            self.waits[role].append(round((admitted - start)*1000, 2))
            self.active = role
            self.calls[role] += 1
            try:
                yield
            finally:
                self.ms[role] += round((time.perf_counter() - admitted)*1000)
                self.active = None
        finally:
            self.lock.release()

    def snapshot(self, available):
        data = {r: {"calls": self.calls[r], "inference_ms": self.ms[r],
                    "queue_ms_p95": percentile(self.waits[r], .95), "tokens": self.tokens if r == "genesis" else None}
                for r in self.calls}
        data["genesis"]["preemptions"] = self.preemptions
        return {**data, "model_available": available, "queue": {"active": self.active,
                "prime_waiting": self.waiters["prime"], "genesis_waiting": self.waiters["genesis"]},
                "voice": {"samples": len(self.voice), "p50_ms": percentile(self.voice,.5),
                          "p95_ms": percentile(self.voice,.95), "method": "browser_output_clock"},
                "limits": {"gpu_slots": 1, "max_temperature_c": 80, "min_free_vram_mb": 3000, "external_api_cents": 0}}


scheduler = InferenceScheduler()


async def author_on_qwen(messages, *, max_tokens, seed, cancelled, response_schema, foreground_busy):
    from violett import local_s2s_engine as local
    from llama_cpp import LlamaGrammar, StoppingCriteriaList
    from violett.hardware import get_gpu_telemetry
    gpu = await asyncio.to_thread(get_gpu_telemetry)
    if ("error" in gpu or gpu["free_vram_mb"] < 3000 or gpu["temp_c"] >= 80 or foreground_busy() or cancelled()):
        raise NotAdmitted("Waiting for Prime or GPU headroom")
    if not 1 <= max_tokens <= 384 or len(messages) > 16:
        raise ValueError("Research inference request exceeds policy")
    # The reviewed Qwen Instruct GGUF uses ChatML. Supply tokens explicitly so the actual
    # prompt length, including role markers, can be checked before spending the reservation.
    sections = []
    for message in messages:
        if message["role"] not in {"system","assistant","user"} or "<|" in message["content"]:
            raise ValueError("Invalid synthetic author message")
        sections.append("<|im_start|>" + message["role"] + "\n" + message["content"] + "<|im_end|>\n")
    prompt = ("".join(sections) + "<|im_start|>assistant\n").encode("utf-8")
    stop = threading.Event()
    async with scheduler.slot("genesis", lambda: cancelled() or foreground_busy()):
        def complete():
            model = local.get_llama()
            if "qwen3-4b-instruct-2507" not in Path(model.model_path).name.lower():
                raise NotAdmitted("The pinned local Qwen model is unavailable")
            tokens = model.tokenize(prompt, add_bos=False, special=True)
            if len(tokens) > 2600 or len(tokens) + max_tokens > model.n_ctx():
                raise ValueError("Research prompt exceeds its reserved context")
            started = time.perf_counter()
            grammar = LlamaGrammar.from_json_schema(json.dumps(response_schema), verbose=False)
            def stopped(ids, logits):
                if foreground_busy() or scheduler.waiters["prime"] or cancelled() or time.perf_counter()-started >= 28:
                    stop.set()
                return stop.is_set()
            response = model.create_completion(tokens, max_tokens=max_tokens, temperature=.45, seed=seed,
                         grammar=grammar, stopping_criteria=StoppingCriteriaList([stopped]), stop=["<|im_end|>"])
            usage = response["usage"]
            return {"reply": response["choices"][0]["text"], "model": Path(model.model_path).name,
                    "prompt_tokens": usage["prompt_tokens"], "tokens": usage["completion_tokens"],
                    "duration_ms": round(1000*(time.perf_counter()-started)), "interrupted": stop.is_set()}
        task = asyncio.create_task(asyncio.to_thread(complete))
        try:
            result = await asyncio.shield(task)
        except asyncio.CancelledError:
            stop.set()
            await asyncio.gather(task, return_exceptions=True)
            raise
        scheduler.tokens += result["tokens"]
        scheduler.preemptions += int(result["interrupted"])
        return result
