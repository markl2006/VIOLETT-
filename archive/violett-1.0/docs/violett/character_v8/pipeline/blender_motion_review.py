"""Render a named Blender action to a CPU-rendered, reviewable H.264 MP4."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys

import bpy
from mathutils import Vector


def open_source(path):
    if path.suffix.lower() == ".blend":
        bpy.ops.wm.open_mainfile(filepath=str(path), use_scripts=False)
    elif path.suffix.lower() == ".glb":
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.gltf(filepath=str(path), import_pack_images=True)
    else:
        raise ValueError("Review accepts an authored .blend or a .glb")
    return bpy.context.scene


def activate_action(scene, name):
    action = bpy.data.actions.get(name)
    if action is None:
        raise ValueError(f"Unknown action {name!r}. Available: {', '.join(bpy.data.actions.keys())}")
    # Use importer-assigned action slots, including animated eye morph values
    # and FX objects. An action name alone does not identify a rig binding.
    owners = list(scene.objects) + list(bpy.data.shape_keys)
    bound = []
    for owner in owners:
        animation = owner.animation_data
        if animation is None:
            continue
        strips = [strip for track in animation.nla_tracks for strip in track.strips if strip.action == action]
        slots = {strip.action_slot for strip in strips}
        if animation.action == action:
            slots.add(animation.action_slot)
        if len(slots) > 1:
            raise ValueError(f"{owner.name}: multiple slots for {action.name}; isolate the source action")
        for track in animation.nla_tracks:
            track.mute = True
            track.is_solo = False
        if slots:
            animation.action = action
            slot = next(iter(slots))
            if slot:
                animation.action_slot = slot
            bound.append(owner.name)
        else:
            animation.action = None
    if not bound:
        raise ValueError("The requested action has no active or NLA source binding in this scene")
    return action, bound


def scene_bounds(scene, frames):
    corners = []
    for frame in frames:
        scene.frame_set(frame)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        for obj in scene.objects:
            if obj.type == "MESH" and not obj.hide_render and obj.visible_get():
                evaluated = obj.evaluated_get(depsgraph)
                corners.extend(evaluated.matrix_world @ Vector(p) for p in evaluated.bound_box)
    if not corners:
        raise ValueError("There are no visible meshes")
    return corners


def light_preview(scene, center, scale):
    world = bpy.data.worlds.new("Review World")
    world.use_nodes = True
    scene.world = world
    nodes, links = world.node_tree.nodes, world.node_tree.links
    ambient = nodes.get("Background")
    ambient.inputs["Color"].default_value = (0.18, 0.18, 0.18, 1.0)
    backdrop = nodes.new("ShaderNodeBackground")
    backdrop.inputs["Color"].default_value = (0.035, 0.031, 0.048, 1.0)
    light_path = nodes.new("ShaderNodeLightPath")
    mix = nodes.new("ShaderNodeMixShader")
    links.new(light_path.outputs["Is Camera Ray"], mix.inputs[0])
    links.new(ambient.outputs[0], mix.inputs[1])
    links.new(backdrop.outputs[0], mix.inputs[2])
    links.new(mix.outputs[0], nodes.get("World Output").inputs["Surface"])
    for label, offset, watts in (
        ("Key", (-0.9, -1.5, 1.4), 135),
        ("Fill", (1.1, -1.0, 0.6), 75),
        ("Rim", (0, 1.4, 1.0), 120),
    ):
        lamp = bpy.data.lights.new(f"Review {label}", "AREA")
        lamp.energy = watts * scale ** 2
        lamp.shape = "DISK"
        lamp.size = scale * 1.8
        obj = bpy.data.objects.new(lamp.name, lamp)
        scene.collection.objects.link(obj)
        obj.location = center + Vector(offset) * scale
        obj.rotation_euler = (center - obj.location).to_track_quat("-Z", "Y").to_euler()


def configure_render(scene, center, span, angle, resolution, samples):
    direction = Vector((math.sin(math.radians(angle)), -math.cos(math.radians(angle)), 0.055))
    camera_data = bpy.data.cameras.new("Review Camera")
    camera = bpy.data.objects.new(camera_data.name, camera_data)
    scene.collection.objects.link(camera)
    camera.location = center + direction * (4 * span)
    camera.rotation_euler = (center - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera_data.type = "ORTHO"
    camera_data.ortho_scale = span
    camera_data.clip_end = max(100.0, span * 12)
    scene.camera = camera
    # Light only the in-memory review scene. Preserve source material nodes.
    for obj in scene.objects:
        if obj.type == "LIGHT":
            obj.hide_render = True
    light_preview(scene, center, span)
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.exposure = 0
    scene.view_settings.gamma = 1
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = samples
    scene.cycles.max_bounces = 2
    scene.cycles.use_denoising = True
    scene.cycles.denoiser = "OPENIMAGEDENOISE"
    scene.cycles.denoising_use_gpu = False
    scene.render.threads_mode = "FIXED"
    scene.render.threads = 1
    scene.render.use_persistent_data = True
    scene.render.use_compositing = False
    scene.render.use_sequencer = False
    scene.render.film_transparent = False
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.resolution_x = resolution
    scene.render.resolution_y = resolution
    scene.render.resolution_percentage = 100


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--action", required=True)
    parser.add_argument("--kind", required=True, choices=("historical-reference", "unapproved-candidate"))
    parser.add_argument("--ffmpeg", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--angle", type=float, default=0, help="Degrees from Blender −Y, towards +X")
    parser.add_argument("--size", type=int, default=416)
    parser.add_argument("--samples", type=int, default=2)
    parser.add_argument("--stride", type=int, default=3, help="Sample one in N source frames")
    parser.add_argument("--start", type=int)
    parser.add_argument("--end", type=int)
    parser.add_argument("--center", type=float, nargs=3, help="Optional fixed Blender world-space close-up origin")
    parser.add_argument("--span", type=float, help="Optional fixed square camera span in world units")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    source, out = args.source.resolve(), args.out.resolve()
    if out.exists() or out.suffix.lower() != ".mp4" or not args.ffmpeg.is_file():
        parser.error("Use a new MP4 output path and the full path to an installed FFmpeg")
    if args.size < 32 or args.size % 2 or args.samples < 1 or args.stride < 1:
        parser.error("Size must be even and at least 32, samples and stride must be positive")
    if (args.center is None) != (args.span is None) or (args.span is not None and args.span <= 0):
        parser.error("Supply both --center and a positive --span to fix the camera")
    frames_dir = out.with_suffix(".frames")
    frames_dir.mkdir(parents=True)
    scene = open_source(source)
    action, bound = activate_action(scene, args.action)
    first, last = action.frame_range
    start = args.start if args.start is not None else math.ceil(first)
    end = args.end if args.end is not None else math.floor(last)
    if not first <= start < end <= last:
        parser.error(f"Requested frame range must lie within the action [{first}, {last}]")
    frames = list(range(start, end + 1, args.stride))
    if len(frames) < 2:
        parser.error("Frame range and stride must yield at least two frames")
    if args.center is not None:
        center, span = Vector(args.center), args.span
    else:
        corners = scene_bounds(scene, [frames[i * (len(frames) - 1) // 4] for i in range(5)])
        low = Vector(tuple(min(p[axis] for p in corners) for axis in range(3)))
        high = Vector(tuple(max(p[axis] for p in corners) for axis in range(3)))
        center = (low + high) * 0.5
        extent = high - low
        span = 1.14 * max(extent.z, math.hypot(extent.x, extent.y))
    configure_render(scene, center, span, args.angle, args.size, args.samples)
    for index, frame in enumerate(frames):
        scene.frame_set(frame)
        scene.render.filepath = str(frames_dir / f"frame-{index:04d}.png")
        bpy.ops.render.render(write_still=True)
    fps = scene.render.fps / scene.render.fps_base
    rate = fps / args.stride
    subprocess.run(
        [str(args.ffmpeg.resolve()), "-hide_banner", "-loglevel", "error", "-n",
         "-framerate", str(rate), "-i", str(frames_dir / "frame-%04d.png"),
         "-an", "-c:v", "libx264", "-threads", "1", "-pix_fmt", "yuv420p",
         "-movflags", "+faststart", str(out)],
        check=True,
    )
    with source.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    report = {
        "status": args.kind, "source": str(source), "sha256": digest,
        "action": action.name, "action_bindings": bound, "blender": bpy.app.version_string,
        "camera": {"angle_from_minus_y": args.angle, "center": list(center), "span": span},
        "source_frames": [frames[0], frames[-1], args.stride],
        "frames_rendered": len(frames), "preview_fps": rate, "source_fps": fps,
        "render": {"engine": "CYCLES CPU", "threads": 1, "size": args.size, "samples": args.samples},
        "output": str(out),
    }
    out.with_suffix(".json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
