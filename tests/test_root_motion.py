"""Root-motion helpers and settings (no Blender)."""
import json
import stat
import sys

import pytest

from framemill import recipe
from framemill.app import lock_framing_label, remember_framing, stride_note
from framemill.blender import runner
from framemill.root_motion import (
    clip_floor_z,
    compensated_xy,
    cycle_period,
    fit_framing_size,
    framed_size,
    loop_end_is_unique,
    open_loop_travel,
    pick_root_bone,
    pixels_per_unit,
    recentered_target,
    root_carries_travel,
    stride_px,
    travel_fraction,
    travel_per_cycle,
    xy_travel,
)
from framemill.settings import RenderSettings, sample_source_times


def test_fit_framing_size_uses_max_frame_or_union():
    travelling = [
        ((0.0, 0.0, 0.0), (1.0, 1.0, 2.0)),
        ((4.0, 0.0, 0.0), (5.0, 1.0, 2.0)),
        ((8.0, 0.0, 0.0), (9.5, 1.0, 2.0)),
    ]
    assert fit_framing_size(travelling, True) == (1.5, 1.0, 2.0)
    assert fit_framing_size(travelling, False) == (9.5, 1.0, 2.0)
    assert fit_framing_size([], True) == (1.0, 1.0, 1.0)


def test_xy_travel_is_net_ground_distance():
    assert xy_travel([(0.0, 0.0, 1.0)]) == 0.0
    assert xy_travel([(0.0, 0.0, 1.0), (3.0, 4.0, 9.0)]) == 5.0


def test_recentered_target_keeps_shared_z():
    frame = (6.0, 2.0, 1.0)
    aimed = (0.0, 0.0, 4.0)
    assert recentered_target(frame, aimed, True) == (6.0, 2.0, 4.0)
    assert recentered_target(frame, aimed, False) == aimed


def test_remove_root_motion_roundtrips_in_settings():
    settings = RenderSettings(remove_root_motion=True)
    loaded = RenderSettings.from_dict(settings.to_dict())
    assert loaded.remove_root_motion is True
    assert settings.render_config()["remove_root_motion"] is True
    assert RenderSettings().remove_root_motion is False


def test_camera_follows_the_straight_root_line_only():
    # Root at (1, 2) walks 0.8 units along -Y over frames 10-42.
    period = cycle_period(10, 42)
    travel = travel_per_cycle((1.0, 2.0), (1.0, 1.2), 10, 42, period)
    assert travel == pytest.approx((0.0, -0.8))
    quarter = compensated_xy((1.0, 2.0), travel, travel_fraction(18, 10, period))
    assert quarter == pytest.approx((1.0, 1.8))
    # Nothing but the anchor, the travel and the time goes in, so a limb
    # swinging out to one side has no way to move the camera.
    assert compensated_xy((1.0, 2.0), travel, 0.0) == (1.0, 2.0)
    assert compensated_xy((1.0, 2.0), (0.0, 0.0), 0.7) == (1.0, 2.0)
    assert travel_fraction(5, 5, 0) == 0.0


def test_floor_is_the_clip_minimum_and_size_holds_every_frame():
    frames = [
        ((-0.2, -0.2, 0.00), (0.2, 0.2, 1.00)),
        ((-0.2, -0.5, 0.03), (0.2, 0.2, 0.98)),   # leg forward, toe lifted
        ((-0.2, -0.2, -0.01), (0.2, 0.3, 0.99)),  # heel dips below the floor
    ]
    assert clip_floor_z(frames) == -0.01
    assert clip_floor_z([]) == 0.0
    targets = [(0.0, 0.0)] * 3
    # Farthest reach from the camera target on each axis, doubled; height from
    # the clip floor to the highest point of any frame.
    assert framed_size(frames, targets) == pytest.approx((0.4, 1.0, 1.01))
    assert framed_size([], []) == (1.0, 1.0, 1.0)


def test_stride_px_is_travel_in_finished_cell_pixels():
    # A 96 x 128 cell showing 1.6 world units of height is 80 px per unit.
    assert pixels_per_unit(96, 128, 1080, 1440, 1.6) == pytest.approx(80.0)
    assert stride_px(0.5, 96, 128, 1080, 1440, 1.6) == pytest.approx(40.0)
    # A render narrower than the cell is cropped top and bottom to the cell's
    # aspect, so the cell shows less height and each unit covers more pixels.
    assert pixels_per_unit(128, 128, 720, 1440, 1.6) == pytest.approx(160.0)
    # A wider render only loses its sides.
    assert pixels_per_unit(96, 128, 1920, 1080, 1.6) == pytest.approx(80.0)
    assert stride_px(0.5, 96, 128, 1080, 1440, 0.0) == 0.0


def test_root_bone_choice_prefers_the_hips():
    mixamo = [("mixamorig:Hips", None), ("mixamorig:Spine", "mixamorig:Hips"),
              ("mixamorig:LeftUpLeg", "mixamorig:Hips")]
    assert pick_root_bone(mixamo) == "mixamorig:Hips"
    # A static root bone above the pelvis: the pelvis is what moves.
    rooted = [("Root", None), ("Pelvis", "Root"), ("Spine", "Pelvis"), ("PelvisTwist", "Spine")]
    assert pick_root_bone(rooted) == "Pelvis"
    assert pick_root_bone([("Base", None), ("Arm", "Base")]) == "Base"
    assert pick_root_bone([]) is None
    assert root_carries_travel((0.0, -0.7), (0.0, -0.69), 0.4)
    assert not root_carries_travel((0.0, 0.0), (0.0, -0.7), 0.4)


def test_loop_end_detection_and_cycle_length():
    start = [(0.0, 0.0, 0.0), (0.0, 0.30, -0.5)]
    repeat = [(0.0, 0.0, 0.0), (0.0, 0.301, -0.5)]
    last_new = [(0.0, 0.0, 0.0), (0.0, 0.26, -0.5)]
    assert not loop_end_is_unique(start, repeat, height=1.0)
    assert loop_end_is_unique(start, last_new, height=1.0)
    assert cycle_period(1, 33) == 32
    assert cycle_period(1, 32, end_is_unique=True) == 32
    assert cycle_period(5, 5, end_is_unique=True) == 0.0
    # The root has only covered 31 of the 32 frame steps by the last new pose.
    assert travel_per_cycle((0.0, 0.0), (0.0, -0.62), 1, 32, 32) == pytest.approx((0.0, -0.64))


def test_open_loop_travel_allows_for_the_hips_swaying():
    import math

    # Hips advance 0.02 a frame and sway 0.03 either way over a 32-frame cycle.
    def root(frame):
        return (0.0, -0.02 * frame + 0.03 * math.sin(2 * math.pi * frame / 32 + 0.6))

    true_travel = -0.64
    estimate = open_loop_travel(root(0), root(1), root(30), root(31))
    stretched = travel_per_cycle(root(0), root(31), 0, 31, 32)
    assert estimate[1] == pytest.approx(true_travel, abs=0.0005)
    assert abs(stretched[1] - true_travel) > 0.004
    # With no sway the two agree.
    assert open_loop_travel((0, 0), (0, -0.02), (0, -0.60), (0, -0.62)) == pytest.approx((0, -0.64))


def test_sample_times_for_a_loop_that_ends_on_its_last_new_pose():
    # 32 new poses in frames 1-32, one output frame each.
    assert sample_source_times(1, 32, 32, end_is_unique=True) == pytest.approx(range(1, 33))
    assert sample_source_times(1, 32, 8, end_is_unique=True) == pytest.approx(range(1, 33, 4))
    # More output frames than source frames: the samples that fall in the gap
    # between the last pose and the wrap hold the last pose.
    assert sample_source_times(0, 1, 4, end_is_unique=True) == [0.0, 0.5, 1.0, 1.0]
    # One-shot clips have no wrap and are unaffected.
    assert (sample_source_times(1, 32, 4, loop_mode="oneshot", end_is_unique=True)
            == sample_source_times(1, 32, 4, loop_mode="oneshot"))
    assert RenderSettings(frames=4, loop_end="unique").sample_times(0, 3) == [0.0, 1.0, 2.0, 3.0]
    assert RenderSettings(frames=4).sample_times(0, 4) == [0.0, 1.0, 2.0, 3.0]
    assert RenderSettings(frames=4, loop_end="duplicate").sample_times(
        0, 4, end_is_unique=True) == [0.0, 1.0, 2.0, 3.0]
    with pytest.raises(ValueError, match="Loop end"):
        RenderSettings(loop_end="sometimes").validate()
    assert RenderSettings.from_dict({"frames": 4}).loop_end == "auto"


REPORT = {"ortho_scale": 1.080885, "origin": [-0.0004, 0.0033, 0.4798], "feet_z": -0.0066,
          "root_travel": 0.7, "travel_xy": [0.0, -0.7], "stride_px": 82.8951,
          "reference": "bone:mixamorig:Hips", "root_motion_removed": True,
          "loop_end": "duplicate", "period": 35.0, "source_start": 2, "source_end": 37,
          "sample_times": [2.0, 10.75, 19.5, 28.25]}


def test_locked_framing_copies_scale_and_origin_only():
    settings = RenderSettings(frames=4, remove_root_motion=True, anchor="feet")
    locked = settings.with_locked_framing(REPORT)
    assert (locked.framing_mode, locked.framing_scale) == ("fixed", 1.080885)
    assert (locked.framing_origin_x, locked.framing_origin_y,
            locked.framing_origin_z) == (-0.0004, 0.0033, 0.4798)
    assert locked.remove_root_motion is True and locked.frames == 4
    assert settings.framing_mode == "fit"
    locked.validate()
    with pytest.raises(ValueError, match="no usable framing"):
        settings.with_locked_framing({"ortho_scale": 0, "origin": [0, 0, 0]})


def test_sidecar_records_the_render_and_can_lock_another_sheet():
    settings = RenderSettings(frames=4, remove_root_motion=True)
    meta = recipe.animation_metadata(settings, clip_name="walk.fbx", render_report=REPORT)
    assert meta["render"]["stride_px"] == 82.8951
    assert meta["render"]["ortho_scale"] == 1.080885
    assert meta["render"]["framing_origin"] == [-0.0004, 0.0033, 0.4798]
    assert meta["render"]["feet_z"] == -0.0066
    assert meta["timing"]["sample_times"] == REPORT["sample_times"]
    assert meta["timing"]["loop_end"] == "duplicate"
    assert (meta["timing"]["source_start"], meta["timing"]["source_end"]) == (2, 37)
    # Without a report the sidecar is what it was before.
    plain = recipe.animation_metadata(settings, clip_name="walk.fbx")
    assert "render" not in plain and "loop_end" not in plain["timing"]
    locked = RenderSettings().with_locked_framing(recipe.framing_from_metadata(meta))
    assert locked.framing_scale == 1.080885
    with pytest.raises(ValueError, match="does not record"):
        recipe.framing_from_metadata(plain)
    assert "stride 82.90 px per cycle" in recipe.framing_summary(REPORT)
    assert "stride" not in recipe.framing_summary({**REPORT, "stride_px": 0.0})


def test_lock_remembers_the_sheet_when_the_next_clip_is_previewed():
    walk_preview = remember_framing(None, REPORT, "walk.fbx", True)
    assert walk_preview["kind"] == "preview"
    walk_sheet = remember_framing(walk_preview, REPORT, "walk.fbx", False)
    assert lock_framing_label(walk_sheet) == "Lock framing to last sheet (walk.fbx)"
    # Loading idle.fbx previews it straight away. That must not replace the
    # walk sheet the idle is about to be locked to.
    idle_report = {**REPORT, "ortho_scale": 0.9, "stride_px": 0.0}
    assert remember_framing(walk_sheet, idle_report, "idle.fbx", True) is walk_sheet
    assert remember_framing(walk_sheet, idle_report, "idle.fbx", False)["source"] == "idle.fbx"
    assert remember_framing(walk_sheet, None, "idle.fbx", False) is walk_sheet
    assert stride_note(REPORT) == " Stride 82.90 px per cycle."
    assert stride_note(idle_report) == "" and stride_note(None) == ""


def test_framing_report_survives_a_long_render_log(tmp_path):
    # Blender prints several lines per frame; a full sheet pushes the framing
    # line (printed before the first frame) out of the 200-line tail.
    if sys.platform == "win32":
        pytest.skip("uses a shell script as the stand-in for Blender")
    fake = tmp_path / "blender"
    fake.write_text("#!/bin/sh\n"
                    f"echo 'FRAMEMILL: FRAMING {json.dumps(REPORT)}'\n"
                    "i=0; while [ $i -lt 600 ]; do echo \"Fra:$i Mem:1M\"; i=$((i+1)); done\n"
                    "echo 'FRAMEMILL: COMPLETE'\n")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    lines = runner._run(str(fake), [], None, 0)
    assert runner.framing_report(lines) == REPORT
    assert runner.framing_report(["FRAMEMILL: COMPLETE"]) is None
    assert runner.framing_report(["FRAMEMILL: FRAMING not json"]) is None
