"""Capture and restore operator-owned Genesis staging sources without modifying the live checkout."""

import argparse
import difflib
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

from violett.genesis.baseline import ROOT, _dpapi, atomic_file, digest, encoded, source_file


def safe_member(name):
    path = PurePosixPath(name)
    return (str(path) == name and not path.is_absolute() and "\\" not in name and ":" not in name
            and all(part not in ("..",".","") and not part.startswith(".") for part in path.parts))


def staging_area():
    return (Path(os.environ["LOCALAPPDATA"])/"Violett"/"staging").resolve()


def verify_live(baseline):
    mismatches = [n for n, sha in baseline["source_hashes"].items() if digest(source_file(ROOT,n)) != sha]
    if mismatches:
        raise ValueError("Live inputs have drifted since the overnight baseline: " + ", ".join(mismatches))


MODEL_FIXTURES = {
    "models/llm/Llama-3.2-1B-Instruct-Q4_K_M.gguf":"6f85a640a97cf2bf5b8e764087b1e83da0fdb51d7c9fab7d0fece9385611df83",
    "models/kokoro/kokoro-v1.0.onnx":"beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a",
    "models/kokoro/voices-v1.0.bin":"bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
    "experiments/voice/samples/leda_reference.wav":"6a7ccf1bc3a4010ce29ca8c36cd3a04541b75c779a14f366af6b69d395ac5c6f"}


def file_sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def install_fixtures(source,destination):
    source=Path(source).absolute()
    destination=Path(destination).absolute()
    if (source==destination or any(p.resolve()!=p or p.parent!=staging_area() or not (p/".ready").is_file()
                                    for p in (source,destination))):
        raise ValueError("Select two distinct prepared staging trees.")
    for name, expected in MODEL_FIXTURES.items():
        old,new=source/name,destination/name
        if old.resolve()!=old or new.resolve()!=new or not old.is_file():
            raise ValueError("Fixture outside the reviewed staging source.")
        if new.exists():
            if file_sha(new)!=expected:
                raise ValueError("Existing staged model fixture differs from the pinned bytes.")
            continue
        new.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=new.parent,delete=False) as temp:
            temp_path=Path(temp.name)
        try:
            shutil.copyfile(old,temp_path)
            if file_sha(temp_path)!=expected:
                raise ValueError("Local model fixture differs from the reviewed checksum.")
            # The operator can retry a partial installation without replacing changed assets.
            os.link(temp_path,new)
        finally:
            temp_path.unlink(missing_ok=True)
    atomic_file(destination/"fixtures-manifest.json",encoded(MODEL_FIXTURES))
    return {"verified_fixtures":len(MODEL_FIXTURES),"destination":str(destination)}


def capture(directory, stage, label):
    base = json.loads((directory/"baseline.json").read_bytes())
    verify_live(base)
    stage = stage.resolve()
    if stage.parent != staging_area() or not (stage/".ready").is_file():
        raise ValueError("Select the separate prepared staging tree.")
    names = set(base["source_hashes"])
    for pattern in ("violett/genesis/*.py","tools/genesis_*.py","tests/test_genesis*.py",
                    "violett/genesis_*.py","tools/overnight_*.py"):
        names.update(n.relative_to(stage).as_posix() for n in stage.glob(pattern) if n.is_file())
    # Keep the staged operator guides alongside their versioned source.
    names.update(n.relative_to(stage).as_posix() for n in (stage/"docs/violett").glob("GENESIS_*.md") if n.is_file())
    inert_design="tools/genesis_followup_unique_leaf.py.txt"
    if (stage/inert_design).is_file():
        if digest(source_file(stage,inert_design))!="3a0f8db040b446f4a4b69ab96ce724ac5cc1318d3455e73aeaa881321a6762aa":
            raise ValueError("The inert retrieval design differs from the reviewed text.")
        names.add(inert_design)
    legacy_fixture = "tests/fixtures/genesis_v1_evaluator.zip"
    if (stage/legacy_fixture).is_file():
        if digest(source_file(stage,legacy_fixture)) != "e3b8db3616df08569ab4240198ec1f316f9d1d6481b0c8dc2215ed231d0a1753":
            raise ValueError("Historical synthetic evaluator archive needs independent review.")
        names.add(legacy_fixture)
    if any(not safe_member(n) for n in names):
        raise ValueError("Unexpected staging source path.")
    files = {n:source_file(stage,n) for n in sorted(names)}
    hashes = {n:digest(v) for n,v in files.items()}
    changed = {n:h for n,h in hashes.items() if base["source_hashes"].get(n) != h}
    revision = digest(encoded(hashes))
    folder = directory/"checkpoints"/revision
    manifest = {"label":label,"baseline":base["source_sha256"],"revision":revision,"files":hashes,"changed":changed}
    buf = io.BytesIO()
    with ZipFile(io.BytesIO(_dpapi((directory/"base.dpapi").read_bytes(),decrypt=True))) as old:
        with ZipFile(buf,"w",ZIP_DEFLATED) as archive:
            for n in changed:
                content = files[n]
                archive.writestr("source/"+n,content)
                before = old.read(n) if n in base["source_hashes"] else b""
                if n == legacy_fixture:
                    archive.writestr("patch/"+n+".diff","Historical fixture SHA-256 "+digest(content))
                else:
                    diff = difflib.unified_diff(before.decode("utf-8-sig").splitlines(keepends=True),
                                                content.decode("utf-8-sig").splitlines(keepends=True), "a/"+n,"b/"+n)
                    archive.writestr("patch/"+n+".diff","".join(diff))
    if any(digest(source_file(stage,n)) != h for n,h in hashes.items()):
        raise ValueError("Source changed while preserving this checkpoint. Retry the capture.")
    if not (folder/"changes.dpapi").exists():
        atomic_file(folder/"changes.dpapi",_dpapi(buf.getvalue()))
    with ZipFile(io.BytesIO(_dpapi((folder/"changes.dpapi").read_bytes(),decrypt=True))) as check:
        if any(digest(check.read("source/"+n)) != h for n,h in changed.items()):
            raise ValueError("Stage recovery archive failed readback verification.")
    atomic_file(folder/"manifest.json",encoded(manifest))
    atomic_file(directory/"latest.json",encoded({"revision":revision,"label":label}))
    return {"revision":revision,"files":len(files),"changed":len(changed),"label":label}


def restore(directory, revision, destination):
    if not re.fullmatch("[0-9a-f]{64}",revision):
        raise ValueError("Use a recorded full checkpoint digest.")
    destination=destination.absolute()
    if destination.parent.resolve()!=staging_area() or destination.exists() or destination.resolve()!=destination:
        raise ValueError("Restore into a new direct child of the staging directory.")
    folder=directory/"checkpoints"/revision
    manifest=json.loads((folder/"manifest.json").read_bytes())
    base=json.loads((directory/"baseline.json").read_bytes())
    if (digest(encoded(manifest["files"])) != revision or manifest["baseline"]!=base["source_sha256"]
            or any(not safe_member(n) for n in manifest["files"])):
        raise ValueError("Invalid source recovery manifest.")
    with ZipFile(io.BytesIO(_dpapi((directory/"base.dpapi").read_bytes(),decrypt=True))) as original:
        with ZipFile(io.BytesIO(_dpapi((folder/"changes.dpapi").read_bytes(),decrypt=True))) as changed:
            files={n:changed.read("source/"+n) if n in manifest["changed"] else original.read(n)
                   for n in manifest["files"]}
    if any(digest(b)!=manifest["files"][n] for n,b in files.items()):
        raise ValueError("Recovered bytes do not match their reviewed fingerprints.")
    destination.mkdir()
    for name,body in files.items():
        atomic_file(destination/name,body)
    atomic_file(destination/".ready",revision.encode())
    return {"restored":len(files),"revision":revision,"destination":str(destination)}


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("action",choices=("capture","restore","fixtures"))
    p.add_argument("--window",required=True)
    p.add_argument("--stage",type=Path,required=True)
    p.add_argument("--label",default="progress")
    p.add_argument("--revision")
    p.add_argument("--fixture-source",type=Path)
    args=p.parse_args()
    if not re.fullmatch(r"\d{8}",args.window):
        p.error("Select an eight-digit commissioning window.")
    directory=ROOT/"state"/"genesis-overnight"/args.window
    if args.action=="restore":
        result=restore(directory,args.revision or "",args.stage)
    elif args.action=="fixtures":
        if not args.fixture_source:
            p.error("Supply a prepared source tree with the checksum-pinned local fixtures.")
        result=install_fixtures(args.fixture_source,args.stage)
    else:
        result=capture(directory,args.stage,args.label)
    print(json.dumps(result))
