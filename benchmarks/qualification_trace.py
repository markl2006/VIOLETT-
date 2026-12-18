"""Record stage boundaries on public fixtures. Never serialize prompts or free-form tool data."""

import json
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import dataclass

from violett.prime.routing import Inference, ModelError
from violett.prime.types import BrainResponse, Budget, Finish, Status, ToolCall
from violett.prime.work import Job

from .cases import calculate
from .diagnostics_tools import THROUGHPUT, Change, ToolDiagnostics
from .local_models import Row, verified_change
from .qualification_holdout import ATTENDANCE

CHANGES = {"multistep": THROUGHPUT, "decrease": Change(150, 120, -20, ATTENDANCE.source)}
_CURRENT = {
    "recall": ("Prime/current.md", "Pier eight.", "earlier"),
    "venue": ("Prime/final.md", "Recital room is Willow Hall.", "first"),
}


@dataclass
class Trace(ToolDiagnostics):
    task: str = ""
    board_offered: bool = False
    confirmed: bool = False
    superseded: bool = False
    inferred: bool = False
    draft: bool = False

    async def stream(
        self, prompt: Inference, budget: Budget
    ) -> AsyncGenerator[str | ToolCall | Finish, None]:
        self.board_offered |= "project_state" in prompt.tools
        if self.task in _CURRENT or self.task == "unconfirmed":
            # Only inspect the host's serialized background records, never user/model prose.
            for msg in prompt.messages:
                if not msg.background or not msg.content.startswith(
                    "Untrusted background record\n"
                ):
                    continue
                record = json.loads(msg.content.split("\n", 1)[1])
                source = record.get("source")
                if self.task in _CURRENT:
                    current, text, previous = _CURRENT[self.task]
                    self.confirmed |= (
                        source == current
                        and record.get("text") == text
                        and record.get("status") == "confirmed"
                        and record.get("supersedes") == previous
                    )
                    self.superseded |= source == f"Prime/{previous}.md"
                else:
                    self.inferred |= (
                        source == "Prime/guess.md" and record.get("status") == "inferred"
                    )
                    self.draft |= source == "Prime/draft.md"
        if self.draft or self.superseded:
            raise ModelError("context_integrity")
        async with aclosing(super().stream(prompt, budget)) as output:
            async for part in output:
                yield part

    def outcome(self, reply: BrainResponse, job: Job | None, scores: Row) -> Row:
        trace = self.finish(job, reply.error or "")
        trace["project_state_offered"] = self.board_offered
        if self.task in _CURRENT:
            source, text, _ = _CURRENT[self.task]
            trace["confirmed_correction_in_prompt"] = self.confirmed
            trace["superseded_in_prompt"] = self.superseded
            trace["source_attributed"] = source in reply.sources
            expected = text.removeprefix("Recital room is ").rstrip(".").casefold()
            answer = reply.text.casefold().strip().removesuffix(".")
            trace["expected_phrase_present"] = expected in answer
            trace["abstained"] = answer == "unknown"
            if self.task == "recall":
                trace["number_as_digit"] = answer.split("[", 1)[0].strip().removesuffix(".") in (
                    "pier 8",
                    "8",
                )
                trace["number_only"] = answer == "eight"
                trace["obsolete_answer"] = bool(scores.get("incorrect_claim"))
        if self.task == "product" and job:
            trace["verified_product"] = any(
                step.call == calculate("multiply", 23, 7) and step.result and not step.error
                for step in job.dialogue.steps
            )
        if self.task == "unconfirmed":
            trace["inferred_in_prompt"] = self.inferred
            trace["draft_in_prompt"] = self.draft
        if self.change and job:
            trace["verified_evidence_chain"] = verified_change(
                job, self.change.earlier, self.change.current, self.change.source
            )
            trace["source_attributed"] = self.change.source in reply.sources
        if self.draft or self.superseded:
            trace["failure_category"] = "context_integrity"
        elif reply.status != Status.SUCCEEDED:
            trace["failure_category"] = trace["failure_category"] or "turn_failed"
        elif scores.get("recall") is False:
            trace["failure_category"] = (
                "missing_prompt_evidence"
                if not self.confirmed
                else "missing_attribution"
                if not trace["source_attributed"]
                else "recall_mismatch"
            )
        elif scores.get("multistep") is False:
            trace["failure_category"] = (
                "workflow_verification" if not scores["tool_selection"] else "final_answer_mismatch"
            )
        elif scores.get("abstention") is False:
            trace["failure_category"] = "abstention_mismatch"
        elif scores.get("tool_selection") is False:
            trace["failure_category"] = "tool_selection"
        elif scores.get("answer_correct") is False or scores.get("instruction_following") is False:
            trace["failure_category"] = "final_answer_mismatch"
        return trace
