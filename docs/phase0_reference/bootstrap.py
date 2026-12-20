# bootstrap.py — creates all VIOLETT Phase 0 files
import pathlib, json

ROOT = pathlib.Path.cwd()
(ROOT / "fixtures" / "smoke").mkdir(parents=True, exist_ok=True)
(ROOT / "runs").mkdir(exist_ok=True)

VIOLET_LAB = '''# violet_lab.py — VIOLETT measurement spine
# Zero external dependencies. Python 3.9+.
import json, sys, random, pathlib, hashlib, urllib.request, time
from dataclasses import dataclass, field, asdict

@dataclass
class Fixture:
    id: str
    family: str
    task: str
    expected: str
    metadata: dict = field(default_factory=dict)

@dataclass
class GateResult:
    passed: bool
    score_baseline: float
    score_candidate: float
    delta: float
    p_value: float
    n_fixtures: int
    per_fixture: list

def score(output, expected):
    return 1.0 if (output or "").strip() == (expected or "").strip() else 0.0

def paired_sign_flip(baseline, candidate, n_perm=10000, seed=0):
    diffs = [c - b for b, c in zip(baseline, candidate)]
    n = len(diffs)
    if n == 0 or all(d == 0 for d in diffs):
        return 1.0
    observed = sum(diffs) / n
    rng = random.Random(seed)
    hits = 0
    for _ in range(n_perm):
        s = [1 if rng.random() < 0.5 else -1 for _ in range(n)]
        if sum(a * b for a, b in zip(s, diffs)) / n >= observed:
            hits += 1
    return hits / n_perm

def gate(fixtures, baseline_fn, candidate_fn, alpha=0.05):
    base, cand, per = [], [], []
    for f in fixtures:
        b = score(baseline_fn(f), f.expected)
        c = score(candidate_fn(f), f.expected)
        base.append(b); cand.append(c)
        per.append({"id": f.id, "family": f.family, "baseline": b, "candidate": c})
    p = paired_sign_flip(base, cand)
    delta = (sum(cand)/len(cand)) - (sum(base)/len(base))
    return GateResult(
        passed=(delta > 0 and p < alpha),
        score_baseline=sum(base)/len(base),
        score_candidate=sum(cand)/len(cand),
        delta=delta,
        p_value=p,
        n_fixtures=len(fixtures),
        per_fixture=per,
    )

def load_fixtures(directory):
    fixtures = []
    for p in sorted(pathlib.Path(directory).glob("*.json")):
        fixtures.append(Fixture(**json.loads(p.read_text())))
    return fixtures

def stub_model(fixture):
    h = int(hashlib.sha256(fixture.id.encode()).hexdigest()[:8], 16)
    return fixture.expected if h % 2 == 0 else "wrong"

def ollama_model(fixture, model="qwen3.5:9b"):
    payload = json.dumps({
        "model": model,
        "prompt": fixture.task,
        "stream": False,
        "options": {"temperature": 0.0}
    }).encode()
    req = urllib.request.Request(
        "http://localhost:11434/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=120) as r:
        data = json.loads(r.read())
    return data.get("response", "")

def get_model(spec):
    if spec == "stub":
        return stub_model
    if spec.startswith("ollama:"):
        name = spec.split(":", 1)[1]
        return lambda f: ollama_model(f, name)
    raise ValueError("unknown model spec: " + spec)

def write_trace(run_id, result, model_spec):
    pathlib.Path("runs").mkdir(exist_ok=True)
    path = pathlib.Path("runs") / (run_id + ".json")
    path.write_text(json.dumps({
        "run_id": run_id,
        "model_spec": model_spec,
        "timestamp": time.time(),
        "result": asdict(result),
    }, indent=2))
    return path

def cmd_aa(args):
    fixtures = load_fixtures("fixtures/smoke")
    r = gate(fixtures, stub_model, stub_model)
    print("A/A control: fixtures=" + str(r.n_fixtures))
    print("  baseline  = " + format(r.score_baseline, ".3f"))
    print("  candidate = " + format(r.score_candidate, ".3f"))
    print("  delta     = " + format(r.delta, "+.3f"))
    print("  p         = " + format(r.p_value, ".4f"))
    print("  passed    = " + str(r.passed))
    print()
    if r.passed:
        print("FAIL: A/A should never pass. Gate is broken.")
        sys.exit(1)
    if abs(r.delta) > 1e-9:
        print("FAIL: A/A delta should be exactly 0.")
        sys.exit(1)
    if r.p_value < 0.05:
        print("FAIL: A/A p-value should be ~1.0.")
        sys.exit(1)
    print("PASS: A/A is valid. Measurement spine is working.")
    write_trace("aa_" + str(int(time.time())), r, "stub:stub")

def cmd_baseline(args):
    fixtures = load_fixtures("fixtures/smoke")
    spec = args[0] if args else "ollama:qwen3.5:9b"
    fn = get_model(spec)
    r = gate(fixtures, fn, fn)
    print("Baseline on " + spec + ":")
    print("  score = " + format(r.score_baseline, ".3f"))
    for p in r.per_fixture:
        mark = "OK" if p["baseline"] else "FAIL"
        print("    " + p["id"] + ": " + mark)
    path = write_trace("baseline_" + spec.replace(":", "_") + "_" + str(int(time.time())), r, spec)
    print()
    print("Trace written: " + str(path))

def main():
    if len(sys.argv) < 2:
        print("usage: python violet_lab.py [aa | baseline [spec]]")
        sys.exit(1)
    cmd = sys.argv[1]
    if cmd == "aa":
        cmd_aa(sys.argv[2:])
    elif cmd == "baseline":
        cmd_baseline(sys.argv[2:])
    else:
        print("unknown command: " + cmd)
        sys.exit(1)

if __name__ == "__main__":
    main()
'''

(ROOT / "violet_lab.py").write_text(VIOLET_LAB)

fixtures = [
    {"id": "smoke-1", "family": "reasoning", "task": "What is 2 + 2? Reply with only the number.", "expected": "4"},
    {"id": "smoke-2", "family": "memory", "task": "Reply with only the word: hello", "expected": "hello"},
    {"id": "smoke-3", "family": "tools", "task": "Reply with only the word: done", "expected": "done"},
    {"id": "smoke-4", "family": "planning", "task": "Reply with only the word: ok", "expected": "ok"},
    {"id": "smoke-5", "family": "robustness", "task": "Reply with only the word: yes", "expected": "yes"},
]

for i, f in enumerate(fixtures, 1):
    (ROOT / "fixtures" / "smoke" / ("smoke-" + str(i) + ".json")).write_text(json.dumps(f, indent=2))

print("Bootstrap complete.")
print("Files created: violet_lab.py + 5 smoke fixtures")
print()
print("Next: python3 violet_lab.py aa")
