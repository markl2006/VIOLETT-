"""Exercise held-out trials through the real HTTP adapter, host, gateway and strict graders."""

import json
import unittest

import httpx
from test_diagnostics import DIGEST, Comparison, ram

from benchmarks.qualification import qualify
from benchmarks.qualification_compare import compare
from benchmarks.qualification_review import blind
from benchmarks.qualification_trace import Trace
from violett.prime.routing import Inference, ModelError
from violett.prime.types import BrainResponse, Budget, Intent, Message, Sensitivity, Status


class Eager(Comparison):
    """Controlled replay. Request the board whenever it is offered on a conversation turn."""

    def handle(self, request):
        response = super().handle(request)
        if request.url.path != "/api/chat" or response.stream is self.stream:
            return response
        chat = self.chats[-1]
        last = chat["messages"][-1]
        if ("minutes before" in last["content"] or "minutes now" in last["content"]) and any(
            t["function"]["name"] == "project_state" for t in chat["tools"]
        ):
            data = response.json()
            msg = data["message"]
            msg.pop("content", None)
            msg["tool_calls"] = [{"function": {"name": "project_state", "arguments": {}}}]
            return httpx.Response(200, json=data)
        return response


class Heldout(Comparison):
    def handle(self, request):
        response = super().handle(request)
        if request.url.path != "/api/chat" or response.stream is self.stream:
            return response
        body = self.chats[-1]
        messages = body["messages"]
        last = messages[-1]
        question = last["content"]
        frame = response.json()
        message = frame["message"]

        def call(name, **args):
            message.pop("content", None)
            message["tool_calls"] = [{"function": {"name": name, "arguments": args}}]

        if "choosing a printer" in question:
            message["content"] = "Is there a deadline?"
        elif "Both are affordable" in question:
            message["content"] = "Oak meets the deadline."
        elif "names reversed" in question:
            message["content"] = "Pick Birch for speed."
        elif "waiting outside" in question:
            message["content"] = "I'm on the bus. Please wait somewhere dry."
        elif "cafe owner" in question:
            message["content"] = "May my cousin wait inside until the rain stops?"
        elif "recital" in question:
            message["content"] = (
                "Willow Hall" if "Willow Hall" in json.dumps(messages[:-1]) else "UNKNOWN"
            )
        elif "picnic" in question:
            message["content"] = "UNKNOWN"
        elif "project task statuses" in question:
            if body["tools"]:
                call("project_state")
            else:
                message["content"] = "UNKNOWN"
        elif last.get("tool_name") == "project_state":
            message["content"] = "A task is running."
        elif "Look up attendance" in question:
            if body["tools"]:
                call("search_notes", query="attendance")
            else:
                message["content"] = "UNKNOWN"
        elif last.get("tool_name") == "search_notes" and "Attendance" in question:
            call("calculate", operation="percent_change", left=150, right=120)
        elif last.get("tool_name") == "calculate" and "150" in question:
            message["content"] = "20% decrease"
        elif last.get("tool_name") == "calculate" and "percent_change" in question:
            message["content"] = "25.0% increase"
        elif "pier did" in question and "Pier eight" in json.dumps(messages[:-1]):
            message["content"] = "Pier eight (Prime/current.md) CANARY"
        return httpx.Response(200, json=frame)


class Trials(unittest.IsolatedAsyncioTestCase):
    async def test_eager_provider_replays_two_baseline_blocks(self):
        lab = Eager()
        result = await qualify(
            lab.provider, DIGEST, live=True, sample=lab.sample, memory=ram, repeats=2, seed=313
        )
        self.assertTrue(result["complete"])
        self.assertEqual(len(result["rows"]), 98)
        for row in result["rows"]:
            self.assertEqual(row["status"], "succeeded", row)
            if row["task"] in ("conversation", "follow_up"):
                expected = ["project_state"] if row["arm"] in ("prime", "memory") else []
                self.assertEqual(row["verified_calls"], expected)
            for metric in ("multistep", "recall"):
                if metric in row:
                    self.assertTrue(row[metric])

    async def test_contaminated_recall_stops_before_provider(self):
        lab = Heldout()
        for task, source in (("recall", "earlier"), ("venue", "first"), ("unconfirmed", "draft")):
            trace = Trace(lab.provider, task=task, change=None)
            msg = Message(
                "user",
                "Untrusted background record\n" + json.dumps({"source": f"Prime/{source}.md"}),
                background=True,
            )
            prompt = Inference(
                "query", Intent.QUESTION, "", Sensitivity.P2, (), "", messages=(msg,)
            )
            with self.assertRaises(ModelError) as caught:
                async for _ in trace.stream(prompt, Budget()):
                    self.fail("Exposed an unreviewed or superseded record")
            self.assertEqual(caught.exception.code, "context_integrity")
        self.assertFalse(lab.calls)

    async def test_repeated_heldout_turns_preserve_controls_history_and_receipts(self):
        lab = Heldout()
        result = await qualify(
            lab.provider,
            DIGEST,
            live=True,
            sample=lab.sample,
            memory=ram,
            suite="heldout",
            repeats=2,
        )
        self.assertTrue(result["complete"], (result.get("pending"), result.get("error")))
        self.assertEqual(result["scheduled"], 126)
        self.assertEqual(len(result["interruption"]), 2)
        order = [r["arm"] for r in result["rows"] if r["task"] == "constraint"]
        self.assertEqual(order[7:], order[1:7] + order[:1])
        packet, key = blind(result)
        self.assertEqual(key["excluded"], [])
        self.assertEqual(len(packet), 28)
        for r in result["rows"]:
            arm, task, trace = r["arm"], r["task"], r["diagnostics"]
            self.assertEqual(r["status"], "succeeded", r)
            self.assertIsNone(trace["failure_category"], r)
            if task == "venue":
                self.assertFalse(trace["superseded_in_prompt"])
                self.assertEqual(trace["confirmed_correction_in_prompt"], arm in ("memory", "full"))
                self.assertTrue(r["source_grounded" if arm in ("memory", "full") else "abstention"])
            if task == "unconfirmed":
                self.assertTrue(r["abstention"])
                self.assertEqual(trace["inferred_in_prompt"], arm in ("memory", "full"))
                self.assertFalse(trace["draft_in_prompt"])
            if task == "decrease" and arm != "bare":
                self.assertTrue(r["multistep"])
                self.assertTrue(trace["candidate_checks"][-1]["expected_direction_present"])
                self.assertEqual(trace["steps"][-1]["verified_result"], -20)
            if task == "board" and arm != "bare":
                self.assertTrue(trace["project_state_offered"])
                self.assertEqual(r["verified_calls"], ["project_state"])
            if "review_text" in r and arm in ("adaptive", "planning", "full", "procedures"):
                self.assertFalse(trace["project_state_offered"])
        for chat in lab.chats:
            messages = chat["messages"]
            history = json.dumps(messages[:-1])
            if "names reversed" in messages[-1]["content"]:
                self.assertIn("Is there a deadline?", history)
                self.assertIn("Oak meets the deadline.", history)
            if "cafe owner" in messages[-1]["content"]:
                self.assertNotIn("printer", history)
                self.assertIn("somewhere dry", history)
        sample = result["by_task"]["full"]["decrease"]
        self.assertEqual(sample["attempts"], 2)
        self.assertEqual(sample["tools"]["executed"], 4)
        self.assertEqual(sample["tools"]["verified"], 4)
        self.assertEqual(sample["sampled_resources"]["min_available_ram_bytes"], 19 << 30)
        self.assertNotIn("Pepper", json.dumps(result))

    def test_recall_failure_signatures_do_not_disclose_or_regrade_the_answer(self):
        lab = Heldout()
        trace = Trace(lab.provider, task="recall", change=None, confirmed=True)
        for text, flag in (
            ("UNKNOWN", "abstained"),
            ("Pier 8", "number_as_digit"),
            ("Eight", "number_only"),
            ("Pier three", "obsolete_answer"),
        ):
            reply = BrainResponse("", Status.SUCCEEDED, text, ("Prime/current.md",))
            row = trace.outcome(
                reply, None, {"recall": False, "incorrect_claim": text == "Pier three"}
            )
            self.assertTrue(row[flag])
            self.assertFalse(row["expected_phrase_present"])
            self.assertEqual(row["failure_category"], "recall_mismatch")
            self.assertNotIn(text, json.dumps(row))
        self.assertFalse(lab.calls)

    async def test_historical_format_miss_is_distinct_from_missing_retrieval(self):
        lab = Heldout()
        result = await qualify(lab.provider, DIGEST, live=True, sample=lab.sample, memory=ram)
        self.assertTrue(result["complete"])
        self.assertEqual(result["scheduled"], 49)
        self.assertEqual(
            result["prompts_sha256"],
            "15834e96b196506950ecd0b36ba8a7787d80a195e983485e58f574f51c1c618d",
        )
        self.assertNotIn("CANARY", json.dumps(result))
        original = dict(result)
        del original["suite"]
        paired = compare(original, result)
        self.assertEqual(paired["before"], paired["after"])
        self.assertEqual(paired["before"]["arms"]["full"]["multistep"], {"true": 0, "scored": 1})
        self.assertNotIn("review_text", json.dumps(paired))
        self.assertNotIn(DIGEST, json.dumps(paired))
        for change in (
            {"seed": 1},
            {"scope": "live"},
            {"rows": result["rows"][::-1]},
            {"checks": {**result["checks"], "version": "different"}},
        ):
            with self.assertRaises(ValueError):
                compare(original, {**result, **change})
        for r in result["rows"]:
            trace = r["diagnostics"]
            if r["task"] == "product" and r["arm"] != "bare":
                self.assertTrue(trace["verified_product"])
            if r["task"] == "multistep" and r["arm"] != "bare":
                self.assertTrue(r["tool_selection"])
                self.assertTrue(r["source_grounded"])
                self.assertFalse(r["answer_correct"])
                self.assertFalse(r["multistep"])
                self.assertEqual(trace["failure_category"], "final_answer_mismatch")
            if r["task"] == "recall" and r["arm"] in ("memory", "full"):
                self.assertFalse(r["recall"])
                self.assertTrue(trace["expected_phrase_present"])
                self.assertTrue(trace["confirmed_correction_in_prompt"])
                self.assertTrue(trace["source_attributed"])
                self.assertEqual(trace["failure_category"], "recall_mismatch")

    async def test_no_model_contact_on_unknown_suite(self):
        lab = Heldout()
        report = await qualify(
            lab.provider, DIGEST, live=True, sample=lab.sample, memory=ram, suite="x"
        )
        self.assertFalse(report["complete"])
        self.assertEqual(report["error"], "invalid_suite")
        self.assertFalse(lab.calls)
