"""One-time, non-destructive backup before retiring SphereWorld Scatter Tools.

Run this script in Blender while the old standalone Scatter add-on is still
enabled and the intended .blend file is open. It writes only a JSON custom
property to SphereWorld root objects; it does not change mesh geometry or tags.
"""

import bpy
import json

BACKUP_KEY = "swp_scatter_settings_backup_v1"
ROOT_FLAG = "swp_is_world_root"

backed_up = 0
skipped = 0

for root in bpy.data.objects:
    if not bool(root.get(ROOT_FLAG, False)):
        continue

    try:
        settings = getattr(root, "swp_scatter_settings", None)
        if settings is None:
            skipped += 1
            print(f"[SphereWorld backup] {root.name}: Scatter settings are not registered; skipped.")
            continue

        payload = {
            "schema": 1,
            "active_tag_index": int(settings.active_tag_index),
            "tags": [
                {
                    "name": str(entry.name),
                    "color": [float(component) for component in entry.color],
                }
                for entry in settings.tags
            ],
        }
        root[BACKUP_KEY] = json.dumps(payload, ensure_ascii=False)
        backed_up += 1
        print(f"[SphereWorld backup] {root.name}: saved {len(payload['tags'])} Scatter tag definitions.")
    except Exception as exc:
        skipped += 1
        print(f"[SphereWorld backup] {root.name}: ERROR: {type(exc).__name__}: {exc}")

print(f"[SphereWorld backup] Complete: {backed_up} world(s) backed up, {skipped} skipped.")
print("Save the .blend file before disabling the old Scatter add-on.")
