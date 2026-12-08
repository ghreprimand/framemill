# Settings reference

Defaults shown are the built-in values before any preset or saved config. The GUI groups
these under **Sprite geometry**, **Appearance**, and **Layout & timing**; the values live
in `framemill/settings.py` (`RenderSettings`) and `framemill/export.py` (`ExportConfig`).

**Reset to defaults** in the export dialog returns the render and export settings to the
values in this table (export goes back to PNG RGBA). It keeps the loaded model and the
Blender path, and asks for confirmation first.

## Sprite geometry

| Setting | Default | Notes |
| --- | --- | --- |
| `angles` | `8` | Directions rendered: 1, 4, 8, or 16. |
| `frames` | `8` | Output frames per direction (1 to 64). Changes sampling density, not clip duration. |
| `frame_width` | `96` | Sprite cell width in pixels. |
| `frame_height` | `128` | Sprite cell height in pixels. |
| `render_width` | `1080` | Blender render width before downscale. Matches the 3:4 cell so no rendered pixels are cropped away. |
| `render_height` | `1440` | Blender render height before downscale. |

## Direction and layout

| Setting | Default | Notes |
| --- | --- | --- |
| `start_direction` | `S` | Which direction is the first cell. |
| `rotation` | `ccw` | `cw` or `ccw`. Clockwise from North is N, NE, E, SE, S, SW, W, NW. |
| `layout_axis` | `rows` | `rows` = directions down, frames across; `cols` = transposed. |

See [Orientation](orientation.md) for the full direction model.

## Animation and timing

| Setting | Default | Notes |
| --- | --- | --- |
| `loop_mode` | `loop` | `loop` excludes the final endpoint and wraps phase; `oneshot` includes both endpoints. |
| `phase_offset` | `0.0` | 0 to 1, shifts which pose is frame 0. Loop only. |
| `reverse` | `false` | Play the cycle backwards. |
| `anim_start_override` | none | Trim the detected source start frame. |
| `anim_end_override` | none | Trim the detected source end frame. |
| `idle_frame_index` | none | Advanced first-frame replacement slot. |
| `loop_end` | `auto` | Loop only. What the last frame of the source range is. `duplicate`: a repeat of the first pose, so one cycle is `end - start` frames (how Mixamo and most tools export a loop). `unique`: the last new pose, so one cycle is `end - start + 1` frames; sampling it as a duplicate would skip a frame of motion at the wrap. `auto` compares the two poses at render time and picks; the choice is recorded in the sidecar. |
| `remove_root_motion` | `false` | Keep a travelling clip in the cell. The camera and light follow the straight line the root travels over one cycle, at constant speed, from the root's position at the range start. They do not follow the limbs, so a swinging arm or leg cannot push the character sideways, and the floor line is the lowest point of the whole clip, so a lifted toe cannot bob it. Fit sizing holds every frame around that line. The root is the armature's hips/pelvis bone (or its first parentless bone); a model without a skeleton uses the middle of its bounds at the range ends. The render reports the travel and the stride in pixels. Leave off when the source is already in-place (for example Mixamo In Place). |

## Source facing

| Setting | Default | Notes |
| --- | --- | --- |
| `source_yaw` | `0.0` | Degrees around world Z after import. Rotates the source and its animation, independent of sheet order and preview facing. |

## Framing and anchor

| Setting | Default | Notes |
| --- | --- | --- |
| `framing_mode` | `fit` | `fit` fills each clip to the cell from its own bounds (minimal auto margins); `fixed` uses a world-unit scale and origin. Fit maximizes per clip; use `fixed` for pixel-identical sizing across clips. |
| `fit_basis` | `contain` | Fit mode only. `contain` (default) uses the larger of height and width so a pose is not cropped; `height` scales to character height; `width` scales to the wider of X and Y. |
| `ortho_scale_mult` | `1.0` | Extra margin beyond the automatic fill. `1.0` fills the cell; raise for more breathing room (the model looks smaller). |
| `framing_scale` | `2.0` | World-unit orthographic scale in fixed mode. |
| `framing_origin_x/y/z` | `0.0` | World-unit look-at point, fixed mode only. With `remove_root_motion` on, this is where the camera aims at the start of the cycle. |
| `anchor` | `feet` | `feet` keeps the lowest point at a consistent cell position (best when the engine places actors by their feet); `center` uses the bounds centre. Fit mode only; fixed mode uses the origin. |
| `output_offset_x/y` | `0` | Finished-cell pixels. +X right, +Y down. |

**Lock framing** (Camera section) copies the scale and look-at point of the last rendered
sheet into `framing_mode = fixed`, `framing_scale` and `framing_origin_x/y/z`. Render the
walk, lock, then load the idle or stairs clip: it renders at the same size, with the same
floor line and the same pivot. Before any sheet has been rendered the button copies the
current preview instead. The CLI equivalent is `--lock-framing walk_sheet.json`.

Use fixed world scale plus a shared origin and offsets so related sheets (walk, idle,
attack) line up. Fit mode maximizes each clip on its own and can shift between poses.

## Camera, light, and colour

| Setting | Default | Notes |
| --- | --- | --- |
| `camera_pitch` | `90.0` | 90 is level; smaller looks down from above. |
| `camera_distance` | `2.52` | Places the camera and the light. Not a zoom control. |
| `light_energy` | `1000.0` | Key light power. |
| `light_color` | `#FFFFFF` | Key light colour. |
| `shadow_soft_size` | `0.1` | Light softness. |
| `ambient_color` | `#FFFFFF` | Ambient/world colour. |
| `ambient_strength` | `1.0` | Ambient contribution. |
| `view_transform` | `Standard` | `Standard`, `AgX`, or `Filmic`. |
| `look` | `None` | Colour-management look. |
| `exposure` | `0.0` | Exposure stops. |
| `gamma` | `1.0` | Gamma. |
| `specular_ior` | `0.5` | Specular IOR for materials. |

## Render engine

| Setting | Default | Notes |
| --- | --- | --- |
| `engine` | `BLENDER_EEVEE` | Blender render engine. |
| `samples` | `64` | Render samples. |

## Export (`ExportConfig`)

Applied in the **Export sprite sheet** dialog. Re-exporting reuses the composed sheet
without rendering again.

| Setting | Default | Notes |
| --- | --- | --- |
| `format` | `png` | `png`, `tga`, or `bmp`. |
| `depth` | `32` | `32`, `24`, or `8` bit. |
| `background` | `transparent` | `transparent`, `magic_pink`, or `solid`. |
| `solid_color` | `#000000` | Background colour when `solid`. |
| `alpha_mode` | `soft` | `soft` keeps anti-aliased edges; `hard` thresholds them. |
| `alpha_cutoff` | `128` | Threshold for `hard` alpha. |
| `dilate` | `0` | Edge-bleed iterations in pixels. Extends hidden RGB, not the silhouette. |
| `dither` | `none` | `none`, `ordered`, or `floyd`. For reduced-colour output. |
| `palette_source` | `auto` | `auto` builds an adaptive palette from the sheet; `file` loads a master palette; `fixed` uses colours you enter. |
| `palette_path` | none | Master palette file when `palette_source` is `file`. Accepts an indexed BMP, PNG, or GIF, or a `.pal`, `.gpl`, or `.hex` file. |
| `palette_colors` | `256` | Colours for the adaptive (`auto`) palette. |
| `fixed_palette` | none | Ordered colour list when `palette_source` is `fixed`. The first colour is index 0. |
| `write_metadata` | `false` | Write a JSON sidecar next to the image. |

The `file` and `fixed` palettes keep their colour order exactly and are never reordered
or prepended, so an 8-bit sheet can share a scene's global palette (for example the
game's `BG_00.BMP`). For indexed output the transparent key (magic pink) must be present
in the palette, usually at index 0; if it is missing the export stops with a clear error.
Adaptive palettes place the key at index 0 automatically. See
[Export and palettes](export-and-palettes.md) for the palette modes and how to build and
share a master palette.

Built-in export presets: PNG RGBA (modern), PNG engine atlas (dilated), TGA magic-pink
(legacy 2D), and BMP 8-bit indexed (DOS). See [Recipes & metadata](recipes-and-metadata.md)
for the sidecar contents.
