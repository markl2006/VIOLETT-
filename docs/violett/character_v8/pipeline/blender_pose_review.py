"""Measure an authored Blender pose plan relative to its neutral frame."""

import argparse
import json
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils.bvhtree import BVHTree


MATRIX_PATH = Path(__file__).with_name("pose_gate_matrix.json")


def object_named(scene, name, kind):
    obj = scene.objects.get(name)
    if obj is None or obj.type != kind:
        raise ValueError(f"Expected a {kind} scene object named {name!r}")
    return obj


def edge_indices(mesh):
    edges = np.empty((len(mesh.edges), 2), dtype=np.int32)
    mesh.edges.foreach_get("vertices", edges.ravel())
    return edges


def evaluated_world(body, graph, baseline_edges):
    evaluated = body.evaluated_get(graph)
    mesh = evaluated.to_mesh()
    try:
        if len(mesh.vertices) != len(body.data.vertices) or not np.array_equal(edge_indices(mesh), baseline_edges):
            raise ValueError("Evaluated mesh changes edge topology. Use a deformation-only inspection copy.")
        points = np.empty((len(mesh.vertices), 3), dtype=np.float64)
        mesh.vertices.foreach_get("co", points.ravel())
        matrix = np.asarray(evaluated.matrix_world)
        return points @ matrix[:3, :3].T + matrix[:3, 3]
    finally:
        evaluated.to_mesh_clear()


def vertex_weights(body, armature, tolerance):
    joints = {bone.name for bone in armature.data.bones if bone.use_deform}
    group_ids = {group.index for group in body.vertex_groups if group.name in joints}
    totals = [
        sum(group.weight for group in vertex.groups if group.group in group_ids)
        for vertex in body.data.vertices
    ]
    invalid = [i for i, total in enumerate(totals) if not np.isfinite(total) or abs(total - 1.0) > tolerance]
    return {"deform_groups": len(group_ids), "uninfluenced_vertices": totals.count(0),
            "invalid_total_count": len(invalid), "invalid_vertex_examples": invalid[:24], "tolerance": tolerance}


def bone_changes(armature, graph, tolerance):
    rig = armature.evaluated_get(graph)
    rows = []
    non_finite = []
    for bone in rig.pose.bones:
        if not np.isfinite(np.asarray(bone.matrix)).all():
            non_finite.append(bone.name)
            continue
        if not bone.bone.use_deform:
            continue
        length_ratio = bone.length / bone.bone.length
        scale = list(bone.matrix.to_scale())
        if abs(length_ratio - 1.0) > tolerance or any(abs(value - 1.0) > tolerance for value in scale):
            rows.append({"bone": bone.name, "length_ratio": length_ratio, "pose_scale": scale})
    return {"non_finite_pose_matrices": non_finite, "length_or_scale_changes": rows, "tolerance": tolerance}


def edge_lengths(points, edges):
    return np.linalg.norm(points[edges[:, 0]] - points[edges[:, 1]], axis=1)


def edge_diagnostics(current, baseline, threshold):
    usable = np.flatnonzero(baseline > 1e-9)
    if not usable.size:
        raise ValueError("No nonzero length edges in the neutral frame")
    ratios = current[usable] / baseline[usable]
    max_indices = ratios.argsort()[-10:][::-1]
    return {
        "neutral_edges_too_short": len(baseline) - int(usable.size),
        "over_threshold": int(np.count_nonzero(ratios > threshold)),
        "review_trigger": threshold,
        "ratio_min": float(ratios.min()),
        "ratio_p01": float(np.percentile(ratios, 1)),
        "ratio_p99": float(np.percentile(ratios, 99)),
        "ratio_max": float(ratios.max()),
        "longest_ratio_examples": [
            {"edge_index": int(usable[index]), "ratio": float(ratios[index])}
            for index in max_indices
        ],
    }


def setup_proximity(body, pairs, sample_limit):
    result = []
    for pair in pairs:
        source = body.vertex_groups[pair["sample_group"]].index
        target = body.vertex_groups[pair["surface_group"]].index
        sample = [v.index for v in body.data.vertices if any(g.group == source and g.weight > 0 for g in v.groups)]
        surface = {v.index for v in body.data.vertices if any(g.group == target and g.weight > 0 for g in v.groups)}
        polygons = [tuple(p.vertices) for p in body.data.polygons if all(i in surface for i in p.vertices)]
        if not sample or not polygons or surface.intersection(sample) or pair["distance"] <= 0:
            raise ValueError(f"Proximity pair needs disjoint nonempty regions, complete surface faces and a positive distance: {pair}")
        stride = max(1, (len(sample) + sample_limit - 1) // sample_limit)
        result.append((pair, sample[::stride], polygons))
    return result


def proximity(points, regions):
    findings = []
    for pair, source, polygons in regions:
        tree = BVHTree.FromPolygons(points, polygons)
        distances = [tree.find_nearest(points[index])[3] for index in source]
        findings.append({
            **pair, "samples": len(distances), "nearest_world_distance": min(distances),
            "inside_review_distance_count": sum(distance < pair["distance"] for distance in distances),
        })
    return findings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Unapproved authoring .blend")
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    if args.source.suffix.lower() != ".blend" or args.out.exists():
        parser.error("Use a Blender input file and a new report path")
    plan = json.loads(args.plan.read_text(encoding="utf-8"))
    pose_frames = plan["frames"]
    if "neutral" not in pose_frames or not all(type(frame) is int for frame in pose_frames.values()):
        parser.error("List frames as integer values keyed by case ID, including neutral")
    gate = json.loads(MATRIX_PATH.read_text(encoding="utf-8"))
    required = {test["case"] + suffix for test in gate["tests"] for suffix in test["sides"]}
    bpy.ops.wm.open_mainfile(filepath=str(args.source.resolve()), use_scripts=False)
    scene = bpy.context.scene
    body = object_named(scene, plan["body"], "MESH")
    rig = object_named(scene, plan["armature"], "ARMATURE")
    if not any(mod.type == "ARMATURE" and mod.object == rig and mod.show_viewport for mod in body.modifiers):
        raise ValueError("The review body needs an active Armature modifier targeting the specified rig")
    edges = edge_indices(body.data)
    weight = vertex_weights(body, rig, 1e-4)
    # A positive value on any vertex is enough to mark membership in a review region.
    regions = setup_proximity(body, plan.get("proximity_pairs", []), sample_limit=512)
    scene.frame_set(pose_frames["neutral"])
    graph = bpy.context.evaluated_depsgraph_get()
    neutral = evaluated_world(body, graph, edges)
    if not np.isfinite(neutral).all():
        raise ValueError("Neutral pose contains non-finite vertices; cannot serve as a baseline")
    baseline = edge_lengths(neutral, edges)
    report = {
        "status": "Review required", "source": str(args.source.resolve()), "blender": bpy.app.version_string,
        "body": body.name, "rig": rig.name, "missing_required_cases": sorted(required - pose_frames.keys()),
        "visual_review": "Pending shoulder, elbow, wrist and finger review and operator approval",
        "weights": weight, "frames": {},
        "proximity_scope": "Optional unsigned, sampled surface distances in Blender world units. This flags proximity, not signed penetration. Review normalized rest distance and expected contacts alongside renders.",
    }
    finite_check_failed = False
    for case, frame in pose_frames.items():
        scene.frame_set(frame)
        graph = bpy.context.evaluated_depsgraph_get()
        matrices = [np.asarray(obj.evaluated_get(graph).matrix_world) for obj in (body, rig)]
        points = evaluated_world(body, graph, edges)
        valid = bool(np.isfinite(points).all() and all(np.isfinite(m).all() for m in matrices))
        joints = bone_changes(rig, graph, 1e-4)
        finite_check_failed |= not valid or bool(joints["non_finite_pose_matrices"])
        report["frames"][case] = {
            "frame": frame, "finite_world_transforms_and_vertices": valid, "bones": joints,
            "edges": edge_diagnostics(edge_lengths(points, edges), baseline, 2.0) if valid else None,
            "proximity": proximity(points, regions) if valid else None,
        }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
        handle.write("\n")
    print(f"{len(pose_frames)} sampled poses; {len(report['missing_required_cases'])} gate cases pending; {args.out}")
    if finite_check_failed or weight["invalid_total_count"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
