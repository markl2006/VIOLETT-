"""Hash local character sources and optionally make verified, versioned copies."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
from zipfile import BadZipFile, ZipFile


BASE = Path(__file__).resolve().parents[1]
MESH_TYPES = {".blend", ".blend1", ".glb", ".gltf", ".fbx", ".obj", ".dae", ".vrm", ".usd", ".usdz"}
MEDIA_TYPES = {".png", ".jpg", ".webp", ".tga", ".psd", ".mp4", ".webm", ".html", ".zip"}
NAME_HINTS = ("violett", "meshy", "starlit", "shadow character", "donor", "a-pose", "gold_standard")
SKIP_DIRS = {".git", ".venv", "__pycache__", "node_modules", ".pytest_cache"}


def file_hash(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def relevant(path, expected_sizes):
    if path.suffix.lower() in MESH_TYPES:
        return True
    if path.suffix.lower() not in MEDIA_TYPES:
        return False
    return any(word in path.name.lower() for word in NAME_HINTS) or path.stat().st_size in expected_sizes


def inventory(roots, manifest, excluded):
    expected_sizes = {entry["bytes"] for entry in manifest["assets"]}
    seen = set()
    files = []
    warnings = []

    def walk_error(error):
        warnings.append(str(error))

    for root in roots:
        if not root.is_dir():
            continue
        for folder, subdirs, filenames in os.walk(root, onerror=walk_error):
            current = Path(folder)
            subdirs[:] = [
                name for name in sorted(subdirs)
                if name not in SKIP_DIRS
                and not (current / name).is_symlink()
                and not (current / name).is_junction()
                and (current / name).resolve() != excluded
            ]
            for name in sorted(filenames):
                candidate = current / name
                try:
                    if candidate.is_symlink() or not relevant(candidate, expected_sizes):
                        continue
                    path = candidate.resolve()
                    if path in seen:
                        continue
                    seen.add(path)
                    entry = {"path": str(path), "bytes": path.stat().st_size, "sha256": file_hash(path)}
                    if path.suffix.lower() == ".zip":
                        try:
                            with ZipFile(path) as archive:
                                entry["archive_members"] = [
                                    {"name": item.filename, "bytes": item.file_size}
                                    for item in archive.infolist() if not item.is_dir()
                                ]
                        except BadZipFile:
                            warnings.append(f"Could not read ZIP directory: {path}")
                    files.append(entry)
                except OSError as error:
                    warnings.append(str(error))
    return files, warnings


def verified_copy(source, target, expected, readonly):
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if file_hash(target) != expected:
            raise ValueError(f"Existing copy differs; choose a new version: {target}")
    else:
        # Exclusive create prevents overwriting existing development edits.
        with source.open("rb") as reader, target.open("xb") as writer:
            try:
                shutil.copyfileobj(reader, writer)
            except OSError as error:
                raise OSError(f"Copy interrupted. Preserve the source and use a new version: {target}") from error
        if file_hash(target) != expected:
            raise ValueError(f"Copy checksum mismatch: {target}")
    if readonly:
        target.chmod(stat.S_IREAD)
    return str(target)


def resolve_manifest(manifest, files, local, version):
    identities = []
    for entry in manifest["assets"]:
        matches = [f for f in files if f["sha256"] == entry["sha256"]]
        same_name = [
            f for f in files if Path(f["path"]).name.lower() == entry["filename"].lower()
            and f["sha256"] != entry["sha256"]
        ]
        identity = dict(entry, status="hash-verified" if matches else "missing exact hash",
                        matches=matches, different_content_same_filename=same_name)
        if version and matches:
            master = local / "master" / entry["filename"]
            work = local / "working" / version / entry["filename"]
            identity["read_only_copy"] = verified_copy(Path(matches[0]["path"]), master, entry["sha256"], True)
            identity["development_copy"] = verified_copy(master, work, entry["sha256"], False)
        identities.append(identity)
    return identities


def stage_donor(source, local, version):
    source = source.resolve()
    digest = file_hash(source)
    entry = {"source": str(source), "bytes": source.stat().st_size, "sha256": digest, "status": "uninspected candidate"}
    if version:
        master = local / "master" / "donors" / digest / source.name
        work = local / "working" / version / source.name
        entry["read_only_copy"] = verified_copy(source, master, digest, True)
        entry["development_copy"] = verified_copy(master, work, digest, False)
    return entry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, action="append", required=True, help="Repeat for additional search roots")
    parser.add_argument("--manifest", type=Path, default=BASE / "ASSET_MANIFEST.json")
    parser.add_argument("--out", type=Path, default=BASE / "local")
    parser.add_argument("--stage", metavar="VERSION", help="Stage matching SHA-256 assets into read-only master and a working version")
    parser.add_argument("--donor", type=Path, action="append", default=[], help="Explicitly supplied, uninspected GLB or FBX")
    args = parser.parse_args()
    if args.stage and (Path(args.stage).name != args.stage or args.stage in {".", ".."}):
        parser.error("stage version must be a directory name")
    if any(not path.is_file() or path.suffix.lower() not in {".glb", ".fbx"} for path in args.donor):
        parser.error("--donor must specify an existing GLB or FBX file")
    local = args.out.resolve()
    args.manifest = args.manifest.resolve()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    files, warnings = inventory(args.root, manifest, local)
    identities = resolve_manifest(manifest, files, local, args.stage)
    donors = [stage_donor(source, local, args.stage) for source in args.donor]
    report = {
        "roots": [str(root.resolve()) for root in args.root if root.is_dir()],
        "unavailable_roots": [str(root) for root in args.root if not root.is_dir()],
        "scope": "Local files by supported mesh extension, known filename terms or manifest byte size. ZIP directory entries only.",
        "required_new_asset": manifest["required_new_asset"],
        "warning": "A hash match verifies identity. Asset licensing and anatomy approval require separate review.",
        "manifest_assets": identities,
        "submitted_donors": donors,
        "discovered": files,
        "scan_warnings": warnings,
    }
    local.mkdir(parents=True, exist_ok=True)
    (local / "inventory.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for entry in identities:
        print(f"{entry['status']}: {entry['filename']}")
    print(f"{len(files)} files; {len(warnings)} scan warnings; report: {local / 'inventory.json'}")


if __name__ == "__main__":
    main()
