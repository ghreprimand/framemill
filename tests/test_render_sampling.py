"""Exercise Blender-side sampling without needing Blender in the unit suite."""
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from framemill.settings import RenderSettings


@pytest.fixture
def renderer(monkeypatch):
    sampled = []
    scene = SimpleNamespace(render=SimpleNamespace(filepath=""), frame_current=1)
    scene.frame_set = lambda f, subframe=0: sampled.append(f + subframe)
    bpy = SimpleNamespace(context=SimpleNamespace(scene=scene),
                          ops=SimpleNamespace(render=SimpleNamespace(render=lambda **kw: None)))
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    monkeypatch.setitem(sys.modules, "mathutils", SimpleNamespace())
    path = Path(__file__).parents[1] / "framemill/blender/render_sprites.py"
    spec = importlib.util.spec_from_file_location("render_sampling_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name in ("clear_scene", "adjust_materials", "setup_render", "setup_camera", "setup_light"):
        monkeypatch.setattr(module, name, lambda *args: None)
    monkeypatch.setattr(module, "import_model", lambda path: [])
    monkeypatch.setattr(module, "anim_range", lambda objs: (1, 21))
    monkeypatch.setattr(module, "max_bounds", lambda *args: ((0, 0, 0), (1, 1, 2)))
    module.unstubbed_measure_clip = module.measure_clip
    # Measuring the clip visits the range ends before any frame is rendered.
    # These tests are about which poses get rendered, so it is replaced with a
    # clip that stands still and ends on a repeat of its first pose.
    monkeypatch.setattr(module, "measure_clip", lambda objs, cfg, start, end: {
        "root": None, "reference": "bounds", "start_root": (0.0, 0.0, 0.0),
        "end_is_unique": False, "period": float(end - start), "travel_xy": (0.0, 0.0)})
    return module, sampled


@pytest.mark.parametrize("phase,reverse", [(0, False), (.25, False), (.25, True)])
def test_preview_pose_matches_first_sheet_pose(renderer, tmp_path, phase, reverse):
    module, sampled = renderer
    cfg = RenderSettings(angles=1, frames=4, phase_offset=phase, reverse=reverse).render_config()
    module.render_all("walk.fbx", tmp_path, cfg, preview=True)
    first = sampled[0]
    sampled.clear()
    module.render_all("walk.fbx", tmp_path, cfg)
    assert first == sampled[0]
    assert len(set(sampled)) == 4


def test_zero_frame_override_and_fractional_sampling(renderer, tmp_path):
    module, sampled = renderer
    cfg = RenderSettings(angles=1, frames=4, anim_start_override=0,
                         anim_end_override=10).render_config()
    module.render_all("walk.fbx", tmp_path, cfg)
    assert sampled == [0, 2.5, 5, 7.5]


def test_oneshot_preview_matches_first_sheet_pose(renderer, tmp_path):
    module, sampled = renderer
    cfg = RenderSettings(angles=1, frames=5, loop_mode="oneshot",
                         anim_start_override=0, anim_end_override=10).render_config()
    module.render_all("walk.fbx", tmp_path, cfg, preview=True)
    first = sampled[0]
    sampled.clear()
    module.render_all("walk.fbx", tmp_path, cfg)
    assert first == sampled[0] == 0
    assert sampled[-1] == 10


def test_oneshot_samples_include_final_endpoint(renderer, tmp_path):
    module, sampled = renderer
    cfg = RenderSettings(angles=1, frames=4, loop_mode="oneshot",
                         anim_start_override=0, anim_end_override=10,
                         phase_offset=.5).render_config()
    module.render_all("walk.fbx", tmp_path, cfg)
    assert sampled[0] == 0
    assert sampled[-1] == 10
    assert sampled == pytest.approx([0, 10 / 3, 20 / 3, 10])


def test_oneshot_reverse_does_not_wrap(renderer, tmp_path):
    module, sampled = renderer
    cfg = RenderSettings(angles=1, frames=3, loop_mode="oneshot", reverse=True,
                         anim_start_override=0, anim_end_override=10).render_config()
    module.render_all("walk.fbx", tmp_path, cfg)
    assert sampled == [10, 5, 0]


def test_apply_source_yaw_parents_roots_so_animation_can_update_local(renderer):
    module, _ = renderer

    class FakeMatrix:
        def __init__(self):
            self.identity_called = False

        def identity(self):
            self.identity_called = True

    class FakeObj:
        def __init__(self, name, parent=None):
            self.name = name
            self.parent = parent
            self.matrix_parent_inverse = FakeMatrix()
            self.matrix_world = "local-pose"

    empty = type("Empty", (), {"rotation_euler": (0, 0, 0)})()
    linked = []
    module.bpy.data = SimpleNamespace(objects=SimpleNamespace(new=lambda *a, **k: empty))
    module.bpy.context.scene.collection = SimpleNamespace(
        objects=SimpleNamespace(link=lambda obj: linked.append(obj)))
    root = FakeObj("MovingArm")
    child = FakeObj("Mesh", parent=root)
    module.apply_source_yaw([root, child], 90)
    assert linked == [empty]
    assert root.parent is empty
    assert child.parent is root
    assert root.matrix_parent_inverse.identity_called
    assert root.matrix_world == "local-pose"
    assert empty.rotation_euler[2] != 0
    module.apply_source_yaw([root], 0)
    assert root.parent is empty


def test_source_yaw_is_applied_once_and_does_not_reorder_sheet(renderer, tmp_path, monkeypatch):
    module, _ = renderer
    seen = []
    monkeypatch.setattr(module, "apply_source_yaw", lambda objs, yaw: seen.append(yaw))
    written = []
    monkeypatch.setattr(module.bpy.ops.render, "render", lambda **kw: written.append(
        Path(module.bpy.context.scene.render.filepath).stem))
    cfg = RenderSettings(angles=4, frames=1, start_direction="S", rotation="cw",
                         source_yaw=90).render_config()
    module.render_all("walk.fbx", tmp_path, cfg)
    assert seen == [90]
    assert [name.split("_")[0] for name in written] == ["S", "W", "N", "E"]


def test_idle_preview_uses_same_idle_pose_as_sheet(renderer, tmp_path):
    module, sampled = renderer
    cfg = RenderSettings(angles=1, frames=4, phase_offset=.25, idle_frame_index=3).render_config()
    module.render_all("walk.fbx", tmp_path, cfg, idle="idle.fbx", preview=True)
    assert sampled == [3]
    sampled.clear()
    module.render_all("walk.fbx", tmp_path, cfg, idle="idle.fbx")
    assert sampled[-1] == 3
    assert len(sampled) == 4


@pytest.mark.parametrize("explicit_layout", [True, False])
@pytest.mark.parametrize("rotation,expected", [
    ("cw", ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]),
    ("ccw", ["N", "NW", "W", "SW", "S", "SE", "E", "NE"]),
])
def test_renderer_visits_directions_in_compass_order(renderer, tmp_path, monkeypatch,
                                                     explicit_layout, rotation, expected):
    module, _ = renderer
    written = []
    monkeypatch.setattr(module.bpy.ops.render, "render", lambda **kw: written.append(
        Path(module.bpy.context.scene.render.filepath).stem))
    cfg = RenderSettings(angles=8, frames=1, start_direction="N", rotation=rotation).render_config()
    if not explicit_layout:
        cfg.pop("_layout")
    module.render_all("walk.fbx", tmp_path, cfg)
    assert written == [f"{name}_00" for name in expected]


def test_single_override_is_checked_against_detected_range(renderer, tmp_path):
    module, _ = renderer
    cfg = RenderSettings(angles=1, anim_start_override=100).render_config()
    with pytest.raises(ValueError, match="Source start"):
        module.render_all("walk.fbx", tmp_path, cfg)


def test_remove_root_motion_calls_setup_camera_per_frame(renderer, tmp_path, monkeypatch):
    # The camera used to aim at the middle of each frame's bounds. It now
    # follows the straight line between the root's start and end positions, so
    # the fakes here answer by source time. On this clip (a rigid box sliding
    # 0.8 units per frame) both give the same numbers.
    module, _ = renderer
    cameras = []
    monkeypatch.setattr(module, "setup_camera",
                        lambda center, size, angle, cfg: cameras.append((center, size)))
    now = {"t": 0.0}
    module.bpy.context.scene.frame_set = lambda f, subframe=0: now.update(t=f + subframe)
    monkeypatch.setattr(module, "mesh_bounds", lambda objs: (
        (0.8 * now["t"], 0.0, 0.0), (0.8 * now["t"] + 1.0, 1.0, 2.0)))
    monkeypatch.setattr(module, "measure_clip", lambda objs, cfg, start, end: {
        "root": None, "reference": "bounds", "start_root": (0.5, 0.5, 1.0),
        "end_is_unique": False, "period": 10.0, "travel_xy": (8.0, 0.0)})
    cfg = RenderSettings(angles=1, frames=4, remove_root_motion=True, anchor="center",
                         anim_start_override=0, anim_end_override=10).render_config()
    module.render_all("walk.fbx", tmp_path, cfg)
    assert len(cameras) == 4
    assert cameras[0][1] == (1.0, 1.0, 2.0)
    assert cameras[0][0][0] == 0.5
    assert cameras[-1][0][0] == 6.5
    assert cameras[0][0][2] == 1.0


def test_camera_ortho_scale_matches_host_fit_basis(renderer):
    from framemill.settings import framing_ortho_scale

    module, _ = renderer
    size = (6.0, 2.0, 2.0)
    for basis in ("height", "width", "contain"):
        cfg = RenderSettings(fit_basis=basis, ortho_scale_mult=2).render_config()
        assert module.camera_ortho_scale(size, cfg) == pytest.approx(
            framing_ortho_scale(RenderSettings(fit_basis=basis, ortho_scale_mult=2), size))


def test_inspect_includes_dimensions_and_mesh_count(renderer, monkeypatch):
    import json

    module, _ = renderer
    logs = []
    monkeypatch.setattr(module, "clear_scene", lambda: None)
    monkeypatch.setattr(module, "import_model", lambda path: [
        SimpleNamespace(type="MESH"), SimpleNamespace(type="MESH"),
        SimpleNamespace(type="ARMATURE"),
    ])
    monkeypatch.setattr(module, "mesh_bounds", lambda objs: ((0.0, 0.0, 0.0), (1.25, 0.5, 2.0)))
    monkeypatch.setattr(module, "first_action_name", lambda objs: "Walk")
    monkeypatch.setattr(module, "log", logs.append)
    module.bpy.context.scene.render.fps = 30
    module.do_inspect("walk.fbx")
    payload = json.loads(logs[-1].split("INSPECT ", 1)[1])
    assert payload["action"] == "Walk"
    assert payload["dimensions"] == [1.25, 0.5, 2.0]
    assert payload["mesh_count"] == 2
    assert "frame_start" in payload and "duration_frames" in payload


def test_root_motion_off_sets_camera_once_per_direction(renderer, tmp_path, monkeypatch):
    module, _ = renderer
    cameras = []
    monkeypatch.setattr(module, "setup_camera", lambda *args: cameras.append(args))
    cfg = RenderSettings(angles=2, frames=3, remove_root_motion=False).render_config()
    module.render_all("walk.fbx", tmp_path, cfg)
    assert len(cameras) == 2


class FakeClip:
    """A walk whose root travels in a straight line while its limbs swing.

    Everything answers by the scene's current source time, so the renderer's
    own measuring and sampling run unchanged.
    """

    def __init__(self, module, monkeypatch, *, speed=(0.0, -0.02), start=0, period=10,
                 has_bone=True):
        self.module, self.start, self.period, self.speed = module, start, period, speed
        self.now = float(start)
        self.rendered, self.cameras, self.logs = [], [], []
        scene = module.bpy.context.scene
        scene.frame_set = lambda f, subframe=0: setattr(self, "now", f + subframe)
        monkeypatch.setattr(module.bpy.ops.render, "render",
                            lambda **kw: self.rendered.append(self.now))
        root = (SimpleNamespace(), SimpleNamespace(name="Hips")) if has_bone else None
        monkeypatch.setattr(module, "measure_clip", module.unstubbed_measure_clip)
        monkeypatch.setattr(module, "find_root", lambda objs: root)
        monkeypatch.setattr(module, "root_position", lambda objs, r: self.root()
                            if r is not None else module.rm.center_from_bounds(*self.bounds()))
        monkeypatch.setattr(module, "pose_points", lambda objs, r: self.pose())
        monkeypatch.setattr(module, "mesh_bounds", lambda objs: self.bounds())
        monkeypatch.setattr(module, "setup_camera", lambda center, size, angle, cfg:
                            self.cameras.append((center, module.camera_ortho_scale(size, cfg))))
        monkeypatch.setattr(module, "log", self.logs.append)

    def phase(self):
        return ((self.now - self.start) / self.period) % 1.0

    def root(self):
        t = self.now - self.start
        return (1.0 + self.speed[0] * t, 2.0 + self.speed[1] * t, 0.5)

    def swing(self):
        import math
        return math.sin(2 * math.pi * self.phase())

    def pose(self):
        return [(0.0, 0.0, 0.0), (0.0, 0.3 * self.swing(), -0.5)]

    def bounds(self):
        x, y, _ = self.root()
        swing = self.swing()
        # One leg reaches further forward than the other reaches back, and the
        # lowest point lifts off the floor for part of the cycle.
        return ((x - 0.2, y - 0.2 - 0.25 * max(swing, 0.0), 0.02 * max(-swing, 0.0)),
                (x + 0.2, y + 0.2 + 0.05 * max(-swing, 0.0), 1.0 - 0.01 * abs(swing)))

    def framing(self):
        import json
        line = next(m for m in self.logs if m.startswith("FRAMEMILL: FRAMING "))
        return json.loads(line.split("FRAMING ", 1)[1])


def test_root_motion_follows_the_root_line_not_the_limbs(renderer, tmp_path, monkeypatch):
    module, _ = renderer
    clip = FakeClip(module, monkeypatch)
    cfg = RenderSettings(angles=1, frames=8, remove_root_motion=True, anchor="feet",
                         anim_start_override=0, anim_end_override=10).render_config()
    module.render_all("walk.fbx", tmp_path, cfg)
    assert len(clip.cameras) == 8
    for i, (center, _) in enumerate(clip.cameras):
        # Exactly the root's start position plus this frame's share of the
        # straight-line travel. The lopsided leg swing moves the bounds'
        # midpoint by up to 0.125 units and must not appear here.
        assert center[0] == pytest.approx(1.0)
        assert center[1] == pytest.approx(2.0 - 0.2 * i / 8)
    # One floor line for the clip: the camera height never follows a lifted foot.
    assert len({round(center[2], 9) for center, _ in clip.cameras}) == 1
    assert len({scale for _, scale in clip.cameras}) == 1
    report = clip.framing()
    assert report["feet_z"] == 0.0
    assert report["reference"] == "bone:Hips"
    assert report["root_travel"] == pytest.approx(0.2)
    assert report["travel_xy"] == pytest.approx([0.0, -0.2])
    assert report["origin"][:2] == pytest.approx([1.0, 2.0])
    assert report["stride_px"] == pytest.approx(0.2 * 128 / report["ortho_scale"], abs=1e-3)
    assert f"FRAMEMILL: ROOTTRAVEL {0.2:.6g}" in clip.logs
    assert any(m.startswith("FRAMEMILL: STRIDE_PX ") for m in clip.logs)


def test_root_motion_without_a_skeleton_ramps_between_the_bounds(renderer, tmp_path, monkeypatch):
    module, _ = renderer
    clip = FakeClip(module, monkeypatch, has_bone=False)
    cfg = RenderSettings(angles=1, frames=4, remove_root_motion=True,
                         anim_start_override=0, anim_end_override=10).render_config()
    module.render_all("crate.glb", tmp_path, cfg)
    report = clip.framing()
    assert report["reference"] == "bounds"
    # Start and end poses match, so the middle of the bounds travels as far as
    # the object does, and the camera moves along that line at constant speed.
    assert report["travel_xy"] == pytest.approx([0.0, -0.2])
    ys = [center[1] for center, _ in clip.cameras]
    assert [round(ys[i + 1] - ys[i], 9) for i in range(3)] == [-0.05] * 3


def test_loop_that_ends_on_its_last_new_pose_wraps_without_a_skipped_frame(
        renderer, tmp_path, monkeypatch):
    module, _ = renderer
    # A ten-frame cycle exported as frames 0-9: frame 9 is the last new pose,
    # and frame 10 (not in the file) would be the first pose again.
    clip = FakeClip(module, monkeypatch, period=10)
    settings = RenderSettings(angles=1, frames=5, remove_root_motion=True,
                              anim_start_override=0, anim_end_override=9)
    module.render_all("walk.fbx", tmp_path, settings.render_config())
    # Evenly spaced through the real ten-frame cycle. Wrapping over the nine
    # frames in the file would give 0, 1.8, ... 7.2, then jump 2.8 frames back
    # to the start instead of 2.
    assert clip.rendered == pytest.approx([0, 2, 4, 6, 8])
    report = clip.framing()
    assert report["loop_end"] == "unique"
    assert report["period"] == 10
    assert report["sample_times"] == pytest.approx([0, 2, 4, 6, 8])
    # The stride covers the whole cycle, including the frame the file leaves out.
    assert report["root_travel"] == pytest.approx(0.2)
    assert settings.sample_times(0, 9, end_is_unique=True) == pytest.approx(clip.rendered)

    clip.rendered.clear()
    settings.loop_end = "duplicate"
    module.render_all("walk.fbx", tmp_path, settings.render_config())
    assert clip.rendered == pytest.approx([0, 1.8, 3.6, 5.4, 7.2])


def test_loop_whose_end_repeats_the_start_keeps_the_usual_wrap(renderer, tmp_path, monkeypatch):
    module, _ = renderer
    clip = FakeClip(module, monkeypatch, period=10)
    cfg = RenderSettings(angles=1, frames=4, anim_start_override=0,
                         anim_end_override=10).render_config()
    module.render_all("walk.fbx", tmp_path, cfg)
    assert clip.rendered == [0, 2.5, 5, 7.5]
    assert clip.framing()["loop_end"] == "duplicate"


def test_locked_framing_puts_related_clips_under_one_camera(renderer, tmp_path, monkeypatch):
    module, _ = renderer
    walk = FakeClip(module, monkeypatch)
    settings = RenderSettings(angles=1, frames=4, remove_root_motion=True,
                              anim_start_override=0, anim_end_override=10)
    module.render_all("walk.fbx", tmp_path, settings.render_config())
    fitted = list(walk.cameras)
    locked = settings.with_locked_framing(walk.framing())
    assert locked.framing_mode == "fixed"

    # The same walk under the locked framing is the same sheet.
    walk.cameras.clear()
    module.render_all("walk.fbx", tmp_path, locked.render_config())
    for (a, a_scale), (b, b_scale) in zip(fitted, walk.cameras, strict=True):
        assert b == pytest.approx(a, abs=1e-5)
        assert b_scale == pytest.approx(a_scale, abs=1e-5)

    # An idle of the same character stands still with different bounds. Fit
    # would size and centre it on those; locked, it gets the walk's camera.
    idle = FakeClip(module, monkeypatch, speed=(0.0, 0.0))
    monkeypatch.setattr(module, "mesh_bounds",
                        lambda objs: ((0.7, 1.9, 0.0), (1.4, 2.2, 0.9)))
    module.render_all("idle.fbx", tmp_path, locked.render_config())
    assert len(idle.cameras) == 4
    for center, scale in idle.cameras:
        assert center == pytest.approx(fitted[0][0], abs=1e-5)
        assert scale == pytest.approx(fitted[0][1], abs=1e-5)
