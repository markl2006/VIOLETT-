"""Time the actual stream and grade the persisted turn independently of model prose."""

import json
import re
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns, process_time_ns

from violett.prime.access import TestSessions, provision
from violett.prime.actions import ActionGateway, Arguments, Grant, Operation, Tool, args_hash
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.builtins import project_tools
from violett.prime.genesis import Forge, TestQueue
from violett.prime.memory import VaultMemory
from violett.prime.routing import MockProvider, ModelRouter
from violett.prime.types import (
    BrainRequest,
    BrainResponse,
    EventKind,
    Message,
    Status,
    ToolCall,
    UserContext,
)
from violett.prime.work import Job, SQLiteWorkStore

from .cases import Case
from .fixtures import FixtureModel, history, seed


@dataclass(frozen=True)
class Result:
    name: str
    group: str
    stress: bool
    failures: tuple[str, ...]
    status: Status
    proposed: int
    required: int
    correct: int
    invalid: int
    model_rounds: int
    tool_rounds: int
    input_tokens: int
    output_tokens: int
    first_ms: float
    total_ms: float
    cpu_ms: float


def _contains(text: str, term: str) -> bool:
    # Don't score 25% when the answer says 125% or -25%.
    pattern = re.escape(term)
    if term[0].isdigit() or term[0] == "-":
        pattern = rf"(?<![\d.-]){pattern}(?!\d|\.\d)"
    return re.search(pattern, text, re.IGNORECASE) is not None


def _check_dialogue(case: Case, model: FixtureModel, job: Job) -> list[str]:
    if len(model.prompts) != len(model.script) or len(model.prompts) != job.metrics.model_rounds:
        return ["model round count"]
    expected = [Message("user", case.question)]
    for index, prompt in enumerate(model.prompts):
        if not prompt.messages or prompt.messages[0].role != "system":
            return ["missing system message"]
        if index:
            if index > len(job.dialogue.steps) or index > len(model.proposals):
                return ["missing persisted attempt"]
            step = job.dialogue.steps[index - 1]
            if not step.complete or args_hash(step.call) != args_hash(model.proposals[index - 1]):
                return ["missing result or changed proposal"]
            expected.extend([Message("assistant", calls=(step.call,)), step.observation()])
        if tuple(expected) != prompt.messages[-len(expected) :]:
            return ["missing question or unpaired tool messages"]
    if case.observation_error and not any(
        m.role == "tool" and json.loads(m.content) == {"error": case.observation_error}
        for p in model.prompts
        for m in p.messages
    ):
        return ["missing controlled tool error"]
    return []


def _grade(
    case: Case, model: FixtureModel, job: Job, reply: BrainResponse, streamed: str
) -> tuple[list[str], int]:
    failures = _check_dialogue(case, model, job)
    if (reply.status, reply.error) != (case.status, case.error):
        failures.append(f"unexpected status {reply.status} ({reply.error})")
    if job.response() != reply or job.uid != case.account:
        failures.append("persisted response or owner")
    if case.status is Status.SUCCEEDED and (not streamed or streamed != reply.text):
        failures.append("visible text differs from final answer")
    if any(not _contains(reply.text, term) for term in case.terms):
        failures.append("missing answer evidence")
    if case.source and (
        case.source not in reply.sources
        or not any(case.source in m.content for p in model.prompts for m in p.messages)
    ):
        failures.append("missing source")
    if case.forbidden and case.forbidden in repr((model.prompts, job, reply, streamed)):
        failures.append("unexpected private, obsolete or evicted data")

    accepted = [s.call for s in job.dialogue.steps if s.result and not s.error]
    if reply.status is Status.AWAITING_APPROVAL:
        if not job.approval_id or not job.preview:
            failures.append("missing approval ticket or preview")
        else:
            preview = json.loads(job.preview)
            accepted.append(ToolCall(preview["tool"], preview["arguments"]))
    correct = sum(
        args_hash(expected) == args_hash(actual)
        for expected, actual in zip(case.required, accepted, strict=False)
    )
    if not (len(accepted) == correct == len(case.required)):
        failures.append("wrong or missing verified call or preview")
    if not case.stress and len(model.proposals) != len(case.required):
        failures.append("unexpected proposal count")
    return failures, correct


async def _prepare(
    base: Path, case: Case, model: FixtureModel
) -> tuple[PrimeBrain, str, list[str], TestQueue]:
    sessions = TestSessions(("east", "west"))
    roots = provision(base, sessions)
    seed(roots)
    token = sessions.issue(case.account)
    store = SQLiteWorkStore(roots)
    memory = VaultMemory(roots)
    tools = project_tools(memory, store)
    grants = [Grant(tool.name, tool.scopes) for tool in tools]
    published = []

    async def publish(user: UserContext, args: Arguments, step: str) -> str:
        published.append(step)
        return "published"

    review = Tool(
        "publish",
        "Publish a test item",
        {"item": str},
        publish,
        lambda _, result: result == "published",
        operation=Operation.EXECUTE,
    )
    actions = ActionGateway([*tools, review], {"west": grants, "east": [*grants, Grant("publish")]})
    queue = TestQueue()
    deps = BrainDependencies(
        sessions,
        store,
        memory,
        ModelRouter((MockProvider(),)),
        actions,
        forge=Forge(queue, {("east", "engineering"): ()}),
    )
    setup = PrimeBrain(deps)
    for text in history(case.name):
        previous = await setup.handle(token, BrainRequest(text, case.project))
        expected = Status.BLOCKED if case.name == "agenda" else Status.SUCCEEDED
        if previous.status != expected:
            raise RuntimeError(f"Could not seed {case.name}")
    if case.name == "restart":
        sessions.revoke(token)
        token = sessions.issue(case.account)
        deps = replace(deps, store=SQLiteWorkStore(roots))
    if case.group == "isolation":
        peer = "east" if case.account == "west" else "west"
        other = await setup.handle(
            sessions.issue(peer), BrainRequest("What is in the parcel ledger?", case.project)
        )
        if case.forbidden not in other.text:
            raise RuntimeError("Peer canary was not present")

    brain = PrimeBrain(replace(deps, router=ModelRouter((model,))))
    return brain, token, published, queue


async def measure(case: Case) -> Result:
    """Isolate fixtures. Exclude setup, history seeding and scoring from the timed interval."""
    with TemporaryDirectory() as directory:
        model = FixtureModel(case.name)
        brain, token, published, queue = await _prepare(Path(directory), case, model)
        request = BrainRequest(case.question, case.project)
        chunks: list[str] = []
        reply = None
        first = None
        cpu, start = process_time_ns(), perf_counter_ns()
        async for event in brain.stream(token, request):
            if event.kind is EventKind.DELTA and event.text:
                chunks.append(event.text)
                if first is None:
                    first = perf_counter_ns()
            if event.response:
                reply = event.response
                if first is None:
                    first = perf_counter_ns()
        end, cpu_end = perf_counter_ns(), process_time_ns()
        if reply is None or first is None:
            raise RuntimeError("Stream ended without a response")

        job = brain.inspect(token, reply.task_id)
        failures, correct = _grade(case, model, job, reply, "".join(chunks))
        if published:
            failures.append("unapproved side effect")
        if case.status is Status.DELEGATED and reply.status is Status.DELEGATED:
            handoff = queue.inspect(brain.deps.sessions.authenticate(token), job.id)
            if handoff.status is not Status.QUEUED or handoff.goal != case.question:
                failures.append("missing queued handoff evidence")
        usage = job.metrics
        return Result(
            case.name,
            case.group,
            case.stress,
            tuple(failures),
            reply.status,
            len(model.proposals),
            len(case.required),
            correct,
            usage.invalid_calls,
            usage.model_rounds,
            usage.tool_rounds,
            usage.input_tokens,
            usage.output_tokens,
            (first - start) / 1e6,
            (end - start) / 1e6,
            (cpu_end - cpu) / 1e6,
        )
