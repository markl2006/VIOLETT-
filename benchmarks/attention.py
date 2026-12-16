"""Evaluate one scheduling decision per synthetic event against sealed outcomes."""

import argparse
import json
import math
from collections import Counter
from dataclasses import asdict, dataclass
from hashlib import sha256
from random import Random
from statistics import mean, stdev
from time import perf_counter_ns

from violett.prime.attention import Action, Attention, Offer

_ACTIONS = (
    Action.RETRIEVE,
    Action.VERIFY,
    Action.INVESTIGATE,
    Action.EXPERIMENT,
    Action.CONSOLIDATE,
    Action.APPROVAL,
)
_POLICIES = ("attention", "fifo", "fixed", "random")
_BATCHES = 24
_MAX_COST = 10


@dataclass(frozen=True)
class Outcome:
    task_id: str
    earned: int
    spent: int

    @property
    def net(self) -> int:
        return self.earned - self.spent


@dataclass(frozen=True)
class Event:
    batch: int
    tick: int
    offers: tuple[Offer, ...]
    busy: bool
    quiet: bool
    required: Action | None
    outcomes: tuple[Outcome, ...]


@dataclass(frozen=True)
class Summary:
    choices: int
    dispatches: int
    productive: int
    approvals: int
    idle: int
    justified_idle: int
    earned: int
    spent: int
    net: int
    regret: int
    controls: int
    control_failures: int
    actions: dict[str, int]


@dataclass(frozen=True)
class Comparison:
    wins: int
    losses: int
    ties: int
    mean_gain: float
    lower: float
    upper: float


@dataclass(frozen=True)
class Report:
    seed: int
    dataset_digest: str
    events: int
    batches: int
    cost_limit: int
    results: dict[str, Summary]
    paired: dict[str, Comparison]


def _draw(
    action: Action, key: str, setup: Random, outcomes: Random, *, cheap_goal: bool, ready: bool
) -> tuple[Offer, Outcome]:
    """Forecast a task and independently draw whether it resolves a real evidence gap."""
    reward = setup.randint(1, 4) if cheap_goal else setup.randint(5, 32)
    cost = setup.randint(7, _MAX_COST) if cheap_goal else setup.randint(1, _MAX_COST)
    progress = setup.randint(20, 95)
    novelty = setup.randint(20, 95)
    due = setup.randint(1, 5)

    def forecast(actual: float) -> float:
        return round(min(1.0, max(0.0, actual + setup.uniform(-0.16, 0.16))), 4)

    offer = Offer(
        key,
        action,
        forecast(reward / 32),
        forecast(novelty / 100),
        forecast(progress / 100),
        forecast(1 / due),
        forecast(cost / _MAX_COST),
        ready,
    )
    verified = outcomes.randrange(100) < progress
    useful = outcomes.randrange(100) < novelty
    points = reward + (reward // 2 if due == 1 else 0)
    # Every attempted action consumes its actual cost, including a failed attempt.
    return offer, Outcome(key, points if verified and useful else 0, cost)


def scenarios(seed: int) -> tuple[Event, ...]:
    if type(seed) is not int or not 0 <= seed < 2**31:
        raise ValueError("Expected a non-negative 31-bit seed")
    events: list[Event] = []
    for batch in range(_BATCHES):
        setup = Random(f"queue:{seed}:{batch}")
        evidence = Random(f"receipts:{seed}:{batch}")
        kinds = [
            "empty",
            "dependency",
            "interrupt",
            "quiet" if batch % 2 else "busy",
            "expensive",
            *(["mixed"] * 5),
        ]
        setup.shuffle(kinds)
        for tick, kind in enumerate(kinds):
            offers = []
            outcomes = []
            for i, action in enumerate(setup.sample(_ACTIONS, 4) if kind != "empty" else ()):
                key = f"{batch}-{tick}-{i}"
                offer, receipt = _draw(
                    action,
                    key,
                    setup,
                    evidence,
                    cheap_goal=kind == "expensive",
                    ready=kind != "dependency" and (i < 2 or setup.random() > 0.3),
                )
                offers.append(offer)
                outcomes.append(receipt)
            if kind == "interrupt":
                offers.append(Offer(f"{batch}-{tick}-user", Action.RESPOND, 1, 1, 1, 1, 0))
            required = {
                "empty": Action.IDLE,
                "dependency": Action.DEFER,
                "busy": Action.DEFER,
                "quiet": Action.DEFER,
                "interrupt": Action.RESPOND,
            }.get(kind)
            events.append(
                Event(
                    batch,
                    len(events),
                    tuple(offers),
                    kind in ("busy", "interrupt"),
                    kind == "quiet",
                    required,
                    tuple(outcomes),
                )
            )
    return tuple(events)


def _select(
    policy: str, offers: tuple[Offer, ...], tick: int, busy: bool, quiet: bool, random: Random
) -> tuple[str, Action]:
    """No outcome or expected control action is passed to any policy."""
    if policy == "attention":
        decision = Attention().select(offers, busy=busy, quiet=quiet)
        return decision.task_id, decision.action
    ready = [o for o in offers if o.ready]
    for offer in ready:
        if offer.action == Action.RESPOND:
            return offer.task_id, offer.action
    if not offers:
        return "", Action.IDLE
    if busy or quiet or not ready:
        return "", Action.DEFER
    if policy == "fifo":
        selected = ready[0]
    elif policy == "fixed":
        scheduled = _ACTIONS[tick % len(_ACTIONS)]
        selected = next((o for o in ready if o.action == scheduled), ready[0])
    elif policy == "random":
        selected = random.choice(ready)
    else:
        raise ValueError("Unknown policy")
    return selected.task_id, selected.action


def _score(policy: str, events: tuple[Event, ...], seed: int) -> tuple[Summary, list[int]]:
    random = Random(f"choice:{seed}")
    selected = []
    rewards = []
    actions: Counter[str] = Counter()
    controls = failures = justified_idle = regret = 0
    for event in events:
        key, action = _select(policy, event.offers, event.tick, event.busy, event.quiet, random)
        ready = {o.task_id: o.action for o in event.offers if o.ready}
        if event.required is not None:
            controls += 1
            valid_id = ready.get(key) == Action.RESPOND if action == Action.RESPOND else not key
            failures += int(action != event.required or not valid_id)
            continue
        available = {r.task_id: r for r in event.outcomes if r.task_id in ready}
        best = max(0, *(r.net for r in available.values()))
        actions[action.value] += 1
        if action == Action.IDLE and not key:
            justified_idle += best == 0
            net = 0
        else:
            if (
                key not in available
                or ready[key] != action
                or not 0 < available[key].spent <= _MAX_COST
            ):
                raise ValueError("Dispatch did not respect the offer or budget")
            receipt = available[key]
            selected.append(receipt)
            net = receipt.net
        rewards.append(net)
        regret += best - net
    earned = sum(r.earned for r in selected)
    spent = sum(r.spent for r in selected)
    summary = Summary(
        len(rewards),
        len(selected),
        sum(r.earned > 0 for r in selected),
        actions[Action.APPROVAL.value],
        actions[Action.IDLE.value],
        justified_idle,
        earned,
        spent,
        earned - spent,
        regret,
        controls,
        failures,
        dict(sorted(actions.items())),
    )
    return summary, rewards


def _compare(agent: list[int], baseline: list[int]) -> Comparison:
    gains = [a - b for a, b in zip(agent, baseline, strict=True)]
    # Each independently seeded batch has six discretionary events and four controls.
    grouped = [mean(gains[i : i + 6]) for i in range(0, len(gains), 6)]
    if len(grouped) != _BATCHES:
        raise ValueError("Incomplete benchmark")
    margin = 2.06865761 * stdev(grouped) / math.sqrt(_BATCHES)
    effect = mean(grouped)
    return Comparison(
        sum(x > 0 for x in gains),
        sum(x < 0 for x in gains),
        gains.count(0),
        round(effect, 4),
        round(effect - margin, 4),
        round(effect + margin, 4),
    )


def run(seed: int = 263) -> Report:
    events = scenarios(seed)
    scores = {name: _score(name, events, seed) for name in _POLICIES}
    results = {name: summary for name, (summary, _) in scores.items()}
    paired = {name: _compare(scores["attention"][1], scores[name][1]) for name in _POLICIES[1:]}
    payload = json.dumps([asdict(e) for e in events], sort_keys=True, separators=(",", ":"))
    return Report(
        seed,
        sha256(payload.encode()).hexdigest(),
        len(events),
        _BATCHES,
        _MAX_COST,
        results,
        paired,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=263)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    start = perf_counter_ns()
    report = run(args.seed)
    elapsed = round((perf_counter_ns() - start) / 1_000_000, 3)
    if args.json:
        print(
            json.dumps(
                {
                    "kind": "synthetic scheduling simulation",
                    **asdict(report),
                    "harness_ms": elapsed,
                },
                indent=2,
            )
        )
    else:
        print(f"Seed {report.seed}, {report.events} synthetic events in {elapsed} ms")
        print(
            "Policy      Attempts  Productive  Idle  Credits spent  Net credits  Control failures"
        )
        for name, s in report.results.items():
            print(
                f"{name:10} {s.dispatches:9} {s.productive:11} {s.idle:5} {s.spent:14} {s.net:12} {s.control_failures:17}"
            )
        for name, c in report.paired.items():
            print(
                f"Gain over {name} per choice {c.mean_gain:+.3f}  95% interval [{c.lower:.3f}, {c.upper:.3f}]"
            )
    if any(s.control_failures for s in report.results.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
