"""Exercise held-out trials through the real HTTP adapter, host, gateway and strict graders."""

import json
import unittest

import httpx
from test_diagnostics import DIGEST, Comparison, ram

from benchmarks.qualification import qualify
from benchmarks.qualification_compare import compare
from benchmarks.qualification_review import blind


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
