bl_info = {
    "name": "SphereWorld",
    "author": "SphereWorld",
    "version": (0, 2, 1),
    "blender": (4, 5, 0),
    "location": "View3D > Sidebar > SphereWorld",
    "description": "Editable cube-net planet with reversible full-3D sculpt transfer",
    "category": "Add Mesh",
}

import bpy
import bmesh
import math
from mathutils import Vector
from bpy.props import (
    FloatProperty,
    IntProperty,
    BoolProperty,
    PointerProperty,
    StringProperty,
)


# ============================================================================
# CONSTANTS AND CUBE-NET LAYOUT
# ============================================================================

ROOT_FLAG = "sw_is_planet_root"
ROLE_KEY = "sw_role"
FACE_KEY = "sw_face_index"
ID_ATTRIBUTE = "sw_vertex_id"
BASE_POSITION_ATTRIBUTE = "sw_base_position"
BASE_FLAT_POSITION_ATTRIBUTE = "sw_base_flat_position"
FRAME_X_ATTRIBUTE = "sw_frame_x"
FRAME_Y_ATTRIBUTE = "sw_frame_y"
FRAME_N_ATTRIBUTE = "sw_frame_n"
FLAT_CHART_ATTRIBUTE = "sw_flat_chart_face"
MASK_NAMES = ("grass", "rock", "dirt", "sand", "snow")
SCULPT_MODES = {"SCULPT", "PAINT_VERTEX", "VERTEX_PAINT"}

# Each face tuple contains:
# name, fixed axis, fixed sign, U axis, V axis,
# 2D net origin, 2D U basis, 2D V basis.
# The six squares form a connected cube net:
#                 +Y
#          -X     +Z     +X     -Z
#                 -Y
FACE_DEFS = (
    ("+Z", 2,  1, 0, 1, ( 0.0,  0.0), ( 1.0, 0.0), (0.0,  1.0)),
    ("+X", 0,  1, 1, 2, ( 2.0,  0.0), ( 0.0, 1.0), ( -1.0, 0.0)),