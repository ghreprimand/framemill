"""framemill Blender render script (runs INSIDE Blender's Python).

    blender --background --python render_sprites.py -- \
        --input model.fbx --output frames/ --config config.json [--idle idle.fbx] [--preview] [--inspect]

Reads a JSON config produced from framemill.settings.RenderSettings and renders
one PNG per (direction, frame) named "<DIR>_<NN>.png". All tuning values come
from the config; nothing project-specific is hardcoded.
"""
import importlib.util
import json
import math
import os
import sys
from pathlib import Path

import bpy
import mathutils


def _load_root_motion():
    """Load framemill/root_motion.py (pure Python) from beside this script.

    Blender's Python does not have the framemill package on its path, and the
    root-motion math must be the same code the unit tests cover.
    """
    path = Path(__file__).resolve().parent.parent / "root_motion.py"
    spec = importlib.util.spec_from_file_location("framemill_root_motion", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rm = _load_root_motion()

DIRECTIONS = {
    1: ["S"],
    4: ["S", "E", "N", "W"],
    8: ["S", "SE", "E", "NE", "N", "NW", "W", "SW"],
    16: ["S", "SSE", "SE", "ESE", "E", "ENE", "NE", "NNE",
         "N", "NNW", "NW", "WNW", "W", "WSW", "SW", "SSW"],
}

# Feet anchor leaves this fraction of the framed height as ground below the feet.
FEET_GROUND_MARGIN = 0.05
# Extra fraction of the ortho window kept clear so anti-aliased edges never clip.
AA_MARGIN = 0.02


def log(msg):
    print(msg, flush=True)


def parse_args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    out, i = {}, 0
    flags = {"--input": "input", "--output": "output", "--config": "config", "--idle": "idle"}
    while i < len(argv):
        a = argv[i]
        if a in flags and i + 1 < len(argv):
            out[flags[a]] = argv[i + 1]; i += 2
        elif a == "--preview":
            out["preview"] = True; i += 1
        elif a == "--inspect":
            out["inspect"] = True; i += 1
        else:
            i += 1
    return out


def clear_scene():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete()
    for coll in (bpy.data.meshes, bpy.data.materials, bpy.data.images):
        for block in list(coll):
            if block.users == 0:
                coll.remove(block)


def import_model(filepath):
    ext = Path(filepath).suffix.lower()
    try:
        if ext == ".fbx":
            bpy.ops.import_scene.fbx(filepath=filepath)
        elif ext in (".glb", ".gltf"):
            bpy.ops.import_scene.gltf(filepath=filepath)
        elif ext == ".obj":
            bpy.ops.wm.obj_import(filepath=filepath)
        else:
            raise RuntimeError(f"Unsupported model format: {ext}")
    except RuntimeError as e:
        # Some Blender/FBX combos throw on embedded lights after meshes load.
        if "cast_shadow" not in str(e):
            raise
        log("FRAMEMILL: warning - importer complained about embedded lights, continuing")
    objs = list(bpy.context.selected_objects) or \
        [o for o in bpy.data.objects if o.type in ("MESH", "ARMATURE")]
    return objs


def hex_to_rgb(s):
    s = (s or "#FFFFFF").lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    try:
        return tuple(int(s[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except ValueError:
        return (1.0, 1.0, 1.0)


def adjust_materials(cfg):
    ior = cfg.get("specular_ior", 0.5)
    for mat in bpy.data.materials:
        if not mat.node_tree:
            continue
        has_tex = False
        for node in mat.node_tree.nodes:
            if node.type == "TEX_IMAGE" and node.image:
                has_tex = True
                node.image.colorspace_settings.name = "sRGB"
        if has_tex:
            for node in mat.node_tree.nodes:
                if node.type == "BSDF_PRINCIPLED" and "Specular IOR Level" in node.inputs:
                    node.inputs["Specular IOR Level"].default_value = ior


def anim_range(objs):
    for o in objs:
        ad = o.animation_data
        if ad and ad.action:
            return int(ad.action.frame_range[0]), int(ad.action.frame_range[1])
    return bpy.context.scene.frame_start, bpy.context.scene.frame_end


def first_action_name(objs):
    for o in objs:
        ad = o.animation_data
        if ad and ad.action:
            return ad.action.name
    return None


def apply_source_yaw(objs, yaw_deg):
    """Yaw imported roots via a non-animated parent.

    Mutating ``matrix_world`` is overwritten by object/armature keys on
    ``frame_set``. Parent with an identity inverse so local animation stays
    intact; the empty's Z rotation then applies every frame.
    """
    yaw = float(yaw_deg or 0.0)
    if abs(yaw) < 1e-9:
        return
    empty = bpy.data.objects.new("FMOrient", None)
    bpy.context.scene.collection.objects.link(empty)
    imported = set(objs)
    for o in objs:
        if o.parent is None or o.parent not in imported:
            o.parent = empty
            o.matrix_parent_inverse.identity()
    empty.rotation_euler = (0.0, 0.0, math.radians(yaw))


def sample_source_time(fi, frames, start, end, loop_mode="loop", phase=0.0, reverse=False,
                       end_is_unique=False):
    """Match framemill.settings.sample_source_times for a single output index."""
    length = float(end) - float(start)
    count = max(int(frames), 1)
    if length == 0:
        return float(start)
    if loop_mode == "oneshot":
        frac = 0.0 if count == 1 else fi / (count - 1)
        if reverse:
            frac = 1.0 - frac
        return float(start) + frac * length
    frac = (fi / count) + float(phase or 0.0)
    frac %= 1.0
    if reverse:
        frac = (1.0 - frac) % 1.0
    if end_is_unique:
        # The cycle is one frame longer than the range; see settings.py.
        return min(float(start) + frac * (length + 1.0), float(end))
    return float(start) + frac * length


def camera_ortho_scale(size, cfg):
    if cfg.get("framing_mode") == "fixed":
        scale = float(cfg.get("framing_scale") or 0.0)
        if scale > 0:
            return scale
    fw = float(cfg.get("frame_width") or 96)
    fh = float(cfg.get("frame_height") or 128)
    aspect = fw / max(fh, 1e-9)
    horiz = max(float(size[0]), float(size[1]))
    height = max(float(size[2]), 1e-3)
    width = max(horiz / aspect, 1e-3)
    basis = cfg.get("fit_basis") or "contain"
    if basis == "width":
        extent = width
    elif basis == "contain":
        extent = max(height, width)
    else:
        extent = height
    if cfg.get("anchor") == "feet":
        reserved = AA_MARGIN + FEET_GROUND_MARGIN
    else:
        reserved = 2.0 * AA_MARGIN
    reserved = min(max(reserved, 0.0), 0.95)
    return extent / (1.0 - reserved) * cfg.get("ortho_scale_mult", 1.0)


def camera_target(center, size, cfg):
    if cfg.get("framing_mode") == "fixed":
        return (float(cfg.get("framing_origin_x", 0.0) or 0.0),
                float(cfg.get("framing_origin_y", 0.0) or 0.0),
                float(cfg.get("framing_origin_z", 0.0) or 0.0))
    if cfg.get("anchor") == "feet":
        # Sit the feet near the bottom of the framed area, full body above.
        # The ortho window height is the ortho scale; put the lowest point a
        # small margin above the window's bottom edge.
        scale = camera_ortho_scale(size, cfg)
        feet_z = center[2] - size[2] / 2.0
        return (center[0], center[1], feet_z + scale / 2.0 - scale * FEET_GROUND_MARGIN)
    return center


def mesh_bounds(objs):
    lo = [float("inf")] * 3
    hi = [float("-inf")] * 3
    for o in objs:
        if getattr(o, "type", None) != "MESH":
            continue
        for corner in o.bound_box:
            wc = o.matrix_world @ mathutils.Vector(corner)
            for i in range(3):
                lo[i] = min(lo[i], wc[i])
                hi[i] = max(hi[i], wc[i])
    if lo[0] == float("inf"):
        return (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)
    return tuple(lo), tuple(hi)


def max_bounds(objs, start, end):
    lo = [float("inf")] * 3
    hi = [float("-inf")] * 3
    orig = bpy.context.scene.frame_current
    for f in range(int(start), int(end) + 1):
        bpy.context.scene.frame_set(f)
        flo, fhi = mesh_bounds(objs)
        for i in range(3):
            lo[i] = min(lo[i], flo[i])
            hi[i] = max(hi[i], fhi[i])
    bpy.context.scene.frame_set(orig)
    if lo[0] == float("inf"):
        return (0, 0, 0), (1, 1, 1)
    center = tuple((lo[i] + hi[i]) / 2 for i in range(3))
    size = tuple(hi[i] - lo[i] for i in range(3))
    return center, size


def find_root(objs):
    """(armature, pose bone) that carries the character's ground travel, or None."""
    for o in objs:
        if getattr(o, "type", None) != "ARMATURE":
            continue
        pose = getattr(o, "pose", None)
        bones = list(pose.bones) if pose is not None else []
        if not bones:
            continue
        name = rm.pick_root_bone(
            [(b.name, b.parent.name if b.parent is not None else None) for b in bones])
        for bone in bones:
            if bone.name == name:
                return o, bone
    return None


def _point(vec):
    return (float(vec[0]), float(vec[1]), float(vec[2]))


def root_position(objs, root):
    """World position of the tracked root at the current frame.

    Without an armature the middle of the mesh bounds stands in for it.
    """
    if root is not None:
        arm, bone = root
        return _point(arm.matrix_world @ bone.head)
    return rm.center_from_bounds(*mesh_bounds(objs))


def pose_points(objs, root):
    """The current pose with travel removed: every point relative to the root."""
    if root is not None:
        arm, bone = root
        origin = arm.matrix_world @ bone.head
        return [_point((arm.matrix_world @ b.head) - origin) for b in arm.pose.bones]
    lo, hi = mesh_bounds(objs)
    c = rm.center_from_bounds(lo, hi)
    return [tuple(lo[i] - c[i] for i in range(3)), tuple(hi[i] - c[i] for i in range(3))]


def measure_clip(objs, cfg, start, end):
    """Find where the root is at each end of the range and how the loop closes."""
    scene = bpy.context.scene
    orig = scene.frame_current
    root = find_root(objs)
    scene.frame_set(int(start))
    start_bounds = mesh_bounds(objs)
    start_root, start_pose = root_position(objs, root), pose_points(objs, root)
    scene.frame_set(int(end))
    end_bounds = mesh_bounds(objs)
    end_root, end_pose = root_position(objs, root), pose_points(objs, root)
    size = rm.size_from_bounds(*start_bounds)
    if root is not None:
        # A rig can keep its root bone at the origin and move the mesh another
        # way. Trust the bone only if it went where the mesh went.
        c0, c1 = rm.center_from_bounds(*start_bounds), rm.center_from_bounds(*end_bounds)
        bone_travel = (end_root[0] - start_root[0], end_root[1] - start_root[1])
        mesh_travel = (c1[0] - c0[0], c1[1] - c0[1])
        if not rm.root_carries_travel(bone_travel, mesh_travel, max(size[0], size[1])):
            log(f"FRAMEMILL: warning - bone {root[1].name} does not follow the mesh; "
                "tracking the mesh bounds instead")
            root = None
            scene.frame_set(int(start))
            start_root, start_pose = root_position(objs, root), pose_points(objs, root)
            scene.frame_set(int(end))
            end_root, end_pose = root_position(objs, root), pose_points(objs, root)
    scene.frame_set(orig)

    looping = (cfg.get("loop_mode", "loop") or "loop") != "oneshot"
    choice = cfg.get("loop_end", "auto") or "auto"
    if not looping or end <= start:
        unique = False
    elif choice == "unique":
        unique = True
    elif choice == "duplicate":
        unique = False
    else:
        unique = rm.loop_end_is_unique(start_pose, end_pose, size[2])
    period = rm.cycle_period(start, end, unique)
    travel = rm.travel_per_cycle(start_root, end_root, start, end, period)
    if unique and int(end) - int(start) >= 2:
        # The step back to the first pose is not in the file; estimate it from
        # the steps next to it rather than assuming the root moves evenly.
        scene.frame_set(int(start) + 1)
        second = root_position(objs, root)
        scene.frame_set(int(end) - 1)
        before_last = root_position(objs, root)
        scene.frame_set(orig)
        travel = rm.open_loop_travel(start_root, second, before_last, end_root)
    return {
        "root": root,
        "reference": f"bone:{root[1].name}" if root is not None else "bounds",
        "start_root": start_root,
        "end_is_unique": unique,
        "period": period,
        "travel_xy": travel,
    }


def setup_camera(center, size, angle_deg, cfg):
    for o in [o for o in bpy.data.objects if o.type == "CAMERA"]:
        bpy.data.objects.remove(o)
    cam = bpy.data.cameras.new("FMCamera")
    cam.type = "ORTHO"
    # Pin the ortho scale to the vertical extent so the fit math is independent
    # of render aspect (auto sensor fit maps to the larger dimension, which
    # would flip fit behaviour between portrait and landscape renders).
    cam.sensor_fit = "VERTICAL"
    cam.ortho_scale = camera_ortho_scale(size, cfg)
    obj = bpy.data.objects.new("FMCamera", cam)
    bpy.context.scene.collection.objects.link(obj)
    dist = cfg.get("camera_distance", 2.52)
    pitch = cfg.get("camera_pitch", 90.0)
    a = math.radians(angle_deg)
    obj.location = (center[0] + math.sin(a) * dist * math.sin(math.radians(pitch)),
                    center[1] - math.cos(a) * dist * math.sin(math.radians(pitch)),
                    center[2] + dist * math.cos(math.radians(pitch)))
    obj.rotation_euler = (math.radians(pitch), 0, a)
    bpy.context.scene.camera = obj


def setup_light(center, angle_deg, cfg):
    for o in [o for o in bpy.data.objects if o.type == "LIGHT"]:
        bpy.data.objects.remove(o)
    data = bpy.data.lights.new("FMLight", type="POINT")
    data.energy = cfg.get("light_energy", 1000.0)
    data.color = hex_to_rgb(cfg.get("light_color", "#FFFFFF"))
    data.shadow_soft_size = cfg.get("shadow_soft_size", 0.1)
    obj = bpy.data.objects.new("FMLight", data)
    bpy.context.scene.collection.objects.link(obj)
    a = math.radians(angle_deg)
    d = cfg.get("camera_distance", 2.52) * 1.2
    obj.location = (center[0] + math.sin(a) * d, center[1] - math.cos(a) * d, center[2] + 4.0)


def pick_engine(name):
    try:
        avail = bpy.context.scene.render.bl_rna.properties["engine"].enum_items.keys()
    except (AttributeError, TypeError):
        avail = []
    if name in avail:
        return name
    for cand in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE", "CYCLES"):
        if cand in avail:
            return cand
    return name


def setup_render(cfg, preview):
    s = bpy.context.scene
    if preview:
        s.render.resolution_x = max(2, cfg.get("render_width", 1920) // 2)
        s.render.resolution_y = max(2, cfg.get("render_height", 1080) // 2)
    else:
        s.render.resolution_x = cfg.get("render_width", 1920)
        s.render.resolution_y = cfg.get("render_height", 1080)
    s.render.resolution_percentage = 100
    s.render.image_settings.file_format = "PNG"
    s.render.image_settings.color_mode = "RGBA"
    s.render.film_transparent = True
    s.render.engine = pick_engine(cfg.get("engine", "BLENDER_EEVEE"))
    if hasattr(s, "eevee"):
        try:
            s.eevee.taa_render_samples = cfg.get("samples", 64)
        except (AttributeError, TypeError) as exc:
            log(f"FRAMEMILL: sample setting unavailable: {exc}")
    # Colour management
    try:
        s.view_settings.view_transform = cfg.get("view_transform", "Standard")
        look = cfg.get("look", "None")
        s.view_settings.look = look if look else "None"
    except (TypeError, KeyError):
        pass
    s.view_settings.exposure = cfg.get("exposure", 0.0)
    s.view_settings.gamma = cfg.get("gamma", 1.0)
    # World / ambient
    world = bpy.data.worlds.get("World") or bpy.data.worlds.new("World")
    s.world = world
    world.use_nodes = True
    nodes = world.node_tree.nodes
    links = world.node_tree.links
    nodes.clear()
    bg = nodes.new("ShaderNodeBackground")
    r, g, b = hex_to_rgb(cfg.get("ambient_color", "#FFFFFF"))
    bg.inputs["Color"].default_value = (r, g, b, 1.0)
    bg.inputs["Strength"].default_value = cfg.get("ambient_strength", 1.0)
    out = nodes.new("ShaderNodeOutputWorld")
    links.new(bg.outputs["Background"], out.inputs["Surface"])


def report_framing(cfg, clip, framing, start, end, times):
    """Tell the host what this render used, so related clips can reuse it."""
    scale = camera_ortho_scale(framing["size"], cfg)
    travel = math.hypot(*clip["travel_xy"])
    stride = rm.stride_px(travel, cfg.get("frame_width") or 96, cfg.get("frame_height") or 128,
                          cfg.get("render_width") or 0, cfg.get("render_height") or 0, scale)
    log(f"FRAMEMILL: ROOTTRAVEL {travel:.6g}")
    log(f"FRAMEMILL: STRIDE_PX {stride:.6g}")
    log("FRAMEMILL: FRAMING " + json.dumps({
        "ortho_scale": round(scale, 6),
        "origin": [round(float(v), 6) for v in framing["target"]],
        "feet_z": round(float(framing["feet_z"]), 6),
        "root_travel": round(travel, 6),
        "travel_xy": [round(float(v), 6) for v in clip["travel_xy"]],
        "stride_px": round(stride, 4),
        "reference": clip["reference"],
        "root_motion_removed": bool(cfg.get("remove_root_motion", False)),
        "loop_end": "unique" if clip["end_is_unique"] else "duplicate",
        "period": clip["period"],
        "source_start": start,
        "source_end": end,
        "sample_times": [round(float(t), 6) for t in times],
    }))


def render_all(model, out_dir, cfg, idle=None, preview=False):
    full_layout = cfg.get("_layout")
    if not full_layout:
        n = cfg.get("angles", 8)
        names = DIRECTIONS.get(n, [f"angle{i}" for i in range(n)])
        full_layout = [[nm, -(360.0 / n) * i] for i, nm in enumerate(names)]
        # These canonical camera angles correspond to counter-clockwise facings.
        # Reorder entries, preserving the camera angle attached to each name.
        if n in DIRECTIONS:
            if cfg.get("rotation", "cw") == "cw":
                full_layout = full_layout[:1] + full_layout[1:][::-1]
            start = cfg.get("start_direction", "S")
            first = next((i for i, (name, _) in enumerate(full_layout) if name == start), 0)
            full_layout = full_layout[first:] + full_layout[:first]

    if preview:
        layout = [full_layout[0]]
        frames = 1
    else:
        layout = full_layout
        frames = cfg.get("frames", 4)

    loop_mode = cfg.get("loop_mode", "loop") or "loop"
    phase = 0.0 if loop_mode == "oneshot" else float(cfg.get("phase_offset", 0.0) or 0.0)
    reverse = bool(cfg.get("reverse", False))
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    total = len(layout) * frames

    def render_from(path, frame_indices, ref=None, idle_pose=False):
        clear_scene()
        objs = import_model(path)
        apply_source_yaw(objs, cfg.get("source_yaw", 0.0))
        adjust_materials(cfg)
        start, end = anim_range(objs)
        if cfg.get("anim_start_override") is not None:
            start = cfg["anim_start_override"]
        if cfg.get("anim_end_override") is not None:
            end = cfg["anim_end_override"]
        if start > end:
            raise ValueError("Source start must be at or before the detected/selected source end.")
        if end - start > 10000:
            raise ValueError("Source range must span at most 10000 frames; trim the source range.")
        remove = bool(cfg.get("remove_root_motion", False))
        fixed = cfg.get("framing_mode") == "fixed"
        scene = bpy.context.scene
        clip = measure_clip(objs, cfg, start, end)

        def sample_frame(fi, count=frames):
            return sample_source_time(fi, count, start, end, loop_mode, phase, reverse,
                                      clip["end_is_unique"])

        # Framing and the report use the full sheet's samples even for a
        # preview, so the preview shows the size the sheet will have.
        sheet_frames = max(int(cfg.get("frames", frames) or 1), 1)
        times = [sample_frame(i, sheet_frames) for i in range(sheet_frames)]

        if ref:
            framing = dict(ref)
            framing["travel_xy"] = (0.0, 0.0)
            if remove and not fixed:
                # The replacement pose stands on its own root, on the main
                # clip's floor line and at its scale.
                idle_idx = cfg.get("idle_frame_index")
                scene.frame_set(int(idle_idx if idle_idx is not None else end))
                here = root_position(objs, clip["root"])
                framing["target"] = (here[0], here[1], framing["target"][2])
        elif remove:
            orig = scene.frame_current
            sampled = []
            for af in times:
                scene.frame_set(math.floor(af), subframe=af % 1.0)
                sampled.append(mesh_bounds(objs))
            scene.frame_set(orig)
            anchor = ((float(cfg.get("framing_origin_x", 0.0) or 0.0),
                       float(cfg.get("framing_origin_y", 0.0) or 0.0)) if fixed
                      else (clip["start_root"][0], clip["start_root"][1]))
            targets = [rm.compensated_xy(anchor, clip["travel_xy"],
                                         rm.travel_fraction(af, start, clip["period"]))
                       for af in times]
            size = rm.framed_size(sampled, targets)
            floor = rm.clip_floor_z(sampled)
            center = (anchor[0], anchor[1], floor + size[2] / 2.0)
            framing = {"size": size, "target": camera_target(center, size, cfg),
                       "feet_z": floor, "travel_xy": clip["travel_xy"]}
        else:
            center, size = max_bounds(objs, start, end)
            framing = {"size": size, "target": camera_target(center, size, cfg),
                       "feet_z": center[2] - size[2] / 2.0, "travel_xy": (0.0, 0.0)}
        size, target = framing["size"], framing["target"]
        if not ref:
            report_framing(cfg, clip, framing, start, end, times)
        setup_render(cfg, preview)
        counter = render_from.counter
        for name, deg in layout:
            if not remove:
                setup_camera(target, size, deg, cfg)
                setup_light(target, deg, cfg)
            for fi in frame_indices:
                if idle_pose:
                    idle_idx = cfg.get("idle_frame_index")
                    af = idle_idx if idle_idx is not None else end
                else:
                    af = sample_frame(fi)
                scene.frame_set(math.floor(af), subframe=af % 1.0)
                if remove:
                    # Follow the root's straight-line travel only. The camera
                    # height is the clip's, so nothing bobs with a lifted foot.
                    frac = 0.0 if idle_pose else rm.travel_fraction(af, start, clip["period"])
                    xy = rm.compensated_xy(target, framing["travel_xy"], frac)
                    per_target = (xy[0], xy[1], target[2])
                    setup_camera(per_target, size, deg, cfg)
                    setup_light(per_target, deg, cfg)
                scene.render.filepath = os.path.join(out_dir, f"{name}_{fi:02d}.png")
                bpy.ops.render.render(write_still=True)
                counter += 1
                log(f"FRAMEMILL: PROGRESS {counter}/{total}")
        render_from.counter = counter
        return framing

    render_from.counter = 0
    if idle:
        ref = render_from(model, [] if preview else list(range(1, frames)))
        render_from(idle, [0], ref=ref, idle_pose=True)
    else:
        render_from(model, list(range(frames)))
    log("FRAMEMILL: COMPLETE")


def do_inspect(model):
    clear_scene()
    objs = import_model(model)
    start, end = anim_range(objs)
    lo, hi = mesh_bounds(objs)
    size = (hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2])
    mesh_count = sum(1 for obj in objs if getattr(obj, "type", None) == "MESH")
    log("FRAMEMILL: INSPECT " + json.dumps(
        {"frame_start": int(start), "frame_end": int(end),
         "fps": int(bpy.context.scene.render.fps),
         "action": first_action_name(objs),
         "duration_frames": int(end) - int(start),
         "dimensions": [round(float(size[0]), 4), round(float(size[1]), 4),
                        round(float(size[2]), 4)],
         "mesh_count": int(mesh_count)}))


def main():
    args = parse_args()
    if not args.get("input") or not args.get("config"):
        log("FRAMEMILL: ERROR missing --input/--config")
        sys.exit(1)
    cfg = json.loads(Path(args["config"]).read_text() or "{}")
    if args.get("inspect"):
        do_inspect(args["input"])
        return
    render_all(args["input"], args["output"], cfg,
               idle=args.get("idle"), preview=args.get("preview", False))


if __name__ == "__main__":
    main()
