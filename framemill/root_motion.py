"""Pure helpers for root-motion compensation. No Blender imports."""
from __future__ import annotations

import math

Bounds = tuple[tuple[float, float, float], tuple[float, float, float]]


def size_from_bounds(lo: tuple[float, float, float], hi: tuple[float, float, float]) -> tuple[float, float, float]:
    return (hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2])


def center_from_bounds(lo: tuple[float, float, float], hi: tuple[float, float, float]) -> tuple[float, float, float]:
    return ((lo[0] + hi[0]) / 2.0, (lo[1] + hi[1]) / 2.0, (lo[2] + hi[2]) / 2.0)


def fit_framing_size(per_frame: list[Bounds], remove_root_motion: bool) -> tuple[float, float, float]:
    """Fit-mode size from per-frame lo/hi bounds.

    remove_root_motion True: max single-frame extent (the character, not the travel).
    False: union of every corner across frames (legacy whole-clip box).
    """
    if not per_frame:
        return (1.0, 1.0, 1.0)
    if remove_root_motion:
        sizes = [size_from_bounds(lo, hi) for lo, hi in per_frame]
        return (
            max(s[0] for s in sizes),
            max(s[1] for s in sizes),
            max(s[2] for s in sizes),
        )
    lo = tuple(min(b[0][i] for b in per_frame) for i in range(3))
    hi = tuple(max(b[1][i] for b in per_frame) for i in range(3))
    return size_from_bounds(lo, hi)


def union_center(per_frame: list[Bounds]) -> tuple[float, float, float]:
    if not per_frame:
        return (0.0, 0.0, 0.0)
    lo = tuple(min(b[0][i] for b in per_frame) for i in range(3))
    hi = tuple(max(b[1][i] for b in per_frame) for i in range(3))
    return center_from_bounds(lo, hi)


def recentered_target(
    frame_center: tuple[float, float, float],
    aimed: tuple[float, float, float],
    remove_root_motion: bool,
) -> tuple[float, float, float]:
    """XY from this frame when compensating; Z stays whatever camera_target chose."""
    if remove_root_motion:
        return (frame_center[0], frame_center[1], aimed[2])
    return aimed


def xy_travel(positions: list[tuple[float, float, float]]) -> float:
    """Net ground-plane travel of a root (or bounds center) over the clip."""
    if len(positions) < 2:
        return 0.0
    dx = positions[-1][0] - positions[0][0]
    dy = positions[-1][1] - positions[0][1]
    return math.hypot(dx, dy)


# --- Linear root-motion compensation -----------------------------------------
#
# A travelling clip is kept in the cell by moving the camera along the straight
# line the character's root travels over one cycle, at constant speed. The
# camera never follows the limbs, so an arm or leg swinging out to one side
# cannot shove the character sideways, and the floor line is one value for the
# whole clip, so a lifted toe cannot bob it.

ROOT_BONE_HINTS = ("hips", "pelvis")
# A loop's end frame counts as a repeat of the start pose when no tracked point
# has moved (relative to the root) by more than this fraction of the height.
LOOP_POSE_TOLERANCE = 0.01

XY = tuple[float, float]
Point = tuple[float, float, float]


def pick_root_bone(bones: list[tuple[str, str | None]]) -> str | None:
    """Name of the bone that carries ground travel, from (name, parent) pairs.

    The shallowest hips/pelvis bone wins, because it moves with the character
    whether the travel is keyed on it, on a root bone above it or on the object.
    Without one, the first parentless bone is used.
    """
    if not bones:
        return None
    parents = dict(bones)

    def depth(name: str) -> int:
        steps, seen = 0, set()
        while parents.get(name) is not None and name not in seen:
            seen.add(name)
            name = parents[name]
            steps += 1
        return steps

    hinted = [name for name, _ in bones
              if any(hint in name.lower() for hint in ROOT_BONE_HINTS)]
    if hinted:
        return min(hinted, key=depth)
    for name, parent in bones:
        if parent is None:
            return name
    return bones[0][0]


def pose_gap(start_pose: list[Point], end_pose: list[Point]) -> float:
    """Largest distance any root-relative point moved between two poses."""
    gap = 0.0
    for a, b in zip(start_pose, end_pose, strict=False):
        gap = max(gap, math.dist(a, b))
    return gap


def loop_end_is_unique(start_pose: list[Point], end_pose: list[Point], height: float,
                       tolerance: float = LOOP_POSE_TOLERANCE) -> bool:
    """True when the end frame is the last new pose, not a repeat of the start."""
    return pose_gap(start_pose, end_pose) > max(float(height), 1e-9) * tolerance


def cycle_period(start: float, end: float, end_is_unique: bool = False) -> float:
    """Source frames in one cycle.

    A clip whose end frame repeats the start pose spans ``end - start``. A clip
    that stops on its last new pose needs one more frame to get back to the
    start, so wrapping over ``end - start`` would skip a frame of travel.
    """
    length = float(end) - float(start)
    if length <= 0:
        return 0.0
    return length + 1.0 if end_is_unique else length


def travel_per_cycle(start_xy: XY, end_xy: XY, start: float, end: float,
                     period: float) -> XY:
    """Ground travel over one full cycle, from the root at the range ends."""
    length = float(end) - float(start)
    if length <= 0 or period <= 0:
        return (0.0, 0.0)
    scale = float(period) / length
    return ((end_xy[0] - start_xy[0]) * scale, (end_xy[1] - start_xy[1]) * scale)


def open_loop_travel(first: XY, second: XY, before_last: XY, last: XY) -> XY:
    """Travel per cycle for a loop that stops on its last new pose.

    The file does not contain the step from the last pose back to the first.
    That step is taken to be the average of the steps on either side of it
    (into the last pose, and out of the first), which follows the root's sway
    more closely than stretching the measured travel by one frame.
    """
    return tuple(
        (last[i] - first[i]) + 0.5 * ((last[i] - before_last[i]) + (second[i] - first[i]))
        for i in (0, 1))


def travel_fraction(time: float, start: float, period: float) -> float:
    """How far through the cycle a source time is (0 at the range start)."""
    if period <= 0:
        return 0.0
    return (float(time) - float(start)) / float(period)


def compensated_xy(anchor_xy: XY, travel_xy: XY, fraction: float) -> XY:
    """Camera XY for a frame: the anchor plus the linear share of the travel."""
    return (anchor_xy[0] + travel_xy[0] * fraction,
            anchor_xy[1] + travel_xy[1] * fraction)


def clip_floor_z(per_frame: list[Bounds]) -> float:
    """Lowest point of the whole clip. One floor line for every frame."""
    if not per_frame:
        return 0.0
    return min(lo[2] for lo, _ in per_frame)


def clip_top_z(per_frame: list[Bounds]) -> float:
    if not per_frame:
        return 1.0
    return max(hi[2] for _, hi in per_frame)


def framed_size(per_frame: list[Bounds], targets: list[XY]) -> tuple[float, float, float]:
    """Fit-mode size that holds every frame around its own camera target.

    The camera aims at the root line, not at the middle of the limbs, so the
    horizontal extent is twice the farthest reach from the target on each axis.
    Height runs from the clip's floor to its highest point.
    """
    if not per_frame:
        return (1.0, 1.0, 1.0)
    half = [0.0, 0.0]
    for (lo, hi), target in zip(per_frame, targets, strict=False):
        for axis in (0, 1):
            half[axis] = max(half[axis], abs(lo[axis] - target[axis]),
                             abs(hi[axis] - target[axis]))
    return (2.0 * half[0], 2.0 * half[1], clip_top_z(per_frame) - clip_floor_z(per_frame))


def root_carries_travel(root_travel: XY, bounds_travel: XY, body_width: float) -> bool:
    """False when the tracked bone stayed put while the mesh clearly travelled."""
    off = math.hypot(root_travel[0] - bounds_travel[0], root_travel[1] - bounds_travel[1])
    return off <= 0.5 * max(float(body_width), 1e-9)


def pixels_per_unit(frame_width: float, frame_height: float, render_width: float,
                    render_height: float, ortho_scale: float) -> float:
    """Finished-cell pixels per world unit.

    The orthographic scale is the world height of the render. The compositor
    centre-crops the render to the cell's aspect before scaling it down, so a
    render narrower than the cell loses some of that height.
    """
    if ortho_scale <= 0 or frame_height <= 0:
        return 0.0
    kept = 1.0
    if render_width > 0 and render_height > 0 and frame_width > 0:
        render_aspect = float(render_width) / float(render_height)
        cell_aspect = float(frame_width) / float(frame_height)
        kept = min(1.0, render_aspect / cell_aspect)
    return float(frame_height) / (float(ortho_scale) * kept)


def stride_px(travel: float, frame_width: float, frame_height: float, render_width: float,
              render_height: float, ortho_scale: float) -> float:
    """Pixels the character covers in one cycle at sprite scale 1.0.

    Moving the sprite this far per cycle keeps a planted foot still. Measured
    along the ground; a tilted camera foreshortens travel toward or away from it.
    """
    return float(travel) * pixels_per_unit(frame_width, frame_height, render_width,
                                           render_height, ortho_scale)
