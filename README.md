# Sprite Tools — Blender Plugin

A Blender plugin for exporting and previewing pre-rendered sprite sheets, designed for retro/90s-style RPGs and games that use pre-rendered 3D sprites.

---

## Features

- **Sprite Sheet Exporter** — renders your 3D model from multiple directions and assembles the frames into a single transparent PNG sprite sheet
- **Sprite Sheet Viewer** — loads any sprite sheet and previews it as a live animation directly inside Blender's Image Editor
- **GIF Export** — export any direction (or all directions) as animated GIFs using Pillow, with a one-click install button
- **In-Blender Playback** — frame-accurate animation preview using pre-baked image buffers, with live direction switching during playback

---

## Requirements

| Requirement | Notes |
|---|---|
| Blender 3.0 or later | Tested up to Blender 5.1 |
| Cycles or EEVEE render engine | Workbench does not support transparent film |
| NumPy | Ships with Blender — no install needed |
| Pillow | Optional — only required for GIF export. One-click install provided in the plugin UI |

---

## Installation

1. Download `sprite_tools.py`
2. In Blender, go to **Edit → Preferences → Add-ons → Install…**
3. Select `sprite_tools.py`
4. Enable the checkbox next to **Sprite Tools**

The plugin adds two panels:
- **Sprite Sheet Exporter** — in the 3D Viewport N-panel under **Sprite Tools**
- **Sprite Sheet Viewer** — in the Image Editor N-panel under **Sprite Tools**

---

## Exporter

### Setup

Open the **3D Viewport**, press **N** to open the sidebar, and select the **Sprite Tools** tab.

Before exporting, make sure your scene is prepared:

- Your **model faces East (+X axis)** — the exporter rotates the model around Z to produce each direction, using East as the starting orientation
- Your **camera is aimed at the model** and framed the way you want the sprite to appear
- Your **render engine is set to Cycles or EEVEE** — the exporter forces transparent film during rendering and restores your settings afterward

### Settings

| Setting | Description |
|---|---|
| **Target Object** | The object that will be rotated between direction rows. Usually your character mesh or armature root |
| **Sprite Frame Count** | Number of columns in the output sheet — how many frames the animation has |
| **Start / End Frame** | The Blender timeline range to sample from. Frames are distributed evenly across this range |
| **Sprite Width / Height** | Pixel dimensions of a single sprite cell |
| **N/S/E/W** | Enables 4-direction export at 90° steps |
| **NE/SE/SW/NW** | Enables 8-direction export at 45° steps. Supersedes the cardinals option |
| **Output Directory** | Where the PNG file will be saved |
| **File Name** | Output filename without extension |

### Direction layout

| Selection | Row order (top → bottom) | Step |
|---|---|---|
| Neither | Single row (current facing) | — |
| N/S/E/W | E → S → W → N | 90° |
| NE/SE/SW/NW | E → SE → S → SW → W → NW → N → NE | 45° |

### Output

- A single **transparent PNG** sprite sheet
- Sheet dimensions are shown as a preview in the panel before you export
- Transparency is guaranteed — the exporter forces `film_transparent = True` and `color_mode = RGBA` during rendering, then fully restores your original settings

### After export

The viewer is automatically populated with the exported sheet and loads it immediately — no manual steps required.

---

## Viewer

### Setup

The viewer lives in the **Image Editor**. To access it:

1. Split your workspace and set one area to **Image Editor**
2. Press **N** inside the Image Editor to open its sidebar
3. Select the **Sprite Tools** tab

For the best workflow, keep the **3D Viewport on the left** and the **Image Editor on the right** so you can export and preview without switching workspaces.

### Loading a sheet

Either load a sheet manually or export one — it will auto-load after export.

| Setting | Description |
|---|---|
| **Sprite Sheet** | Path to the PNG file |
| **Cols** | Number of animation frames per row |
| **Rows** | Number of direction rows (1, 4, or 8) |
| **Auto-Detect Rows** | Inspects the image dimensions and guesses the row count based on sprite aspect ratio |

### Direction selection

Once a sheet is loaded, the **Direction** section shows all available directions as clickable buttons. The active direction is highlighted.

- Click any direction button to switch to it directly
- Use the **◀ ▶** arrows to step one direction at a time
- Switching direction works **during playback** — the buffer will rebake automatically on the next tick without stopping

### Preview playback

| Control | Description |
|---|---|
| **Preview FPS** | Playback speed slider |
| **⏮ / ⏭** | Step one frame backward or forward (only active when stopped) |
| **Play** | Bakes all frames for the current direction into Blender image buffers and starts playback |
| **Stop** | Stops playback and restores the static frame view |

Playback works by pre-baking each frame of the current direction as an individual Blender image, then swapping image references in the editor each tick. This approach is accurate and does not drift, as timing is driven by `time.monotonic()` rather than the timer interval.

---

## GIF Export

GIF export requires **Pillow**. If it is not installed, an **Install Pillow** button will appear in the viewer panel.

### Installing Pillow

Click **Install Pillow** in the GIF Export section of the viewer panel. The plugin will:

1. Bootstrap `pip` inside Blender's Python environment
2. Install Pillow into your user site-packages directory (no admin rights required)
3. Verify the install and report the result in the status bar

If Blender reports that Pillow was installed but is still not importable, restart Blender once.

### GIF settings

| Setting | Description |
|---|---|
| **GIF FPS** | Frames per second for the exported GIF |
| **GIF Scale** | Pixel scale multiplier — e.g. `4` produces sprites 4× larger. Uses nearest-neighbour scaling to keep pixel art crisp |
| **Loop GIF** | Loop forever when enabled, play once when disabled |

### Export options

| Button | Output |
|---|---|
| **Save GIF (direction)** | One GIF for the currently selected direction |
| **Save N Separate GIFs** | One GIF per direction row, named `sheet_E.gif`, `sheet_SE.gif`, etc. Only shown for multi-row sheets |
| **Save All Directions (single GIF)** | One GIF containing all directions played in sequence |

GIFs are saved to the same directory as the loaded sprite sheet PNG.

---

## Workflow Example

1. Set up your model and camera in the **3D Viewport** — model facing East (+X), camera aimed and framed
2. Open the **Sprite Tools** tab in the 3D Viewport N-panel
3. Set your **Target Object**, frame range, sprite dimensions, and direction options
4. Click **Export Sprite Sheet** — the sheet renders and the viewer auto-loads the result
5. Switch to the **Image Editor** and open its **Sprite Tools** tab
6. Hit **Play** to preview the animation
7. Click direction buttons to check each facing angle
8. If it all looks good, use **Export GIF** to save a shareable preview

---

## Notes and Caveats

- **Transparent background** requires no solid geometry or background planes behind the model. The world shader is overridden by `film_transparent`, but actual scene objects will still render.
- **Model orientation** — the exporter adds rotation on top of whatever Z rotation the model has when you click Export. Ensure the model is visually facing East at that moment.
- **Workbench renderer** does not support transparent backgrounds. Use Cycles or EEVEE.
- **GIF transparency** — GIF's palette format limits transparency to 1-bit (on/off). Semi-transparent pixels will be treated as fully transparent or fully opaque. For accurate alpha previews, use the in-Blender playback.
- The exporter saves and fully restores all modified scene properties (resolution, render filepath, film transparency, color mode, object rotation, current frame) even if an error occurs mid-export.