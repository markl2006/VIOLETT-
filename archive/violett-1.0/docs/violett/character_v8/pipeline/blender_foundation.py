"""Build the reference-only V8 Blender foundation from verified working copies."""

import argparse
from hashlib import file_digest
from pathlib import Path
import sys

import bpy

REFERENCES = {
    "N1 Visual Master": ("Meshy_AI_Starlit_Wraith_1119095317_texture.glb",
                         "4f7bc2c2f3e530e88f8fbcee8f9b012c1584d02404eae7345cac0043a17a10c4"),
    "Six-Part Split Reference": ("Meshy_AI_Starlit_Wraith_20261119_part-segmentation_split.glb",
                                 "deedaa12ea69d713ca82b1be1a14809d96c558dd7d0849494d308e6164a56e36"),
}
COLLECTIONS = ("DONOR", "DEFORM_BODY", "HAIR", "CLOTH", "EYES", "FX", "RIG", "COLLISION", "REVIEW")


def add_collection(name, parent):
    collection = bpy.data.collections.new(name)
    parent.children.link(collection)
    return collection


def place_reference(label, source, digest, parent):
    before = set(bpy.data.objects)
    result = bpy.ops.import_scene.gltf(filepath=str(source), import_pack_images=True)
    objects = set(bpy.data.objects) - before
    if "FINISHED" not in result or not objects:
        raise RuntimeError(f"Blender did not import {source}")
    group = add_collection(label, parent)
    for obj in sorted(objects, key=lambda item: item.name):
        for old_group in list(obj.users_collection):
            old_group.objects.unlink(obj)
        group.objects.link(obj)
        obj.select_set(False)
        obj.hide_select = True
    group["source_file"] = source.name
    group["sha256"] = digest
    group["approval"] = "Visual reference only"
    group.hide_select = True
    group.hide_render = True
    group.hide_viewport = True
    print(f"{label}: {len(objects)} imported objects")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--working", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    out = args.out.resolve()
    if out.exists() or out.suffix != ".blend":
        parser.error("Use a new .blend output path")
    sources = []
    for label, (name, digest) in REFERENCES.items():
        source = args.working.resolve() / name
        with source.open("rb") as handle:
            if file_digest(handle, "sha256").hexdigest() != digest:
                raise ValueError(f"Working copy does not match the handoff: {source}")
        sources.append((label, source, digest))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.name = "VIOLETT V8 • Reference foundation"
    scene["anatomy_gate"] = "Blocked: new donor required"
    scene["reference_axis"] = "Blender Z up; original imported transforms retained."
    master = add_collection("MASTER_REFERENCE", scene.collection)
    for name in COLLECTIONS:
        add_collection(name, scene.collection)
    for label, source, digest in sources:
        place_reference(label, source, digest, master)
    master.hide_render = True
    master.hide_select = True
    for collection in list(bpy.data.collections):
        if not collection.objects and not collection.children and collection.name not in COLLECTIONS:
            bpy.data.collections.remove(collection)
    bpy.ops.file.pack_all()
    text = bpy.data.texts.new("OPEN FIRST")
    text.write(
        "VIOLETT V8 reference foundation. Donor and deform rig collections are empty.\n"
        "Open MASTER_REFERENCE in the Outliner and enable one reference collection’s viewport toggle.\n"
        "The two source meshes retain imported transforms and packed textures. Select/render locks protect reference data.\n"
        "Create a separate anatomy candidate once an unobstructed donor arrives.\n"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out), compress=True)
    print(f"Saved {out}: {len(bpy.data.images)} image data-blocks")


if __name__ == "__main__":
    main()
