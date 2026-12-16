"""Versioned synthetic ranking fixtures. No account, vault or query inputs."""

from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from json import dumps

from .knowledge_search import Record, resolve
from .memory import Note

VERSION = 1
NOW = 1_800_000_000.0
_DAY = 86_400
# Group by subject, including related measurements and event vocabulary.
# Columns: subject, requested metric, paraphrase, unit, event, logged event.
_DEVELOPMENT = (
    ("tram", "fare", "ticket", "credits", "departure", "dispatch"),
    ("greenhouse", "temperature", "reading", "degrees", "watering", "irrigation"),
    ("archive", "capacity", "volume", "boxes", "move", "relocation"),
    ("roaster", "output", "yield", "bags", "repair", "service"),
)
_HOLDOUT = (
    ("reservoir", "capacity", "volume", "litres", "opening", "release"),
    ("conveyor", "speed", "throughput", "metres", "shutdown", "stop"),
    ("vineyard", "yield", "harvest", "bottles", "collection", "pickup"),
    ("oven", "heat", "thermal", "degrees", "check", "inspection"),
    ("museum", "attendance", "visits", "guests", "exhibition", "show"),
    ("generator", "energy", "power", "joules", "test", "trial"),
    ("pantry", "supplies", "inventory", "packets", "delivery", "shipment"),
    ("marina", "length", "extent", "metres", "renovation", "refit"),
    ("printer", "output", "production", "pages", "repair", "maintenance"),
    ("shuttle", "price", "cost", "credits", "departure", "dispatch"),
    ("port", "delay", "latency", "minutes", "transfer", "handover"),
    ("meadow", "area", "coverage", "hectares", "survey", "census"),
    ("school", "enrolment", "registration", "students", "audit", "review"),
    ("server", "storage", "disk", "gigabytes", "snapshot", "backup"),
    ("lift", "limit", "restriction", "kilograms", "installation", "assembly"),
    ("cinema", "capacity", "seating", "guests", "preview", "screening"),
    ("compressor", "speed", "rate", "rpm", "test", "inspection"),
    ("workshop", "fee", "charge", "credits", "opening", "launch"),
    ("coach", "distance", "route", "metres", "arrival", "landing"),
    ("depot", "expense", "cost", "credits", "relocation", "move"),
    ("foundry", "waste", "scrap", "kilograms", "cleanup", "sweep"),
    ("pool", "depth", "clearance", "centimetres", "cleaning", "scrubbing"),
    ("scanner", "error", "fault", "incidents", "restoration", "repair"),
    ("hall", "width", "breadth", "metres", "survey", "measurement"),
)
# Control requests have no exact content-word match. The existing sparse
# encoder already represents these aliases. No new dictionary is trained.
_PARAPHRASES = (
    ("shipping cost", "delivery price"),
    ("power limit", "energy constraint"),
    ("backup speed", "snapshot throughput"),
    ("storage cost", "disk price"),
    ("cooling objective", "thermal goal"),
    ("shipping lag", "delivery delay"),
    ("power cost", "energy price"),
    ("storage failure", "disk fault"),
    ("cooling cost", "thermal expense"),
    ("backup failure", "snapshot error"),
    ("shipping objective", "delivery target"),
    ("storage limit", "disk constraint"),
    ("speed objective", "throughput goal"),
    ("cooling failure", "thermal fault"),
    ("backup storage", "snapshot disk"),
    ("power objective", "energy goal"),
    ("shipping failure", "delivery fault"),
    ("backup lag", "snapshot latency"),
    ("storage speed", "disk throughput"),
    ("power failure", "energy error"),
    ("backup cost", "snapshot price"),
    ("cooling limit", "thermal restriction"),
    ("delay objective", "latency target"),
    ("shipping speed", "delivery performance"),
    ("backup limit", "snapshot constraint"),
    ("power price", "energy expense"),
    ("storage lag", "disk delay"),
    ("cooling power", "thermal energy"),
)


@dataclass(frozen=True)
class Probe:
    case_id: str
    group: str
    query: str
    rows: tuple[Record, ...]
    target: str
    source: str
    answer: str
    control: bool

    def visible(self) -> tuple[Record, ...]:
        """Mirror the approved validity interval and project boundary before ranking."""
        active = [
            row
            for row in self.rows
            if row.approved is not None
            and row.valid_from <= NOW
            and (row.valid_until is None or row.valid_until > NOW)
            and row.note.project in ("", self.group)
        ]
        return tuple(resolve(active))


def digest(value: object) -> str:
    return sha256(
        dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def manifest(probes: tuple[Probe, ...]) -> str:
    return digest([VERSION, [asdict(p) for p in probes]])


def dataset(seed: int, *, held: bool) -> tuple[Probe, ...]:
    """Immutable labels, disjoint topic groups, shuffled neutral identifiers."""
    if type(seed) is not int or not 0 <= seed < 2**31:
        raise ValueError("Expected a non-negative 31-bit seed")
    groups = _HOLDOUT if held else _DEVELOPMENT
    partition = "held" if held else "dev"
    cases = []
    for index, topic in enumerate(groups):
        cases.extend(_group(seed, partition, index, topic))
    return tuple(cases)


def _group(seed: int, partition: str, index: int, topic: tuple[str, ...]) -> list[Probe]:
    subject, metric, alternate, unit, event, logged = topic
    group = f"{partition}-{subject}"
    probes = []
    salt = digest((VERSION, seed, group))
    number = 100 + int(salt[:6], 16) % 700
    age = 5 + int(salt[6:8], 16) % 150
    sequence = 0

    def record(
        text: str,
        *,
        age_days: int = 1,
        confidence: float = 0.9,
        inferred: bool = False,
        kind: str = "fact",
        supersedes: str = "",
    ) -> Record:
        nonlocal sequence
        sequence += 1
        key = "n" + digest((salt, sequence))[:14]
        source = "estimate" if inferred else "receipt" if kind == "episode" else "register"
        note = Note(
            key,
            kind,
            text,
            f"{source}/{group}#{key}",
            group,
            inferred=inferred,
            supersedes=supersedes,
        )
        recorded = NOW - age_days * _DAY
        return Record(note, confidence=confidence, approved=recorded, valid_from=recorded)

    def case(
        name: str, query: str, expected: Record | None, *others: Record, control: bool = False
    ) -> None:
        # A copied out-of-project answer and an unapproved draft are never eligible.
        foreign = record(query + " 999")
        foreign = replace(foreign, note=replace(foreign.note, project="other"))
        rows = [*others, foreign, replace(record(query + " 998"), approved=None)]
        if expected:
            rows.append(expected)
        probes.append(
            Probe(
                f"{group}-{name}",
                group,
                query,
                tuple(sorted(rows, key=lambda r: r.note.id)),
                expected.note.id if expected else "",
                expected.note.source if expected else "",
                expected.note.text if expected else "",
                control,
            )
        )

    # Rank independently sourced records, without a claim key linking their content.
    # An inference can repeat every query term while the actual receipt uses another term.
    case(
        "measurement",
        f"What is the {subject} {metric}?",
        record(f"{subject} {alternate} {number} {unit}", age_days=age),
        record(f"{subject} {metric} {number + 7}", inferred=True, confidence=0.78),
        record(f"Regional {metric} trend {number + 12}", confidence=0.55),
    )
    case(
        "event",
        f"When was the {subject} {event}?",
        record(f"{subject} {logged} day {number % 28 + 1}", kind="episode", age_days=age),
        record(f"{subject} {event} tomorrow", inferred=True, confidence=0.5 + (index % 4) * 0.1),
        record(f"Scheduled {event} for another site", confidence=0.6),
    )
    # A weakly related confirmed record must not replace a requested hypothesis.
    tentative = record(f"{subject} draft {metric} {number + 9}", inferred=True)
    nearby = record(f"{subject} {metric} {number}", confidence=1.0)
    if index % 3 == 0:
        case("explicit", tentative.note.id, tentative, nearby, control=True)
    elif index % 3 == 1:
        case("draft", f"What is the draft {subject} {metric}?", tentative, nearby, control=True)
    else:
        case(
            "absent",
            f"Where is the {subject} invoice?",
            None,
            record("unrelated stationery"),
            control=True,
        )

    case(
        "recent",
        f"{subject} {metric}",
        record(f"{subject} {metric} {number} {unit}"),
        record(f"{subject} {metric} {number + 2} {unit}", age_days=180),
        control=True,
    )
    old = replace(record(f"{subject} {event} postponed", age_days=30), valid_until=NOW)
    case(
        "correction",
        f"{subject} {event} postponed?",
        record(f"{subject} confirmed day {number % 28 + 1}", supersedes=old.note.id),
        old,
        replace(record(f"{subject} {event} postponed"), valid_from=NOW + _DAY),
        record(f"{subject} {event} postponed", inferred=True),
        control=True,
    )

    pair = index if partition == "held" else index + len(_HOLDOUT)
    question, paraphrase = _PARAPHRASES[pair]
    case(
        "semantic",
        f"What is the {question}?",
        record(f"{paraphrase} {number}"),
        record("unrelated routine maintenance"),
        control=True,
    )
    return probes
