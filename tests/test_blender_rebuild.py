"""Real-Blender proof: the registry rebuilds from the scene it is given.

`rebuild_registry(scene)` used to read `bpy.context.scene.objects`, so on file
load every scene re-bound to the active scene's meshes: an import living in a
second scene came back with no objects, and its export silently had nothing to
compare against.
"""

from __future__ import annotations

import shutil
import textwrap
from pathlib import Path

import pytest

from blender_runner import run

pytestmark = pytest.mark.blender

DATA = Path(__file__).resolve().parent.parent / "data"


def test_rebuild_registry_binds_the_scene_it_is_given(tmp_path):
    work = tmp_path / "assets"
    work.mkdir()
    shutil.copy(DATA / "c_corspidr_0.msh", work / "c_corspidr_0.msh")
    db = tmp_path / "assets.sqlite"

    from thedas_io.asset_db.scanner import scan

    scan([str(work)], str(db))

    script = (
        textwrap.dedent("""\
    import os, sys
    def main():
        sys.path.insert(0, "src")
        import bpy
        import thedas_io as ext
        from thedas_io import ui
        from thedas_io.export import ITEMS, reset
        try:
            ext.unregister()
        except Exception:
            pass
        ext.register()

        sc = bpy.context.scene
        sc.thedas_io_db_path = "@DB@"
        sc.thedas_io_disk_file = os.path.join("@WORK@", "c_corspidr_0.msh")
        sc.thedas_io_disk_local = True
        try:
            bpy.ops.thedas_io.import_file()
            moved = [o.name for o in sc.collection.objects]

            # move the import to a scene that is not the active one
            other = bpy.data.scenes.new("other")
            other.thedas_io_db_path = "@DB@"
            other.thedas_io_registry = sc.thedas_io_registry
            for obj in list(sc.collection.objects):
                other.collection.objects.link(obj)
                sc.collection.objects.unlink(obj)

            reset()
            notes = ui.rebuild_registry(other)
            item = ITEMS.get("c_corspidr_0.msh") or {}
            payload = {
                "notes": notes,
                "model": item.get("model") is not None,
                "pairs": len(item.get("objects") or []),
                "pair_names": [e[0].name for e in item.get("objects") or []],
            }
        finally:
            ext.unregister()

        return {
            "moved": moved,
            "active_scene_objects": len(sc.collection.objects),
            "other_objects": len(other.collection.objects),
            "payload": payload,
        }
    """)
        .replace("@DB@", str(db).replace("\\", "/"))
        .replace("@WORK@", str(work).replace("\\", "/"))
    )
    got = run(script)

    assert got["active_scene_objects"] == 0
    assert got["other_objects"] > 0
    payload = got["payload"]
    assert payload["notes"] == []
    assert payload["model"] is True
    assert payload["pairs"] == 1
    assert payload["pair_names"] == got["moved"]


def test_concave_ngon_exports_without_bridging_tris_and_keeps_tangents():
    script = textwrap.dedent("""\
    import math, sys
    def main():
        sys.path.insert(0, "src")
        import bpy
        from thedas_io.export import _loop_tangents, _rebuild_chunk
        from types import SimpleNamespace

        # Concave L-shape n-gon (area = 3.0). Naive fan from v0 bridges across
        # the upper-right notch and produces inverted-winding triangles.
        verts = [
            (0.0, 0.0, 0.0),
            (2.0, 0.0, 0.0),
            (2.0, 1.0, 0.0),
            (1.0, 1.0, 0.0),
            (1.0, 2.0, 0.0),
            (0.0, 2.0, 0.0),
        ]
        mesh = bpy.data.meshes.new("concave_ngon")
        mesh.from_pydata(verts, [], [(0, 1, 2, 3, 4, 5)])
        uv = mesh.uv_layers.new(name="UVMap")
        for loop in mesh.loops:
            v = mesh.vertices[loop.vertex_index].co
            uv.data[loop.index].uv = (v.x * 0.5, v.y * 0.5)
        mesh.update()
        obj = bpy.data.objects.new("concave_ngon", mesh)
        bpy.context.collection.objects.link(obj)

        class _Decl:
            def __init__(self, usage, usage_index, dtype, offset):
                self.is_terminator = False
                self.usage = usage
                self.usage_index = usage_index
                self.dtype = dtype
                self.offset = offset

        chunk = SimpleNamespace(
            declarators=[
                _Decl(0, 0, 2, 0),
                _Decl(3, 0, 2, 12),
                _Decl(5, 0, 1, 24),
                _Decl(6, 0, 3, 32),
            ],
            stride=48,
            bounds={8017: (0.0, 0.0, 0.0, 1.0), 8018: (2.0, 2.0, 0.0, 1.0)},
            cells={},
        )
        bstate = {"positions": verts, "weights": [{}] * len(verts)}
        _vreg, ireg, _nrows, _ncounts, _bounds, rmap = _rebuild_chunk(chunk, obj, bstate)

        signed_area = 0.0
        bad_winding = 0
        for i in range(0, len(ireg), 3):
            a = verts[rmap[ireg[i]]]
            b = verts[rmap[ireg[i + 1]]]
            c = verts[rmap[ireg[i + 2]]]
            z = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            if z < -1e-6:
                bad_winding += 1
            signed_area += 0.5 * z

        tloops = _loop_tangents(mesh, {i: i for i in range(len(verts))})
        t_lengths = [
            math.sqrt(sum(c * c for c in tloops[i][0])) for i in range(len(verts))
        ] if tloops else []

        return {
            "tri_count": len(ireg) // 3,
            "signed_area": signed_area,
            "bad_winding": bad_winding,
            "tangents_ok": bool(tloops) and len(tloops) == len(verts),
            "min_t_len": min(t_lengths) if t_lengths else 0.0,
        }
    """)
    got = run(script)
    assert got["tri_count"] == 4
    assert got["bad_winding"] == 0
    assert abs(got["signed_area"] - 3.0) < 1e-5
    assert got["tangents_ok"] is True
    assert got["min_t_len"] > 0.99
