"""Exercise Blender skin and morph export/re-import on a non-character test strip."""

import argparse
import json
from pathlib import Path
import sys

import bpy
from mathutils import Vector


BODY = "FixtureStrip"
RIG = "FixtureHinge"


def build_strip():
    profile = [(-0.1, -0.04), (0.1, -0.04), (0.1, 0.04), (-0.1, 0.04)]
    levels = [0.0, 0.42, 0.58, 1.0]
    vertices = [(x, y, z) for z in levels for x, y in profile]
    faces = [(3, 2, 1, 0), (12, 13, 14, 15)]
    for ring in range(len(levels) - 1):
        for side in range(4):
            first = ring * 4 + side
            second = ring * 4 + (side + 1) % 4
            faces.append((first, second, second + 4, first + 4))
    mesh = bpy.data.meshes.new(BODY)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    body = bpy.data.objects.new(BODY, mesh)
    scene = bpy.context.scene
    scene.collection.objects.link(body)
    armature = bpy.data.armatures.new(RIG)
    rig = bpy.data.objects.new(RIG, armature)
    scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    rig.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    root = armature.edit_bones.new("FixtureBase")
    root.head, root.tail = (0, 0, 0), (0, 0, 0.5)
    hinge = armature.edit_bones.new("FixtureTip")
    hinge.head, hinge.tail = (0, 0, 0.5), (0, 0, 1)
    hinge.parent, hinge.use_connect = root, True
    bpy.ops.object.mode_set(mode="OBJECT")
    base_group = body.vertex_groups.new(name="FixtureBase")
    tip_group = body.vertex_groups.new(name="FixtureTip")
    for ring, remainder in enumerate((0.0, 0.25, 0.75, 1.0)):
        indices = list(range(ring * 4, ring * 4 + 4))
        base_group.add(indices, 1.0 - remainder, "REPLACE")
        tip_group.add(indices, remainder, "REPLACE")
    near = body.vertex_groups.new(name="FixtureProximitySample")
    near.add(list(range(12, 16)), 1.0, "REPLACE")
    surface = body.vertex_groups.new(name="FixtureProximitySurface")
    surface.add(list(range(0, 4)), 1.0, "REPLACE")
    modifier = body.modifiers.new("Fixture deform", "ARMATURE")
    modifier.object = rig
    body.parent = rig
    body.shape_key_add(name="Basis")
    flare = body.shape_key_add(name="Flare")
    bow = body.shape_key_add(name="Bow")
    for index in range(12, 16):
        flare.data[index].co.x *= 1.3
        bow.data[index].co.y += 0.08
    tip = rig.pose.bones["FixtureTip"]
    tip.rotation_mode = "XYZ"
    for frame, angle, flare_value, bow_value in ((1, 0.0, 0.0, 0.0), (13, 0.95, 0.75, 0.5), (25, 0.0, 0.0, 0.0)):
        tip.rotation_euler.x = angle
        tip.keyframe_insert(data_path="rotation_euler", frame=frame)
        flare.value = flare_value
        bow.value = bow_value
        flare.keyframe_insert(data_path="value", frame=frame)
        bow.keyframe_insert(data_path="value", frame=frame)
    scene.frame_start, scene.frame_end = 1, 25
    scene.render.fps = 24
    scene.frame_set(1)
    return body


def sample_motion(scene, mesh, frames):
    result = []
    for frame in frames:
        scene.frame_set(frame)
        evaluated = mesh.evaluated_get(bpy.context.evaluated_depsgraph_get())
        points = [list(evaluated.matrix_world @ vertex.co) for vertex in evaluated.data.vertices]
        keys = mesh.data.shape_keys.key_blocks
        result.append({"frame": frame, "world_positions": points, "flare": keys["Flare"].value, "bow": keys["Bow"].value})
    return result


def dump(path, report):
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    body = build_strip()
    scene = bpy.context.scene
    before = sample_motion(scene, body, (1, 13, 25))
    scene.frame_set(1)
    blend = out / "fixture.blend"
    glb = out / "fixture.glb"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend))
    bpy.ops.export_scene.gltf(
        filepath=str(glb), export_format="GLB", export_animation_mode="ACTIVE_ACTIONS",
        export_nla_strips_merged_animation_name="Fixture Motion",
    )
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(glb), disable_bone_shape=True)
    scene = bpy.context.scene
    mesh, = [obj for obj in scene.objects if obj.type == "MESH" and obj.data.shape_keys]
    for ids in (mesh, mesh.data.shape_keys, *[obj for obj in scene.objects if obj.type == "ARMATURE"]):
        if ids.animation_data and ids.animation_data.action is None:
            for track in ids.animation_data.nla_tracks:
                track.mute = False
    # Blender may rebase exported frames. Seek relative to the reimported animation action.
    first = min(action.frame_range[0] for action in bpy.data.actions)
    after = sample_motion(scene, mesh, tuple(int(round(first)) + offset for offset in (0, 12, 24)))
    for original, imported in zip(before, after):
        if max(abs(original[key] - imported[key]) for key in ("flare", "bow")) > 1e-4:
            raise ValueError(f"Reimported morph values differ at frame {original['frame']}")
        src = [Vector(p) for p in original["world_positions"]]
        dest = [Vector(p) for p in imported["world_positions"]]
        # GLB can split shared positions at attribute seams.
        for reference, check in ((src, dest), (dest, src)):
            if any(min((point - other).length for other in reference) > 1e-4 for point in check):
                raise ValueError(f"Reimported deformed positions differ at frame {original['frame']}")
    dump(out / "roundtrip.json", {"result": "passed", "source": before, "reimport": after, "blender": bpy.app.version_string})
    dump(out / "pose-plan.json", {
        "body": BODY, "armature": RIG, "frames": {"neutral": 1, "fixture-bend": 13},
        "proximity_pairs": [{
            "sample_group": "FixtureProximitySample", "surface_group": "FixtureProximitySurface", "distance": 0.08,
        }],
    })
    print(f"Round trip passed for {glb}")


if __name__ == "__main__":
    main()
