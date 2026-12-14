"""Audit and render a local GLB, FBX or Blend in background Blender.

Run with --factory-startup --disable-autoexec --python-exit-code 1.
Reports are diagnostic. An artist must review anatomy and articulation.
"""

import argparse
from array import array
from collections import Counter
from hashlib import file_digest
import json
import math
from pathlib import Path
import sys

import bmesh
import bpy
from mathutils import Vector


FRONT_AXES = {
    "+X": (1, 0, 0),
    "-X": (-1, 0, 0),
    "+Y": (0, 1, 0),
    "-Y": (0, -1, 0),
}
VIEWS = ("front", "left", "rear", "right", "three_quarter", "rear_three_quarter")
MODES = ("shaded", "clay", "wire")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="New output directory")
    parser.add_argument("--role", default="reference", choices=("reference", "donor", "exploratory-rig"))
    parser.add_argument("--frame", type=int, help="Blender frame to evaluate. Defaults to imported/current frame")
    parser.add_argument("--object", action="append", help="Exact mesh object name. Repeat to select several")
    parser.add_argument("--front", choices=FRONT_AXES, help="Blender axis pointing out from the face")
    parser.add_argument("--views", default="", help="Comma-separated views. Omit to audit without rendering")
    parser.add_argument("--modes", default="shaded,clay,wire", help="Comma-separated render modes")
    parser.add_argument("--center", type=float, nargs=3, metavar=("X", "Y", "Z"), help="World-space close-up center")
    parser.add_argument("--span", type=float, help="Close-up image width in Blender units")
    parser.add_argument("--resolution", type=int, default=512, help="Square PNG resolution")
    parser.add_argument("--samples", type=int, default=4, help="CPU Cycles samples")
    parser.add_argument("--threads", type=int, choices=(1, 2), default=1)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    args.views = tuple(args.views.split(",")) if args.views else ()
    args.modes = tuple(args.modes.split(","))
    if set(args.views) - set(VIEWS) or set(args.modes) - set(MODES):
        parser.error(f"views must be selected from {VIEWS}, modes from {MODES}")
    if len(set(args.views)) != len(args.views) or len(set(args.modes)) != len(args.modes):
        parser.error("repeat neither views nor modes")
    if args.views and not args.front:
        parser.error("supply --front for rendered views, for example --front=-Y")
    if (args.center is None) != (args.span is None):
        parser.error("close-ups require both --center and --span")
    if args.center and (not all(math.isfinite(v) for v in args.center + [args.span]) or args.span <= 0):
        parser.error("close-up coordinates must be finite and span must be positive")
    if not 64 <= args.resolution <= 2048 or not 1 <= args.samples <= 32:
        parser.error("resolution must be 64–2048 and samples 1–32")
    args.source = args.source.resolve(strict=True)
    args.out = args.out.resolve()
    return args


def import_source(path):
    suffix = path.suffix.lower()
    if suffix == ".blend":
        bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
        return {"importer": "Blender mainfile", "source_axes": "As authored in the file"}
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if suffix == ".glb":
        bpy.ops.import_scene.gltf(filepath=str(path), merge_vertices=False)
        return {
            "importer": "Blender glTF 2.0, merge_vertices=False",
            "source_axes": "glTF: +Y up, intended +Z front; Blender up is +Z",
            "source_unit": "glTF declares meters. Physical scale still needs a landmark check.",
        }
    if suffix == ".fbx":
        bpy.ops.import_scene.fbx(filepath=str(path), use_manual_orientation=False, use_image_search=False)
        return {
            "importer": "Blender FBX, source orientation, image search disabled",
            "source_axes": "Orientation and unit transform taken from FBX import metadata",
        }
    raise ValueError(f"Unsupported inspection format {suffix}")


def finite(values):
    return all(math.isfinite(value) for value in values)


def json_numbers(values):
    return [value if math.isfinite(value) else None for value in values]


def bounds(vertices):
    low = [math.inf] * 3
    high = [-math.inf] * 3
    for vertex in vertices:
        if finite(vertex):
            for axis, value in enumerate(vertex):
                low[axis] = min(low[axis], value)
                high[axis] = max(high[axis], value)
    if low[0] == math.inf:
        return None
    return {"min": low, "max": high, "dimensions": [b - a for a, b in zip(low, high)]}


def mesh_bounds(mesh, matrix):
    return bounds(matrix @ vertex.co for vertex in mesh.vertices)


def components(bm):
    bm.verts.index_update()
    labels = [None] * len(bm.verts)
    sizes = []
    for root in bm.verts:
        if root.tag:
            continue
        root.tag = True
        stack = [root]
        size = 0
        while stack:
            vertex = stack.pop()
            labels[vertex.index] = len(sizes)
            size += 1
            for edge in vertex.link_edges:
                other = edge.other_vert(vertex)
                if not other.tag:
                    other.tag = True
                    stack.append(other)
        sizes.append(size)
    return sizes, labels


def component_count_with_coincident_vertices(sizes, labels, representatives):
    parents = list(range(len(sizes)))

    def root(label):
        while parents[label] != label:
            parents[label] = parents[parents[label]]
            label = parents[label]
        return label

    merged_count = len(parents)
    for index, representative in enumerate(representatives):
        if index != representative:
            first = root(labels[index])
            other = root(labels[representative])
            if first != other:
                parents[first] = other
                merged_count -= 1
    return merged_count


def inspect_topology(mesh):
    coords = [tuple(vertex.co) for vertex in mesh.vertices]
    valid = [finite(co) for co in coords]
    # Exact, mesh-local coordinates catch separate indices at UV splits without welding the source.
    # Polygon signatures catch identical overlapping polygons inside a mesh object.
    positions = {}
    representatives = []
    valid_count = 0
    for index, (co, is_valid) in enumerate(zip(coords, valid)):
        if not is_valid:
            representatives.append(index)
            continue
        valid_count += 1
        representatives.append(positions.setdefault(co, index))
    coordinate_bounds = bounds(coords)
    extent = max(coordinate_bounds["dimensions"]) if coordinate_bounds else 0
    area_tolerance = extent ** 2 * 1e-12
    polygon_keys = set()
    duplicate_polygons = 0
    for polygon in mesh.polygons:
        key = tuple(sorted(representatives[index] for index in polygon.vertices))
        if key in polygon_keys:
            duplicate_polygons += 1
        polygon_keys.add(key)
    del polygon_keys

    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.normal_update()
        sizes, labels = components(bm)
        boundary = wire = complex_edges = winding = 0
        for edge in bm.edges:
            if edge.is_boundary:
                boundary += 1
            elif edge.is_wire:
                wire += 1
            elif not edge.is_manifold:
                complex_edges += 1
            elif not edge.is_contiguous:
                winding += 1
        return {
            "vertices": len(mesh.vertices),
            "edges": len(mesh.edges),
            "polygons": len(mesh.polygons),
            "polygon_sizes": dict(sorted(Counter(len(poly.vertices) for poly in mesh.polygons).items())),
            "boundary_edges": boundary,
            "wire_edges": wire,
            "nonmanifold_edges_excluding_boundary_and_wire": complex_edges,
            "inconsistent_two_face_winding_edges": winding,
            "component_count_by_shared_indices": len(sizes),
            "component_count_if_exact_coincident_vertices_connected": component_count_with_coincident_vertices(
                sizes, labels, representatives
            ),
            "largest_component_vertex_counts": sorted(sizes, reverse=True)[:12],
            "isolated_vertices": sum(size == 1 for size in sizes),
            "nonfinite_coordinates": len(valid) - valid_count,
            "exact_coincident_vertices_beyond_first": valid_count - len(positions),
            "exact_duplicate_polygons_within_mesh": duplicate_polygons,
            "near_zero_area_faces": sum(face.calc_area() <= area_tolerance for face in bm.faces),
            "near_zero_area_tolerance_local_units_squared": area_tolerance,
            "zero_or_nonfinite_face_normals": sum(not finite(face.normal) or face.normal.length == 0 for face in bm.faces),
            "custom_normals": mesh.has_custom_normals,
        }
    finally:
        bm.free()


def inspect_uv(mesh):
    results = []
    for layer in mesh.uv_layers:
        corners = len(layer.uv)
        values = array("f", [0.0]) * (2 * corners)
        layer.uv.foreach_get("vector", values)
        invalid = out_of_range = 0
        iterator = iter(values)
        for u, v in zip(iterator, iterator):
            if not (math.isfinite(u) and math.isfinite(v)):
                invalid += 1
            elif not (0 <= u <= 1 and 0 <= v <= 1):
                out_of_range += 1
        results.append({
            "name": layer.name,
            "corners": corners,
            "nonfinite": invalid,
            "outside_0_to_1": out_of_range,
        })
    return results


def inspect_image(image):
    resolved = bpy.path.abspath(image.filepath, library=image.library) if image.filepath else None
    packed = bool(image.packed_file or len(image.packed_files))
    available = packed or bool(resolved and Path(resolved).is_file())
    if image.source in {"GENERATED", "VIEWER"}:
        available = image.has_data
    if image.source == "TILED" and not packed and resolved:
        available = all(
            Path(resolved.replace("<UDIM>", str(tile.number)).replace(
                "<UVTILE>", f"u{(tile.number - 1001) % 10 + 1}_v{(tile.number - 1001) // 10 + 1}"
            )).is_file()
            for tile in image.tiles
        )
    return {
        "name": image.name,
        "source": image.source,
        "packed": packed,
        "resolved_path": resolved,
        "available": available,
        "size_pixels": list(image.size),
        "colorspace": image.colorspace_settings.name,
    }


def inspect_materials(obj):
    return [
        {
            "slot": slot.name,
            "material": slot.material.name if slot.material else None,
            "images": sorted({
                node.image.name
                for node in slot.material.node_tree.nodes
                if node.type in {"TEX_IMAGE", "TEX_ENVIRONMENT"} and node.image
            }) if slot.material and slot.material.node_tree else [],
        }
        for slot in obj.material_slots
    ]


def inspect_mesh(obj, depsgraph):
    evaluated = obj.evaluated_get(depsgraph)
    evaluated_mesh = evaluated.to_mesh()
    try:
        world_matrix = evaluated.matrix_world
        determinant = world_matrix.to_3x3().determinant()
        return {
            "object": obj.name,
            "mesh": obj.data.name,
            "parent": obj.parent.name if obj.parent else None,
            "source_location": json_numbers(obj.location),
            "source_rotation_mode": obj.rotation_mode,
            "source_rotation": json_numbers(
                obj.rotation_quaternion if obj.rotation_mode == "QUATERNION"
                else obj.rotation_axis_angle if obj.rotation_mode == "AXIS_ANGLE"
                else obj.rotation_euler
            ),
            "source_scale": json_numbers(obj.scale),
            "world_matrix_at_frame": [json_numbers(row) for row in world_matrix],
            "world_matrix_finite": all(finite(row) for row in world_matrix),
            "world_determinant": determinant if math.isfinite(determinant) else None,
            "world_bounds_before_modifiers": mesh_bounds(obj.data, world_matrix),
            "world_bounds_evaluated": mesh_bounds(evaluated_mesh, world_matrix),
            "evaluated_vertices": len(evaluated_mesh.vertices),
            "evaluated_polygons": len(evaluated_mesh.polygons),
            "evaluated_nonfinite_coordinates": sum(not finite(vertex.co) for vertex in evaluated_mesh.vertices),
            "source_topology": inspect_topology(obj.data),
            "uv_layers": inspect_uv(obj.data),
            "materials": inspect_materials(obj),
            "modifiers": [modifier.type for modifier in obj.modifiers],
            "vertex_groups": len(obj.vertex_groups),
            "shape_keys": [key.name for key in obj.data.shape_keys.key_blocks] if obj.data.shape_keys else [],
            "hidden_render": obj.hide_render,
        }
    finally:
        evaluated.to_mesh_clear()


def make_override(mode):
    material = bpy.data.materials.new(f"V8 Review {mode}")
    material.use_nodes = True
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    surface = nodes.get("Principled BSDF")
    surface.inputs["Base Color"].default_value = (0.48, 0.47, 0.46, 1)
    surface.inputs["Roughness"].default_value = 0.6
    if mode == "wire":
        wire = nodes.new("ShaderNodeWireframe")
        wire.use_pixel_size = True
        wire.inputs["Size"].default_value = 0.7
        mix = nodes.new("ShaderNodeMixRGB")
        mix.inputs[1].default_value = (0.55, 0.54, 0.53, 1)
        mix.inputs[2].default_value = (0.025, 0.023, 0.025, 1)
        emission = nodes.new("ShaderNodeEmission")
        links.new(wire.outputs["Fac"], mix.inputs[0])
        links.new(mix.outputs["Color"], emission.inputs["Color"])
        links.new(emission.outputs[0], nodes.get("Material Output").inputs["Surface"])
    return material


def aim(obj, target):
    obj.rotation_euler = (target - obj.location).to_track_quat("-Z", "Y").to_euler()


def add_area(scene, name, center, offset, extent, energy):
    light = bpy.data.lights.new(name, type="AREA")
    light.energy = energy * extent ** 2
    light.shape = "DISK"
    light.size = 1.8 * extent
    obj = bpy.data.objects.new(name, light)
    scene.collection.objects.link(obj)
    obj.location = center + offset * extent
    aim(obj, center)


def render_views(args, scene, meshes, entries, report):
    selected = {obj.name for obj in meshes}
    for obj in scene.objects:
        if obj.type in {"LIGHT", "MESH", "CURVES", "CURVE", "SURFACE", "FONT", "VOLUME", "META", "POINTCLOUD"}:
            obj.hide_render = obj.name not in selected or (not args.object and obj.hide_render)
    visible = {obj.name for obj in meshes if not obj.hide_render}
    combined = bounds(
        corner
        for entry in entries
        if entry["object"] in visible and entry["world_bounds_evaluated"]
        for corner in (entry["world_bounds_evaluated"]["min"], entry["world_bounds_evaluated"]["max"])
    )
    if not combined:
        raise ValueError("No selected, visible mesh with finite evaluated bounds")
    low, high = Vector(combined["min"]), Vector(combined["max"])
    model_center = (low + high) / 2
    extent = max(combined["dimensions"])
    if extent <= 0:
        raise ValueError("Selected mesh bounds have zero extent")
    center = Vector(args.center) if args.center else model_center
    span = args.span if args.center else 1.14 * extent
    front = Vector(FRONT_AXES[args.front])
    up = Vector((0, 0, 1))
    left = up.cross(front)
    directions = {
        "front": front,
        "left": left,
        "rear": -front,
        "right": -left,
        "three_quarter": front + left * 0.82 + up * 0.16,
        "rear_three_quarter": -front - left * 0.82 + up * 0.16,
    }
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = args.samples
    scene.cycles.use_denoising = True
    scene.cycles.denoiser = "OPENIMAGEDENOISE"
    scene.cycles.denoising_use_gpu = False
    scene.render.threads_mode = "FIXED"
    scene.render.threads = args.threads
    scene.render.use_compositing = False
    scene.render.use_sequencer = False
    scene.render.resolution_x = scene.render.resolution_y = args.resolution
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.film_transparent = False
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.exposure = 0
    scene.view_settings.gamma = 1

    scene.world = bpy.data.worlds.new("V8 neutral review world")
    scene.world.use_nodes = True
    nodes = scene.world.node_tree.nodes
    links = scene.world.node_tree.links
    ambient = nodes.get("Background")
    ambient.inputs["Color"].default_value = (0.25, 0.25, 0.25, 1)
    ambient.inputs["Strength"].default_value = 0.6
    backdrop = nodes.new("ShaderNodeBackground")
    backdrop.inputs["Color"].default_value = (0.065, 0.075, 0.10, 1)
    light_path = nodes.new("ShaderNodeLightPath")
    mix = nodes.new("ShaderNodeMixShader")
    links.new(light_path.outputs["Is Camera Ray"], mix.inputs[0])
    links.new(ambient.outputs[0], mix.inputs[1])
    links.new(backdrop.outputs[0], mix.inputs[2])
    links.new(mix.outputs[0], nodes.get("World Output").inputs["Surface"])
    add_area(scene, "V8 key", model_center, front * 1.5 - left + up * 1.5, extent, 90)
    add_area(scene, "V8 fill", model_center, front + left * 1.2 + up * 0.65, extent, 52)
    add_area(scene, "V8 rim", model_center, -front * 1.4 + up * 1.3, extent, 100)

    camera_data = bpy.data.cameras.new("V8 review camera")
    camera_data.type = "ORTHO"
    camera_data.ortho_scale = span
    camera_data.clip_start = max(extent / 10000, 0.000001)
    camera_data.clip_end = max(extent * 16, camera_data.clip_start * 2)
    camera = bpy.data.objects.new("V8 review camera", camera_data)
    scene.collection.objects.link(camera)
    scene.camera = camera
    view_layer = bpy.context.view_layer
    report["render_setup"] = {
        "engine": "Cycles CPU",
        "threads": args.threads,
        "size": [args.resolution, args.resolution],
        "samples": args.samples,
        "center_world": list(center),
        "span_blender_units": span,
        "viewing_axis_front": args.front,
        "wireframe": "Unlit triangulation with denoising disabled",
    }
    for mode in args.modes:
        scene.cycles.use_denoising = mode != "wire"
        view_layer.material_override = None if mode == "shaded" else make_override(mode)
        for name in args.views:
            camera.location = center + directions[name].normalized() * extent * 3
            aim(camera, center)
            scene.render.filepath = str(args.out / f"{name}_{mode}.png")
            bpy.ops.render.render(write_still=True, layer=view_layer.name)
            report["renders"].append(Path(scene.render.filepath).name)


def main():
    args = parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    with args.source.open("rb") as handle:
        sha256 = file_digest(handle, "sha256").hexdigest()
    report = {
        "source": str(args.source),
        "source_bytes": args.source.stat().st_size,
        "source_sha256": sha256,
        "role": args.role,
        "blender_version": bpy.app.version_string,
        "blender_build": bpy.app.build_hash.decode(),
        "blender_executable": bpy.app.binary_path,
        "manual_gate": "pending" if args.role != "reference" else "reference_only",
        "manual_review": [
            "Confirm world front, physical scale, left/right proportions and silhouette.",
            "Confirm continuous shoulder and axilla topology, distinct limbs and five separated digits per hand.",
            "Inspect outward normal orientation, UV/material seams, and contacts or intersecting surfaces.",
            "Reject topology, completeness and deformation defects before anatomy promotion.",
        ],
        "diagnostic_limits": [
            "Connected components and boundary counts use vertex indices. Importer UV/normal splits can inflate them.",
            "Exact-coincident point connectivity can join touching surfaces and does not establish a closed seam.",
            "Duplicate polygon counts cover exact identical polygons within each mesh. Near duplicates and cross-object intersections require review.",
            "Wire material shows render triangulation, including internal diagonals for quads and n-gons.",
            "Mesh role and material fidelity require manual review. Metrics do not approve anatomy.",
        ],
        "renders": [],
    }
    report_path = args.out / "inspection.json"
    try:
        report.update(import_source(args.source))
        scene = bpy.context.scene
        scene.frame_set(scene.frame_current if args.frame is None else args.frame)
        meshes = [obj for obj in scene.objects if obj.type == "MESH"]
        if args.object:
            unknown = set(args.object) - {obj.name for obj in meshes}
            if unknown:
                raise ValueError(f"Unknown mesh selection {sorted(unknown)}")
            meshes = [obj for obj in meshes if obj.name in args.object]
        if not meshes:
            raise ValueError("Active scene has no inspectable meshes")
        depsgraph = bpy.context.evaluated_depsgraph_get()
        entries = [inspect_mesh(obj, depsgraph) for obj in meshes]
        report.update({
            "scene": scene.name,
            "blender_units": {"system": scene.unit_settings.system, "scale_length": scene.unit_settings.scale_length},
            "evaluated_frame": scene.frame_current,
            "scene_frame_range": [scene.frame_start, scene.frame_end],
            "meshes": entries,
            "object_type_counts": dict(Counter(obj.type for obj in scene.objects)),
            "armatures": [{
                "name": obj.name,
                "bones": len(obj.data.bones),
                "deform_bones": sum(bone.use_deform for bone in obj.data.bones),
            } for obj in scene.objects if obj.type == "ARMATURE"],
            "actions": [{
                "name": action.name,
                "frame_range": json_numbers(action.frame_range),
                "slots": [slot.identifier for slot in action.slots],
            } for action in bpy.data.actions],
            "images": [
                inspect_image(image)
                for image in bpy.data.images
                if image.name not in {"Render Result", "Viewer Node"}
            ],
        })
        if args.views:
            render_views(args, scene, meshes, entries, report)
        report["execution"] = "completed"
    except Exception as exc:
        report["execution"] = "failed"
        report["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        report_path.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"Wrote {report_path} and {len(report['renders'])} image(s)")


if __name__ == "__main__":
    main()
