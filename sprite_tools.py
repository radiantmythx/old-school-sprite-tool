bl_info = {
    "name": "Old School Sprite Tools",
    "author": "",
    "version": (1, 0, 0),
    "blender": (3, 0, 0),
    "location": "View3D > Sidebar > Sprite Tools  |  Image Editor > Sidebar > Sprite Tools",
    "description": "Export pre-rendered sprite sheets and preview them as animations",
    "category": "Render",
}

import bpy
import os
import sys
import math
import time
import subprocess
import numpy as np
from bpy.props import (
    StringProperty, IntProperty, FloatProperty,
    BoolProperty, PointerProperty
)
from bpy.types import Panel, Operator, PropertyGroup


# ===========================================================================
# Shared constants
# ===========================================================================

PREVIEW_IMAGE_NAME = "_SpriteViewerPreview"
SOURCE_IMAGE_NAME  = "_SpriteViewerSource"
FRAME_IMAGE_PREFIX = "_SpriteFrame_"

CARDINALS = [
    ("E",    0.0),
    ("S",  -90.0),
    ("W",  180.0),
    ("N",   90.0),
]

ALL_8 = [
    ("E",    0.0),
    ("SE",  -45.0),
    ("S",   -90.0),
    ("SW", -135.0),
    ("W",   180.0),
    ("NW",  135.0),
    ("N",    90.0),
    ("NE",   45.0),
]

DIRECTION_MAPS = {
    1: ["Current"],
    4: ["E", "S", "W", "N"],
    8: ["E", "SE", "S", "SW", "W", "NW", "N", "NE"],
}

TIMER_TICK = 1.0 / 120.0

# Module-level list of pre-baked bpy.types.Image objects for current direction
_preview_frames: list = []


# ===========================================================================
# Pillow check
# ===========================================================================

def pillow_available() -> bool:
    try:
        from PIL import Image
        return True
    except ImportError:
        return False


# ===========================================================================
# Shared helpers
# ===========================================================================

def get_direction_name(num_rows: int, row_index: int) -> str:
    if num_rows in DIRECTION_MAPS:
        names = DIRECTION_MAPS[num_rows]
        if 0 <= row_index < len(names):
            return names[row_index]
    return f"Row {row_index + 1}"


def get_sheet_pixels_topdown(iw: int, ih: int) -> np.ndarray:
    src = bpy.data.images.get(SOURCE_IMAGE_NAME)
    if src is None:
        raise RuntimeError("Source sheet not loaded.")
    px = np.array(src.pixels[:], dtype=np.float32).reshape((ih, iw, 4))
    return np.flipud(px)


def clear_baked_frames() -> None:
    global _preview_frames
    for img in _preview_frames:
        if img and img.name in bpy.data.images:
            bpy.data.images.remove(img)
    _preview_frames = []


def bake_frames_for_direction(props, direction_row: int) -> list:
    """
    Pre-extract every column cell for *direction_row* into individual
    Blender Images. Swapping image references in the modal is ~100x cheaper
    than writing pixel arrays each tick.
    """
    src = bpy.data.images.get(SOURCE_IMAGE_NAME)
    if src is None:
        return []

    iw, ih = src.size
    sw = props.viewer_sprite_width
    sh = props.viewer_sprite_height

    sheet  = get_sheet_pixels_topdown(iw, ih)
    frames = []

    for col in range(props.viewer_num_columns):
        y0     = direction_row * sh
        x0     = col * sw
        sprite = sheet[y0:y0 + sh, x0:x0 + sw, :].copy()

        img = bpy.data.images.new(
            name=f"{FRAME_IMAGE_PREFIX}{col:04d}",
            width=sw, height=sh,
            alpha=True, float_buffer=False,
        )
        img.pixels = np.flipud(sprite).flatten().tolist()
        frames.append(img)

    return frames


def push_frame_to_editors(context, img) -> None:
    for area in context.screen.areas:
        if area.type == 'IMAGE_EDITOR':
            area.spaces.active.image = img
            area.tag_redraw()


def show_static_frame(props, frame_idx: int) -> None:
    src     = bpy.data.images.get(SOURCE_IMAGE_NAME)
    preview = bpy.data.images.get(PREVIEW_IMAGE_NAME)
    if src is None or preview is None:
        return

    sw, sh = props.viewer_sprite_width, props.viewer_sprite_height
    iw, ih = src.size

    row   = max(0, min(props.direction_index, props.viewer_num_rows - 1))
    col   = max(0, min(frame_idx, props.viewer_num_columns - 1))
    y_bot = ih - (row + 1) * sh
    y_top = ih - row * sh
    x_l   = col * sw
    x_r   = (col + 1) * sw

    all_px = np.array(src.pixels[:], dtype=np.float32).reshape((ih, iw, 4))
    preview.pixels = all_px[y_bot:y_top, x_l:x_r, :].flatten().tolist()
    preview.update()


def tag_image_editors(context) -> None:
    for area in context.screen.areas:
        if area.type == 'IMAGE_EDITOR':
            area.tag_redraw()


def pin_image_to_editors(context, img) -> None:
    for area in context.screen.areas:
        if area.type == 'IMAGE_EDITOR':
            space = area.spaces.active
            space.image = img
            space.use_image_pin = True


def save_sheet_png(sheet: np.ndarray, out_path: str,
                   width: int, height: int) -> None:
    img = bpy.data.images.new(
        name="_SpriteSheetTmp",
        width=width, height=height,
        alpha=True, float_buffer=False,
    )
    img.pixels = np.flipud(sheet).flatten().tolist()
    img.filepath_raw = out_path

    scene      = bpy.context.scene
    orig_fmt   = scene.render.image_settings.file_format
    orig_mode  = scene.render.image_settings.color_mode
    orig_depth = scene.render.image_settings.color_depth

    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode  = 'RGBA'
    scene.render.image_settings.color_depth = '8'

    img.save_render(out_path, scene=scene)

    scene.render.image_settings.file_format = orig_fmt
    scene.render.image_settings.color_mode  = orig_mode
    scene.render.image_settings.color_depth = orig_depth

    bpy.data.images.remove(img)


# ===========================================================================
# Property update callbacks
# ===========================================================================

def _on_direction_change(self, context):
    """
    Called whenever direction_index changes — including while playing.
    If playing, set the rebake flag so the modal picks it up on the next
    tick and refreshes the baked frame buffer without stopping playback.
    If stopped, just refresh the static preview.
    """
    if not self.sheet_loaded:
        return

    if self.is_playing:
        self.needs_rebake = True
    else:
        show_static_frame(self, self.current_frame)
        tag_image_editors(context)


# ===========================================================================
# Properties
# ===========================================================================

class SpriteToolsProperties(PropertyGroup):

    # -----------------------------------------------------------------------
    # Exporter
    # -----------------------------------------------------------------------
    target_object: PointerProperty(
        name="Target Object",
        type=bpy.types.Object,
        description="The object that will be rotated to produce each directional row",
    )
    num_frames:    IntProperty(name="Sprite Frame Count", default=8,  min=1, max=512)
    frame_start:   IntProperty(name="Blender Start Frame", default=1, min=0)
    frame_end:     IntProperty(name="Blender End Frame",   default=8, min=0)
    sprite_width:  IntProperty(name="Sprite Width (px)",   default=64, min=1)
    sprite_height: IntProperty(name="Sprite Height (px)",  default=64, min=1)

    use_cardinals: BoolProperty(
        name="N / S / E / W",
        description="Include the four cardinal directions (E -> S -> W -> N, 90 deg steps)",
        default=False,
    )
    use_diagonals: BoolProperty(
        name="NE / SE / SW / NW",
        description="Include all eight directions at 45 deg steps. Supersedes cardinals.",
        default=False,
    )
    output_dir:      StringProperty(name="Output Directory", subtype='DIR_PATH', default="//")
    output_filename: StringProperty(name="File Name", default="sprite_sheet")

    # -----------------------------------------------------------------------
    # Viewer
    # -----------------------------------------------------------------------
    viewer_filepath:    StringProperty(name="Sprite Sheet", subtype='FILE_PATH', default="")
    viewer_num_columns: IntProperty(name="Columns", default=8, min=1, max=512)
    viewer_num_rows:    IntProperty(name="Rows",    default=1, min=1, max=8)

    direction_index: IntProperty(
        name="Direction",
        default=0, min=0,
        update=_on_direction_change,
    )
    preview_fps: FloatProperty(
        name="Preview FPS",
        description="Playback speed for the in-Blender animation preview",
        default=8.0, min=0.5, max=60.0,
    )
    gif_fps:   FloatProperty(name="GIF FPS",   default=8.0, min=0.5, max=60.0)
    gif_scale: IntProperty(name="GIF Scale",   default=4,   min=1,   max=16)
    gif_loop:  BoolProperty(name="Loop GIF",   default=True)

    # Internal state
    is_playing:           BoolProperty(default=False)
    needs_rebake:         BoolProperty(default=False)   # signals modal to rebake mid-play
    current_frame:        IntProperty(default=0, min=0)
    sheet_loaded:         BoolProperty(default=False)
    viewer_sprite_width:  IntProperty(default=64, min=1)
    viewer_sprite_height: IntProperty(default=64, min=1)


# ===========================================================================
# Pillow install
# ===========================================================================

class SPRITEVIEW_OT_install_pillow(Operator):
    bl_idname      = "spriteview.install_pillow"
    bl_label       = "Install Pillow"
    bl_description = "Install the Pillow image library into Blender's Python (required for GIF export)"

    def execute(self, context):
        import importlib
        import site

        try:
            import ensurepip
            ensurepip.bootstrap(user=True)
        except Exception as e:
            self.report({'WARNING'}, f"ensurepip warning (may be fine): {e}")

        target = site.getusersitepackages()
        os.makedirs(target, exist_ok=True)
        self.report({'INFO'}, f"Installing Pillow into: {target}")

        try:
            result = subprocess.run(
                [sys.executable, "-m", "pip", "install",
                 "--upgrade", "--target", target, "Pillow"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            if result.returncode != 0:
                self.report({'ERROR'}, f"pip error:\n{result.stderr[-500:]}")
                return {'CANCELLED'}
        except Exception as e:
            self.report({'ERROR'}, f"Failed to run pip: {e}")
            return {'CANCELLED'}

        importlib.invalidate_caches()
        if target not in sys.path:
            sys.path.insert(0, target)

        try:
            from PIL import Image  # noqa: F401
            self.report({'INFO'}, "Pillow installed and verified. GIF export is ready!")
        except ImportError:
            self.report({'WARNING'},
                "Pillow installed but still not importable — please restart Blender once.")

        return {'FINISHED'}


# ===========================================================================
# Exporter
# ===========================================================================

class SPRITE_OT_export(Operator):
    bl_idname      = "sprite.export_sheet"
    bl_label       = "Export Sprite Sheet"
    bl_description = "Render every frame/direction and save a transparent PNG sprite sheet"

    @staticmethod
    def _sample_frames(frame_start, frame_end, num_frames):
        if num_frames == 1:
            return [frame_start]
        step = (frame_end - frame_start) / (num_frames - 1)
        return [int(round(frame_start + i * step)) for i in range(num_frames)]

    @staticmethod
    def _read_render_pixels(width, height, filepath):
        img = bpy.data.images.load(filepath, check_existing=False)
        try:
            img.pixels
            px = np.array(img.pixels[:], dtype=np.float32).reshape((height, width, 4))
            return np.flipud(px)
        finally:
            bpy.data.images.remove(img)

    def execute(self, context):
        props = context.scene.sprite_tools_props
        obj   = props.target_object

        if obj is None:
            self.report({'ERROR'}, "No target object selected.")
            return {'CANCELLED'}
        if props.frame_end < props.frame_start:
            self.report({'ERROR'}, "Blender End Frame must be >= Start Frame.")
            return {'CANCELLED'}

        if props.use_diagonals:
            directions = ALL_8
        elif props.use_cardinals:
            directions = CARDINALS
        else:
            directions = [("Current", 0.0)]

        num_rows = len(directions)
        num_cols = props.num_frames
        sw, sh   = props.sprite_width, props.sprite_height

        blender_frames = self._sample_frames(props.frame_start, props.frame_end, num_cols)
        sheet = np.zeros((sh * num_rows, sw * num_cols, 4), dtype=np.float32)

        scene        = context.scene
        orig_rot     = obj.rotation_euler.copy()
        orig_frame   = scene.frame_current
        orig_res_x   = scene.render.resolution_x
        orig_res_y   = scene.render.resolution_y
        orig_res_pct = scene.render.resolution_percentage
        orig_fp      = scene.render.filepath
        orig_fmt     = scene.render.image_settings.file_format
        orig_mode    = scene.render.image_settings.color_mode
        orig_depth   = scene.render.image_settings.color_depth
        orig_transp  = scene.render.film_transparent

        tmp_dir  = bpy.path.abspath("//")
        tmp_path = os.path.join(tmp_dir, "_sprite_tmp_frame.png")

        scene.render.resolution_x               = sw
        scene.render.resolution_y               = sh
        scene.render.resolution_percentage      = 100
        scene.render.film_transparent           = True
        scene.render.image_settings.file_format = 'PNG'
        scene.render.image_settings.color_mode  = 'RGBA'
        scene.render.image_settings.color_depth = '8'
        scene.render.filepath                   = tmp_path

        total   = num_rows * num_cols
        current = 0

        try:
            for row_idx, (dir_name, z_deg) in enumerate(directions):
                obj.rotation_euler.z = orig_rot.z + math.radians(z_deg)
                context.view_layer.update()

                for col_idx, bl_frame in enumerate(blender_frames):
                    scene.frame_set(bl_frame)
                    bpy.ops.render.render(write_still=True)

                    current += 1
                    self.report({'INFO'},
                        f"Rendering {current}/{total}  [{dir_name}  frame {bl_frame}]")

                    if not os.path.exists(tmp_path):
                        raise RuntimeError(
                            f"Render did not produce a file at: {tmp_path}\n"
                            "Check that your output directory is writable."
                        )

                    sprite = self._read_render_pixels(sw, sh, tmp_path)
                    r0 = row_idx * sh
                    c0 = col_idx * sw
                    sheet[r0:r0 + sh, c0:c0 + sw] = sprite

        except RuntimeError as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}

        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            obj.rotation_euler                      = orig_rot
            scene.frame_set(orig_frame)
            scene.render.resolution_x               = orig_res_x
            scene.render.resolution_y               = orig_res_y
            scene.render.resolution_percentage      = orig_res_pct
            scene.render.filepath                   = orig_fp
            scene.render.image_settings.file_format = orig_fmt
            scene.render.image_settings.color_mode  = orig_mode
            scene.render.image_settings.color_depth = orig_depth
            scene.render.film_transparent           = orig_transp
            context.view_layer.update()

        fname = props.output_filename
        if not fname.lower().endswith(".png"):
            fname += ".png"

        out_dir  = bpy.path.abspath(props.output_dir)
        os.makedirs(out_dir, exist_ok=True)
        out_path = os.path.join(out_dir, fname)

        save_sheet_png(sheet, out_path, sw * num_cols, sh * num_rows)
        self.report({'INFO'}, f"Sprite sheet saved -> {out_path}")

        props.viewer_filepath    = out_path
        props.viewer_num_columns = num_cols
        props.viewer_num_rows    = num_rows
        bpy.ops.spriteview.load('INVOKE_DEFAULT')

        return {'FINISHED'}


# ===========================================================================
# Viewer operators
# ===========================================================================

class SPRITEVIEW_OT_load(Operator):
    bl_idname      = "spriteview.load"
    bl_label       = "Load Sheet"
    bl_description = "Load the sprite sheet PNG and prepare the preview"

    def execute(self, context):
        props    = context.scene.sprite_tools_props
        filepath = bpy.path.abspath(props.viewer_filepath)

        if not os.path.exists(filepath):
            self.report({'ERROR'}, f"File not found: {filepath}")
            return {'CANCELLED'}

        props.is_playing  = False
        props.needs_rebake = False
        clear_baked_frames()

        old_src = bpy.data.images.get(SOURCE_IMAGE_NAME)
        if old_src:
            bpy.data.images.remove(old_src)
        src      = bpy.data.images.load(filepath, check_existing=False)
        src.name = SOURCE_IMAGE_NAME

        iw, ih = src.size
        sw = iw // props.viewer_num_columns
        sh = ih // props.viewer_num_rows

        if sw < 1 or sh < 1:
            self.report({'ERROR'}, "Computed sprite size is invalid — check column/row counts.")
            return {'CANCELLED'}

        props.viewer_sprite_width  = sw
        props.viewer_sprite_height = sh

        old_prev = bpy.data.images.get(PREVIEW_IMAGE_NAME)
        if old_prev:
            bpy.data.images.remove(old_prev)
        preview = bpy.data.images.new(
            name=PREVIEW_IMAGE_NAME,
            width=sw, height=sh,
            alpha=True, float_buffer=False,
        )

        props.sheet_loaded    = True
        props.current_frame   = 0
        props.direction_index = 0

        show_static_frame(props, 0)
        pin_image_to_editors(context, preview)
        tag_image_editors(context)

        dir_label = (
            " / ".join(DIRECTION_MAPS[props.viewer_num_rows])
            if props.viewer_num_rows in DIRECTION_MAPS
            else f"{props.viewer_num_rows} rows (custom)"
        )
        self.report({'INFO'},
            f"Loaded {iw}x{ih} px  —  {props.viewer_num_columns} frames x "
            f"{props.viewer_num_rows} rows  ({sw}x{sh} px/sprite)  —  "
            f"directions: {dir_label}"
        )
        return {'FINISHED'}


class SPRITEVIEW_OT_set_direction(Operator):
    """Directly select a direction row by index (used by clickable direction buttons)."""
    bl_idname      = "spriteview.set_direction"
    bl_label       = "Set Direction"
    bl_description = "Switch to this direction"

    index: IntProperty(default=0)

    def execute(self, context):
        props = context.scene.sprite_tools_props
        # Clamp and assign — the update callback on direction_index handles
        # both the static-preview refresh and the mid-playback rebake flag
        props.direction_index = max(0, min(self.index, props.viewer_num_rows - 1))
        return {'FINISHED'}


class SPRITEVIEW_OT_step_direction(Operator):
    bl_idname      = "spriteview.step_direction"
    bl_label       = "Step Direction"
    bl_description = "Switch to the previous or next direction row"

    direction: IntProperty(default=1)

    def execute(self, context):
        props   = context.scene.sprite_tools_props
        new_idx = props.direction_index + self.direction
        props.direction_index = max(0, min(new_idx, props.viewer_num_rows - 1))
        return {'FINISHED'}


class SPRITEVIEW_OT_play(Operator):
    bl_idname      = "spriteview.play"
    bl_label       = "Play"
    bl_description = "Bake frames for the current direction and play in the Image Editor"

    _timer     = None
    _last_time = 0.0

    def modal(self, context, event):
        global _preview_frames
        props = context.scene.sprite_tools_props

        if not props.is_playing:
            self.cancel(context)
            return {'CANCELLED'}

        if event.type == 'TIMER':
            # Direction changed while playing — rebake the new direction's frames
            if props.needs_rebake:
                props.needs_rebake = False
                clear_baked_frames()
                _preview_frames = bake_frames_for_direction(props, props.direction_index)
                props.current_frame = 0
                self._last_time = time.monotonic()
                if _preview_frames:
                    push_frame_to_editors(context, _preview_frames[0])

            elif _preview_frames:
                now = time.monotonic()
                if (now - self._last_time) >= (1.0 / props.preview_fps):
                    self._last_time = now
                    props.current_frame = (props.current_frame + 1) % len(_preview_frames)
                    push_frame_to_editors(context, _preview_frames[props.current_frame])

        return {'PASS_THROUGH'}

    def execute(self, context):
        global _preview_frames
        props = context.scene.sprite_tools_props

        if not props.sheet_loaded:
            self.report({'ERROR'}, "No sprite sheet loaded.")
            return {'CANCELLED'}

        clear_baked_frames()
        _preview_frames = bake_frames_for_direction(props, props.direction_index)

        if not _preview_frames:
            self.report({'ERROR'}, "Failed to bake preview frames.")
            return {'CANCELLED'}

        props.is_playing    = True
        props.needs_rebake  = False
        props.current_frame = 0
        self._last_time     = time.monotonic()

        self._timer = context.window_manager.event_timer_add(
            TIMER_TICK, window=context.window
        )
        context.window_manager.modal_handler_add(self)
        push_frame_to_editors(context, _preview_frames[0])
        return {'RUNNING_MODAL'}

    def cancel(self, context):
        if self._timer:
            context.window_manager.event_timer_remove(self._timer)
            self._timer = None
        props = context.scene.sprite_tools_props
        props.is_playing   = False
        props.needs_rebake = False

        preview = bpy.data.images.get(PREVIEW_IMAGE_NAME)
        if preview:
            pin_image_to_editors(context, preview)
            show_static_frame(props, props.current_frame)
            tag_image_editors(context)


class SPRITEVIEW_OT_stop(Operator):
    bl_idname      = "spriteview.stop"
    bl_label       = "Stop"
    bl_description = "Stop the animation preview"

    def execute(self, context):
        context.scene.sprite_tools_props.is_playing = False
        return {'FINISHED'}


class SPRITEVIEW_OT_step_frame(Operator):
    bl_idname      = "spriteview.step_frame"
    bl_label       = "Step Frame"
    bl_description = "Step one frame forward or backward"

    direction: IntProperty(default=1)

    def execute(self, context):
        props = context.scene.sprite_tools_props
        if not props.sheet_loaded:
            return {'CANCELLED'}
        props.current_frame = (
            (props.current_frame + self.direction) % props.viewer_num_columns
        )
        show_static_frame(props, props.current_frame)
        tag_image_editors(context)
        return {'FINISHED'}


class SPRITEVIEW_OT_auto_detect(Operator):
    bl_idname      = "spriteview.auto_detect"
    bl_label       = "Auto-Detect Rows"
    bl_description = "Guess the number of direction rows from the image aspect ratio"

    def execute(self, context):
        props    = context.scene.sprite_tools_props
        filepath = bpy.path.abspath(props.viewer_filepath)

        if not os.path.exists(filepath):
            self.report({'ERROR'}, f"File not found: {filepath}")
            return {'CANCELLED'}

        tmp = bpy.data.images.load(filepath, check_existing=False)
        iw, ih = tmp.size
        bpy.data.images.remove(tmp)

        if iw < 1 or ih < 1:
            self.report({'ERROR'}, "Could not read image dimensions.")
            return {'CANCELLED'}

        sw_guess   = iw / props.viewer_num_columns
        best_rows  = 1
        best_delta = float('inf')

        for candidate in (1, 4, 8):
            delta = abs(sw_guess - ih / candidate)
            if delta < best_delta:
                best_delta = delta
                best_rows  = candidate

        props.viewer_num_rows = best_rows
        dir_label = " / ".join(DIRECTION_MAPS.get(best_rows, [f"{best_rows} rows"]))
        self.report({'INFO'},
            f"Detected {best_rows} row(s) — {dir_label}  "
            f"(sprite ~{int(sw_guess)}x{int(ih / best_rows)} px)"
        )
        return {'FINISHED'}


class SPRITEVIEW_OT_export_gif(Operator):
    bl_idname      = "spriteview.export_gif"
    bl_label       = "Export GIF"
    bl_description = "Save an animated GIF to disk"

    # 0 = current direction only, -1 = all directions separate files,
    # -2 = all directions in one combined file
    mode: IntProperty(default=0)

    def execute(self, context):
        if not pillow_available():
            self.report({'ERROR'}, "Pillow is not installed. Use the 'Install Pillow' button.")
            return {'CANCELLED'}

        from PIL import Image

        props = context.scene.sprite_tools_props
        if not props.sheet_loaded:
            self.report({'ERROR'}, "No sprite sheet loaded.")
            return {'CANCELLED'}

        src = bpy.data.images.get(SOURCE_IMAGE_NAME)
        if src is None:
            self.report({'ERROR'}, "Source image missing — please reload the sheet.")
            return {'CANCELLED'}

        iw, ih  = src.size
        sw      = props.viewer_sprite_width
        sh      = props.viewer_sprite_height
        dur_ms  = max(1, int(1000.0 / props.gif_fps))
        scale   = props.gif_scale
        loop    = 0 if props.gif_loop else 1

        # Full sheet as top-down uint8 RGBA
        sheet_u8 = np.clip(
            np.flipud(
                np.array(src.pixels[:], dtype=np.float32).reshape((ih, iw, 4))
            ) * 255.0, 0, 255
        ).astype(np.uint8)

        base_path = bpy.path.abspath(props.viewer_filepath)
        base_dir  = os.path.dirname(base_path)
        base_name = os.path.splitext(os.path.basename(base_path))[0]

        def cell_to_pil(row, col):
            cell = sheet_u8[row * sh:(row + 1) * sh, col * sw:(col + 1) * sw, :].copy()
            img  = Image.fromarray(cell, 'RGBA')
            if scale > 1:
                img = img.resize((sw * scale, sh * scale), Image.NEAREST)
            return img

        exported = []

        # ---- Combined: all directions in one GIF, played in sequence ----
        if self.mode == -2:
            all_frames = []
            for row in range(props.viewer_num_rows):
                for col in range(props.viewer_num_columns):
                    all_frames.append(cell_to_pil(row, col))

            out_path = os.path.join(base_dir, f"{base_name}_all_directions.gif")
            all_frames[0].save(
                out_path,
                save_all=True,
                append_images=all_frames[1:],
                loop=loop,
                duration=dur_ms,
                disposal=2,
                optimize=False,
            )
            exported.append(out_path)

        # ---- All directions as separate GIF files -----------------------
        elif self.mode == -1:
            for row in range(props.viewer_num_rows):
                dir_name = get_direction_name(props.viewer_num_rows, row)
                frames   = [cell_to_pil(row, col) for col in range(props.viewer_num_columns)]
                out_path = os.path.join(base_dir, f"{base_name}_{dir_name}.gif")
                frames[0].save(
                    out_path,
                    save_all=True,
                    append_images=frames[1:],
                    loop=loop,
                    duration=dur_ms,
                    disposal=2,
                    optimize=False,
                )
                exported.append(out_path)

        # ---- Current direction only -------------------------------------
        else:
            row      = props.direction_index
            dir_name = get_direction_name(props.viewer_num_rows, row)
            frames   = [cell_to_pil(row, col) for col in range(props.viewer_num_columns)]
            suffix   = f"_{dir_name}" if props.viewer_num_rows > 1 else ""
            out_path = os.path.join(base_dir, f"{base_name}{suffix}.gif")
            frames[0].save(
                out_path,
                save_all=True,
                append_images=frames[1:],
                loop=loop,
                duration=dur_ms,
                disposal=2,
                optimize=False,
            )
            exported.append(out_path)

        for p in exported:
            self.report({'INFO'}, f"GIF saved -> {p}")

        plural = f"{len(exported)} GIFs" if len(exported) > 1 else "GIF"
        self.report({'INFO'}, f"Exported {plural}.")
        return {'FINISHED'}


# ===========================================================================
# Panels
# ===========================================================================

class SPRITE_PT_export_panel(Panel):
    bl_label       = "Sprite Sheet Exporter"
    bl_idname      = "SPRITE_PT_export_panel"
    bl_space_type  = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category    = "Sprite Tools"

    def draw(self, context):
        layout = self.layout
        props  = context.scene.sprite_tools_props

        box = layout.box()
        box.label(text="Scene Setup", icon='OBJECT_DATA')
        box.prop(props, "target_object")

        box = layout.box()
        box.label(text="Animation", icon='RENDER_ANIMATION')
        box.prop(props, "num_frames")
        row = box.row(align=True)
        row.prop(props, "frame_start", text="Start")
        row.prop(props, "frame_end",   text="End")

        box = layout.box()
        box.label(text="Sprite Size", icon='IMAGE_DATA')
        row = box.row(align=True)
        row.prop(props, "sprite_width",  text="W")
        row.prop(props, "sprite_height", text="H")

        box = layout.box()
        box.label(text="Directions", icon='ORIENTATION_GIMBAL')
        box.prop(props, "use_cardinals")
        box.prop(props, "use_diagonals")

        if props.use_cardinals or props.use_diagonals:
            if props.use_diagonals:
                dirs_preview = "E -> SE -> S -> SW -> W -> NW -> N -> NE"
                step_label   = "45 deg steps  (8 rows)"
            else:
                dirs_preview = "E -> S -> W -> N"
                step_label   = "90 deg steps  (4 rows)"
            info = box.box()
            info.label(text=step_label, icon='INFO')
            info.label(text=dirs_preview)
            warn = box.box()
            c = warn.column(align=True)
            c.label(text="Camera must face the model", icon='ERROR')
            c.label(text="and model must be oriented East (+X).")

        box = layout.box()
        box.label(text="Output", icon='FILE_FOLDER')
        box.prop(props, "output_dir")
        box.prop(props, "output_filename")

        rows = 8 if props.use_diagonals else (4 if props.use_cardinals else 1)
        box.label(
            text=f"Sheet: {props.sprite_width * props.num_frames} x "
                 f"{props.sprite_height * rows} px  "
                 f"({props.num_frames} col x {rows} row)",
            icon='LINENUMBERS_OFF',
        )

        layout.separator()
        layout.operator("sprite.export_sheet",
                        text="Export Sprite Sheet", icon='RENDER_STILL')


class SPRITEVIEW_PT_panel(Panel):
    bl_label       = "Sprite Sheet Viewer"
    bl_idname      = "SPRITEVIEW_PT_panel"
    bl_space_type  = 'IMAGE_EDITOR'
    bl_region_type = 'UI'
    bl_category    = "Sprite Tools"

    def draw(self, context):
        layout = self.layout
        props  = context.scene.sprite_tools_props

        # ---- Load -------------------------------------------------------
        box = layout.box()
        box.label(text="Load", icon='IMAGE_DATA')
        box.prop(props, "viewer_filepath", text="")
        row = box.row(align=True)
        row.prop(props, "viewer_num_columns", text="Cols")
        row.prop(props, "viewer_num_rows",    text="Rows")
        row = box.row(align=True)
        row.operator("spriteview.load",        text="Load Sheet",       icon='FILE_REFRESH')
        row.operator("spriteview.auto_detect", text="Auto-Detect Rows", icon='VIEWZOOM')

        if not props.sheet_loaded:
            layout.separator()
            layout.label(text="Load a sprite sheet to begin.", icon='INFO')
            return

        # ---- Sheet info -------------------------------------------------
        box = layout.box()
        box.label(text="Sheet Info", icon='INFO')
        box.label(text=f"Sprite size:  {props.viewer_sprite_width} x {props.viewer_sprite_height} px")
        box.label(text=f"Frames: {props.viewer_num_columns}    Rows: {props.viewer_num_rows}")

        # ---- Direction --------------------------------------------------
        box = layout.box()
        box.label(text="Direction", icon='ORIENTATION_GIMBAL')

        dir_name = get_direction_name(props.viewer_num_rows, props.direction_index)

        # Prev / Next arrows
        row = box.row(align=True)
        op = row.operator("spriteview.step_direction", text="", icon='TRIA_LEFT')
        op.direction = -1
        row.label(text=f"{dir_name}   ({props.direction_index + 1} / {props.viewer_num_rows})")
        op = row.operator("spriteview.step_direction", text="", icon='TRIA_RIGHT')
        op.direction = 1

        # Clickable direction buttons — each one directly selects that row
        if props.viewer_num_rows in DIRECTION_MAPS:
            names = DIRECTION_MAPS[props.viewer_num_rows]
            row   = box.row(align=True)
            for i, name in enumerate(names):
                # Highlight the active direction with a pressed/active look
                is_active = (i == props.direction_index)
                op = row.operator(
                    "spriteview.set_direction",
                    text=name,
                    depress=is_active,   # visually highlights the active button
                )
                op.index = i

        if props.is_playing:
            box.label(text="Direction change will update live", icon='INFO')

        # ---- Preview ----------------------------------------------------
        box = layout.box()
        box.label(text="Preview", icon='PLAY')
        box.prop(props, "preview_fps", slider=True)

        row = box.row(align=True)
        row.enabled = not props.is_playing
        op = row.operator("spriteview.step_frame", text="", icon='FRAME_PREV')
        op.direction = -1
        row.label(text=f"Frame  {props.current_frame + 1}  /  {props.viewer_num_columns}")
        op = row.operator("spriteview.step_frame", text="", icon='FRAME_NEXT')
        op.direction = 1

        row = box.row(align=True)
        if props.is_playing:
            row.operator("spriteview.stop", text="Stop", icon='PAUSE')
        else:
            row.operator("spriteview.play", text=f"Play  ({dir_name})", icon='PLAY')

        # ---- GIF export -------------------------------------------------
        box = layout.box()
        box.label(text="Export GIF", icon='RENDER_ANIMATION')

        if not pillow_available():
            warn = box.box()
            warn.label(text="Pillow not installed", icon='ERROR')
            warn.operator("spriteview.install_pillow",
                          text="Install Pillow", icon='IMPORT')
        else:
            box.prop(props, "gif_fps",   slider=True)
            box.prop(props, "gif_scale", slider=True)
            box.prop(props, "gif_loop")

            col = box.column(align=True)

            # Current direction
            op_cur = col.operator("spriteview.export_gif",
                                  text=f"Save GIF  ({dir_name})", icon='IMAGE_DATA')
            op_cur.mode = 0

            if props.viewer_num_rows > 1:
                # All directions as separate files
                op_sep = col.operator("spriteview.export_gif",
                                      text=f"Save {props.viewer_num_rows} Separate GIFs",
                                      icon='RENDERLAYERS')
                op_sep.mode = -1

                # All directions in one combined GIF
                op_all = col.operator("spriteview.export_gif",
                                      text="Save All Directions  (single GIF)",
                                      icon='RENDER_ANIMATION')
                op_all.mode = -2

            sw = props.viewer_sprite_width  * props.gif_scale
            sh = props.viewer_sprite_height * props.gif_scale
            box.label(text=f"GIF frame size: {sw} x {sh} px")


# ===========================================================================
# Registration
# ===========================================================================

classes = (
    SpriteToolsProperties,
    SPRITE_OT_export,
    SPRITEVIEW_OT_install_pillow,
    SPRITEVIEW_OT_load,
    SPRITEVIEW_OT_play,
    SPRITEVIEW_OT_stop,
    SPRITEVIEW_OT_step_frame,
    SPRITEVIEW_OT_set_direction,
    SPRITEVIEW_OT_step_direction,
    SPRITEVIEW_OT_auto_detect,
    SPRITEVIEW_OT_export_gif,
    SPRITE_PT_export_panel,
    SPRITEVIEW_PT_panel,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.sprite_tools_props = PointerProperty(type=SpriteToolsProperties)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    del bpy.types.Scene.sprite_tools_props
    clear_baked_frames()


if __name__ == "__main__":
    register()