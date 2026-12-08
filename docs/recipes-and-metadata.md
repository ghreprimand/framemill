# Recipes and metadata

framemill writes two optional JSON files. A **recipe** is a portable project file you save
to reopen a setup later. A **metadata sidecar** is a neutral description of an exported
sheet for your game engine. Both are separate from the user `config.json` preferences.

## Recipes

Save a recipe from the GUI (**Save recipe**) or load one (**Load recipe**, or `--recipe`
on the CLI). Recipes are versioned JSON with **relative** source paths, so a project folder
stays portable.

Current recipe version: `1`. Loader limits: 1 MiB max, strict field set, exact version
match. Unknown fields are rejected.

```json
{
  "version": 1,
  "source": "walk.fbx",
  "idle": null,
  "settings": { "...": "render settings (see settings-reference.md)" },
  "export": { "...": "export config (see settings-reference.md)" }
}
```

- `source` is required and stored relative to the recipe file.
- `idle` is the optional advanced first-frame replacement model, or `null`.
- `export.palette_path`, if set, is also stored relative to the recipe.
- CLI recipes restore `source` and `settings`; the `export` block is used by the GUI.

## Master palettes

Export formats, colour depths, and the three palette modes (adaptive, master palette file,
and custom fixed colours), plus how to build a master palette that shares a scene's exact
colours, are covered in [Export and palettes](export-and-palettes.md).

## Metadata sidecar

Enable **Write JSON sidecar** on export (or `--metadata` on the CLI) to write
`sheet.json` next to `sheet.png`. The image does not encode layout or timing rules; the
sidecar makes them explicit for an engine importer. Paths are names only, never absolute
local source locations.

Top-level keys:

| Key | Contents |
| --- | --- |
| `version` | Metadata format version. |
| `clip` | Source clip name (stem only), or `null`. |
| `dimensions` | `frame_width`, `frame_height`, `sheet_width`, `sheet_height`, `layout_axis`. |
| `layout` | `start_direction`, `rotation`, and a `directions` list with per-direction `name`, `index`, `camera_azimuth`, and cell `x`/`y`. |
| `timing` | `loop_mode`, `looping`, `frames`, `playback_fps`, `source_fps`, `source_start`, `source_end`, `sample_times`, `phase_offset`, `reverse`, and `loop_end` (`duplicate` or `unique`, as resolved by the render). |
| `orientation` | `source_yaw`. |
| `framing` | `mode`, `scale`, `origin`, `anchor`, `output_offset`, and offset unit/sign. |
| `pivot` | Resolved anchor/origin/offset for placement in-engine. |
| `replacement` | First-frame replacement info: `enabled`, `slot_index`, `replaces_existing_sample`, `adds_slot`, `blends`, `name`. |
| `render` | What the render measured and used: `stride_px`, `ortho_scale`, `framing_origin`, `feet_z`, `root_travel`, `travel_xy`, `root_reference`, `root_motion_removed`. |

The `render` block:

| Field | Meaning |
| --- | --- |
| `stride_px` | Finished-cell pixels the character covers in one cycle at sprite scale 1.0. Move the sprite this far per cycle and a planted foot stays still. `0` for an in-place clip. Measured along the ground; a tilted camera foreshortens travel toward or away from it. |
| `ortho_scale` | World units of height the cell shows. `frame_height / ortho_scale` is pixels per world unit when the render and the cell have the same aspect. |
| `framing_origin` | World-unit point the camera aimed at for the start of the cycle. |
| `feet_z` | World height of the floor line: the lowest point of the clip. |
| `root_travel`, `travel_xy` | Ground travel of the root over one cycle, in world units. |
| `root_reference` | `bone:<name>` for the tracked bone, or `bounds` when the model has no usable skeleton. |
| `root_motion_removed` | Whether the camera followed that travel. |

`ortho_scale` and `framing_origin` are what **Lock framing** and `--lock-framing` copy, so a
sidecar is enough to render another clip of the same character to match. For a loop that
ends on its last new pose (`loop_end: unique`) the file does not contain the step back to
the first pose, so `stride_px` is an estimate; export the loop with its closing frame for an
exact figure.

Note the two distinct timing values: `playback_fps` is the speed you intend in-engine,
while `source_fps` is the animation's authored frame rate. framemill's frame count controls
sampling density, not playback speed.
