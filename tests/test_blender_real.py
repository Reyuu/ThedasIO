"""Real-Blender proofs (headless). The hand fake covers fast unit
logic only; anything touching bpy semantics runs here.

Every test here spawns a real `blender --background`, so they are marked
`blender` and cost ~2.5 minutes as a group. Select them with -m blender, and
drop them from a fast inner loop with -m "not blender".
"""

from __future__ import annotations

import os
import textwrap

import pytest

from blender_runner import run

pytestmark = pytest.mark.blender


def test_register_under_real_blender():
    assert run(
        textwrap.dedent("""\
        import sys
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            assets = hasattr(bpy.types, "THEDAS_IO_PT_assets")
            bones = hasattr(bpy.types, "THEDAS_IO_PT_bone_map")
            ext.unregister()
            return {"registered": assets,
                    "bone_panel": bones,
                    "unregistered": not hasattr(bpy.types, "THEDAS_IO_PT_assets")}
        """)
    ) == {"registered": True, "bone_panel": True, "unregistered": True}


def test_material_build():
    assert run(
        textwrap.dedent("""\
        import io
        import os
        import sys
        import tempfile
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            from thedas_io.materials import parse_mao
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            from PIL import Image
            tmp = tempfile.mkdtemp()
            diffuse = os.path.join(tmp, "t_0d.dds")
            buf = io.BytesIO()
            Image.new("RGBA", (8, 8), (200, 100, 50, 255)).save(buf, "DDS")
            open(diffuse, "wb").write(buf.getvalue())
            normal = os.path.join(tmp, "t_0n.dds")
            buf = io.BytesIO()
            Image.new("RGBA", (8, 8), (128, 128, 128, 128)).save(buf, "DDS")
            open(normal, "wb").write(buf.getvalue())
            mao = parse_mao('<MaterialObject Name="M"><Material Name="x.mat"></Material>'
                            '<DefaultSemantic Name="Default"></DefaultSemantic>'
                            '<Texture Name="a" ResName="t_0d.dds"></Texture>'
                            '<Texture Name="b" ResName="t_0n.dds"></Texture>'
                            '<Vector4f Name="v" value="1 2 3 4"></Vector4f></MaterialObject>')
            images = {"a": ext.ui.load_image(diffuse), "b": ext.ui.load_image(normal)}
            try:
                mat = ext.ui.build_material("M", mao, images, (0.5, 0.5, 0.5, 1.0))
                bsdf = mat.node_tree.nodes["Specular BSDF"]
                linked = sorted(l.to_socket.name for l in mat.node_tree.links)
                out = {"nodes": sorted(n.type for n in mat.node_tree.nodes),
                       "linked": linked,
                       "targets": sorted(o.target for o in mat.node_tree.nodes
                                         if o.type == "OUTPUT_MATERIAL"),
                       "props": list(mat["v"]),
                       "diffuse_cs": images["a"].colorspace_settings.name,
                       "normal_cs": images["b"].colorspace_settings.name,
                       "normal_px": list(images["b"].pixels[:4])}
            finally:
                for m in list(bpy.data.materials):
                    if m.name == "M":
                        bpy.data.materials.remove(m)
                for name in ("t_0d.dds", "t_0n.dds"):
                    img = bpy.data.images.get(name)
                    if img is not None:
                        bpy.data.images.remove(img)
                ext.unregister()
            return out
        """)
    ) == {
        "nodes": [
            "BSDF_PRINCIPLED",
            "EEVEE_SPECULAR",
            "MIX",
            "NORMAL_MAP",
            "OUTPUT_MATERIAL",
            "OUTPUT_MATERIAL",
            "TEX_COORD",
            "TEX_IMAGE",
            "TEX_IMAGE",
        ],
        "linked": [
            "A",
            "Base Color",
            "Base Color",
            "Color",
            "Normal",
            "Normal",
            "Surface",
            "Surface",
            "Vector",
            "Vector",
        ],
        "targets": ["CYCLES", "EEVEE"],
        "props": [1.0, 2.0, 3.0, 4.0],
        "diffuse_cs": "sRGB",
        "normal_cs": "Non-Color",
        "normal_px": [0.501960813999176, 0.49803924560546875, 1.0, 1.0],
    }


def test_material_channel_packing():
    assert run(
        textwrap.dedent("""\
        import io
        import os
        import sys
        import tempfile
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            from thedas_io.materials import parse_mao
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            from PIL import Image
            tmp = tempfile.mkdtemp()

            def dds(name, color, alpha_spot=False, blue_spot=False):
                img = Image.new("RGBA", (8, 8), color)
                if alpha_spot:
                    img.load()[0, 0] = (color[0], color[1], color[2], 0)
                if blue_spot:
                    img.load()[1, 1] = (color[0], color[1], 0, color[3])
                buf = io.BytesIO()
                img.save(buf, "DDS")
                path = os.path.join(tmp, name)
                open(path, "wb").write(buf.getvalue())
                return ext.ui.load_image(path)

            d = dds("p_0d.dds", (200, 100, 50, 255), alpha_spot=True)
            n = dds("p_0n.dds", (128, 128, 128, 128))
            s = dds("p_0s.dds", (40, 30, 20, 200))
            t = dds("p_0t.dds", (10, 20, 30, 255))
            e = dds("p_0e.dds", (5, 5, 5, 255))
            h = dds("h_0d.dds", (60, 70, 80, 90), blue_spot=True)

            def summary(mat):
                pairs = sorted((l.from_socket.name, l.to_socket.name)
                               for l in mat.node_tree.links)
                return {"pairs": pairs,
                        "types": sorted(nd.type for nd in mat.node_tree.nodes),
                        "labels": sorted(n.label for n in mat.node_tree.nodes
                                         if n.type == "MIX"),
                        "gamma": sorted(n.inputs["Gamma"].default_value
                                        for n in mat.node_tree.nodes
                                        if n.type == "GAMMA"),
                        "invert_fac": sorted(n.inputs["Fac"].default_value
                                             for n in mat.node_tree.nodes
                                             if n.type == "INVERT"),
                        "blend": mat.blend_method}

            def mao(semantic, *textures):
                tex = "".join(f'<Texture Name="{k}" ResName="{v}"></Texture>'
                              for k, v in textures)
                return parse_mao(
                    f'<MaterialObject Name="M"><Material Name="m.mat"></Material>'
                    f'<DefaultSemantic Name="{semantic}"></DefaultSemantic>{tex}'
                    '<Vector4f Name="v" value="1 2 3 4"></Vector4f></MaterialObject>')

            out = {}
            try:
                out["opaque_with_spec"] = summary(ext.ui.build_material(
                    "FULL", mao("ArmourSkinTint", ("d", "p_0d.dds"),
                                              ("n", "p_0n.dds"),
                                              ("s", "p_0s.dds"), ("t", "p_0t.dds"),
                                              ("e", "p_0e.dds")),
                    {"d": d, "n": n, "s": s, "t": t, "e": e}))
                out["face"] = summary(ext.ui.build_material(
                    "FACE", mao("Default", ("d", "p_0d.dds"), ("n", "p_0n.dds")),
                    {"d": d, "n": n}))
                out["blend"] = summary(ext.ui.build_material(
                    "BLEND", mao("AlphaLerpedTint", ("d", "p_0d.dds")),
                    {"d": d}))
                out["punch"] = summary(ext.ui.build_material(
                    "PUNCH", mao("PunchthroughNoTintL2", ("d", "p_0d.dds")),
                    {"d": d}))
                out["pack"] = summary(ext.ui.build_material(
                    "PACK", mao("Default", ("mml_tPackedTexture", "h_0d.dds")),
                    {"mml_tPackedTexture": h}))
            finally:
                for m in list(bpy.data.materials):
                    bpy.data.materials.remove(m)
                for name in ("p_0d.dds", "p_0n.dds", "p_0s.dds", "p_0t.dds",
                             "p_0e.dds", "h_0d.dds"):
                    img = bpy.data.images.get(name)
                    if img is not None:
                        bpy.data.images.remove(img)
                ext.unregister()
            return out
        """)
    ) == {
        "opaque_with_spec": {
            "pairs": [
                ["Alpha", "Color"],
                ["Alpha", "Tint mask (A)"],
                ["Alpha", "Tint mask (A)"],
                ["BSDF", "Surface"],
                ["BSDF", "Surface"],
                ["Color", "Color"],
                ["Color", "Diffuse"],
                ["Color", "Emission Color"],
                ["Color", "Emissive Color"],
                ["Color", "Roughness"],
                ["Color", "Roughness"],
                ["Color", "Specular"],
                ["Color", "Specular"],
                ["Color", "Tint mask (RGB)"],
                ["Color", "Tint mask (RGB)"],
                ["Normal", "Normal"],
                ["Normal", "Normal"],
                ["Result", "Base Color"],
                ["Result", "Base Color"],
                ["Result", "Color"],
                ["UV", "Vector"],
                ["UV", "Vector"],
                ["UV", "Vector"],
                ["UV", "Vector"],
                ["UV", "Vector"],
            ],
            "types": [
                "BSDF_PRINCIPLED",
                "EEVEE_SPECULAR",
                "GAMMA",
                "GROUP",
                "GROUP",
                "INVERT",
                "NORMAL_MAP",
                "OUTPUT_MATERIAL",
                "OUTPUT_MATERIAL",
                "TEX_COORD",
                "TEX_IMAGE",
                "TEX_IMAGE",
                "TEX_IMAGE",
                "TEX_IMAGE",
                "TEX_IMAGE",
            ],
            "labels": [],
            "gamma": [2.5],
            "invert_fac": [0.5],
            "blend": "HASHED",
        },
        "face": {
            "pairs": [
                ["Alpha", "Specular"],
                ["BSDF", "Surface"],
                ["BSDF", "Surface"],
                ["Color", "Base Color"],
                ["Color", "Base Color"],
                ["Color", "Color"],
                ["Normal", "Normal"],
                ["Normal", "Normal"],
                ["UV", "Vector"],
                ["UV", "Vector"],
            ],
            "types": [
                "BSDF_PRINCIPLED",
                "EEVEE_SPECULAR",
                "NORMAL_MAP",
                "OUTPUT_MATERIAL",
                "OUTPUT_MATERIAL",
                "TEX_COORD",
                "TEX_IMAGE",
                "TEX_IMAGE",
            ],
            "labels": [],
            "gamma": [],
            "invert_fac": [],
            "blend": "HASHED",
        },
        "blend": {
            "pairs": [
                ["Alpha", "Color"],
                ["BSDF", "Surface"],
                ["BSDF", "Surface"],
                ["Color", "Alpha"],
                ["Color", "Base Color"],
                ["Color", "Base Color"],
                ["Color", "Transparency"],
                ["UV", "Vector"],
            ],
            "types": [
                "BSDF_PRINCIPLED",
                "EEVEE_SPECULAR",
                "INVERT",
                "OUTPUT_MATERIAL",
                "OUTPUT_MATERIAL",
                "TEX_COORD",
                "TEX_IMAGE",
            ],
            "labels": [],
            "gamma": [],
            "invert_fac": [1.0],
            "blend": "BLEND",
        },
        "pack": {
            "pairs": [
                ["Alpha", "Base Color"],
                ["Alpha", "Base Color"],
                ["BSDF", "Surface"],
                ["BSDF", "Surface"],
                ["Blue", "Color"],
                ["Color", "Alpha"],
                ["Color", "Color"],
                ["Color", "Transparency"],
                ["Green", "Specular"],
                ["UV", "Vector"],
            ],
            "types": [
                "BSDF_PRINCIPLED",
                "EEVEE_SPECULAR",
                "INVERT",
                "OUTPUT_MATERIAL",
                "OUTPUT_MATERIAL",
                "SEPARATE_COLOR",
                "TEX_COORD",
                "TEX_IMAGE",
            ],
            "labels": [],
            "gamma": [],
            "invert_fac": [1.0],
            "blend": "BLEND",
        },
        "punch": {
            # Punchthrough is Transparent but alpha-tested, not blended
            "pairs": [
                ["Alpha", "Color"],
                ["BSDF", "Surface"],
                ["BSDF", "Surface"],
                ["Color", "Alpha"],
                ["Color", "Base Color"],
                ["Color", "Base Color"],
                ["Color", "Transparency"],
                ["UV", "Vector"],
            ],
            "types": [
                "BSDF_PRINCIPLED",
                "EEVEE_SPECULAR",
                "INVERT",
                "OUTPUT_MATERIAL",
                "OUTPUT_MATERIAL",
                "TEX_COORD",
                "TEX_IMAGE",
            ],
            "labels": [],
            "gamma": [],
            "invert_fac": [1.0],
            "blend": "HASHED",
        },
    }


def test_transparency_follows_the_semantic_not_the_alpha():
    """Diffuse alpha is multi-purpose: only a Transparent semantic means opacity.

    Verified against character.mat.xml: all 20 Transparent-render-class
    semantics start with Alpha/Punchthrough/AddvPunchthrough; the other 32 are
    Opaque and ignore the alpha (face-style maps pack the specular map there).
    """
    assert run(
        textwrap.dedent("""\
        def main():
            import sys
            sys.path.insert(0, "src")
            from thedas_io.blender_materials import _cutout_semantic, _transparent_semantic
            transparent = [
                "AlphaArmourSkinTint", "AlphaEmissiveArmourSkinTint",
                "AlphaEmissiveLerpedTint", "AlphaEmissiveMultiplyTint",
                "AlphaEmissiveNoTint", "AlphaLerpedTint", "AlphaMulTintBody",
                "AlphaMultiplyTint", "AlphaNoTint", "AlphaNoTintBody",
                "PunchthroughArmourSkinTintL2", "PunchthroughEmissiveArmourSkinTintL2",
                "PunchthroughEmissiveLerpedTintL2", "PunchthroughEmissiveMultiplyTintL2",
                "PunchthroughEmissiveNoTintL2", "PunchthroughLerpedTintL2",
                "PunchthroughMultiplyTintL2", "PunchthroughNoTintL2",
                "AddvPunchthroughMultiplyTint2S", "AddvPunchthroughMultiplyTint2SL2",
            ]
            opaque = ["ArmourSkinTint", "ArmourSkinTintL2", "ArmourSkinTintL3",
                      "LerpedTint", "LerpedTintL2", "LerpedTintL3", "MultiplyTint",
                      "NoTint", "NoTintL2", "NoTintL3", "Default", "Blend", "Addv",
                      "LOD1", "LOD2", "LOD3", "Hero", "Face", "Weapon"]
            return {
                "transparent": sorted(s for s in transparent
                                      if not _transparent_semantic({"semantic": s})),
                "opaque": sorted(s for s in opaque
                                 if _transparent_semantic({"semantic": s})),
                "cutout": sorted(s for s in transparent
                                 if not _cutout_semantic({"semantic": s})),
            }
        """)
    ) == {
        "transparent": [],
        "opaque": [],
        "cutout": [
            "AlphaArmourSkinTint",
            "AlphaEmissiveArmourSkinTint",
            "AlphaEmissiveLerpedTint",
            "AlphaEmissiveMultiplyTint",
            "AlphaEmissiveNoTint",
            "AlphaLerpedTint",
            "AlphaMulTintBody",
            "AlphaMultiplyTint",
            "AlphaNoTint",
            "AlphaNoTintBody",
        ],
    }


def test_material_uv_flip_is_in_the_image_not_the_nodes():
    # The image is stored the right way up, so the material feeds the texture
    # nodes straight from TexCoord. A Mapping node scaled (1,-1,1) also rendered
    # correctly but texture paint ignores it, so paint landed mirrored against
    # the preview.
    assert run(
        textwrap.dedent("""\
        import io
        import os
        import sys
        import tempfile
        import numpy as np
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            from thedas_io.materials import parse_mao
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            from PIL import Image
            tmp = tempfile.mkdtemp()
            src = Image.new("RGBA", (8, 8), (255, 0, 0, 255))   # top half red
            for y in range(4, 8):                                  # bottom half blue
                for x in range(8):
                    src.putpixel((x, y), (0, 0, 255, 255))
            buf = io.BytesIO()
            src.save(buf, "DDS")
            path = os.path.join(tmp, "f_0d.dds")
            open(path, "wb").write(buf.getvalue())
            mao = parse_mao('<MaterialObject Name="M"><Material Name="m.mat"></Material>'
                            '<DefaultSemantic Name="Default"></DefaultSemantic>'
                            '<Texture Name="d" ResName="f_0d.dds"></Texture>'
                            '</MaterialObject>')
            try:
                image = ext.ui.load_image(path)
                mat = ext.ui.build_material("M", mao, {"d": image})
                flat = np.empty(8 * 8 * 4, dtype=np.float32)
                image.pixels.foreach_get(flat)
                px = flat.reshape(8, 8, 4)
                uv = next(n for n in mat.node_tree.nodes if n.type == "TEX_COORD")
                fed = sorted(
                    l.to_node.type
                    for l in mat.node_tree.links
                    if l.from_node == uv and l.from_socket.name == "UV"
                )
                out = {
                    # image.pixels row 0 is the *bottom* row; it must be the
                    # source's bottom (blue), i.e. stored right way up
                    "bottom": [round(float(v), 2) for v in px[0][0]],
                    "top": [round(float(v), 2) for v in px[7][0]],
                    "has_mapping": any(n.type == "MAPPING" for n in mat.node_tree.nodes),
                    "uv_feeds": fed,
                }
            finally:
                for m in list(bpy.data.materials):
                    bpy.data.materials.remove(m)
                img = bpy.data.images.get("f_0d.dds")
                if img is not None:
                    bpy.data.images.remove(img)
                ext.unregister()
            return out
        """)
    ) == {
        "bottom": [0.0, 0.0, 1.0, 1.0],  # blue
        "top": [1.0, 0.0, 0.0, 1.0],  # red
        "has_mapping": False,
        "uv_feeds": ["TEX_IMAGE"],
    }


def test_zero_alpha_diffuse_renders():
    assert run(
        textwrap.dedent("""\
        import io
        import os
        import sys
        import tempfile
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            from thedas_io.materials import parse_mao
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            import mathutils
            from PIL import Image
            tmp = tempfile.mkdtemp()
            buf = io.BytesIO()
            Image.new("RGBA", (8, 8), (200, 100, 50, 0)).save(buf, "DDS")
            path = os.path.join(tmp, "z_0d.dds")
            open(path, "wb").write(buf.getvalue())
            mao = parse_mao('<MaterialObject Name="M"><Material Name="m.mat"></Material>'
                            '<DefaultSemantic Name="Default"></DefaultSemantic>'
                            '<Texture Name="d" ResName="z_0d.dds"></Texture>'
                            '</MaterialObject>')
            try:
                img = ext.ui.load_image(path)
                mode = img.alpha_mode
                mat = ext.ui.build_material("M", mao, {"d": img})
                tex = next(n for n in mat.node_tree.nodes if n.type == "TEX_IMAGE")
                emit = mat.node_tree.nodes.new("ShaderNodeEmission")
                outn = next(n for n in mat.node_tree.nodes
                            if n.type == "OUTPUT_MATERIAL")
                mat.node_tree.links.new(tex.outputs["Color"], emit.inputs["Color"])
                mat.node_tree.links.new(emit.outputs["Emission"], outn.inputs["Surface"])
                mesh = bpy.data.meshes.new("m")
                obj = bpy.data.objects.new("o", mesh)
                bpy.context.collection.objects.link(obj)
                mesh.from_pydata([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)],
                                 [], [(0, 1, 2, 3)])
                mesh.update()
                uvlayer = mesh.uv_layers.new(name="UVMap")
                quad = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
                for poly in mesh.polygons:
                    for loop_i, loop_v in zip(poly.loop_indices, quad):
                        uvlayer.data[loop_i].uv = loop_v
                obj.data.materials.append(mat)
                cam = bpy.data.objects.new("c", bpy.data.cameras.new("c"))
                bpy.context.collection.objects.link(cam)
                cam.location = (0.0, -2.5, 0.9)
                cam.rotation_euler = (mathutils.Vector((0, 0, 0.0)) - cam.location
                                      ).to_track_quat("-Z", "Y").to_euler()
                sc = bpy.context.scene
                sc.camera = cam
                sun = bpy.data.objects.new("s", bpy.data.lights.new("s", "SUN"))
                sun.data.energy = 3.0
                bpy.context.collection.objects.link(sun)
                sc.render.engine = "CYCLES"
                sc.cycles.device = "CPU"
                sc.cycles.samples = 1
                sc.render.resolution_x = 32
                sc.render.resolution_y = 32
                sc.render.filepath = os.path.join(tmp, "r.png")
                sc.render.film_transparent = True
                bpy.ops.render.render(write_still=True)
                got = Image.open(os.path.join(tmp, "r.png")).convert("RGBA")
                px = [p for p in got.getdata() if p[3] > 10]
                import statistics as st
                mean = [round(st.mean(c), 1) for c in zip(*px)] if px else []
                brown = len(px) > 200 and mean[0] > 100 and mean[0] > mean[2] + 20
                out = {"mode": mode, "brown": brown}
            finally:
                for o in list(bpy.context.scene.objects):
                    bpy.data.objects.remove(o, do_unlink=True)
                ext.unregister()
            return out
        """)
    ) == {"mode": "CHANNEL_PACKED", "brown": True}


def test_tint_group_wiring():
    # Every tnt value reaches its own point, and the specular side is tinted too.
    got = run(
        textwrap.dedent("""\
        import io
        import os
        import sys
        import tempfile
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            from thedas_io.materials import parse_mao
            from thedas_io.tnt import NAMES
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            from PIL import Image
            tmp = tempfile.mkdtemp()

            def dds(name, color):
                img = Image.new("RGBA", (8, 8), color)
                buf = io.BytesIO()
                img.save(buf, "DDS")
                path = os.path.join(tmp, name)
                open(path, "wb").write(buf.getvalue())
                return ext.ui.load_image(path)

            d = dds("g_0d.dds", (200, 100, 50, 255))
            t = dds("g_0t.dds", (10, 20, 30, 255))
            s = dds("g_0s.dds", (90, 90, 90, 255))
            mao = parse_mao(
                '<MaterialObject Name="M"><Material Name="m.mat"></Material>'
                '<DefaultSemantic Name="Default"></DefaultSemantic>'
                '<Texture Name="d" ResName="g_0d.dds"></Texture>'
                '<Texture Name="t" ResName="g_0t.dds"></Texture>'
                '<Texture Name="s" ResName="g_0s.dds"></Texture>'
                '<Vector4f Name="v" value="1 2 3 4"></Vector4f></MaterialObject>')
            try:
                mat = ext.ui.build_material("M", mao, {"d": d, "t": t, "s": s})
                pairs = sorted((l.from_socket.name, l.to_socket.name)
                               for l in mat.node_tree.links)

                def read(group):
                    tree = group.node_tree

                    def origin(node):
                        # "node label:socket" - keeps the two Red sockets apart
                        return sorted("%s:%s" % (l.from_node.label, l.from_socket.name)
                                      for l in tree.links if l.to_node == node)

                    return {
                        "name": tree.name,
                        "iface": sorted((s.name, s.socket_type)
                                        for s in tree.interface.items_tree
                                        if hasattr(s, "socket_type")),
                        "defaults": {s.name: [round(x, 2) for x in s.default_value]
                                     for s in tree.interface.items_tree
                                     if hasattr(s, "socket_type") and s.name in NAMES},
                        "alphas": {s.name: round(s.default_value, 2)
                                   for s in tree.interface.items_tree
                                   if getattr(s, "socket_type", "") == "NodeSocketFloat"},
                        "chain": sorted([n.label] + sorted(
                            (l.to_socket.name,
                             "%s:%s" % (l.from_node.label, l.from_socket.name))
                            for l in tree.links if l.to_node == n)
                            for n in tree.nodes if n.type == "MIX"),
                        "levels": sorted([n.label, origin(n)]
                                         for n in tree.nodes if n.type == "MATH"),
                        "seps": sorted((l.from_socket.name, l.to_node.label,
                                        l.to_socket.name)
                                       for l in tree.links
                                       if l.to_node.type == "SEPARATE_COLOR"),
                        "outs": sorted((l.from_socket.name, l.to_socket.name)
                                       for l in tree.links
                                       if l.to_node.type == "GROUP_OUTPUT"),
                    }

                groups = sorted((read(n) for n in mat.node_tree.nodes
                                 if n.type == "GROUP"),
                                key=lambda g: g["name"])
                out = {"pairs": pairs, "groups": groups}
            finally:
                for m in list(bpy.data.materials):
                    bpy.data.materials.remove(m)
                for name in ("g_0d.dds", "g_0t.dds", "g_0s.dds"):
                    img = bpy.data.images.get(name)
                    if img is not None:
                        bpy.data.images.remove(img)
                for g in list(bpy.data.node_groups):
                    bpy.data.node_groups.remove(g)
                ext.unregister()
            return out
        """)
    )
    assert got == {
        "groups": [
            {
                "alphas": {"Diffuse opacity A": 0.0, "Tint mask (A)": 0.0},
                "chain": [
                    [
                        "Diffuse A tint",
                        ["A", "Diffuse B tint:Result"],
                        ["B", ":Diffuse A"],
                        ["Factor", "Diffuse A:Value"],
                    ],
                    [
                        "Diffuse B tint",
                        ["A", "Diffuse G tint:Result"],
                        ["B", ":Diffuse B"],
                        ["Factor", "Diffuse B:Value"],
                    ],
                    [
                        "Diffuse G tint",
                        ["A", "Diffuse R tint:Result"],
                        ["B", ":Diffuse G"],
                        ["Factor", "Diffuse G:Value"],
                    ],
                    [
                        "Diffuse R tint",
                        ["A", ":Diffuse"],
                        ["B", ":Diffuse R"],
                        ["Factor", "Diffuse R:Value"],
                    ],
                ],
                "defaults": {
                    "Diffuse A": [1.0, 1.0, 1.0, 1.0],
                    "Diffuse B": [1.0, 1.0, 1.0, 1.0],
                    "Diffuse G": [1.0, 1.0, 1.0, 1.0],
                    "Diffuse R": [1.0, 1.0, 1.0, 1.0],
                    "Diffuse opacity": [0.0, 0.0, 0.0, 0.0],
                },
                "iface": [
                    ["Diffuse", "NodeSocketColor"],
                    ["Diffuse A", "NodeSocketColor"],
                    ["Diffuse B", "NodeSocketColor"],
                    ["Diffuse G", "NodeSocketColor"],
                    ["Diffuse R", "NodeSocketColor"],
                    ["Diffuse opacity", "NodeSocketColor"],
                    ["Diffuse opacity A", "NodeSocketFloat"],
                    ["Result", "NodeSocketColor"],
                    ["Tint mask (A)", "NodeSocketFloat"],
                    ["Tint mask (RGB)", "NodeSocketColor"],
                ],
                "levels": [
                    ["Diffuse A", [":Diffuse opacity A", ":Tint mask (A)"]],
                    ["Diffuse B", ["Diffuse opacity:Blue", "mask channels:Blue"]],
                    ["Diffuse G", ["Diffuse opacity:Green", "mask channels:Green"]],
                    ["Diffuse R", ["Diffuse opacity:Red", "mask channels:Red"]],
                ],
                "name": "DAO Tint Diffuse",
                "outs": [["Result", "Result"]],
                "seps": [
                    ["Diffuse opacity", "Diffuse opacity", "Color"],
                    ["Tint mask (RGB)", "mask channels", "Color"],
                ],
            },
            {
                "alphas": {"Specular opacity A": 0.0, "Tint mask (A)": 0.0},
                "chain": [
                    [
                        "Specular A tint",
                        ["A", "Specular B tint:Result"],
                        ["B", ":Specular A"],
                        ["Factor", "Specular A:Value"],
                    ],
                    [
                        "Specular B tint",
                        ["A", "Specular G tint:Result"],
                        ["B", ":Specular B"],
                        ["Factor", "Specular B:Value"],
                    ],
                    [
                        "Specular G tint",
                        ["A", "Specular R tint:Result"],
                        ["B", ":Specular G"],
                        ["Factor", "Specular G:Value"],
                    ],
                    [
                        "Specular R tint",
                        ["A", ":Specular"],
                        ["B", ":Specular R"],
                        ["Factor", "Specular R:Value"],
                    ],
                ],
                "defaults": {
                    "Specular A": [1.0, 1.0, 1.0, 1.0],
                    "Specular B": [1.0, 1.0, 1.0, 1.0],
                    "Specular G": [1.0, 1.0, 1.0, 1.0],
                    "Specular R": [1.0, 1.0, 1.0, 1.0],
                    "Specular opacity": [0.0, 0.0, 0.0, 0.0],
                },
                "iface": [
                    ["Result", "NodeSocketColor"],
                    ["Specular", "NodeSocketColor"],
                    ["Specular A", "NodeSocketColor"],
                    ["Specular B", "NodeSocketColor"],
                    ["Specular G", "NodeSocketColor"],
                    ["Specular R", "NodeSocketColor"],
                    ["Specular opacity", "NodeSocketColor"],
                    ["Specular opacity A", "NodeSocketFloat"],
                    ["Tint mask (A)", "NodeSocketFloat"],
                    ["Tint mask (RGB)", "NodeSocketColor"],
                ],
                "levels": [
                    ["Specular A", [":Specular opacity A", ":Tint mask (A)"]],
                    ["Specular B", ["Specular opacity:Blue", "mask channels:Blue"]],
                    ["Specular G", ["Specular opacity:Green", "mask channels:Green"]],
                    ["Specular R", ["Specular opacity:Red", "mask channels:Red"]],
                ],
                "name": "DAO Tint Specular",
                "outs": [["Result", "Result"]],
                "seps": [
                    ["Specular opacity", "Specular opacity", "Color"],
                    ["Tint mask (RGB)", "mask channels", "Color"],
                ],
            },
        ],
        "pairs": [
            ["Alpha", "Color"],
            ["Alpha", "Tint mask (A)"],
            ["Alpha", "Tint mask (A)"],
            ["BSDF", "Surface"],
            ["BSDF", "Surface"],
            ["Color", "Diffuse"],
            ["Color", "Roughness"],
            ["Color", "Roughness"],
            ["Color", "Specular"],
            ["Color", "Specular"],
            ["Color", "Tint mask (RGB)"],
            ["Color", "Tint mask (RGB)"],
            ["Result", "Base Color"],
            ["Result", "Base Color"],
            ["Result", "Color"],
            ["UV", "Vector"],
            ["UV", "Vector"],
            ["UV", "Vector"],
        ],
    }


def test_edited_texture_exports_the_right_way_up():
    # image.pixels is bottom-up, PIL is top-down. Reading a painted image back
    # without undoing the flip writes a V-flipped texture into the game.
    assert run(
        textwrap.dedent("""\
        import io
        import os
        import sys
        import tempfile
        import numpy as np
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            from thedas_io.export import _texture_bytes, remember, reset
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            from PIL import Image
            reset()
            tmp = tempfile.mkdtemp()
            src = Image.new("RGBA", (8, 8), (255, 0, 0, 255))    # top half red
            for y in range(4, 8):                                   # bottom half blue
                for x in range(8):
                    src.putpixel((x, y), (0, 0, 255, 255))
            buf = io.BytesIO()
            src.save(buf, "DDS")
            raw = buf.getvalue()
            path = os.path.join(tmp, "f_0d.dds")
            open(path, "wb").write(raw)
            try:
                image = ext.ui.load_image(path)
                item = remember("f_0d.dds", "texture", None, raw)
                item["objects"] = [image]
                out = {"untouched_is_raw": _texture_bytes(item) is None}

                # paint: fill blender's *bottom* row green, as the brush would
                flat = np.empty(8 * 8 * 4, dtype=np.float32)
                image.pixels.foreach_get(flat)
                px = flat.reshape(8, 8, 4)
                px[0, :] = (0.0, 1.0, 0.0, 1.0)
                image.pixels.foreach_set(flat.reshape(-1))
                image.update()

                encoded = _texture_bytes(item)
                out["encoded"] = encoded is not None
                with Image.open(io.BytesIO(encoded)) as im:
                    im.load()
                    arr = np.asarray(im.convert("RGBA"))
                out["top_left"] = [int(v) for v in arr[0, 0]]
                out["bottom_left"] = [int(v) for v in arr[7, 0]]
            finally:
                reset()
                img = bpy.data.images.get("f_0d.dds")
                if img is not None:
                    bpy.data.images.remove(img)
                ext.unregister()
            return out
        """)
    ) == {
        "untouched_is_raw": True,
        "encoded": True,
        # the brush hit blender's bottom row, so green belongs at the bottom of
        # the file. reading the buffer back as top-down would flip it to the top.
        "top_left": [255, 0, 0, 255],
        "bottom_left": [0, 255, 0, 255],
    }


def test_import_msh_sample():
    assert run(
        textwrap.dedent("""\
        import os
        import sys
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            from thedas_io.export import ITEMS
            from thedas_io.msh.description import MSHReader
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            raw = open(os.path.join("data", "c_corspidr_3.msh"), "rb").read()
            mesh = MSHReader(raw).mesh
            objs = [ext.ui.build_chunk_object(bpy.context, mesh, c, raw, "c_corspidr_3.msh")
                    for c in mesh.chunks]
            try:
                o = objs[0]
                md = o.data
                stashed = ITEMS.get("c_corspidr_3.msh")
                out = {"verts": len(md.vertices), "tris": len(md.polygons),
                       "uvs": len(md.uv_layers), "groups": len(o.vertex_groups),
                       "mapped": len(list(o.get("thedas_io_row_to_vert") or [])),
                       "stashed": stashed is not None
                       and [ob for ob, _ in stashed["objects"]] == objs}
            finally:
                for o in objs:
                    bpy.data.objects.remove(o, do_unlink=True)
                ext.unregister()
            return out
        """)
    ) == {"verts": 330, "tris": 656, "uvs": 1, "groups": 64, "mapped": 1100, "stashed": True}


def test_weld_can_be_turned_off():
    assert run(
        textwrap.dedent("""\
        import os
        import sys
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            from thedas_io.msh.description import MSHReader
            raw = open(os.path.join("data", "c_corspidr_3.msh"), "rb").read()
            m = MSHReader(raw).mesh
            chunk = m.chunks[0]
            welded = ext.ui.build_chunk_object(bpy.context, m, chunk, raw, "w.msh", True)
            split = ext.ui.build_chunk_object(bpy.context, m, chunk, raw, "s.msh", False)
            try:
                out = {
                    "welded_verts": len(welded.data.vertices),
                    "split_verts": len(split.data.vertices),
                    "same_tris": len(welded.data.polygons) == len(split.data.polygons),
                    "welded_mapped": len(list(welded.get("thedas_io_row_to_vert") or [])),
                    "split_mapped": len(list(split.get("thedas_io_row_to_vert") or [])),
                    "split_groups": len(split.vertex_groups),
                    "welded_groups": len(welded.vertex_groups),
                    "welded_unique_pos": len({tuple(round(c, 6) for c in v.co)
                                             for v in welded.data.vertices}),
                    "split_unique_pos": len({tuple(round(c, 6) for c in v.co)
                                            for v in split.data.vertices}),
                    "weld_default": bpy.context.scene.bl_rna.properties[
                        "thedas_io_weld"].default,
                }
            finally:
                for o in (welded, split):
                    bpy.data.objects.remove(o, do_unlink=True)
                ext.unregister()
            return out
        """)
    ) == {
        "welded_verts": 330,
        "split_verts": 1100,
        "same_tris": True,
        "welded_mapped": 1100,
        "split_mapped": 0,
        "welded_groups": 64,
        "split_groups": 64,
        "welded_unique_pos": 330,
        "split_unique_pos": 330,
        "weld_default": True,
    }


def test_import_mmh_pair():
    assert run(
        textwrap.dedent("""\
        import os
        import sys
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            from thedas_io.mmh.description import MMHReader
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            raw = open(os.path.join("data", "c_corspidra_0.mmh"), "rb").read()
            tree = MMHReader(raw).tree
            from thedas_io.msh.description import MSHReader
            mraw = open(os.path.join("data", "c_corspidr_0.msh"), "rb").read()
            smesh = MSHReader(mraw).mesh
            chunks = {}
            for chunk in smesh.chunks:
                chunks[chunk.name] = ext.ui.build_chunk_object(
                    bpy.context, smesh, chunk, mraw, "c_corspidr_0.msh")
            stats = ext.ui.build_hierarchy(bpy.context, tree, chunks)
            try:
                arm = next(o for o in bpy.context.scene.objects if o.type == "ARMATURE")
                bones = arm.data.bones
                gob = bones.get("GOB")
                chain = [gob.name]
                b = gob
                while b.children:
                    b = sorted(b.children, key=lambda x: x.name)[0]
                    chain.append(b.name)
                    if len(chain) > 6:
                        break
                chunk = chunks["C_CORSPIDR_Mesh1"]
                out = {"bones": len(bones), "empties": stats["empties"],
                       "linked": stats["linked"], "missing": stats["missing"],
                       "mesh_nodes": [[n.name, c.name] for n, c in stats["mesh_nodes"]],
                       "chain": chain[:4],
                       "parent": chunk.parent.name if chunk.parent else None,
                       "parent_type": chunk.parent_type,
                       "renamed": sorted(g.name for g in chunk.vertex_groups)[:3],
                       "leftover": [g.name for g in chunk.vertex_groups if g.name.startswith("bone_")]}
            finally:
                for o in list(bpy.context.scene.objects):
                    if o.type in ("ARMATURE", "EMPTY") or o.name.startswith(
                            ("c_corspidra", "C_CORSPIDR", "CrustHook", "GOB")):
                        bpy.data.objects.remove(o, do_unlink=True)
                ext.unregister()
            return out
        """)
    ) == {
        "bones": 68,
        "empties": 16,
        "linked": ["Mesh1"],
        "missing": [],
        "mesh_nodes": [["Mesh1", "C_CORSPIDR_Mesh1"]],
        "chain": ["GOB", "GOD", "Root", "JSpiderButt01"],
        "parent": "c_corspidra_0.mmh",
        "parent_type": "OBJECT",
        "renamed": ["ArmL01", "ArmL02", "ArmL03"],
        "leftover": [],
    }


def test_import_mmh_skin_mapping():
    assert run(
        textwrap.dedent("""\
        import os
        import sys
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            from thedas_io.geometry import bone_names, decode_chunk
            from thedas_io.mmh.description import MMHReader
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            raw = open(os.path.join("data", "c_corspidra_0.mmh"), "rb").read()
            tree = MMHReader(raw).tree
            from thedas_io.msh.description import MSHReader
            mraw = open(os.path.join("data", "c_corspidr_0.msh"), "rb").read()
            smesh = MSHReader(mraw).mesh
            chunks = {}
            for chunk in smesh.chunks:
                chunks[chunk.name] = ext.ui.build_chunk_object(
                    bpy.context, smesh, chunk, mraw, "c_corspidr_0.msh")
            stats = ext.ui.build_hierarchy(bpy.context, tree, chunks)
            try:
                names = bone_names(tree)
                node = next(n for n in tree.walk() if n.kind == "mshh")
                order = node.values.get(6255) or []
                chunk = smesh.chunks[0]
                obj = chunks[chunk.name]
                from thedas_io.geometry import weld_positions
                build = decode_chunk(smesh, chunk)
                groups = build["groups"]
                row_to_vert = weld_positions(build["positions"])[1]
                n = len(obj.data.vertices)
                step = max(1, n // 150)
                mismatches = []
                checked = 0
                for v in range(0, n, step):
                    members = [(w, b) for b, ms in groups.items()
                               for vv, w in ms if row_to_vert[vv] == v]
                    if not members:
                        continue
                    want = names[order[max(members)[1]]]
                    got = max(((g.weight, obj.vertex_groups[g.group].name)
                               for g in obj.data.vertices[v].groups),
                              default=(0.0, None))[1]
                    checked += 1
                    if got != want:
                        mismatches.append([v, want, got])
                out = {"checked": checked > 50, "mismatches": mismatches[:5]}
            finally:
                for o in list(bpy.context.scene.objects):
                    bpy.data.objects.remove(o, do_unlink=True)
                ext.unregister()
            return out
        """)
    ) == {"checked": True, "mismatches": []}


def test_import_usrp_hooks():
    assert run(
        textwrap.dedent("""\
        import os
        import sys
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            from thedas_io.gff40.description import GFFWriter
            from thedas_io.mmh.description import MMHReader
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            from mathutils import Vector
            raw = open(os.path.join("data", "c_corspidra_0.mmh"), "rb").read()
            writer = GFFWriter.from_bytes(raw)
            crst = int.from_bytes(b"crst", "little")
            swapped = 0
            for sd in writer.struct_defs:
                if sd.type_fourcc == crst:
                    sd.type_fourcc = int.from_bytes(b"usrp", "little")
                    swapped += 1
            assert swapped == 1
            uraw = writer.write()
            tree = MMHReader(uraw).tree
            assert all(n.kind != "crst" for n in tree.walk())
            from thedas_io.msh.description import MSHReader
            mraw = open(os.path.join("data", "c_corspidr_0.msh"), "rb").read()
            smesh = MSHReader(mraw).mesh
            chunks = {}
            for chunk in smesh.chunks:
                chunks[chunk.name] = ext.ui.build_chunk_object(
                    bpy.context, smesh, chunk, mraw, "c_corspidr_0.msh")
            stats = ext.ui.build_hierarchy(bpy.context, tree, chunks)
            try:
                from thedas_io.export import export_bytes, remember
                from thedas_io.geometry import flatten
                reg = remember("u.mmh", "mmh", tree, uraw)
                reg["hosts"] = stats["hosts"]
                same = export_bytes(reg) == uraw
                hook = sorted((o for o in bpy.context.scene.objects
                               if o.type == "EMPTY"), key=lambda o: o.name)[0]
                before = tuple(hook.matrix_world.translation)
                hook.matrix_world.translation = tuple(
                    Vector(before) + Vector((0.05, 0.0, 0.0)))
                moved_raw = export_bytes(reg)
                want = {n.name: loc for n, _, loc, _, _ in flatten(tree) if n.name}
                got = {n.name: loc for n, _, loc, _, _ in
                       flatten(MMHReader(moved_raw).tree) if n.name}
                moved = all(abs(a - b) < 1e-4 for a, b in zip(
                    got[hook.name], (before[0] + 0.05, before[1], before[2])))
                kept = all(got[k] == want[k] for k in want if k != hook.name)
                out = {"bones": stats["bones"], "empties": stats["empties"],
                       "same": same, "moved": moved and moved_raw != uraw,
                       "kept": kept}
            finally:
                for o in list(bpy.context.scene.objects):
                    bpy.data.objects.remove(o, do_unlink=True)
                ext.unregister()
            return out
        """)
    ) == {"bones": 68, "empties": 16, "same": True, "moved": True, "kept": True}


_SETUP = textwrap.dedent("""\
    import io
    import os
    import shutil
    import sys
    import tempfile
    def setup():
        sys.path.insert(0, "src")
        import thedas_io as ext
        from thedas_io.asset_db.scanner import scan
        from thedas_io.erf.description import ERFWriter
        from PIL import Image
        tmp = tempfile.mkdtemp()
        shutil.copy(os.path.join("data", "c_corspidr_3.msh"), os.path.join(tmp, "x.msh"))
        for name, color in (("x_0d.dds", (200, 100, 50, 255)),
                            ("x_0n.dds", (128, 128, 128, 128))):
            buf = io.BytesIO()
            Image.new("RGBA", (8, 8), color).save(buf, "DDS")
            open(os.path.join(tmp, name), "wb").write(buf.getvalue())
        open(os.path.join(tmp, "x.mao"), "w").write(
            '<MaterialObject Name="X"><Material Name="x.mat"></Material>'
            '<DefaultSemantic Name="Default"></DefaultSemantic>'
            '<Texture Name="a" ResName="x_0d.dds"></Texture>'
            '<Texture Name="b" ResName="x_0n.dds"></Texture>'
            '<Vector4f Name="v" value="1 2 3 4"></Vector4f></MaterialObject>')
        w = ERFWriter()
        w.add_entry("x.msh", open(os.path.join(tmp, "x.msh"), "rb").read())
        with open(os.path.join(tmp, "p.erf"), "wb") as f:
            f.write(w.write())
        db = os.path.join(tmp, "t.sqlite")
        scan(tmp, db)
        try:
            ext.unregister()
        except Exception:
            pass
        ext.register()
        import bpy
        sc = bpy.context.scene
        sc.thedas_io_db_path = db
        bpy.ops.thedas_io.refresh_assets()
        for i, item in enumerate(sc.thedas_io_assets):
            if item.filename == "x.msh":
                sc.thedas_io_index = i
                bpy.ops.thedas_io.import_asset()
                break  # loose + archive rows share a filename; import once
        return tmp

    def cleanup():
        import thedas_io as ext
        import bpy
        for o in list(bpy.context.scene.objects):
            bpy.data.objects.remove(o, do_unlink=True)
        for m in list(bpy.data.materials):
            bpy.data.materials.remove(m)
        for name in ("x_0d.dds", "x_0n.dds"):
            img = bpy.data.images.get(name)
            if img is not None:
                bpy.data.images.remove(img)
        ext.unregister()
    """)


def test_import_material_diagnostics():
    assert run(
        _SETUP
        + textwrap.dedent("""\
        def main():
            tmp = setup()
            import thedas_io as ext
            import bpy
            try:
                notes = []
                mat = ext.ui.apply_materials(os.path.join(tmp, "missing.mao"), [],
                                             notes=notes)
                open(os.path.join(tmp, "bad.mao"), "w").write(
                    '<MaterialObject Name="B"><Material Name="b.mat"></Material>'
                    '<DefaultSemantic Name="Default"></DefaultSemantic>'
                    '<Texture Name="a" ResName="x_0d.dds"></Texture>'
                    '<Texture Name="b" ResName="nope.dds"></Texture>'
                    '<Vector4f Name="v" value="1 2 3 4"></Vector4f></MaterialObject>')
                notes2 = []
                mat2 = ext.ui.apply_materials(os.path.join(tmp, "bad.mao"), [],
                                              notes=notes2)
                from PIL import Image
                buf = io.BytesIO()
                Image.new("RGBA", (8, 8), (10, 20, 30, 255)).save(buf, "DDS")
                open(os.path.join(tmp, "x_0t.dds"), "wb").write(buf.getvalue())
                open(os.path.join(tmp, "tint.mao"), "w").write(
                    '<MaterialObject Name="T"><Material Name="t.mat"></Material>'
                    '<DefaultSemantic Name="ArmourSkinTint"></DefaultSemantic>'
                    '<Texture Name="mml_tDiffuse" ResName="x_0d.dds"></Texture>'
                    '<Texture Name="mml_tTintMask" ResName="x_0t.dds"></Texture>'
                    '</MaterialObject>')
                notes3 = []
                mat3 = ext.ui.apply_materials(os.path.join(tmp, "tint.mao"), [],
                                              notes=notes3)
                out = {"mat": mat, "notes": notes,
                       "mat2": mat2.name if mat2 else None, "notes2": notes2,
                       "mat3": mat3.name if mat3 else None, "notes3": notes3,
                       "props": list(mat2["v"]) if mat2 and "v" in mat2 else []}
                texes = [n for n in mat2.node_tree.nodes if n.type == "TEX_IMAGE"] \
                    if mat2 else []
                ph = next((n for n in texes if n.image is not None
                           and n.image.name == "nope.dds"), None)
                out["placeholder"] = None if ph is None else {
                    "tag": ph.image.get("thedas_io_missing"),
                    "px": list(ph.image.pixels[:4])}
            finally:
                cleanup()
            return out
        """)
    ) == {
        "mat": None,
        "notes": ["MAO not found: missing.mao (scan its package first)"],
        "mat2": "B",
        "notes2": ["bad.mao: textures not found: nope.dds"],
        "mat3": "T",
        # a missing <model>.tnt is normal: tints are named by item variation
        "notes3": [],
        "props": [1, 2, 3, 4],
        "placeholder": {"tag": "nope.dds", "px": [1.0, 0.0, 1.0, 1.0]},
    }


def test_import_msh_with_material():
    assert run(
        _SETUP
        + textwrap.dedent("""\
        def main():
            tmp = setup()
            import bpy
            try:
                objs = [o for o in bpy.context.scene.objects if o.name == "C_CORSPIDR_Mesh1"]
                mat = objs[0].data.materials[0] if objs else None
                out = {"mat": mat.name if mat else None,
                       "links": sorted(l.to_socket.name for l in mat.node_tree.links) if mat else [],
                       "props": list(mat["v"]) if mat and "v" in mat else []}
            finally:
                cleanup()
            return out
        """)
    ) == {
        "mat": "X",
        "links": [
            "Base Color",
            "Base Color",
            "Color",
            "Normal",
            "Normal",
            "Surface",
            "Surface",
            "Vector",
            "Vector",
        ],
        "props": [1.0, 2.0, 3.0, 4.0],
    }


def test_export_untouched_roundtrip():
    assert run(
        _SETUP
        + textwrap.dedent("""\
        def main():
            tmp = setup()
            import thedas_io.export as ex
            import bpy
            out_dir = os.path.join(tmp, "out")
            try:
                res = sorted(bpy.ops.thedas_io.export_assets(directory=out_dir))
                names = sorted(ex.ITEMS)
                same = {n: open(os.path.join(out_dir, n), "rb").read()
                        == open(os.path.join(tmp, n), "rb").read() for n in names}
            finally:
                cleanup()
            return {"res": res, "names": names, "same": same}
        """)
    ) == {
        "res": ["FINISHED"],
        "names": ["x.mao", "x.msh", "x_0d.dds", "x_0n.dds"],
        "same": {"x.mao": True, "x.msh": True, "x_0d.dds": True, "x_0n.dds": True},
    }


def test_tangent_recompute_matches_stored():
    """Gate: Blender MikkTSpace == game tangent convention on untouched data.

    Recomputes loop tangents on a fresh import and diffs against the stored
    tangent/binormal rows. Mean agreement must be tight (a convention error
    - flipped signs, swapped axes - lands near 1.0-2.0, not noise); maxima
    are not gated because degenerate-UV islands legitimately differ between
    tangent algorithms. Frames must be unit triplets on average with w
    uniformly 1.0. If the means ever fail, _patch_tangents must fall back
    to keep-source-bytes, not ship inverted shading.
    """
    out = run(
        _SETUP
        + textwrap.dedent("""\
        def main():
            import math
            import os
            import sys
            sys.path.insert(0, "src")
            import thedas_io as ext
            from thedas_io.export import _loop_tangents
            from thedas_io.geometry import decode_chunk
            from thedas_io.msh.description import MSHReader
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            raw = open(os.path.join("data", "c_corspidr_3.msh"), "rb").read()
            mesh = MSHReader(raw).mesh
            objs = [ext.ui.build_chunk_object(bpy.context, mesh, c, raw, "c_corspidr_3.msh")
                    for c in mesh.chunks]
            try:
                obj = objs[0]
                build = decode_chunk(mesh, mesh.chunks[0])
                row_loop = {}
                for i, poly in enumerate(obj.data.polygons):
                    for j, r in enumerate(build["triangles"][i]):
                        row_loop.setdefault(r, poly.loop_start + j)
                got = _loop_tangents(obj.data, row_loop)
                diffs, units, dots, ws = [], [], [], []
                for r, (t, b) in got.items():
                    wt = build["tangents"][6][r]
                    wb = build["tangents"][7][r]
                    diffs.extend([abs(h - w) for h, w in zip(t, wt[:3])])
                    diffs.extend([abs(h - w) for h, w in zip(b, wb[:3])])
                    ws.extend([wt[3], wb[3]])
                    n = build["normals"][r]
                    units.append(abs(math.dist(t, (0, 0, 0)) - 1.0))
                    units.append(abs(math.dist(b, (0, 0, 0)) - 1.0))
                    dots.append(abs(t[0] * n[0] + t[1] * n[1] + t[2] * n[2]))
                out = {"rows": len(got),
                       "mean": round(sum(diffs) / len(diffs), 4),
                       "unit_mean": round(sum(units) / len(units), 6),
                       "ortho_mean": round(sum(dots) / len(dots), 6),
                       "ortho_max": round(max(dots), 4),
                       "w": sorted(set(w for w in ws))}
            finally:
                for o in objs:
                    bpy.data.objects.remove(o, do_unlink=True)
                ext.unregister()
            return out
        """)
    )
    assert out["rows"] == 1100
    assert out["mean"] < 0.2  # convention failure reads ~1.0, not noise
    assert out["unit_mean"] < 0.01  # degenerate-UV rows excluded from max
    assert out["ortho_mean"] < 0.05
    assert out["w"] == [1.0]


def test_export_edited_items():
    assert run(
        _SETUP
        + textwrap.dedent("""\
        def _compare(src_path, out_path):
            from thedas_io.geometry import decode_chunk, weld_positions
            from thedas_io.msh.description import MSHReader
            a = MSHReader(open(src_path, "rb").read()).mesh
            b = MSHReader(open(out_path, "rb").read()).mesh
            da = decode_chunk(a, a.chunks[0])
            db = decode_chunk(b, b.chunks[0])

            def drift(pairs, tol=1e-6):
                return all(abs(x - y) <= tol for pa, pb in pairs for x, y in zip(pa, pb))

            # the moved Blender vert fans out to every twin row on export
            _, mp = weld_positions(da["positions"])
            moved_rows = [r for r in range(len(da["positions"])) if mp[r] == 0]
            pos = [(da["positions"][r], db["positions"][r])
                   for r in range(len(da["positions"])) if r not in moved_rows]
            twins = [(da["positions"][r], db["positions"][r]) for r in moved_rows]
            # tangent frames follow positions/normals: rows whose frame
            # drifted (the edit plus its tilted neighbors) get recomputed
            # values, the rest keep source bytes exactly
            reframed = {
                r
                for r in range(len(da["positions"]))
                if max(abs(a - b) for a, b in
                       zip(db["positions"][r], da["positions"][r])) > 1e-6
                or (any(da["normals"][r])
                    and max(abs(a - b) for a, b in
                            zip(db["normals"][r], da["normals"][r])) > 2e-3)
            }
            uv = [list(zip(da["uvs"][k], db["uvs"][k])) for k in sorted(da["uvs"])]

            def flat(groups):
                return {(b, v): w for b, members in groups.items() for v, w in members}

            skin_a, skin_b = flat(da["groups"]), flat(db["groups"])
            mx = [max(p[i] for p in db["positions"]) for i in range(3)]
            bounds = b.chunks[0].bounds
            return {"counts": (len(db["positions"]), len(db["triangles"]))
                    == (len(da["positions"]), len(da["triangles"])),
                    "moved": abs(db["positions"][0][0] - (da["positions"][0][0] + 0.05)) < 5e-3,
                    "twins": (len(moved_rows) > 1
                              and all(abs(pb[0] - (pa[0] + 0.05)) < 5e-3
                                      for pa, pb in twins)),
                    "others": drift(pos),
                    "tris": da["triangles"] == db["triangles"],
                    "uv": all(drift(layer) for layer in uv),
                    "tangent": (set(da["tangents"]) == set(db["tangents"])
                                == {6, 7} and all(
                                    da["tangents"][u][r] == db["tangents"][u][r]
                                    for u in (6, 7)
                                    for r in range(len(da["positions"]))
                                    if r not in reframed)),
                    "tangent_fresh": any(
                        da["tangents"][u][r] != db["tangents"][u][r]
                        for u in (6, 7) for r in reframed),
                    "groups": skin_a.keys() == skin_b.keys()
                    and all(abs(skin_a[k] - skin_b[k]) <= 1e-3 for k in skin_a),
                    "bounds": all(abs(bounds[8018][i] - mx[i]) <= 1e-6 for i in range(3))}

        def main():
            tmp = setup()
            import numpy as np
            import bpy
            from PIL import Image
            img = bpy.data.images["x_0d.dds"]
            px = np.empty(len(img.pixels), dtype=np.float32)
            img.pixels.foreach_get(px)
            px[:4] = (0.0, 1.0, 0.0, 1.0)
            img.pixels.foreach_set(px)
            obj = bpy.data.objects["C_CORSPIDR_Mesh1"]
            obj.data.vertices[0].co[0] += 0.05
            obj.data.update()
            out_dir = os.path.join(tmp, "out")
            try:
                res = sorted(bpy.ops.thedas_io.export_assets(directory=out_dir))
                same = {n: open(os.path.join(out_dir, n), "rb").read()
                        == open(os.path.join(tmp, n), "rb").read()
                        for n in ("x.mao", "x.msh", "x_0d.dds", "x_0n.dds")}
                dds = Image.open(os.path.join(out_dir, "x_0d.dds"))
                dds.load()
                geo = _compare(os.path.join(tmp, "x.msh"), os.path.join(out_dir, "x.msh"))
            finally:
                cleanup()
            return {"res": res, "same": same, "dds": [dds.format, list(dds.size)], "geo": geo}
        """)
    ) == {
        "res": ["FINISHED"],
        "same": {"x.mao": True, "x.msh": False, "x_0d.dds": False, "x_0n.dds": True},
        "dds": ["DDS", [8, 8]],
        "geo": {
            "counts": True,
            "moved": True,
            "twins": True,
            "others": True,
            "tris": True,
            "uv": True,
            "tangent": True,
            "tangent_fresh": True,
            "groups": True,
            "bounds": True,
        },
    }


def test_export_edited_mao():
    assert run(
        _SETUP
        + textwrap.dedent("""\
        def main():
            tmp = setup()
            import bpy
            from thedas_io.materials import parse_mao
            mat = bpy.data.materials["X"]
            mat["v"] = [9.0, 8.0, 7.0, 6.0]
            alt = bpy.data.images["x_0d.dds"].copy()
            alt.name = "alt_0d.dds"
            swapped = None
            for node in mat.node_tree.nodes:
                if (node.type == "TEX_IMAGE" and node.image is not None
                        and node.image.name == "x_0d.dds"):
                    node.image = alt
                    swapped = node.name
            out_dir = os.path.join(tmp, "out")
            try:
                res = sorted(bpy.ops.thedas_io.export_assets(directory=out_dir))
                out = parse_mao(open(os.path.join(out_dir, "x.mao"),
                                     encoding="utf-8").read())
                same_msh = open(os.path.join(out_dir, "x.msh"), "rb").read() == open(
                    os.path.join(tmp, "x.msh"), "rb").read()
                same_dds = open(os.path.join(out_dir, "x_0d.dds"), "rb").read() == open(
                    os.path.join(tmp, "x_0d.dds"), "rb").read()
            finally:
                cleanup()
            return {"res": res, "swapped": swapped is not None,
                    "vectors": out["vectors"], "textures": out["textures"],
                    "same_msh": same_msh, "same_dds": same_dds}
        """)
    ) == {
        "res": ["FINISHED"],
        "swapped": True,
        "vectors": {"v": [9.0, 8.0, 7.0, 6.0]},
        "textures": {"a": "alt_0d.dds", "b": "x_0n.dds"},
        "same_msh": True,
        "same_dds": True,
    }


def test_import_mmh_material_by_6001():
    assert run(
        textwrap.dedent("""\
        import os
        import shutil
        import sys
        import tempfile
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            from thedas_io.asset_db.scanner import scan
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            tmp = tempfile.mkdtemp()
            shutil.copy(os.path.join("data", "c_corspidra_0.mmh"),
                        os.path.join(tmp, "y.mmh"))
            shutil.copy(os.path.join("data", "c_corspidr_0.msh"),
                        os.path.join(tmp, "c_corspidr_0.msh"))
            open(os.path.join(tmp, "c_corspidr.mao"), "w").write(
                '<MaterialObject Name="M6001"><Material Name="m.mat"></Material>'
                '<DefaultSemantic Name="Default"></DefaultSemantic>'
                '<Vector4f Name="v" value="1 2 3 4"></Vector4f></MaterialObject>')
            db = os.path.join(tmp, "t.sqlite")
            scan(tmp, db)
            sc = bpy.context.scene
            sc.thedas_io_db_path = db
            bpy.ops.thedas_io.refresh_assets()
            res = None
            for i, item in enumerate(sc.thedas_io_assets):
                if item.filename == "y.mmh":
                    sc.thedas_io_index = i
                    res = sorted(bpy.ops.thedas_io.import_asset())
            try:
                obj = bpy.data.objects["C_CORSPIDR_Mesh1"]
                mat = obj.data.materials[0] if obj.data.materials else None
                out = {"mat": mat.name if mat else None,
                       "props": list(mat["v"]) if mat and "v" in mat else []}
            finally:
                for o in list(bpy.context.scene.objects):
                    bpy.data.objects.remove(o, do_unlink=True)
                ext.unregister()
            return {"res": res, "mat": out["mat"], "props": out["props"]}
        """)
    ) == {"res": ["FINISHED"], "mat": "M6001", "props": [1, 2, 3, 4]}


def test_reopening_restores_the_export_registry():
    """The reported bug: a reopened .blend says "Nothing imported yet".

    The registry is Python-side, so it is written into the scene as a JSON
    descriptor of names and re-resolved from the asset database on load.
    """
    first = run(
        _MMH_SETUP
        + textwrap.dedent("""\
        def main():
            from types import SimpleNamespace
            from typing import Any, cast
            tmp, res = mmh_setup()
            try:
                import bpy
                from thedas_io.export import ITEMS
                from thedas_io.ui import _store_registry
                _store_registry(bpy.context.scene)
                bpy.ops.wm.save_as_mainfile(
                    filepath=os.path.join(tmp, "scene.blend"))
                return {"blend": os.path.join(tmp, "scene.blend"),
                        "db": bpy.context.scene.thedas_io_db_path,
                        "items": sorted(ITEMS)}
            finally:
                mmh_cleanup()
        """)
    )
    assert first["items"], "the import should have registered something"
    again = run(
        textwrap.dedent("""\
        import os
        import sys
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            ext.register()          # so the load_post handler is installed
            import bpy
            bpy.ops.wm.open_mainfile(filepath=r"%s")
            from thedas_io.export import ITEMS, export_all
            scene = bpy.context.scene
            out = os.path.join(os.path.dirname(bpy.data.filepath), "out")
            scene.thedas_io_export_dir = out
            from thedas_io.ui import _sync_export_items
            _sync_export_items(scene)
            written, errors = export_all(out, scene.thedas_io_export_tint,
                                        scene.thedas_io_tint_name)
            return {"db": scene.thedas_io_db_path,
                    "items": sorted(ITEMS),
                    "result": sorted(written),
                    "errors": errors}
        """)
        % first["blend"].replace("\\", "\\\\")
    )
    assert again["db"] == first["db"]
    assert again["items"] == first["items"]  # the registry came back
    assert again["errors"] == []  # and every resource re-encodes
    assert "c_corspidra_0.mmh" in again["result"]
    assert "c_corspidr_0.msh" in again["result"]


def test_external_edit_reload_cycle():
    """import -> save -> edit the file -> reload -> export sees the edit.

    The pixels are packed into the .blend so reopening works, and the file in
    thedas_io_textures/ is re-read on demand because a packed image ignores
    image.reload(). Export never reads the file: it compares stock bytes to
    these pixels, so the cache may be any format Pillow reads.
    """
    assert run(
        textwrap.dedent("""\
        import io
        import os
        import sys
        import tempfile
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            from types import SimpleNamespace
            from PIL import Image
            project = tempfile.mkdtemp()
            bpy.ops.wm.save_as_mainfile(
                filepath=os.path.join(project, "scene.blend"))
            src = os.path.join(project, "src")
            os.makedirs(src, exist_ok=True)
            path = os.path.join(src, "p_0d.dds")
            buf = io.BytesIO()
            Image.new("RGBA", (4, 4), (64, 64, 64, 255)).save(buf, "DDS")
            open(path, "wb").write(buf.getvalue())
            out = {}
            try:
                img = ext.ui.load_image(path)
                out["packed"] = img.packed_file is not None
                out["before"] = [round(v, 3) for v in list(img.pixels[:4])]

                # an external edit, saved as PNG - a different format on purpose
                cached = os.path.join(project, "thedas_io_textures", "p_0d.dds")
                buf2 = io.BytesIO()
                Image.new("RGBA", (4, 4), (200, 10, 10, 255)).save(buf2, "PNG")
                open(cached, "wb").write(buf2.getvalue())

                # nothing changes until the reload
                out["stale"] = [round(v, 3) for v in list(img.pixels[:4])]
                ext.ui.reload_textures()
                out["after"] = [round(v, 3) for v in list(img.pixels[:4])]
                out["still_packed"] = img.packed_file is not None

                # and the export must notice the difference
                from thedas_io.export import export_all
                out_dir = os.path.join(project, "out")
                _written, out["errors"] = export_all(out_dir)
                out["exported_changed"] = (
                    open(os.path.join(out_dir, "p_0d.dds"), "rb").read()
                    != open(path, "rb").read())
            finally:
                for im in list(bpy.data.images):
                    if im.name == "p_0d.dds":
                        bpy.data.images.remove(im)
                ext.unregister()
            return out
        """)
    ) == {
        "packed": True,
        "before": [0.251, 0.251, 0.251, 1.0],
        "stale": [0.251, 0.251, 0.251, 1.0],  # untouched until reload
        "after": [0.784, 0.039, 0.039, 1.0],  # PNG edit, read back
        "still_packed": True,
        "exported_changed": True,
        "errors": [],
    }


def test_reload_works_after_reopening_the_blend():
    """The reported bug: 'Reloaded 0 texture(s)' after reopening.

    Reopening restores the packed images but leaves the import registry
    empty, so reload must find textures from bpy.data.images instead.
    """
    first = run(
        textwrap.dedent("""\
        import io
        import os
        import sys
        import tempfile
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            from PIL import Image
            project = tempfile.mkdtemp()
            bpy.ops.wm.save_as_mainfile(
                filepath=os.path.join(project, "scene.blend"))
            src = os.path.join(project, "src")
            os.makedirs(src, exist_ok=True)
            path = os.path.join(src, "p_0d.dds")
            buf = io.BytesIO()
            Image.new("RGBA", (4, 4), (64, 64, 64, 255)).save(buf, "DDS")
            open(path, "wb").write(buf.getvalue())
            img = ext.ui.load_image(path)
            # the material needs a real user (a mesh) or Blender purges it,
            # and the packed image with it
            bpy.ops.mesh.primitive_cube_add()
            cube = bpy.context.active_object
            mat = bpy.data.materials.new("M")
            mat.use_nodes = True
            mat.node_tree.nodes.new("ShaderNodeTexImage").image = img
            cube.data.materials.append(mat)
            bpy.ops.wm.save_as_mainfile(   # now save it for real
                filepath=os.path.join(project, "scene.blend"))
            return {"blend": os.path.join(project, "scene.blend"),
                    "cache": os.path.join(project, "thedas_io_textures")}
        """)
    )
    # a fresh Blender: packed images restored, ITEMS empty
    again = run(
        textwrap.dedent("""\
        import io
        import os
        import sys
        def main():
            sys.path.insert(0, "src")
            import bpy
            from PIL import Image
            bpy.ops.wm.open_mainfile(filepath=r"%s")
            import thedas_io.ui as ui
            from thedas_io.export import ITEMS
            img = bpy.data.images.get("p_0d.dds")
            registry = len([i for i in ITEMS.values() if i.get("kind") == "texture"])
            # an external edit, in PNG form again
            buf = io.BytesIO()
            Image.new("RGBA", (4, 4), (10, 200, 20, 255)).save(buf, "PNG")
            open(os.path.join(r"%s", "p_0d.dds"), "wb").write(buf.getvalue())
            done, missing, failed = ui.reload_textures()
            after = bpy.data.images.get("p_0d.dds")
            return {"registry": registry,
                    "reloaded": done,
                    "failed": failed,
                    "found": [n for _i, n in ui._texture_images()],
                    "after": ([round(v, 3) for v in list(after.pixels[:4])]
                              if after else None)}
        """)
        % (first["blend"].replace("\\", "\\\\"), first["cache"].replace("\\", "\\\\"))
    )
    assert again["registry"] == 0  # the registry really is empty
    assert again["found"] == ["p_0d.dds"]  # discovered from bpy.data.images
    assert again["reloaded"] == ["p_0d.dds"]  # reload still found it
    assert again["failed"] == []
    # 10,200,20 through a PNG round trip: exact in R and G, B off by one step
    assert again["after"] == [0.039, 0.784, 0.078, 1.0]


def test_reopening_the_blend_keeps_the_packed_texture():
    # The pixels live in the .blend, so no cache file is needed to reopen.
    first = run(
        textwrap.dedent("""\
        import io
        import os
        import sys
        import tempfile
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            from PIL import Image
            project = tempfile.mkdtemp()
            src = os.path.join(project, "src")
            os.makedirs(src, exist_ok=True)
            path = os.path.join(src, "p_0d.dds")
            buf = io.BytesIO()
            Image.new("RGBA", (4, 4), (64, 64, 64, 255)).save(buf, "DDS")
            open(path, "wb").write(buf.getvalue())
            img = ext.ui.load_image(path)
            mat = bpy.data.materials.new("M")
            mat.use_nodes = True
            mat.node_tree.nodes.new("ShaderNodeTexImage").image = img
            # delete the cache: the .blend alone must carry the pixels
            import shutil
            shutil.rmtree(os.path.join(project, "thedas_io_textures"), ignore_errors=True)
            bpy.ops.wm.save_as_mainfile(
                filepath=os.path.join(project, "scene.blend"))
            return {"packed": img.packed_file is not None,
                    "blend": os.path.join(project, "scene.blend")}
        """)
    )
    assert first["packed"] is True
    again = run(
        textwrap.dedent("""\
        def main():
            import bpy
            bpy.ops.wm.open_mainfile(filepath=r"%s")
            img = bpy.data.images.get("p_0d.dds")
            if img is None:
                return {"found": False}
            return {"found": True,
                    "first": [round(v, 3) for v in list(img.pixels[:4])]}
        """)
        % first["blend"].replace("\\", "\\\\")
    )
    # the cache was deleted before saving, so these pixels came from the .blend
    assert again == {"found": True, "first": [0.251, 0.251, 0.251, 1.0]}


def test_export_edited_normal():
    assert run(
        _SETUP
        + textwrap.dedent("""\
        def main():
            tmp = setup()
            import numpy as np
            import bpy
            from PIL import Image
            img = bpy.data.images["x_0n.dds"]
            px = np.empty(len(img.pixels), dtype=np.float32)
            img.pixels.foreach_get(px)
            px.reshape(-1, 4)[:] = (1.0, 127.0 / 255.0, 128.0 / 255.0, 1.0)
            img.pixels.foreach_set(px)
            out_dir = os.path.join(tmp, "out")
            try:
                res = sorted(bpy.ops.thedas_io.export_assets(directory=out_dir))
                same = {n: open(os.path.join(out_dir, n), "rb").read()
                        == open(os.path.join(tmp, n), "rb").read()
                        for n in ("x.mao", "x.msh", "x_0d.dds", "x_0n.dds")}
                got = Image.open(os.path.join(out_dir, "x_0n.dds"))
                got.load()
                rgba = got.convert("RGBA")
                w, h = rgba.size
                ch = [rgba.split()[i].getdata() for i in range(4)]
                import statistics as st
                stats = [[round(min(c)), round(max(c))] for c in ch]
            finally:
                cleanup()
            return {"res": res, "same": same, "size": [w, h], "stats": stats}
        """)
    ) == {
        "res": ["FINISHED"],
        "same": {"x.mao": True, "x.msh": True, "x_0d.dds": True, "x_0n.dds": False},
        "size": [8, 8],
        "stats": [[128, 128], [128, 128], [128, 128], [255, 255]],
    }


_MMH_SETUP = textwrap.dedent("""\
    import os
    import sys
    import tempfile
    def mmh_setup():
        sys.path.insert(0, "src")
        import thedas_io as ext
        from thedas_io.asset_db.scanner import scan
        from thedas_io.erf.description import ERFWriter
        tmp = tempfile.mkdtemp()
        for archive, entries in (("modelhierarchies.erf", ["c_corspidra_0.mmh"]),
                                 ("modelmeshdata.erf", ["c_corspidr_0.msh"])):
            w = ERFWriter()
            for name in entries:
                w.add_entry(name, open(os.path.join("data", name), "rb").read())
            open(os.path.join(tmp, archive), "wb").write(w.write())
        db = os.path.join(tmp, "t.sqlite")
        scan(tmp, db)
        try:
            ext.unregister()
        except Exception:
            pass
        ext.register()
        import bpy
        sc = bpy.context.scene
        sc.thedas_io_db_path = db
        bpy.ops.thedas_io.refresh_assets()
        res = None
        for i, item in enumerate(sc.thedas_io_assets):
            if item.filename == "c_corspidra_0.mmh":
                sc.thedas_io_index = i
                res = sorted(bpy.ops.thedas_io.import_asset())
        return tmp, res

    def mmh_cleanup():
        import thedas_io as ext
        import bpy
        for o in list(bpy.context.scene.objects):
            bpy.data.objects.remove(o, do_unlink=True)
        for m in list(bpy.data.materials):
            bpy.data.materials.remove(m)
        ext.unregister()
    """)


def test_export_untouched_mmh():
    assert run(
        _MMH_SETUP
        + textwrap.dedent("""\
        def main():
            tmp, res = mmh_setup()
            import bpy
            out_dir = os.path.join(tmp, "out")
            try:
                from thedas_io.export import ITEMS
                exp = sorted(bpy.ops.thedas_io.export_assets(directory=out_dir))
                names = sorted(ITEMS)
                same = {n: open(os.path.join(out_dir, n), "rb").read()
                        == open(os.path.join("data", n), "rb").read() for n in names}
                stats = {"objects": len(bpy.context.scene.objects),
                         "bones": sum(len(o.data.bones) for o in bpy.context.scene.objects
                                      if o.type == "ARMATURE")}
            finally:
                mmh_cleanup()
            return {"res": res, "exp": exp, "names": names, "same": same, "stats": stats}
        """)
    ) == {
        "res": ["FINISHED"],
        "exp": ["FINISHED"],
        "names": ["c_corspidr_0.msh", "c_corspidra_0.mmh"],
        "same": {"c_corspidr_0.msh": True, "c_corspidra_0.mmh": True},
        "stats": {"objects": 18, "bones": 68},
    }


def test_imported_rig_is_internally_consistent():
    # everything the rig needs to be right at once: heads, frame axes, handedness,
    # parenting, naming and the export tags. two real bugs slipped past the byte
    # identity tests, both only visible here.
    assert run(
        _MMH_SETUP
        + textwrap.dedent("""\
        def main():
            import math
            mmh_setup()  # puts src on sys.path, so import after it
            import bpy
            from thedas_io.geometry import bone_frame, flatten
            from thedas_io.mmh.description import load
            arm = next(o for o in bpy.context.scene.objects if o.type == "ARMATURE")
            bones = {b.name: b for b in arm.data.bones}
            rows = flatten(load(os.path.join("data", "c_corspidra_0.mmh")))
            parents = {id(n): p for n, p, _, _, _ in rows}
            out = {"count": len(bones), "dupes": [], "zero": [], "head_err": 0.0,
                   "frame_err": 0.0, "left_handed": 0, "bad_parent": 0, "untagged": 0}
            for n, _p, l, q, _ in rows:
                if n.kind != "node" or not n.name or n.name not in bones:
                    continue
                b = bones[n.name]
                out["head_err"] = max(out["head_err"],
                                      math.dist(tuple(l), tuple(b.head_local)))
                m = b.matrix_local.to_3x3()
                got = [(m[0][i], m[1][i], m[2][i]) for i in range(3)]
                for k in range(3):
                    fa, ga = bone_frame(q)[k], got[k]
                    out["frame_err"] = max(out["frame_err"], math.degrees(
                        math.acos(max(-1.0, min(1.0, sum(fa[i] * ga[i] for i in range(3)))))))
                x, y, z = got
                det = (x[0] * (y[1] * z[2] - y[2] * z[1])
                       - x[1] * (y[0] * z[2] - y[2] * z[0])
                       + x[2] * (y[0] * z[1] - y[1] * z[0]))
                if det < 0:
                    out["left_handed"] += 1
                if b.name.rsplit(".", 1)[-1].isdigit():
                    out["dupes"].append(b.name)
                if b.length < 1e-6:
                    out["zero"].append(b.name)
                anc = parents[id(n)]
                while anc is not None and anc.kind != "node":
                    anc = parents[id(anc)]
                want = anc.name if (anc is not None and anc.name) else None
                if want != (b.parent.name if b.parent else None):
                    out["bad_parent"] += 1
            out["untagged"] = sum(1 for p in arm.pose.bones
                                  if p.get("thedas_io_node") is None)
            out["head_err"] = round(out["head_err"], 4)
            out["frame_err"] = round(out["frame_err"], 1)
            mmh_cleanup()
            return out
    """)
    ) == {
        "count": 68,
        "dupes": [],
        "zero": [],
        "head_err": 0.0,
        "frame_err": 0.1,
        "left_handed": 0,
        "bad_parent": 0,
        "untagged": 0,
    }


_PHY_SETUP = textwrap.dedent("""\
    import os
    import shutil
    import sys
    import tempfile
    def phy_setup():
        sys.path.insert(0, "src")
        import thedas_io as ext
        tmp = tempfile.mkdtemp()
        for name in ("qm_uhm_basb_0.mmh", "qm_uhm_basb_0.phy"):
            shutil.copy(os.path.join("data", name), os.path.join(tmp, name))
        ext.register()
        # the experimental switch lives on the loaded extension's prefs
        import bpy
        for _addon in bpy.context.preferences.addons.values():
            _prefs = getattr(_addon, "preferences", None)
            if _prefs is not None and hasattr(_prefs, "thedas_io_enable_phy"):
                _prefs.thedas_io_enable_phy = True
        return tmp

    def phy_cleanup(tmp):
        import thedas_io as ext
        import bpy
        for o in list(bpy.context.scene.objects):
            bpy.data.objects.remove(o, do_unlink=True)
        ext.unregister()
    """)


def test_collision_proxies_bind_to_bones_and_round_trip():
    # a .phy beside the .mmh becomes plain proxies on the bones it names, and
    # edits come back out as the fields the toolset documents as hand-editable
    assert run(
        _PHY_SETUP
        + textwrap.dedent("""\
        def main():
            import bpy
            tmp = phy_setup()  # puts src on sys.path, so import after it
            from thedas_io import export, ui
            from thedas_io.phy.description import PhyReader
            try:
                ui._import_row(
                    bpy.context,
                    {"package": None, "filename": "qm_uhm_basb_0.mmh",
                     "ext": ".mmh", "path": tmp + "/qm_uhm_basb_0.mmh"},
                    None, True, lambda t, m: None, True,
                )
                item = export.ITEMS["qm_uhm_basb_0.mmh"]
                proxies = item.get("collision") or []
                out = {
                    "count": len(proxies),
                    "bones": sorted(p.get("thedas_io_phy_bone") for p in proxies),
                    "parented": all(p.parent_type == "BONE" for p in proxies),
                    "static_geometry": proxies[0]["thedas_io_phy_mask_static_geometry"],
                    "untouched_writes_nothing": export._phy_bytes(item) is None,
                }
                out_dir = os.path.join(tmp, "out")
                written, errors = export.export_all(out_dir)
                out["written_before"] = written
                out["errors"] = errors
                out["phy_absent_when_unchanged"] = not os.path.exists(
                    os.path.join(out_dir, "qm_uhm_basb_0.phy"))

                proxies[0]["thedas_io_phy_radius"] = 0.33
                proxies[0]["thedas_io_phy_mask_placeables"] = 1
                proxies[0].location = (0.5, 0.0, 0.0)

                written, errors = export.export_all(out_dir)
                out["written_after"] = written
                out["errors_after"] = errors
                src = open(os.path.join("data", "qm_uhm_basb_0.phy"), "rb").read()
                after = open(os.path.join(out_dir, "qm_uhm_basb_0.phy"), "rb").read()
                out["phy_changed"] = after != src
                one = PhyReader(src).shapes[0]
                two = PhyReader(after).shapes[0]
                out["radius"] = [round(one.radius, 4), round(two.radius, 4)]
                out["position"] = [round(v, 3) for v in two.position[:3]]
                out["placeables"] = [one.masks["placeables"],
                                     two.masks["placeables"]]
                others = PhyReader(after).shapes[1]
                keep = PhyReader(src).shapes[1]
                out["other_shape_untouched"] = (
                    others.radius == keep.radius and others.masks == keep.masks)
                out["check_model"] = export.check_model()
            finally:
                phy_cleanup(tmp)
            return out
    """)
    ) == {
        "count": 2,
        "bones": ["Head", "Neck1"],
        "parented": True,
        "static_geometry": 0,
        "untouched_writes_nothing": True,
        "written_before": ["qm_uhm_basb_0.mmh"],
        "errors": [],
        "phy_absent_when_unchanged": True,
        "written_after": ["qm_uhm_basb_0.mmh", "qm_uhm_basb_0.phy"],
        "errors_after": [],
        "phy_changed": True,
        "radius": [0.0817, 0.33],
        "position": [0.5, 0.0, 0.0],
        "placeables": [0, 1],
        "other_shape_untouched": True,
        "check_model": [],
    }


def test_collision_proxy_sits_exactly_at_the_files_transform():
    # a .phy transform is in the bone's node space, where the node x axis runs
    # along the bone; the proxy's basis stays in that space and the parent
    # inverse carries the head shift and the node -> bone axes. Pin the world.
    assert run(
        _PHY_SETUP
        + textwrap.dedent("""\
def main():
            import bpy
            tmp = phy_setup()  # puts src on sys.path, so import after it
            from mathutils import Quaternion, Vector
            from thedas_io import export, ui
            from thedas_io.phy.description import PhyReader
            from thedas_io.phy.scene import NODE_TO_BONE, QP
            try:
                ui._import_row(
                    bpy.context,
                    {"package": None, "filename": "qm_uhm_basb_0.mmh",
                     "ext": ".mmh", "path": tmp + "/qm_uhm_basb_0.mmh"},
                    None, True, lambda t, m: None, True,
                )
                bpy.context.view_layer.update()
                item = export.ITEMS["qm_uhm_basb_0.mmh"]
                proxies = item.get("collision") or []
                arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
                reader = PhyReader(open(os.path.join(
                    tmp, "qm_uhm_basb_0.phy"), "rb").read())
                out = {"worst_position_error": 0.0, "worst_axis_error": 0.0}
                for proxy, shape in zip(proxies, reader.shapes):
                    bone = arm.data.bones[shape.bone]
                    local = NODE_TO_BONE @ Vector((*shape.position[:3], 1.0))
                    want = arm.matrix_world @ (bone.matrix_local @ local)
                    err = (proxy.matrix_world.translation - want.to_3d()).length
                    out["worst_position_error"] = max(
                        out["worst_position_error"], err)
                    q = shape.rotation
                    qrot = Quaternion((q[3], q[0], q[1], q[2]))
                    bone_rot = (arm.matrix_world @ bone.matrix_local).to_quaternion()
                    want_axis = (bone_rot @ QP @ qrot) @ Vector((0.0, 0.0, 1.0))
                    got = (proxy.matrix_world.to_quaternion()
                           @ Vector((0.0, 0.0, 1.0)))
                    out["worst_axis_error"] = max(
                        out["worst_axis_error"], abs(got.dot(want_axis)))
            finally:
                phy_cleanup(tmp)
            return {k: round(v, 6) for k, v in out.items()}
    """)
    ) == {"worst_position_error": 0.0, "worst_axis_error": 1.0}


def test_add_collision_writes_a_new_shape_into_the_phy():
    # adding is a structural rewrite, not an in-place patch: the parent's
    # CHILDREN list is repointed at a larger region
    assert run(
        _PHY_SETUP
        + textwrap.dedent("""\
        def main():
            import bpy
            tmp = phy_setup()  # puts src on sys.path, so import after it
            from thedas_io import export, ui
            from thedas_io.phy.description import PhyReader
            try:
                ui._import_row(
                    bpy.context,
                    {"package": None, "filename": "qm_uhm_basb_0.mmh",
                     "ext": ".mmh", "path": tmp + "/qm_uhm_basb_0.mmh"},
                    None, True, lambda t, m: None, True,
                )
                item = export.ITEMS["qm_uhm_basb_0.mmh"]
                before = PhyReader(item["phy_raw"]).summary()
                arm = next(o for o in bpy.context.scene.objects
                           if o.type == "ARMATURE")
                bpy.context.view_layer.objects.active = arm
                arm.select_set(True)
                neck = arm.data.bones.get("Neck1")
                for pb in arm.pose.bones:
                    pb.select = pb.name == neck.name
                added = sorted(bpy.ops.thedas_io.add_collision(
                    kind="CAPSULE", radius=0.07, height=0.25))
                out_dir = os.path.join(tmp, "out")
                written, errors = export.export_all(out_dir)
                after = PhyReader(open(os.path.join(out_dir,
                                                     "qm_uhm_basb_0.phy"), "rb").read())
                out = {
                    "added": added,
                    "errors": errors,
                    "phy_written": "qm_uhm_basb_0.phy" in written,
                    "shapes_before": before["shapes"],
                    "shapes_after": after.summary()["shapes"],
                    "originals": sorted(round(s.radius, 4) for s in after.shapes
                                        if s.name.startswith("HED")),
                    "names_unique": len({s.name for s in after.shapes})
                                    == len(after.shapes),
                    "added_name": sorted(s.name for s in after.shapes
                                         if not s.name.startswith("HED")),
                    "check_model": export.check_model(),
                }
            finally:
                phy_cleanup(tmp)
            return out
    """)
    ) == {
        "added": ["FINISHED"],
        "errors": [],
        "phy_written": True,
        "shapes_before": 2,
        "shapes_after": 3,
        "originals": [0.0817, 0.1061],
        "names_unique": True,
        "added_name": ["Capsule_Neck1"],
        "check_model": [],
    }


def test_export_edited_mmh():
    assert run(
        _MMH_SETUP
        + textwrap.dedent("""\
        def main():
            tmp, res = mmh_setup()
            import bpy
            from thedas_io.geometry import node_local
            from thedas_io.mmh.description import MMHReader
            arm = next(o for o in bpy.context.scene.objects if o.type == "ARMATURE")
            arm.select_set(True)
            bpy.context.view_layer.objects.active = arm
            bpy.ops.object.mode_set(mode="EDIT")
            bone = arm.data.edit_bones["Spine02"]
            head = bone.head
            bone.head = (head[0], head[1], head[2] + 0.05)
            bone.name = "Spine02X"
            bpy.ops.object.mode_set(mode="OBJECT")

            def locals_by_name(path):
                tree = MMHReader(open(path, "rb").read()).tree
                return {n.name: node_local(n.values) for n in tree.walk() if n.name}

            out_dir = os.path.join(tmp, "out")
            try:
                from thedas_io.export import ITEMS
                exp = sorted(bpy.ops.thedas_io.export_assets(directory=out_dir))
                names = sorted(ITEMS)
                same = {n: open(os.path.join(out_dir, n), "rb").read()
                        == open(os.path.join("data", n), "rb").read() for n in names}
                src = locals_by_name(os.path.join("data", "c_corspidra_0.mmh"))
                out = locals_by_name(os.path.join(out_dir, "c_corspidra_0.mmh"))
                checks = {"renamed": "Spine02X" in out and "Spine02" not in out,
                          "others": set(src) - {"Spine02"} == set(out) - {"Spine02X"},
                          "moved": any(abs(a - b) > 1e-4 for a, b in zip(
                              src["Spine02"][0], out["Spine02X"][0])),
                          "untouched": all(src[k] == out[k] for k in src if k != "Spine02")}
            finally:
                mmh_cleanup()
            return {"res": res, "exp": exp, "names": names, "same": same, "checks": checks}
        """)
    ) == {
        "res": ["FINISHED"],
        "exp": ["FINISHED"],
        "names": ["c_corspidr_0.msh", "c_corspidra_0.mmh"],
        "same": {"c_corspidr_0.msh": True, "c_corspidra_0.mmh": False},
        "checks": {"renamed": True, "others": True, "moved": True, "untouched": True},
    }


def test_export_edited_msh_from_pose():
    # A posed bone must reach the MSH: the base mesh never moves on its own.
    assert run(
        _MMH_SETUP
        + textwrap.dedent("""\
        def main():
            tmp, res = mmh_setup()
            import bpy
            from thedas_io.export import export_bytes
            from thedas_io.export import ITEMS
            from thedas_io.geometry import decode_chunk
            from thedas_io.msh.description import MSHReader
            item = ITEMS["c_corspidr_0.msh"]

            def positions(raw):
                mesh = MSHReader(raw).mesh
                return decode_chunk(mesh, mesh.chunks[0])["positions"]

            try:
                src = positions(item["raw"])
                rest_clean = export_bytes(item) == item["raw"]
                arm = next(o for o in bpy.context.scene.objects if o.type == "ARMATURE")
                pb = arm.pose.bones["Spine02"]
                pb.rotation_mode = "QUATERNION"
                pb.rotation_quaternion = (0.92387953, 0.38268343, 0.0, 0.0)
                bpy.context.view_layer.update()
                out_bytes = export_bytes(item)
                got = positions(out_bytes)
                moved = sum(1 for a, b in zip(src, got) if max(abs(x - y) for x, y in zip(a, b)) > 1e-4)
            finally:
                mmh_cleanup()
            return {"rest_clean": rest_clean, "changed": out_bytes != item["raw"],
                    "moved": moved > 0}
        """)
    ) == {"rest_clean": True, "changed": True, "moved": True}


def test_export_edited_msh_from_weight_paint():
    # Repainted weights are mesh data, so they must reach the MSH too.
    assert run(
        _MMH_SETUP
        + textwrap.dedent("""\
        def main():
            tmp, res = mmh_setup()
            import bpy
            from thedas_io.export import ITEMS, export_bytes
            from thedas_io.geometry import decode_chunk
            from thedas_io.msh.description import MSHReader
            item = ITEMS["c_corspidr_0.msh"]
            # the MSH has several chunks: keep the object and its chunk together
            src = MSHReader(item["raw"]).mesh
            idx, obj = next((i, o) for i, (o, _) in enumerate(item["objects"])
                            if o.get("thedas_io_bone_index"))
            chunk = src.chunks[idx]
            try:
                vg = obj.vertex_groups["Spine02"]
                local = obj["thedas_io_bone_index"]["Spine02"]
                verts = [v.index for v in obj.data.vertices
                         if any(g.group == vg.index and g.weight > 0.0 for g in v.groups)][:16]
                vg.add(verts, 1.0, "REPLACE")
                bpy.context.view_layer.update()
                out_bytes = export_bytes(item)
                out = MSHReader(out_bytes).mesh
                from thedas_io.geometry import weld_positions
                mp = weld_positions(
                    decode_chunk(src, chunk)["positions"])[1]
                # painting merged verts covers every twin row, not just the
                # rows whose index happens to match: verify in row space
                covered = [r for r in range(len(mp)) if mp[r] in set(verts)]
                painted = {}
                for bone, members in decode_chunk(out, out.chunks[idx])["groups"].items():
                    for v, w in members:
                        if v in covered:
                            painted.setdefault(v, {})[bone] = w
                # a full paint dominates, and the stored row must sum to 1 (the
                # reader divides by it, so an unnormalized row would inflate the pose)
                dominated = all(d[local] == max(d.values()) for d in painted.values())
                normalized = all(abs(sum(d.values()) - 1.0) < 0.005 for d in painted.values())
            finally:
                mmh_cleanup()
            return {"changed": out_bytes != item["raw"],
                    "all_painted": len(painted) == len(covered) >= len(verts),
                    "dominated": dominated, "normalized": normalized}
        """)
    ) == {"changed": True, "all_painted": True, "dominated": True, "normalized": True}


def test_export_skips_msh_while_in_edit_mode():
    # Edit-mode moves live in the cage: exporting there would write stale bytes.
    assert run(
        _MMH_SETUP
        + textwrap.dedent("""\
        def main():
            tmp, res = mmh_setup()
            import bpy
            from thedas_io.export import export_all
            out_dir = os.path.join(tmp, "out")
            try:
                mesh_obj = next(o for o in bpy.context.scene.objects if o.type == "MESH")
                bpy.context.view_layer.objects.active = mesh_obj
                mesh_obj.select_set(True)
                bpy.ops.object.mode_set(mode="EDIT")
                bpy.ops.mesh.select_all(action="SELECT")
                bpy.ops.transform.translate(value=(0, 0, 0.5))
                written, errors = export_all(out_dir)
            finally:
                bpy.ops.object.mode_set(mode="OBJECT")
                mmh_cleanup()
            return {"written": sorted(written), "errors": len(errors),
                    "mentions_edit_mode": any("Edit Mode" in e for e in errors)}
        """)
    ) == {"written": ["c_corspidra_0.mmh"], "errors": 1, "mentions_edit_mode": True}


def test_extension_filter_is_a_combo_box():
    # Real RNA, not fake_bpy: the Extension row must be an ENUM with (None)/MSH/MMH.
    assert run(
        textwrap.dedent("""\
        import os
        import sys
        import tempfile
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            from thedas_io.asset_db.scanner import scan
            from thedas_io.erf.description import ERFWriter
            prop = bpy.types.Scene.bl_rna.properties["thedas_io_filter_ext"]
            items = [(it.identifier, it.name) for it in prop.enum_items]
            kind, default = prop.type, prop.default
            tmp = tempfile.mkdtemp()
            w = ERFWriter()
            w.add_entry("a.msh", b"mesh")
            w.add_entry("b.mmh", b"tree")
            open(os.path.join(tmp, "p.erf"), "wb").write(w.write())
            db = os.path.join(tmp, "t.sqlite")
            scan(tmp, db)
            sc = bpy.context.scene
            sc.thedas_io_db_path = db
            rows = {}
            for value in ("NONE", "MSH", "MMH"):
                sc.thedas_io_filter_ext = value
                bpy.ops.thedas_io.refresh_assets()
                rows[value] = [r.filename for r in sc.thedas_io_assets]
            ext.unregister()
            return {"kind": kind, "items": items, "default": default, "rows": rows}
        """)
    ) == {
        "kind": "ENUM",
        "items": [
            ["NONE", "(None)"],
            ["MSH", "MSH"],
            ["MMH", "MMH"],
            ["ANI", "ANI"],
            ["MOR", "MOR"],
            ["MOP", "MOP"],
        ],
        "default": "NONE",
        "rows": {"NONE": ["a.msh", "b.mmh"], "MSH": ["a.msh"], "MMH": ["b.mmh"]},
    }


def test_export_edited_msh_from_edit_mode():
    # The user flow: import, move a vertex in Edit Mode, export â€” the msh must land.
    assert run(
        textwrap.dedent("""\
        import os
        import shutil
        import sys
        import tempfile
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            from thedas_io.asset_db.scanner import scan
            from thedas_io.erf.description import ERFWriter
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            tmp = tempfile.mkdtemp()
            for name in ("c_corspidra_0.mmh", "c_corspidr_0.msh"):
                shutil.copy(os.path.join("data", name), os.path.join(tmp, name))
            w = ERFWriter()
            for name in ("c_corspidra_0.mmh", "c_corspidr_0.msh"):
                w.add_entry(name, open(os.path.join(tmp, name), "rb").read())
            open(os.path.join(tmp, "p.erf"), "wb").write(w.write())
            db = os.path.join(tmp, "t.sqlite")
            scan(tmp, db)
            sc = bpy.context.scene
            sc.thedas_io_db_path = db
            bpy.ops.thedas_io.refresh_assets()
            i = next(k for k, r in enumerate(sc.thedas_io_assets) if r.filename == "c_corspidra_0.mmh")
            sc.thedas_io_index = i
            imported = sorted(bpy.ops.thedas_io.import_asset())
            try:
                obj = next(o for o in bpy.context.scene.objects
                           if o.type == "MESH" and o.get("thedas_io_bone_index"))
                bpy.context.view_layer.objects.active = obj
                obj.select_set(True)
                bpy.ops.object.mode_set(mode="EDIT")
                bpy.ops.mesh.select_all(action="SELECT")
                bpy.ops.transform.translate(value=(0, 0, 0.5))
                out = os.path.join(tmp, "out")
                res = sorted(bpy.ops.thedas_io.export_assets(directory=out))
                names = sorted(os.listdir(out))
                from thedas_io.export import ITEMS
                edited = (open(os.path.join(out, "c_corspidr_0.msh"), "rb").read()
                          != open(os.path.join("data", "c_corspidr_0.msh"), "rb").read())
            finally:
                for o in list(bpy.context.scene.objects):
                    bpy.data.objects.remove(o, do_unlink=True)
                ext.unregister()
            return {"imported": imported, "res": res, "names": names, "edited": edited}
        """)
    ) == {
        "imported": ["FINISHED"],
        "res": ["FINISHED"],
        "names": ["c_corspidr_0.msh", "c_corspidra_0.mmh"],
        "edited": True,
    }


def test_tint_export_from_real_sockets():
    # The material is the source of truth: real sockets, real tnt, real 6340.
    assert run(
        textwrap.dedent("""\
        import io
        import os
        import struct
        import sys
        import tempfile
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            from thedas_io.export import ITEMS, export_all, remember
            from thedas_io.materials import parse_mao
            from thedas_io.mmh.description import MMHReader
            from thedas_io.msh.description import MSHReader
            from thedas_io.tnt import NAMES, alpha_input, parse
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            from PIL import Image
            tmp = tempfile.mkdtemp()
            images = {}
            for semantic, name, color in (("d", "q_0d", (200, 100, 50, 255)),
                                          ("s", "q_0s", (40, 30, 20, 200)),
                                          ("t", "q_0t", (10, 20, 30, 255))):
                buf = io.BytesIO()
                Image.new("RGBA", (8, 8), color).save(buf, "DDS")
                path = os.path.join(tmp, f"{name}.dds")
                open(path, "wb").write(buf.getvalue())
                images[semantic] = ext.ui.load_image(path)
                mao_text = ('<MaterialObject Name="M"><Material Name="m.mat"></Material>'
                            '<DefaultSemantic Name="Default"></DefaultSemantic>'
                            '<Texture Name="d" ResName="q_0d.dds"></Texture>'
                            '<Texture Name="s" ResName="q_0s.dds"></Texture>'
                            '<Texture Name="t" ResName="q_0t.dds"></Texture>'
                            '</MaterialObject>')
                mao = parse_mao(mao_text)
            raw = open(os.path.join("data", "c_corspidra_0.mmh"), "rb").read()
            try:
                mat = ext.ui.build_material("M", mao, images)
                groups = {n.node_tree.name.split(" ", 2)[2]: n
                          for n in mat.node_tree.nodes if n.type == "GROUP"}
                # values a user would type into each group, incl. both split alphas
                typed = {"Diffuse": {"Diffuse R": (0.25, 0.5, 0.75, 0.9),
                                     "Diffuse opacity": (0.5, 0.4, 0.3, 0.9)},
                         "Specular": {"Specular B": (0.1, 0.2, 0.3, 0.5),
                                      "Specular opacity": (0.0, 0.0, 0.0, 0.0)}}
                for side, values in typed.items():
                    for name, colour in values.items():
                        groups[side].inputs[name].default_value = colour
                        if alpha_input(name):
                            groups[side].inputs[alpha_input(name)].default_value = colour[3]
                sraw = open(os.path.join("data", "c_corspidr_0.msh"), "rb").read()
                obj = ext.ui.build_chunk_object(
                    bpy.context, MSHReader(sraw).mesh, MSHReader(sraw).mesh.chunks[0],
                    sraw, "c_corspidr_0.msh")
                obj.data.materials.clear()
                obj.data.materials.append(mat)
                item = remember("c_corspidra_0.mmh", "mmh", MMHReader(raw).tree, raw)
                item["meshes"] = [obj]
                remember("m.mao", "mao", mao, mao_text.encode("utf-8"))
                out = os.path.join(tmp, "out")
                written, errors = export_all(out, tint=True)
                # the tint rides in the MAO as mml_vTintMaskColours: no .tnt file
                baked = parse_mao(open(os.path.join(out, "m.mao"), encoding="utf-8").read())
                array = [a for _, a in baked["extra"] if a.get("Name") == "mml_vTintMaskColours"]
                flat = [float(x) for x in array[0]["value"].split()]
                values = {n: tuple(flat[i * 4:i * 4 + 4]) for i, n in enumerate(NAMES)}
                wanted = {n: v for vals in typed.values() for n, v in vals.items()}
                got = {n: [round(v, 3) for v in values[n]] for n in wanted}
                untouched = {n: [round(v, 3) for v in values[n]]
                             for n in NAMES if n not in wanted}
                tnt_files = [f for f in os.listdir(out) if f.endswith(".tnt")]
                assert tnt_files == ["c_corspidra_0.tnt"]
                # the .tnt carries the same values the MAO array got
                from thedas_io.tnt import parse as parse_tnt
                disk = parse_tnt(open(os.path.join(out, "c_corspidra_0.tnt"), "rb").read())
                tnt_name = "c_corspidra_0.tnt"
                for n in wanted:
                    assert [round(v, 3) for v in disk[n]] == got[n]
                # the mmh on disk must now leave the variation tint off
                from thedas_io.gff40.description import GFFReader
                from thedas_io.export import _field, _gff_paths
                gff = GFFReader(open(os.path.join(out, "c_corspidra_0.mmh"), "rb").read())
                fourcc = int.from_bytes(b"mshh", "little")
                flags = [gff.decode_scalar(f, base)
                         for _, si, base in _gff_paths(gff, 0, 0)
                         if gff.struct_defs[si].type_fourcc == fourcc
                         for f in gff.struct_defs[si].field_instances
                         if f.label_id == 6340]
            finally:
                for o in list(bpy.context.scene.objects):
                    bpy.data.objects.remove(o, do_unlink=True)
                for m in list(bpy.data.materials):
                    bpy.data.materials.remove(m)
                for g in list(bpy.data.node_groups):
                    bpy.data.node_groups.remove(g)
                for name in ("q_0d.dds", "q_0s.dds", "q_0t.dds"):
                    img = bpy.data.images.get(name)
                    if img is not None:
                        bpy.data.images.remove(img)
                ITEMS.clear()
                ext.unregister()
            return {"written": sorted(written), "errors": errors, "got": got,
                    "untouched": untouched, "flags": flags, "tnt": tnt_name}
        """)
    ) == {
        "written": [
            "c_corspidr_0.msh",
            "c_corspidra_0.mmh",
            "c_corspidra_0.tnt",
            "m.mao",
            "q_0d.dds",
            "q_0s.dds",
            "q_0t.dds",
        ],
        "errors": [],
        "got": {
            "Diffuse R": [0.25, 0.5, 0.75, 0.9],
            "Specular B": [0.1, 0.2, 0.3, 0.5],
            "Diffuse opacity": [0.5, 0.4, 0.3, 0.9],
            "Specular opacity": [0.0, 0.0, 0.0, 0.0],
        },
        "untouched": {
            "Diffuse A": [1.0, 1.0, 1.0, 1.0],
            "Diffuse B": [1.0, 1.0, 1.0, 1.0],
            "Diffuse G": [1.0, 1.0, 1.0, 1.0],
            "Specular A": [1.0, 1.0, 1.0, 1.0],
            "Specular G": [1.0, 1.0, 1.0, 1.0],
            "Specular R": [1.0, 1.0, 1.0, 1.0],
        },
        "flags": [0],
        "tnt": "c_corspidra_0.tnt",
    }


def test_reimport_edited_msh(tmp_path):
    out_dir = str(tmp_path / "out").replace("\\", "/")
    pass1 = (
        _SETUP
        + textwrap.dedent("""\
        def main():
            tmp = setup()
            import bpy
            obj = bpy.data.objects["C_CORSPIDR_Mesh1"]
            obj.data.vertices[0].co[0] += 0.05
            obj.data.update()
            try:
                res = sorted(bpy.ops.thedas_io.export_assets(directory="@OUT@"))
            finally:
                cleanup()
            return {"res": res}
        """)
    ).replace("@OUT@", out_dir)
    assert run(pass1) == {"res": ["FINISHED"]}
    pass2 = textwrap.dedent("""\
        import os
        import sys
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            from thedas_io.asset_db.scanner import scan
            from thedas_io.geometry import decode_chunk
            from thedas_io.msh.description import MSHReader
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            db = os.path.join("@OUT@", "t.sqlite")
            scan("@OUT@", db)
            sc = bpy.context.scene
            sc.thedas_io_db_path = db
            bpy.ops.thedas_io.refresh_assets()
            res = None
            for i, item in enumerate(sc.thedas_io_assets):
                if item.filename == "x.msh":
                    sc.thedas_io_index = i
                    res = sorted(bpy.ops.thedas_io.import_asset())
            try:
                obj = bpy.data.objects["C_CORSPIDR_Mesh1"]
                got = [tuple(v.co) for v in obj.data.vertices]
                mesh = MSHReader(open(
                    os.path.join("data", "c_corspidr_3.msh"), "rb").read()).mesh
                want = decode_chunk(mesh, mesh.chunks[0])["positions"]
                # the stored weld map expands merged verts back to rows: the
                # moved Blender vert fans out to every twin row, the rest
                # must match the source exactly
                weld = list(obj["thedas_io_row_to_vert"])
                expanded = [got[v] for v in weld]
                moved = [r for r in range(len(want)) if weld[r] == 0]
                mat = obj.data.materials[0] if obj.data.materials else None
                out = {"res": res, "verts": len(got),
                       "mapped": len(weld),
                       "moved": abs(got[0][0] - (want[0][0] + 0.05)) < 5e-3,
                       "twins": (len(moved) > 1
                                 and all(abs(expanded[r][0] - (want[r][0] + 0.05)) < 5e-3
                                         for r in moved)),
                       "kept": all(abs(a - b) < 1e-6
                                   for r in range(len(want)) if r not in moved
                                   for a, b in zip(expanded[r], want[r])),
                       "mat": mat.name if mat else None}
            finally:
                for o in list(bpy.context.scene.objects):
                    bpy.data.objects.remove(o, do_unlink=True)
                ext.unregister()
            return out
        """).replace("@OUT@", out_dir)
    assert run(pass2) == {
        "res": ["FINISHED"],
        "verts": 330,
        "mapped": 1100,
        "moved": True,
        "twins": True,
        "kept": True,
        "mat": "X",
    }


def test_reimport_edited_mmh(tmp_path):
    out_dir = str(tmp_path / "out").replace("\\", "/")
    pass1 = (
        _MMH_SETUP
        + textwrap.dedent("""\
        def main():
            tmp, res = mmh_setup()
            import bpy
            arm = next(o for o in bpy.context.scene.objects if o.type == "ARMATURE")
            arm.select_set(True)
            bpy.context.view_layer.objects.active = arm
            bpy.ops.object.mode_set(mode="EDIT")
            bone = arm.data.edit_bones["Spine02"]
            head = bone.head
            bone.head = (head[0], head[1], head[2] + 0.05)
            bone.name = "Spine02X"
            bpy.ops.object.mode_set(mode="OBJECT")
            try:
                exp = sorted(bpy.ops.thedas_io.export_assets(directory="@OUT@"))
            finally:
                mmh_cleanup()
            return {"exp": exp}
        """)
    ).replace("@OUT@", out_dir)
    assert run(pass1) == {"exp": ["FINISHED"]}
    pass2 = textwrap.dedent("""\
        import os
        import sys
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            from thedas_io.asset_db.scanner import scan
            from thedas_io.geometry import flatten
            from thedas_io.mmh.description import MMHReader
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            db = os.path.join("@OUT@", "t.sqlite")
            scan("@OUT@", db)
            sc = bpy.context.scene
            sc.thedas_io_db_path = db
            bpy.ops.thedas_io.refresh_assets()
            res = None
            for i, item in enumerate(sc.thedas_io_assets):
                if item.filename == "c_corspidra_0.mmh":
                    sc.thedas_io_index = i
                    res = sorted(bpy.ops.thedas_io.import_asset())
            try:
                arm = next(o for o in bpy.context.scene.objects
                           if o.type == "ARMATURE")
                bones = arm.data.bones
                tree = MMHReader(open(os.path.join(
                    "data", "c_corspidra_0.mmh"), "rb").read()).tree
                want = {n.name: loc for n, _, loc, _, _ in flatten(tree) if n.name}
                # NB: Bone.head lies for parented bones in 5.2 (head reads
                # back permuted); matrix_local.translation is exact.
                head = tuple(bones["Spine02X"].matrix_local.translation)
                root = tuple(bones["Root"].matrix_local.translation)
                chunk = bpy.data.objects.get("C_CORSPIDR_Mesh1")
                out = {"res": res, "bones": len(bones),
                       "renamed": "Spine02X" in bones and "Spine02" not in bones,
                       "moved": all(abs(a - b) < 1e-4 for a, b in zip(
                           head, (want["Spine02"][0], want["Spine02"][1],
                                  want["Spine02"][2] + 0.05))),
                       "kept": all(abs(a - b) < 1e-5 for a, b in zip(
                           root, want["Root"])),
                       "chunk_parent": chunk.parent.name if chunk and chunk.parent else None}
            finally:
                for o in list(bpy.context.scene.objects):
                    bpy.data.objects.remove(o, do_unlink=True)
                ext.unregister()
            return out
        """).replace("@OUT@", out_dir)
    assert run(pass2) == {
        "res": ["FINISHED"],
        "bones": 68,
        "renamed": True,
        "moved": True,
        "kept": True,
        "chunk_parent": "c_corspidra_0.mmh",
    }


def test_scan_button_populates_list():
    assert run(
        textwrap.dedent("""\
        import os
        import sys
        import tempfile
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            from thedas_io.erf.description import ERFWriter
            tmp = tempfile.mkdtemp()
            w = ERFWriter()
            with open(os.path.join("data", "c_corspidr_3.msh"), "rb") as f:
                w.add_entry("a.msh", f.read())
            with open(os.path.join(tmp, "p.erf"), "wb") as f:
                f.write(w.write())
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            sc = bpy.context.scene
            sc.thedas_io_db_path = os.path.join(tmp, "t.sqlite")
            res = sorted(bpy.ops.thedas_io.scan_assets(directory=tmp))
            names = [i.filename for i in sc.thedas_io_assets]
            subtypes = {p: bpy.types.Scene.bl_rna.properties[p].subtype
                        for p in ("thedas_io_export_dir",)}
            ext.unregister()
            return {"res": res, "names": names, "subtypes": subtypes}
        """)
    ) == {"res": ["FINISHED"], "names": ["a.msh"], "subtypes": {"thedas_io_export_dir": "DIR_PATH"}}


def test_autoload_saved_database():
    assert run(
        textwrap.dedent("""\
        import os
        import sys
        import tempfile
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            from thedas_io.asset_db.scanner import scan
            from thedas_io.erf.description import ERFWriter
            tmp = tempfile.mkdtemp()
            w = ERFWriter()
            with open(os.path.join("data", "c_corspidr_3.msh"), "rb") as f:
                w.add_entry("a.msh", f.read())
            with open(os.path.join(tmp, "p.erf"), "wb") as f:
                f.write(w.write())
            db = os.path.join(tmp, "t.sqlite")
            scan(tmp, db)
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            sc = bpy.context.scene
            sc.thedas_io_db_path = db
            sc.thedas_io_assets.clear()
            ext.ui._on_file_load(None)
            names = [i.filename for i in sc.thedas_io_assets]
            ext.ui._on_file_load(None)
            twice = [i.filename for i in sc.thedas_io_assets]
            ext.unregister()
            return {"names": names, "twice": twice}
        """)
    ) == {"names": ["a.msh"], "twice": ["a.msh"]}


def test_import_archived_names_clean():
    assert run(
        textwrap.dedent("""\
        import io
        import os
        import sys
        import tempfile
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            from thedas_io.asset_db.scanner import scan
            from thedas_io.erf.description import ERFWriter
            from thedas_io.export import ITEMS
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            from PIL import Image
            tmp = tempfile.mkdtemp()
            buf = io.BytesIO()
            Image.new("RGBA", (8, 8), (200, 100, 50, 255)).save(buf, "DDS")
            w = ERFWriter()
            with open(os.path.join("data", "c_corspidr_3.msh"), "rb") as f:
                w.add_entry("x.msh", f.read())
            w.add_entry("x.mao", b'<MaterialObject Name="X"><Material Name="x.mat"></Material>'
                                  b'<DefaultSemantic Name="Default"></DefaultSemantic>'
                                  b'<Texture Name="a" ResName="x_0d.dds"></Texture>'
                                  b'</MaterialObject>')
            w.add_entry("x_0d.dds", buf.getvalue())
            with open(os.path.join(tmp, "p.erf"), "wb") as f:
                f.write(w.write())
            db = os.path.join(tmp, "t.sqlite")
            scan(tmp, db)
            sc = bpy.context.scene
            sc.thedas_io_db_path = db
            bpy.ops.thedas_io.refresh_assets()
            res = None
            for i, item in enumerate(sc.thedas_io_assets):
                if item.filename == "x.msh" and item.package == "p.erf":
                    sc.thedas_io_index = i
                    res = sorted(bpy.ops.thedas_io.import_asset())
            try:
                obj = bpy.data.objects["C_CORSPIDR_Mesh1"]
                mat = obj.data.materials[0] if obj.data.materials else None
                out = {"items": sorted(ITEMS),
                       "images": sorted(i.name for i in bpy.data.images
                                        if i.name.endswith(".dds")),
                       "mat": mat.name if mat else None}
            finally:
                for o in list(bpy.context.scene.objects):
                    bpy.data.objects.remove(o, do_unlink=True)
                ext.unregister()
            return {"res": res, "out": out}
        """)
    ) == {
        "res": ["FINISHED"],
        "out": {"items": ["x.mao", "x.msh", "x_0d.dds"], "images": ["x_0d.dds"], "mat": "X"},
    }


def test_browser_refresh_and_import():
    assert run(
        textwrap.dedent("""\
        import os
        import sys
        import tempfile
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            from thedas_io.asset_db.scanner import scan
            from thedas_io.erf.description import ERFWriter
            tmp = tempfile.mkdtemp()
            w = ERFWriter()
            with open(os.path.join("data", "c_corspidr_3.msh"), "rb") as f:
                w.add_entry("a.msh", f.read())
            with open(os.path.join(tmp, "p.erf"), "wb") as f:
                f.write(w.write())
            db = os.path.join(tmp, "t.sqlite")
            scan(tmp, db)
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            sc = bpy.context.scene
            sc.thedas_io_db_path = db
            bpy.ops.thedas_io.refresh_assets()
            n = len(sc.thedas_io_assets)
            sc.thedas_io_index = 0
            res = bpy.ops.thedas_io.import_asset()
            names = [i.filename for i in sc.thedas_io_assets]
            ext.unregister()
            return {"n": n, "res": sorted(res), "names": names}
        """)
    ) == {"n": 1, "res": ["FINISHED"], "names": ["a.msh"]}


def test_mesh_shape_proxy_is_its_decoded_geometry():
    # a mesh shape's proxy is the NXS geometry itself, not a marker box
    assert run(
        textwrap.dedent("""\
        def main():
            import os
            import sys
            sys.path.insert(0, "src")
            import bpy
            import thedas_io as ext
            ext.register()
            try:
                from thedas_io.phy import scene
                from thedas_io.phy.description import PhyReader
                raw = open(os.path.join("data", "cai_lrgcrna_0.phy"), "rb").read()
                out = []
                for shape in PhyReader(raw).shapes:
                    mesh = scene._mesh_for(shape)
                    out.append((len(mesh.vertices), len(mesh.polygons)))
                return out
            finally:
                for o in list(bpy.context.scene.objects):
                    bpy.data.objects.remove(o, do_unlink=True)
                ext.unregister()
        """)
    ) == [[28, 52], [16, 28]]


def test_scaling_a_proxy_resizes_the_exported_phy():
    # dimensions are read through the object's scale, so scaling the proxy is
    # the way to resize the shape (a capsule runs along X: radius across Y/Z,
    # cylinder length along X)
    assert run(
        _PHY_SETUP
        + textwrap.dedent("""\
        def main():
            import bpy
            tmp = phy_setup()  # puts src on sys.path, so import after it
            from thedas_io import export, ui
            from thedas_io.phy.description import PhyReader
            try:
                ui._import_row(
                    bpy.context,
                    {"package": None, "filename": "qm_uhm_basb_0.mmh",
                     "ext": ".mmh", "path": tmp + "/qm_uhm_basb_0.mmh"},
                    None, True, lambda t, m: None, True,
                )
                item = export.ITEMS["qm_uhm_basb_0.mmh"]
                proxies = item.get("collision") or []
                proxies[0].scale = (2.0, 2.0, 2.0)
                out_dir = os.path.join(tmp, "out")
                written, errors = export.export_all(out_dir)
                raw = open(os.path.join(out_dir, "qm_uhm_basb_0.phy"),
                           "rb").read()
                after = PhyReader(raw).shapes
                return {
                    "written": written,
                    "errors": errors,
                    "radius": [round(s.radius, 4) for s in after],
                    "height": [round(s.height, 4) for s in after],
                }
            finally:
                phy_cleanup(tmp)
        """)
    ) == {
        "written": ["qm_uhm_basb_0.mmh", "qm_uhm_basb_0.phy"],
        "errors": [],
        "radius": [0.1635, 0.1061],
        "height": [0.0503, 0.0598],
    }


def test_a_mesh_dropped_in_the_collision_collection_is_adopted():
    # drop any mesh into the model's own collision collection and set
    # thedas_io_phy_bone; export adopts it as a collision anchored to that bone
    assert run(
        _PHY_SETUP
        + textwrap.dedent("""\
        def main():
            import bpy
            tmp = phy_setup()  # puts src on sys.path, so import after it
            from thedas_io import export, ui
            from thedas_io.phy.description import PhyReader
            from thedas_io.phy import scene as phy_scene
            try:
                ui._import_row(
                    bpy.context,
                    {"package": None, "filename": "qm_uhm_basb_0.mmh",
                     "ext": ".mmh", "path": tmp + "/qm_uhm_basb_0.mmh"},
                    None, True, lambda t, m: None, True,
                )
                item = export.ITEMS["qm_uhm_basb_0.mmh"]
                arm = item["armature"]
                head = arm.data.bones["Head"]
                cube = bpy.data.objects.new("DroppedHull", None)
                cube.location = (0.5, 0.25, 1.0)
                phy_scene.collection_for("qm_uhm_basb_0.mmh").objects.link(cube)
                cube["thedas_io_phy_bone"] = "Head"
                cube["thedas_io_phy_kind"] = "capsule"
                cube["thedas_io_phy_radius"] = 0.07
                cube["thedas_io_phy_height"] = 0.1\n                bpy.context.view_layer.update()\n                out_dir = os.path.join(tmp, "out")
                written, errors = export.export_all(out_dir)
                raw = open(os.path.join(out_dir, "qm_uhm_basb_0.phy"),
                           "rb").read()
                shapes = PhyReader(raw).shapes
                new = [s for s in shapes if s.name == "Capsule_Head"]
                from mathutils import Vector
                from thedas_io.phy.scene import NODE_TO_BONE
                got = None
                if new:
                    offset = head.matrix_local.to_3x3() @ (
                        NODE_TO_BONE.to_3x3() @ Vector(new[0].position[:3]))
                    world = head.head_local + offset
                    got = tuple(round(v, 2) for v in world)
                expect = tuple(round(v, 2) for v in cube.location)
                return {
                    "written": written,
                    "errors": errors,
                    "count": len(shapes),
                    "new_kind": new[0].kind if new else None,
                    "new_bone": new[0].bone if new else None,
                    "pos_ok": got == expect,
                    "radius": round(new[0].radius, 4) if new else None,
                }
            finally:
                phy_cleanup(tmp)
        """)
    ) == {
        "written": ["qm_uhm_basb_0.mmh", "qm_uhm_basb_0.phy"],
        "errors": [],
        "count": 3,
        "new_kind": "caps",
        "new_bone": "Head",
        "pos_ok": True,
        "radius": 0.07,
    }


def test_collision_collection_is_local_to_its_model_and_follows_selection():
    # one collection per imported model, tagged with the owner; the panel follows
    # whatever part of the model is selected; proxies follow bone rotation
    assert run(
        _PHY_SETUP
        + textwrap.dedent("""\
        def main():
            import bpy
            tmp = phy_setup()  # puts src on sys.path, so import after it
            from thedas_io import export, ui
            from thedas_io.phy import scene as phy_scene
            from thedas_io.phy.operators import current_item
            try:
                ui._import_row(
                    bpy.context,
                    {"package": None, "filename": "qm_uhm_basb_0.mmh",
                     "ext": ".mmh", "path": tmp + "/qm_uhm_basb_0.mmh"},
                    None, True, lambda t, m: None, True,
                )
                item = export.ITEMS["qm_uhm_basb_0.mmh"]
                arm = item["armature"]
                proxies = item.get("collision") or []
                collection = phy_scene.collection_for("qm_uhm_basb_0.mmh")
                model = phy_scene.model_collection("qm_uhm_basb_0.mmh")

                body = bpy.data.objects.new("TestBody", bpy.data.meshes.new("TestBody"))
                bpy.context.collection.objects.link(body)
                body.parent = arm
                picks = {}
                for label, obj in (("mesh", body), ("arm", arm), ("proxy", proxies[0])):
                    bpy.context.view_layer.objects.active = obj
                    picks[label] = current_item(bpy.context) is item

                proxy = proxies[0]
                bpy.context.view_layer.update()
                bone = arm.pose.bones[proxy.parent_bone]
                bone_y = (arm.matrix_world @ bone.matrix).col[1].to_3d().normalized()
                aligned = abs(proxy.matrix_world.col[2].to_3d().normalized().dot(bone_y))

                before = tuple(proxy.matrix_world.to_quaternion())
                bone.rotation_mode = "QUATERNION"
                bone.rotation_quaternion = (0.7071068, 0.0, 0.0, 0.7071068)
                bpy.context.view_layer.update()
                after = tuple(proxy.matrix_world.to_quaternion())

                return {
                    "collection": collection.name,
                    "tag": collection.get(phy_scene.COLLECTION_TAG),
                    "housed": all(o.name in collection.objects for o in proxies),
                    "nested": collection.name in model.children,
                    "no_global": bpy.data.collections.get("ThedasIO Collision") is None,
                    "picks": picks,
                    "aligned": round(aligned, 2),
                    "follows_rotation": before != after,
                }
            finally:
                phy_cleanup(tmp)
        """)
    ) == {
        "collection": "qm_uhm_basb_0 Collision",
        "tag": "qm_uhm_basb_0.mmh",
        "housed": True,
        "nested": True,
        "no_global": True,
        "picks": {"mesh": True, "arm": True, "proxy": True},
        "aligned": 0.99,
        "follows_rotation": True,
    }


def test_old_collision_proxies_are_migrated_on_load():
    # pre-change blend: global collection, old parent inverse, X-axis capsule,
    # no frame tag. migrate_item must move and rebuild it, not leave it stale.
    assert run(
        _PHY_SETUP
        + textwrap.dedent("""\
        def main():
            import bpy
            from types import SimpleNamespace
            from mathutils import Matrix
            tmp = phy_setup()  # puts src on sys.path, so import after it
            from thedas_io import export, ui
            from thedas_io.phy import scene as phy_scene
            try:
                ui._import_row(
                    bpy.context,
                    {"package": None, "filename": "qm_uhm_basb_0.mmh",
                     "ext": ".mmh", "path": tmp + "/qm_uhm_basb_0.mmh"},
                    None, True, lambda t, m: None, True,
                )
                item = export.ITEMS["qm_uhm_basb_0.mmh"]
                arm = item["armature"]
                proxy = (item.get("collision") or [])[0]
                bone = arm.data.bones[proxy.parent_bone]

                # the old parent inverse and the old X-axis capsule
                tail = Matrix.Translation((0.0, bone.length, 0.0))
                parent = bone.matrix_local @ tail
                proxy.matrix_parent_inverse = (parent.inverted_safe()
                                               @ Matrix.Translation(bone.head_local))
                del proxy[phy_scene.PROXY_FRAME]
                old = bpy.data.meshes.new("OldCapsule")
                old.from_pydata([(-0.1, 0, 0), (0.1, 0, 0), (0, 0.05, 0)], [], [(0, 1, 2)])
                proxy.data = old
                legacy = bpy.data.collections.new("ThedasIO Collision")
                bpy.context.scene.collection.children.link(legacy)
                for c in list(proxy.users_collection):
                    c.objects.unlink(proxy)
                legacy.objects.link(proxy)

                phy_scene.migrate_item(
                    item, SimpleNamespace(scene=bpy.context.scene,
                                          collection=bpy.context.scene.collection))
                bpy.context.view_layer.update()
                collection = phy_scene.collection_for("qm_uhm_basb_0.mmh")
                pose = arm.pose.bones[proxy.parent_bone]
                bone_y = (
                    arm.matrix_world.to_3x3() @ pose.matrix.to_3x3()
                ).col[1].normalized()
                return {
                    "frame": proxy.get(phy_scene.PROXY_FRAME),
                    "moved": proxy.name in collection.objects,
                    "rebuilt": proxy.data.name != "OldCapsule",
                    "listed": proxy in (item.get("collision") or []),
                    "aligned": round(abs(
                        proxy.matrix_world.col[2].to_3d().normalized().dot(bone_y)), 2),
                }
            finally:
                phy_cleanup(tmp)
        """)
    ) == {"frame": 2, "moved": True, "rebuilt": True, "listed": True, "aligned": 0.99}


@pytest.mark.skipif(
    not os.environ.get("THEDAS_COOK_DLL"),
    reason="set THEDAS_COOK_DLL to the game's nxcooking.dll",
)
def test_add_mesh_collision_cooks_selected_faces():
    assert run(
        _PHY_SETUP
        + textwrap.dedent("""\
        def main():
            import bpy
            tmp = phy_setup()  # puts src on sys.path, so import after it
            from thedas_io import export, ui
            from thedas_io.phy.description import PhyReader
            try:
                # the capsule fixture has no mshs struct: borrow one with a baked mesh
                shutil.copy(os.path.join("data", "cai_lrgcrna_0.phy"),
                            os.path.join(tmp, "qm_uhm_basb_0.phy"))
                ui._import_row(
                    bpy.context,
                    {"package": None, "filename": "qm_uhm_basb_0.mmh",
                     "ext": ".mmh", "path": tmp + "/qm_uhm_basb_0.mmh"},
                    None, True, lambda t, m: None, True,
                )
                dll = os.environ["THEDAS_COOK_DLL"]
                for addon in bpy.context.preferences.addons.values():
                    prefs = getattr(addon, "preferences", None)
                    if prefs is not None and hasattr(prefs, "thedas_io_game_dir"):
                        prefs.thedas_io_game_dir = dll.rsplit("\\\\bin_ship\\\\", 1)[0]

                item = export.ITEMS["qm_uhm_basb_0.mmh"]
                arm = item["armature"]
                mesh = bpy.data.meshes.new("Hull")
                mesh.from_pydata(
                    [(0, 0, 0), (0.2, 0, 0), (0, 0.2, 0), (0, 0, 0.2)], [],
                    [(0, 1, 2), (0, 1, 3), (0, 2, 3), (1, 2, 3)],
                )
                # selected vertices, no selected faces: the operator builds a hull
                for v in mesh.vertices:
                    v.select = True
                obj = bpy.data.objects.new("Hull", mesh)
                bpy.context.collection.objects.link(obj)
                obj.parent = arm
                bpy.context.view_layer.objects.active = obj
                obj.select_set(True)
                bpy.context.scene.thedas_io_collision_bone = "GOB"

                result = bpy.ops.thedas_io.add_collision(kind="MESH")

                out_dir = os.path.join(tmp, "out")
                written, errors = export.export_all(out_dir)
                path = os.path.join(out_dir, "qm_uhm_basb_0.phy")
                raw = open(path, "rb").read() if os.path.exists(path) else b""
                added = next((s for s in PhyReader(raw).shapes
                              if s.name == "Mesh_GOB"), None) if raw else None
                return {
                    "result": sorted(result),
                    "written": written,
                    "errors": errors,
                    "kind": added.kind if added else None,
                    "verts": added.mesh.vertex_count if added and added.mesh else None,
                    "tris": added.mesh.tri_count if added and added.mesh else None,
                }
            finally:
                phy_cleanup(tmp)
        """)
    ) == {
        "result": ["FINISHED"],
        "written": ["qm_uhm_basb_0.mmh", "qm_uhm_basb_0.phy"],
        "errors": [],
        "kind": "mshs",
        "verts": 4,
        "tris": 4,
    }


def test_mesh_collision_keeps_its_position_on_export():
    # a mesh shape's vertices are centred on the shape's own origin (the real
    # 12x16 m stairs collision sits at +-0.1 m), so POSITION is what places it
    # on the bone. Reading the proxy's location back as zero wrote that zero
    # over the file's transform, so a plain import/export moved every mesh
    # collision whose POSITION was not already zero (69 of the 148 in the
    # shipped game).
    assert run(
        _PHY_SETUP
        + textwrap.dedent("""\
        def main():
            import bpy
            tmp = phy_setup()  # puts src on sys.path, so import after it
            from thedas_io import export, ui
            from thedas_io.phy.description import PhyReader
            from thedas_io.phy.export import phy_bytes
            try:
                # the capsule fixture has no mesh shape, so borrow one and move
                # it off the origin through the patcher the tool itself uses
                raw = open(os.path.join("data", "cai_lrgcrna_0.phy"), "rb").read()
                shapes = PhyReader(raw).shapes
                moved = shapes[0].path
                raw = phy_bytes(raw, {moved: {"position": (1.5, -2.0, 3.0, 1.0)}})
                open(os.path.join(tmp, "qm_uhm_basb_0.phy"), "wb").write(raw)

                ui._import_row(
                    bpy.context,
                    {"package": None, "filename": "qm_uhm_basb_0.mmh",
                     "ext": ".mmh", "path": tmp + "/qm_uhm_basb_0.mmh"},
                    None, True, lambda t, m: None, True,
                )
                item = export.ITEMS["qm_uhm_basb_0.mmh"]
                parsed = item.get("phy_shapes") or []
                proxies = item.get("collision") or []
                pair = [(s, p) for s, p in zip(parsed, proxies)
                        if s.mesh is not None]
                return {
                    "mesh_shapes": len(pair),
                    "file_position": [round(v, 3)
                                      for v in pair[0][0].position[:3]],
                    "proxy_location": [round(v, 3)
                                       for v in pair[0][1].location],
                    "untouched_writes_nothing": export._phy_bytes(item) is None,
                    "vertices_kept": len(pair[0][1].data.vertices),
                }
            finally:
                phy_cleanup(tmp)
        """)
    ) == {
        "mesh_shapes": 2,
        "file_position": [1.5, -2.0, 3.0],
        "proxy_location": [1.5, -2.0, 3.0],
        "untouched_writes_nothing": True,
        "vertices_kept": 28,
    }


def test_a_phy_that_cases_a_bone_differently_still_parents():
    # the .phy repeats the mmh's node names, so a file can disagree with the
    # armature on casing; the proxy still has to land on the bone, and store the
    # armature's own spelling so later edits and adoption address the same bone
    assert run(
        _PHY_SETUP
        + textwrap.dedent("""\
        def main():
            import bpy
            tmp = phy_setup()  # puts src on sys.path, so import after it
            from thedas_io import ui
            from thedas_io.phy.description import PhyReader
            from thedas_io.phy.scene import build_proxies
            try:
                ui._import_row(
                    bpy.context,
                    {"package": None, "filename": "qm_uhm_basb_0.mmh",
                     "ext": ".mmh", "path": tmp + "/qm_uhm_basb_0.mmh"},
                    None, True, lambda t, m: None, True,
                )
                arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
                reader = PhyReader(open(os.path.join(
                    tmp, "qm_uhm_basb_0.phy"), "rb").read())
                before = sorted(s.bone for s in reader.shapes)
                for cobj in reader.objects:
                    for shape in cobj.shapes:
                        shape.bone = shape.bone.swapcase()
                bones = {b.name: arm for b in arm.data.bones}
                made = build_proxies(bpy.context, reader, bones, "case_probe")
                return {
                    "file_bones": before,
                    "asked": sorted(s.bone for s in reader.shapes),
                    "parented": sorted(o.parent_bone for o in made),
                    "stored": sorted(o["thedas_io_phy_bone"] for o in made),
                    "unparented": [o.name for o in made if o.parent_type != "BONE"],
                }
            finally:
                phy_cleanup(tmp)
        """)
    ) == {
        "file_bones": ["Head", "Neck1"],
        "asked": ["hEAD", "nECK1"],
        "parented": ["Head", "Neck1"],
        "stored": ["Head", "Neck1"],
        "unparented": [],
    }


def test_a_new_shape_lands_on_the_cursor_and_on_the_picked_bone():
    assert run(
        _PHY_SETUP
        + textwrap.dedent("""\
        def main():
            import bpy
            tmp = phy_setup()  # puts src on sys.path, so import after it
            from thedas_io import export, ui
            from thedas_io.phy.description import PhyReader
            try:
                ui._import_row(
                    bpy.context,
                    {"package": None, "filename": "qm_uhm_basb_0.mmh",
                     "ext": ".mmh", "path": tmp + "/qm_uhm_basb_0.mmh"},
                    None, True, lambda t, m: None, True,
                )
                item = export.ITEMS["qm_uhm_basb_0.mmh"]
                arm = next(o for o in bpy.context.scene.objects
                           if o.type == "ARMATURE")
                bpy.context.view_layer.objects.active = arm
                bpy.context.scene.thedas_io_collision_bone = "Head"
                bpy.context.scene.cursor.location = (0.5, 0.25, 1.0)
                head = arm.data.bones["Head"]

                added = sorted(bpy.ops.thedas_io.add_collision(
                    kind="CAPSULE", radius=0.2, height=0.2))
                proxy = item["collision"][-1]
                out_dir = os.path.join(tmp, "out")
                written, errors = export.export_all(out_dir)
                shapes = PhyReader(open(os.path.join(out_dir,
                                                     "qm_uhm_basb_0.phy"),
                                        "rb").read()).shapes
                new = [s for s in shapes if s.name.startswith("Capsule_Head")]
                from mathutils import Vector
                from thedas_io.phy.scene import NODE_TO_BONE
                cursor = bpy.context.scene.cursor.location
                rest = head.matrix_local.to_quaternion()
                offset = rest.inverted() @ (Vector(cursor) - head.head_local)
                expect = (round(offset[1], 2), round(offset[2], 2), round(offset[0], 2))
                got = tuple(round(v, 2) for v in new[0].position[:3]) if new else None
                world_ok = False
                if new:
                    world = head.head_local + head.matrix_local.to_3x3() @ (
                        NODE_TO_BONE.to_3x3() @ Vector(new[0].position[:3]))
                    world_ok = tuple(round(v, 2) for v in world) == tuple(
                        round(v, 2) for v in cursor)
                return {
                    "added": added,
                    "errors": errors,
                    "count": len(shapes),
                    "spawned": [proxy.name, proxy.get("thedas_io_phy_kind"),
                                proxy.parent_bone],
                    "pos_ok": got == expect,
                    "world_ok": world_ok,
                    "bone": new[0].bone if new else None,
                    "radius": round(new[0].radius, 3) if new else None,
                }
            finally:
                phy_cleanup(tmp)
        """)
    ) == {
        "added": ["FINISHED"],
        "errors": [],
        "count": 3,
        "spawned": ["Capsule_Head", "caps", "Head"],
        "pos_ok": True,
        "world_ok": True,
        "bone": "Head",
        "radius": 0.2,
    }


def test_removing_a_shape_cuts_it_out_of_the_phy():
    assert run(
        _PHY_SETUP
        + textwrap.dedent("""\
        def main():
            import bpy
            tmp = phy_setup()  # puts src on sys.path, so import after it
            from thedas_io import export, ui
            from thedas_io.phy.description import PhyReader
            try:
                ui._import_row(
                    bpy.context,
                    {"package": None, "filename": "qm_uhm_basb_0.mmh",
                     "ext": ".mmh", "path": tmp + "/qm_uhm_basb_0.mmh"},
                    None, True, lambda t, m: None, True,
                )
                item = export.ITEMS["qm_uhm_basb_0.mmh"]
                doomed = item["collision"][0]
                name = doomed.name
                done = sorted(bpy.ops.thedas_io.remove_collision(shape=name))
                listed = [o.name for o in item["collision"]]
                shapes_kept = [s.name for s in item.get("phy_shapes") or []]

                out_dir = os.path.join(tmp, "out")
                written, errors = export.export_all(out_dir)
                after = PhyReader(open(os.path.join(out_dir,
                                                    "qm_uhm_basb_0.phy"), "rb").read())
                return {
                    "done": done,
                    "gone_from_scene": bpy.data.objects.get(name) is None,
                    "listed": listed,
                    "shapes_kept": shapes_kept,
                    "written": written,
                    "errors": errors,
                    "left": [s.name for s in after.shapes],
                    "check_model": export.check_model(),
                }
            finally:
                phy_cleanup(tmp)
        """)
    ) == {
        "done": ["FINISHED"],
        "gone_from_scene": True,
        "listed": ["HED_Capsule02"],
        "shapes_kept": ["HED_Capsule02"],
        "written": ["qm_uhm_basb_0.mmh", "qm_uhm_basb_0.phy"],
        "errors": [],
        "left": ["HED_Capsule02"],
        "check_model": [],
    }


def test_moving_a_shape_to_another_bone_rewrites_it_under_that_bone():
    # moving a file shape = cut it out of the old bone, add it under the new:
    # same size and transform, new parent
    assert run(
        _PHY_SETUP
        + textwrap.dedent("""\
        def main():
            import bpy
            tmp = phy_setup()  # puts src on sys.path, so import after it
            from thedas_io import export, ui
            from thedas_io.phy.description import PhyReader
            try:
                ui._import_row(
                    bpy.context,
                    {"package": None, "filename": "qm_uhm_basb_0.mmh",
                     "ext": ".mmh", "path": tmp + "/qm_uhm_basb_0.mmh"},
                    None, True, lambda t, m: None, True,
                )
                item = export.ITEMS["qm_uhm_basb_0.mmh"]
                moving = item["collision"][1]
                was = PhyReader(item["phy_raw"]).shapes[1]
                done = sorted(bpy.ops.thedas_io.pick_collision_bone(
                    shape=moving.name, bone="Neck1"))

                out_dir = os.path.join(tmp, "out")
                written, errors = export.export_all(out_dir)
                after = PhyReader(open(os.path.join(out_dir,
                                                    "qm_uhm_basb_0.phy"), "rb").read())
                moved = after.shapes[1]
                return {
                    "done": done,
                    "before_bone": was.bone,
                    "after_bone": moved.bone,
                    "proxy_bone": moving.get("thedas_io_phy_bone"),
                    "all_bones": sorted(s.bone for s in after.shapes),
                    "radius": [round(was.radius, 4), round(moved.radius, 4)],
                    "position": [round(was.position[1], 4),
                                 round(moved.position[1], 4)],                    "count": len(after.shapes),
                    "written": written,
                    "errors": errors,
                    "check_model": export.check_model(),
                }
            finally:
                phy_cleanup(tmp)
        """)
    ) == {
        "done": ["FINISHED"],
        "before_bone": "Head",
        "after_bone": "Neck1",
        "proxy_bone": "Neck1",
        "all_bones": ["Neck1", "Neck1"],
        "radius": [0.1061, 0.1061],
        "position": [-0.0371, -0.0371],
        "count": 2,
        "written": ["qm_uhm_basb_0.mmh", "qm_uhm_basb_0.phy"],
        "errors": [],
        "check_model": [],
    }


def test_phy_is_gated_when_the_switch_is_turned_off():
    # collision handling is on by default; turning it off makes import skip
    # proxies and export leave the .phy out
    assert run(
        textwrap.dedent("""\
        import os
        import shutil
        import sys
        import tempfile
        def main():
            sys.path.insert(0, "src")
            import bpy
            import thedas_io as ext
            tmp = tempfile.mkdtemp()
            for name in ("qm_uhm_basb_0.mmh", "qm_uhm_basb_0.phy"):
                shutil.copy(os.path.join("data", name), os.path.join(tmp, name))
            ext.register()
            try:
                for addon in bpy.context.preferences.addons.values():
                    prefs = getattr(addon, "preferences", None)
                    if prefs is not None and hasattr(prefs, "thedas_io_enable_phy"):
                        prefs.thedas_io_enable_phy = False
                from thedas_io import export, ui
                ui._import_row(
                    bpy.context,
                    {"package": None, "filename": "qm_uhm_basb_0.mmh",
                     "ext": ".mmh", "path": tmp + "/qm_uhm_basb_0.mmh"},
                    None, True, lambda t, m: None, True,
                )
                item = export.ITEMS["qm_uhm_basb_0.mmh"]
                out = {
                    "collision": len(item.get("collision") or []),
                    "phy_additions": bool(item.get("phy_additions")),
                }
                out_dir = os.path.join(tmp, "out")
                written, errors = export.export_all(out_dir)
                out["phy_written"] = os.path.exists(
                    os.path.join(out_dir, "qm_uhm_basb_0.phy"))
                return out
            finally:
                for o in list(bpy.context.scene.objects):
                    bpy.data.objects.remove(o, do_unlink=True)
                ext.unregister()
        main()
        """)
    ) == {"collision": 0, "phy_additions": False, "phy_written": False}


def test_animation_loads_from_the_asset_list_like_any_other_import():
    # the clip is picked from the scanned asset list - the same rows the .erf /
    # .rim scan fills - and read through extract(), not from a separate file
    assert run(
        textwrap.dedent("""\
        import os
        import sys
        sys.path.insert(0, "src")
        def main():
            import bpy
            import thedas_io as ext
            ext.register()
            try:
                arm = bpy.data.armatures.new("rig")
                obj = bpy.data.objects.new("rig", arm)
                bpy.context.collection.objects.link(obj)
                bpy.context.view_layer.objects.active = obj
                bpy.ops.object.mode_set(mode="EDIT")
                eb = arm.edit_bones.new("Chest")
                eb.head = (0.0, 0.0, 1.0)
                eb.tail = (0.0, 0.0, 1.1)
                eb2 = arm.edit_bones.new("LeftClav")
                eb2.parent = eb
                eb2.head = (0.2, 0.0, 1.05)
                eb2.tail = (0.25, 0.0, 1.05)
                bpy.ops.object.mode_set(mode="OBJECT")
                arm.bones["Chest"]["thedas_io_xprt"] = "chest_rotation"
                row = bpy.context.scene.thedas_io_assets.add()
                row.filename = "c_dog.sit_p.ani"
                row.ext = ".ani"
                row.package = ""
                row.path = os.path.abspath(os.path.join("data", "c_dog.sit_p.ani"))
                bpy.context.scene.thedas_io_index = (
                    len(bpy.context.scene.thedas_io_assets) - 1)
                out = {}
                res = bpy.ops.thedas_io.load_animation(fps=30.0)
                out["result"] = sorted(res)
                act = obj.animation_data.action
                out["action_name"] = (
                    act.name if act and not act.name.rsplit(".", 1)[-1].isdigit()
                    else act.name.rsplit(".", 1)[0] if act else None)
                if act:
                    from thedas_io.ani.scene import _fcurves
                    curves = _fcurves(act)
                    out["chest_rot"] = any(
                        "Chest" in fc.data_path and
                        "rotation_quaternion" in fc.data_path
                        for fc in curves)
                    out["fcurves"] = len(curves)
                    bpy.context.scene.frame_set(0)
                    bpy.context.view_layer.update()
                    q0 = tuple(obj.pose.bones["Chest"].rotation_quaternion)
                    bpy.context.scene.frame_set(28)
                    bpy.context.view_layer.update()
                    q1 = tuple(obj.pose.bones["Chest"].rotation_quaternion)
                    out["plays"] = q0 != q1
                    out["other_at_rest"] = all(
                        abs(obj.pose.bones["LeftClav"].rotation_quaternion[i]
                            - (1.0 if i == 0 else 0.0)) < 1e-6
                        for i in range(4))
                return out
            finally:
                for o in list(bpy.context.scene.objects):
                    bpy.data.objects.remove(o, do_unlink=True)
                ext.unregister()
        main()
        """)
    ) == {
        "result": ["FINISHED"],
        "action_name": "c_dog.sit_p.ani",
        "chest_rot": True,
        "fcurves": 14,
        "plays": True,
        "other_at_rest": True,
    }


def test_ani_world_targets_match_the_mmh_node_chain():
    # compare Blender's evaluated bones to the game-space chain evaluated from
    # the MMH local transforms + ANI channel values. This catches axis/frame
    # mistakes that a key-count test cannot see.
    assert run(
        textwrap.dedent("""\
        import math
        import os
        import sys
        sys.path.insert(0, "src")
        def main():
            import bpy
            from mathutils import Matrix, Quaternion, Vector
            import thedas_io as ext
            ext.register()
            try:
                from thedas_io import ui
                from thedas_io.geometry import node_local
                from thedas_io.mmh.description import MMHReader
                from thedas_io.ani.description import ANIReader
                from thedas_io.ani.scene import _sample
                ui._import_row(
                    bpy.context,
                    {"package": None, "filename": "c_doga_0.mmh",
                     "ext": ".mmh", "path": os.path.abspath(
                         os.path.join("data", "c_doga_0.mmh"))},
                    None, True, lambda t, m: None, True,
                )
                arm = next(o for o in bpy.context.scene.objects
                           if o.type == "ARMATURE")
                tree = MMHReader(open("data/c_doga_0.mmh", "rb").read()).tree
                anim = ANIReader(open("data/c_dog.sit_p.ani", "rb").read()).animation
                from thedas_io.ani.scene import build_action
                fps = 30.0
                build_action(anim, arm, fps)

                parent = {}
                xprts = {}
                for n in tree.walk():
                    for c in n.children:
                        parent[id(c)] = n
                    if n.kind == "node":
                        xprts[n.name] = {
                            str(c.values[6052]): c.values[6052]
                            for c in n.children
                            if c.kind == "xprt" and c.values.get(6052)
                        }
                channels = {n.name: n for n in anim.nodes}

                def chain(node):
                    out = []
                    cur = node
                    while cur is not None:
                        if cur.kind == "node":
                            out.append(cur)
                        cur = parent.get(id(cur))
                    return list(reversed(out))

                def node_matrix(bone_name, time=None):
                    m = Matrix.Identity(4)
                    for n in chain(next(n for n in tree.walk()
                                        if n.kind == "node" and n.name == bone_name)):
                        pos, q, _ = node_local(n.values)
                        rest_pos = Vector(pos[:3])
                        rest_quat = Quaternion((q[3], q[0], q[1], q[2]))
                        for export_name in xprts.get(n.name, {}):
                            ch = channels.get(export_name)
                            if ch is None or time is None:
                                continue
                            if ch.target in (2, 4):
                                q = _sample(ch.keys, time)
                            elif ch.target == 6:
                                off = Vector(_sample(ch.keys, time)[:3])
                                pos = rest_pos + rest_quat @ off
                        quat = Quaternion((q[3], q[0], q[1], q[2]))
                        m = m @ Matrix.LocRotScale(Vector(pos[:3]), quat,
                                                   (1.0, 1.0, 1.0))
                    return m

                errors = []
                for bone_name, export_name in (("Chest", "chest_rotation"),
                                               ("LeftFemor", "leftfemor_rotation"),
                                               ("LeftClav", "leftclav_rotation")):
                    ch = channels[export_name]
                    t = ch.keys[min(7, len(ch.keys) - 1)][0]
                    b = arm.data.bones[bone_name]
                    rest_node = node_matrix(bone_name)
                    anim_node = node_matrix(bone_name, t)
                    target = anim_node @ rest_node.inverted() @ b.matrix_local
                    frame = t * fps
                    whole = math.floor(frame)
                    bpy.context.scene.frame_set(whole, subframe=frame-whole)
                    bpy.context.view_layer.update()
                    got = arm.pose.bones[bone_name].matrix
                    locerr = (got.to_translation() - target.to_translation()).length
                    roterr = got.to_quaternion().rotation_difference(
                        target.to_quaternion()).angle
                    errors.append((locerr, roterr))
                out = {
                    "bones": len(errors),
                    "max_loc": round(max(e[0] for e in errors), 6),
                    "max_rot": round(max(e[1] for e in errors), 6),
                }
            finally:
                for o in list(bpy.context.scene.objects):
                    bpy.data.objects.remove(o, do_unlink=True)
                ext.unregister()
            return out
    """)
    ) == {"bones": 3, "max_loc": 0.0, "max_rot": 0.0}


def test_edited_pose_exports_back_into_the_ani():
    # unedited export is byte-identical; an edited chest pose changes only the
    # keys that moved, the file keeps its size, and the rest is untouched
    assert run(
        textwrap.dedent("""\
        import os
        import sys
        sys.path.insert(0, "src")
        def main():
            import bpy
            from mathutils import Matrix
            import thedas_io as ext
            ext.register()
            try:
                from thedas_io import ui
                from thedas_io.ani.description import ANIReader
                from thedas_io.ani.export import export_action
                from thedas_io.ani.scene import build_action
                ui._import_row(
                    bpy.context,
                    {"package": None, "filename": "c_doga_0.mmh", "ext": ".mmh",
                     "path": os.path.abspath(os.path.join("data", "c_doga_0.mmh"))},
                    None, True, lambda t, m: None, True,
                )
                arm = next(o for o in bpy.context.scene.objects
                           if o.type == "ARMATURE")
                raw = open(os.path.join("data", "c_dog.sit_p.ani"), "rb").read()
                anim = ANIReader(raw).animation
                action = build_action(anim, arm, 30.0)
                arm.animation_data_create().action = action
                out = {}
                out["unedited_identical"] = export_action(
                    bpy.context, arm, raw, 30.0) == raw
                chest = next(b.name for b in arm.data.bones
                             if "chest_rotation" in (b.get("thedas_io_xprt") or "").split(","))
                bpy.context.scene.frame_set(0)
                pb = arm.pose.bones[chest]
                pb.matrix = Matrix.Rotation(0.3, 4, "Z") @ pb.matrix
                pb.keyframe_insert("rotation_quaternion", frame=0)
                edited = export_action(bpy.context, arm, raw, 30.0)
                after = ANIReader(edited).animation
                before_chest = anim.by_name("chest_rotation").keys
                after_chest = after.by_name("chest_rotation").keys
                out["same_size"] = len(edited) == len(raw)
                out["first_key_moved"] = before_chest[0][1] != after_chest[0][1]
                out["later_keys_kept"] = before_chest[1:] == after_chest[1:]
                out["other_channels_kept"] = all(
                    n.keys == anim.by_name(n.name).keys
                    for n in after.nodes if n.name != "chest_rotation")
                return out
            finally:
                ext.unregister()
        """),
    ) == {
        "unedited_identical": True,
        "same_size": True,
        "first_key_moved": True,
        "later_keys_kept": True,
        "other_channels_kept": True,
    }


def test_da2_raw_node_ids_stay_raw_and_bind_only_by_their_id():
    # da2 names a channel by its u32 id: with no table nothing binds, never a
    # wrong bone. a bone stamped with the id binds, and a 48-bit only clip
    # still has to produce key times.
    assert run(
        textwrap.dedent("""\
        import os
        import sys
        sys.path.insert(0, "src")
        def main():
            import bpy
            import thedas_io as ext
            ext.register()
            try:
                from thedas_io import ui
                from thedas_io.ani.description import Animation, AnimNode, ROTATION48
                from thedas_io.ani.scene import _fcurves, build_action
                ui._import_row(
                    bpy.context,
                    {"package": None, "filename": "c_doga_0.mmh", "ext": ".mmh",
                     "path": os.path.abspath(os.path.join("data", "c_doga_0.mmh"))},
                    None, True, lambda t, m: None, True,
                )
                arm = next(o for o in bpy.context.scene.objects
                           if o.type == "ARMATURE")
                node = AnimNode("506703156", ROTATION48,
                                [(0.0, (0.0, 0.0, 0.0, 1.0)),
                                 (1.0, (0.0, 0.0, 0.3826834, 0.9238795))])
                anim = Animation("hash.ani", 1.0, False, [node])
                out = {}
                out["raw_id_binds_nothing"] = len(_fcurves(build_action(anim, arm, 30.0))) == 0
                out["table_binds_by_name"] = len(_fcurves(
                    build_action(anim, arm, 30.0, {"506703156": "chest_rotation"}))) > 0
                arm.data.bones[0]["thedas_io_xprt"] = "506703156"
                stamped = build_action(anim, arm, 30.0)
                out["raw_id_binds_when_stamped"] = len(_fcurves(stamped)) > 0
                out["rotation_only_has_keys"] = len(stamped.frame_range) > 0
                return out
            finally:
                ext.unregister()
        """),
    ) == {
        "raw_id_binds_nothing": True,
        "table_binds_by_name": True,
        "raw_id_binds_when_stamped": True,
        "rotation_only_has_keys": True,
    }


def test_export_assets_writes_an_edited_ani_next_to_its_armature():
    # export all writes the .ani the armature plays, but only once its keys
    # moved: an untouched clip re-encodes to its source bytes and is left out
    assert run(
        textwrap.dedent("""\
        import os
        import sys
        import tempfile
        sys.path.insert(0, "src")
        def main():
            import bpy
            from mathutils import Matrix
            import thedas_io as ext
            ext.register()
            try:
                from thedas_io import ui
                from thedas_io.ani.description import ANIReader
                ui._import_row(
                    bpy.context,
                    {"package": None, "filename": "c_doga_0.mmh", "ext": ".mmh",
                     "path": os.path.abspath(os.path.join("data", "c_doga_0.mmh"))},
                    None, True, lambda t, m: None, True,
                )
                arm = next(o for o in bpy.context.scene.objects
                           if o.type == "ARMATURE")
                bpy.context.view_layer.objects.active = arm
                ani = os.path.abspath(os.path.join("data", "c_dog.sit_p.ani"))
                bpy.ops.thedas_io.load_animation(filepath=ani, fps=30.0)
                raw = open(ani, "rb").read()

                quiet = tempfile.mkdtemp()
                bpy.ops.thedas_io.export_assets(directory=quiet)
                out = {"unedited_writes_no_ani": not any(
                    n.lower().endswith(".ani") for n in os.listdir(quiet))}

                chest = next(b.name for b in arm.data.bones
                             if "chest_rotation" in
                             (b.get("thedas_io_xprt") or "").split(","))
                bpy.context.scene.frame_set(0)
                pb = arm.pose.bones[chest]
                pb.matrix = Matrix.Rotation(0.3, 4, "Z") @ pb.matrix
                pb.keyframe_insert("rotation_quaternion", frame=0)

                edited = tempfile.mkdtemp()
                bpy.ops.thedas_io.export_assets(directory=edited)
                target = os.path.join(edited, "c_dog.sit_p.ani")
                out["ani_written"] = os.path.isfile(target)
                if out["ani_written"]:
                    before = ANIReader(raw).animation.by_name("chest_rotation").keys
                    after = ANIReader(open(target, "rb").read()).animation
                    out["chest_moved"] = before[0][1] != after.by_name(
                        "chest_rotation").keys[0][1]
                return out
            finally:
                ext.unregister()
        """),
    ) == {
        "unedited_writes_no_ani": True,
        "ani_written": True,
        "chest_moved": True,
    }


def test_export_assets_writes_every_clip_the_armature_loaded():
    # several clips on one rig: each exports its own edits, and a clip stamped
    # for another armature is left alone
    assert run(
        textwrap.dedent("""\
        import os
        import sys
        import tempfile
        sys.path.insert(0, "src")
        def main():
            import bpy
            from mathutils import Matrix
            import thedas_io as ext
            ext.register()
            try:
                from thedas_io import ui
                ui._import_row(
                    bpy.context,
                    {"package": None, "filename": "c_doga_0.mmh", "ext": ".mmh",
                     "path": os.path.abspath(os.path.join("data", "c_doga_0.mmh"))},
                    None, True, lambda t, m: None, True,
                )
                arm = next(o for o in bpy.context.scene.objects
                           if o.type == "ARMATURE")
                bpy.context.view_layer.objects.active = arm
                ani = os.path.abspath(os.path.join("data", "c_dog.sit_p.ani"))

                def load(name=None):
                    bpy.ops.thedas_io.load_animation(filepath=ani, fps=30.0)
                    act = arm.animation_data.action
                    if name:
                        act.name = name
                    return act

                def nudge(action, frame, angle):
                    arm.animation_data.action = action
                    bpy.context.scene.frame_set(frame)
                    pb = arm.pose.bones[chest]
                    pb.matrix = Matrix.Rotation(angle, 4, "Z") @ pb.matrix
                    pb.keyframe_insert("rotation_quaternion", frame=frame)

                chest = next(b.name for b in arm.data.bones
                             if "chest_rotation" in
                             (b.get("thedas_io_xprt") or "").split(","))
                first = load()
                nudge(first, 0, 0.3)
                second = load("c_dog.sit_p_b.ani")
                nudge(second, 1, -0.2)
                foreign = first.copy()
                foreign.name = "other_rig.ani"
                foreign["thedas_io_ani_armature"] = "not_this_armature"

                out_dir = tempfile.mkdtemp()
                bpy.ops.thedas_io.export_assets(directory=out_dir)
                names = sorted(os.listdir(out_dir))
                out = {"files": [n for n in names if n.lower().endswith(".ani")]}
                out["foreign_skipped"] = "other_rig.ani" not in names
                a = open(os.path.join(out_dir, "c_dog.sit_p.ani"), "rb").read()
                b = open(os.path.join(out_dir, "c_dog.sit_p_b.ani"), "rb").read()
                out["own_edits"] = a != b
                return out
            finally:
                ext.unregister()
        """),
    ) == {
        "files": ["c_dog.sit_p.ani", "c_dog.sit_p_b.ani"],
        "foreign_skipped": True,
        "own_edits": True,
    }


def test_import_preset_assembles_parts_on_one_rig():
    # a .mor's parts import on their own rigs, then the first rig drives them
    # all; the preset's tint rows land on the material groups, and a .mop
    # patches only the rows it carries
    assert run(
        textwrap.dedent("""\
        import json
        import os
        import sys
        sys.path.insert(0, "src")
        def main():
            import bpy
            import thedas_io as ext
            ext.register()
            try:
                bpy.context.preferences.use_preferences_save = False
                bpy.context.scene.thedas_io_game = "DAO"
                from thedas_io.morph.description import MORReader
                from thedas_io.morph.importer import preset_armature

                def socket(obj_name, group_name, field):
                    for mat in bpy.data.objects[obj_name].data.materials:
                        for node in mat.node_tree.nodes:
                            group = getattr(node, "node_tree", None)
                            if group is not None and group.name == group_name:
                                return tuple(round(v, 3) for v in node.inputs[field].default_value)
                    return None

                def number(obj_name, group_name, field):
                    for mat in bpy.data.objects[obj_name].data.materials:
                        for node in mat.node_tree.nodes:
                            group = getattr(node, "node_tree", None)
                            if group is not None and group.name == group_name:
                                return round(float(node.inputs[field].default_value), 2)
                    return None

                path = os.path.abspath(os.path.join("data", "hm_cir100_inn_pat.mor"))
                out = {"res": sorted(bpy.ops.thedas_io.import_mor(filepath=path))}
                armatures = [o for o in bpy.data.objects if o.type == "ARMATURE"]
                meshes = [o for o in bpy.data.objects if o.type == "MESH"]
                master = preset_armature(bpy.context)
                out["master"] = master.name if master else ""
                out["parts"] = [p["name"] for p in json.loads(master["thedas_io_preset_parts"])]
                out["meshes"] = sorted(o.name for o in meshes)
                out["driven"] = all(
                    any(m.type == "ARMATURE" and m.object is master for m in o.modifiers)
                    for o in meshes
                )
                out["extra_hidden"] = all(
                    o.hide_viewport and o.parent is master
                    for o in armatures if o is not master
                )
                tints = json.loads(master["thedas_io_preset_tints"])
                out["tints"] = [t["name"] for t in tints]
                out["face_diffuse_a"] = socket(
                    "HM_UHM_BAS_FaceM1", "DAO Tint Diffuse", "Diffuse A")

                mop = os.path.abspath(os.path.join("data", "hm_hm1.mop"))
                out["mop_res"] = sorted(bpy.ops.thedas_io.import_mop(filepath=mop))
                out["mop_name"] = master.get("thedas_io_mop")
                out["face_after"] = socket(
                    "HM_UHM_BAS_FaceM1", "DAO Tint Diffuse", "Diffuse A")
                out["parts_still"] = len(json.loads(master["thedas_io_preset_parts"]))

                def image_of(obj_name, role):
                    for mat in bpy.data.objects[obj_name].data.materials:
                        for node in mat.node_tree.nodes:
                            if node.type == "TEX_IMAGE" and node.get("thedas_io_role") == role:
                                return node.image.name if node.image else ""
                    return ""

                out["age_normal"] = image_of(
                    "HM_UHM_BAS_FaceM1", "ageNormal").split(".")[0]
                out["age_diffuse"] = image_of(
                    "HM_UHM_BAS_FaceM1", "ageDiffuse").split(".")[0]

                return out
            finally:
                ext.unregister()
        """),
    ) == {
        "res": ["FINISHED"],
        "master": "hm_uhm_basa_0.mmh",
        "parts": ["HM_UHM_BASa_0", "hm_uem_basa_0", "hm_har_hc3a_0", "hm_ulm_basa_0"],
        "meshes": [
            "HM_HAR_HC3_HairM1",
            "HM_HAR_HC3_HairM2",
            "HM_UEM_BAS_EyesM1",
            "HM_UHM_BAS_FaceM1",
            "HM_ULM_BAS_LashesM1",
        ],
        "driven": True,
        "extra_hidden": True,
        "tints": ["t1_skn_003", "t3_eye_gry", "t3_har_dbr", "t1_stb_dbr", "t1_stb_dbr"],
        "face_diffuse_a": [0.94, 0.86, 0.66, 1.0],
        "mop_res": ["FINISHED"],
        "mop_name": "hm1",
        "face_after": [0.83, 0.78, 0.78, 1.0],
        "parts_still": 4,
        "age_normal": "uh_hed_olda_0n",
        "age_diffuse": "uh_hed_olda_0d",
    }


def test_morph_shapes_become_shape_keys():
    # a model param names a shape .mmh: its mesh lands as a shape key so the
    # toolset's shape slider is Blender's key value, and the shape import leaves
    # no objects behind
    assert run(
        textwrap.dedent("""\
        import os
        import sys
        sys.path.insert(0, "src")
        def main():
            import bpy
            import thedas_io as ext
            ext.register()
            try:
                bpy.context.preferences.use_preferences_save = False
                bpy.context.scene.thedas_io_game = "DAO"
                from thedas_io.morph.description import MORReader
                from thedas_io.morph.importer import (
                    apply_shapes, import_preset, preset_armature, rig_meshes)
                path = os.path.abspath(os.path.join("data", "hm_cir100_inn_pat.mor"))
                row = {"package": None, "filename": "hm_cir100_inn_pat.mor",
                       "ext": ".mor", "path": path}
                import_preset(bpy.context, MORReader(open(path, "rb").read()), row,
                              None, True, lambda level, message: None)
                arm = preset_armature(bpy.context)
                applied = apply_shapes(bpy.context, arm,
                                       [("uhm_chm_09a_0", 0.5)], row, None, True,
                                       "DAO", lambda level, message: None)
                face = next(o for o in rig_meshes(arm) if o.name.endswith("_FaceM1"))
                shape_keys = getattr(face.data, "shape_keys", None)
                keys = []
                if shape_keys is not None:
                    keys = [(k.name, round(k.value, 2)) for k in shape_keys.key_blocks
                            if k.name != "Basis"]
                return {
                    "applied": applied,
                    "keys": keys,
                    "leftover": sorted(o.name for o in bpy.data.objects
                                       if "UHM_CHM" in o.name.upper()),
                    "objects": len([o for o in bpy.data.objects if o.type == "ARMATURE"]),
                }
            finally:
                ext.unregister()
        """),
    ) == {
        "applied": ["FaceM1:uhm_chm_09a_0"],
        "keys": [["shape uhm_chm_09a_0", 0.5]],
        "leftover": [],
        "objects": 4,
    }


def test_tint_files_paint_their_nodes():
    # a slot names a .tnt: loading it must write those ten colours into the
    # node's tint groups, which is the path a .mop that only names tints needs
    assert run(
        textwrap.dedent("""\
        import os
        import sys
        sys.path.insert(0, "src")
        def main():
            import bpy
            import thedas_io as ext
            ext.register()
            try:
                bpy.context.preferences.use_preferences_save = False
                bpy.context.scene.thedas_io_game = "DAO"
                from thedas_io.morph.description import MORReader
                from thedas_io.morph.importer import (
                    apply_tint_files, import_preset, preset_armature)

                path = os.path.abspath(os.path.join("data", "hm_cir100_inn_pat.mor"))
                row = {"package": None, "filename": "hm_cir100_inn_pat.mor",
                       "ext": ".mor", "path": path}
                import_preset(bpy.context, MORReader(open(path, "rb").read()), row,
                              None, True, lambda level, message: None)
                arm = preset_armature(bpy.context)
                tint = os.path.abspath(os.path.join("data", "t1_skn_003.tnt"))

                def socket(obj_name, field):
                    mat = bpy.data.objects[obj_name].data.materials[0]
                    for node in mat.node_tree.nodes:
                        group = getattr(node, "node_tree", None)
                        if group is not None and group.name == "DAO Tint Diffuse":
                            return tuple(round(v, 3) for v in node.inputs[field].default_value)
                    return None

                out = {"before": socket("HM_UHM_BAS_FaceM1", "Diffuse R")}
                out["applied"] = apply_tint_files(
                    arm, [{"name": "t1_skn_003", "file": tint}],
                    lambda level, message: None)
                out["after"] = socket("HM_UHM_BAS_FaceM1", "Diffuse R")
                return out
            finally:
                ext.unregister()
        """),
    ) == {
        "before": [0.0, 0.0, 0.0, 0.0],
        "applied": ["FaceM1:t1_skn_003"],
        "after": [1.0, 1.0, 1.0, 1.0],
    }


def test_mop_imports_the_head_it_overrides():
    # picking a .mop with nothing imported builds the head from the mop's own
    # parts, then applies the override; the asset list filter offers MOR/MOP
    assert run(
        textwrap.dedent("""\
        import os
        import sys
        sys.path.insert(0, "src")
        def main():
            import bpy
            import thedas_io as ext
            ext.register()
            try:
                bpy.context.preferences.use_preferences_save = False
                bpy.context.scene.thedas_io_game = "DAO"
                from thedas_io import ui
                from thedas_io.morph.importer import preset_armature, rig_meshes
                from thedas_io.morph.operators import run_preset
                path = os.path.abspath(os.path.join("data", "hm_hm1.mop"))
                row = {"package": None, "filename": "hm_hm1.mop",
                       "ext": ".mop", "path": path}
                result = run_preset(bpy.context, open(path, "rb").read(), row,
                                    lambda level, message: None)
                arm = preset_armature(bpy.context)
                return {
                    "result": sorted(result),
                    "master": arm.name if arm else "",
                    "mop": arm.get("thedas_io_mop") if arm else "",
                    "meshes": sorted(o.name for o in rig_meshes(arm)) if arm else [],
                    "exts": [item[0] for item in ui._EXT_ITEMS],
                }
            finally:
                ext.unregister()
        """),
    ) == {
        "result": ["FINISHED"],
        "master": "hm_uhm_basa_0.mmh",
        "mop": "hm1",
        "meshes": [
            "HM_HAR_HB1_HairM1",
            "HM_HAR_HB1_HairM2",
            "HM_UEM_BAS_EyesM1",
            "HM_UHM_BAS_FaceM1",
            "HM_ULM_BAS_LashesM1",
        ],
        "exts": ["NONE", "MSH", "MMH", "ANI", "MOR", "MOP"],
    }


def test_hand_keyframes_at_any_time_become_new_keys():
    # a keyframe between the file's own key times (3.5 s, 4.75 s) is exported
    # as a new key; the other channels are unchanged
    assert run(
        textwrap.dedent("""\
        import os
        import sys
        sys.path.insert(0, "src")
        def main():
            import bpy
            from mathutils import Matrix
            import thedas_io as ext
            ext.register()
            try:
                from thedas_io import ui
                from thedas_io.ani.description import ANIReader
                from thedas_io.ani.export import export_action
                import math
                from thedas_io.ani.scene import build_action
                ui._import_row(
                    bpy.context,
                    {"package": None, "filename": "c_doga_0.mmh", "ext": ".mmh",
                     "path": os.path.abspath(os.path.join("data", "c_doga_0.mmh"))},
                    None, True, lambda t, m: None, True,
                )
                arm = next(o for o in bpy.context.scene.objects
                           if o.type == "ARMATURE")
                raw = open(os.path.join("data", "c_dog.sit_p.ani"), "rb").read()
                anim = ANIReader(raw).animation
                action = build_action(anim, arm, 30.0)
                arm.animation_data_create().action = action
                chest = next(b.name for b in arm.data.bones
                             if "chest_rotation" in (b.get("thedas_io_xprt") or "").split(","))
                pb = arm.pose.bones[chest]
                for frame, angle in ((105.0, 0.3), (142.5, 0.5)):
                    bpy.context.scene.frame_set(int(frame))
                    bpy.context.scene.frame_subframe = frame - int(frame)
                    bpy.context.view_layer.update()
                    pb.matrix = Matrix.Rotation(angle, 4, "Z") @ pb.matrix
                    pb.keyframe_insert("rotation_quaternion", frame=frame)
                edited = export_action(bpy.context, arm, raw, 30.0)
                after = ANIReader(edited).animation
                keys = after.by_name("chest_rotation").keys
                def near(t):
                    return [(tt, q) for tt, q in keys if abs(tt - t) < 0.01]
                orig = anim.by_name("chest_rotation").keys
                out = {}
                out["key_at_3_5"] = len(near(3.5)) == 1
                out["key_at_4_75"] = len(near(4.75)) == 1
                from mathutils import Quaternion
                a = Quaternion((near(3.5)[0][1][3], *near(3.5)[0][1][:3]))
                b = Quaternion((orig[-1][1][3], *orig[-1][1][:3]))
                out["posed_at_3_5"] = a.rotation_difference(b).angle > 0.1
                out["length"] = abs(after.length - 4.75) < 1e-3
                def same(x, y):
                    def close(q, r):
                        if len(q) == 4:
                            d = abs(sum(a * b for a, b in zip(q, r)))
                            return 2 * math.acos(min(1.0, d)) < 1e-3
                        return all(abs(a - b) < 1e-3 for a, b in zip(q, r))
                    return len(x) == len(y) and all(
                        abs(s - t) < 1e-3 and close(q, r)
                        for (s, q), (t, r) in zip(x, y))
                out["bad"] = [n.name for n in after.nodes if n.name != "chest_rotation" and not same(n.keys, anim.by_name(n.name).keys)]
                out["others_kept"] = not out["bad"]
                return out
            finally:
                ext.unregister()
        """),
    ) == {
        "key_at_3_5": True,
        "key_at_4_75": True,
        "posed_at_3_5": True,
        "length": True,
        "bad": [],
        "others_kept": True,
    }


def test_import_buttons_play_an_ani_on_the_armature():
    assert run(
        textwrap.dedent("""\
        import os
        import sys
        sys.path.insert(0, "src")
        def main():
            import bpy
            import thedas_io as ext
            ext.register()
            try:
                from thedas_io import ui
                from thedas_io.ani.scene import _fcurves
                ui._import_row(bpy.context, {"package": None, "filename": "c_doga_0.mmh",
                    "ext": ".mmh", "path": os.path.abspath(
                        os.path.join("data", "c_doga_0.mmh"))},
                    None, True, lambda t, m: None, True)
                arm = next(o for o in bpy.context.scene.objects
                           if o.type == "ARMATURE")
                bpy.context.view_layer.objects.active = arm
                scene = bpy.context.scene
                out = {}
                row = scene.thedas_io_assets.add()
                row.filename = "c_dog.sit_p.ani"
                row.ext = ".ani"
                row.package = ""
                row.path = os.path.abspath(os.path.join("data", "c_dog.sit_p.ani"))
                scene.thedas_io_index = len(scene.thedas_io_assets) - 1
                out["selected"] = sorted(bpy.ops.thedas_io.import_asset())
                act = arm.animation_data.action if arm.animation_data else None
                out["selected_curves"] = len(_fcurves(act)) if act else 0
                arm.animation_data.action = None
                scene.thedas_io_disk_file = os.path.abspath(
                    os.path.join("data", "c_dog.sit_p.ani"))
                out["file"] = sorted(bpy.ops.thedas_io.import_file())
                act = arm.animation_data.action if arm.animation_data else None
                out["file_curves"] = len(_fcurves(act)) if act else 0
                out["same"] = (out["selected_curves"] == out["file_curves"]
                               and out["selected_curves"] > 0)
                return out
            finally:
                ext.unregister()
        """),
    ) == {
        "selected": ["FINISHED"],
        "selected_curves": 567,
        "file": ["FINISHED"],
        "file_curves": 567,
        "same": True,
    }


def test_export_leaves_the_current_frame_alone():
    # export samples the pose across the clip, but must put the scene back
    # exactly where it was, subframe included
    assert run(
        textwrap.dedent("""\
        import os
        import sys
        sys.path.insert(0, "src")
        def main():
            import bpy
            import thedas_io as ext
            ext.register()
            try:
                from thedas_io import ui
                from thedas_io.ani.description import ANIReader
                from thedas_io.ani.export import export_action
                from thedas_io.ani.scene import build_action
                ui._import_row(bpy.context, {"package": None, "filename": "c_doga_0.mmh",
                    "ext": ".mmh", "path": os.path.abspath(
                        os.path.join("data", "c_doga_0.mmh"))},
                    None, True, lambda t, m: None, True)
                arm = next(o for o in bpy.context.scene.objects
                           if o.type == "ARMATURE")
                raw = open(os.path.join("data", "c_dog.sit_p.ani"), "rb").read()
                arm.animation_data_create().action = build_action(
                    ANIReader(raw).animation, arm, 30.0)
                bpy.context.scene.frame_set(12, subframe=0.4)
                export_action(bpy.context, arm, raw, 30.0)
                out = {
                    "frame": bpy.context.scene.frame_current,
                    "subframe": round(bpy.context.scene.frame_subframe, 4),
                }
                return out
            finally:
                ext.unregister()
        """),
    ) == {"frame": 12, "subframe": 0.4}


def test_export_refreshes_tangents_with_weld_off():
    # With Weld off there is one Blender vertex per MSH row, so the row indices
    # _patch_chunk walks are the Blender ones. Tangents still have to be
    # recomputed for the rows that moved; they used to be left as the source
    # bytes, silently, because the un-welded path never built them.
    assert run(
        textwrap.dedent("""\
        import os
        import sys
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            ext.register()
            import bpy
            from thedas_io import ui
            from thedas_io.export import export_bytes
            from thedas_io.geometry import decode_chunk, USAGE_TANGENT
            from thedas_io.msh.description import MSHReader

            raw = open(os.path.join("data", "c_corspidr_0.msh"), "rb").read()
            src = MSHReader(raw).mesh
            chunk = src.chunks[0]
            obj = ui.build_chunk_object(bpy.context, src, chunk, raw,
                                         "c_corspidr_0.msh", False)
            item = {"file": "c_corspidr_0.msh", "kind": "msh", "model": src,
                    "raw": raw, "objects": [(obj, chunk)]}
            before = decode_chunk(src, chunk)["tangents"][USAGE_TANGENT]

            vert = obj.data.vertices[0]
            vert.co = (vert.co.x + 1.5, vert.co.y, vert.co.z)
            bpy.context.view_layer.update()

            out = MSHReader(export_bytes(item)).mesh
            after = decode_chunk(out, out.chunks[0])["tangents"][USAGE_TANGENT]
            return {
                "mapped": len(list(obj.get("thedas_io_row_to_vert") or [])),
                "before": len(before),
                "after": len(after),
                "changed": sum(1 for x, y in zip(before, after) if x != y),
            }
        """),
    ) == {"mapped": 0, "before": 5448, "after": 5448, "changed": 3}


def test_tint_export_covers_every_tinted_material():
    # The DAO Tint group is shared by every material now. It used to be built
    # per material, so Blender uniquified the name after the first ("DAO Tint
    # Diffuse.001") and the exporter, which matches the name exactly, tinted
    # only the first material and quietly wrote the rest untinted.
    assert run(
        textwrap.dedent("""\
        import io
        import os
        import sys
        import tempfile
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            from PIL import Image
            from thedas_io.export import ITEMS, export_all, remember
            from thedas_io.materials import parse_mao
            from thedas_io.mmh.description import MMHReader
            from thedas_io.msh.description import MSHReader
            from thedas_io.tnt import NAMES, alpha_input

            tmp = tempfile.mkdtemp()
            images = {}
            for semantic, name, color in (("d", "q_0d", (200, 100, 50, 255)),
                                          ("s", "q_0s", (40, 30, 20, 200)),
                                          ("t", "q_0t", (10, 20, 30, 255))):
                buf = io.BytesIO()
                Image.new("RGBA", (8, 8), color).save(buf, "DDS")
                path = os.path.join(tmp, f"{name}.dds")
                open(path, "wb").write(buf.getvalue())
                images[semantic] = ext.ui.load_image(path)

            mao_text = ('<MaterialObject Name="M{n}"><Material Name="m{n}.mat"></Material>'
                        '<DefaultSemantic Name="Default"></DefaultSemantic>'
                        '<Texture Name="d" ResName="q_0d.dds"></Texture>'
                        '<Texture Name="s" ResName="q_0s.dds"></Texture>'
                        '<Texture Name="t" ResName="q_0t.dds"></Texture>'
                        '</MaterialObject>')
            sraw = open(os.path.join("data", "c_corspidr_0.msh"), "rb").read()
            mesh = MSHReader(sraw).mesh
            raw = open(os.path.join("data", "c_corspidra_0.mmh"), "rb").read()
            remember("c_corspidra_0.mmh", "mmh", MMHReader(raw).tree, raw)

            typed = {"Diffuse R": (0.25, 0.5, 0.75, 0.9),
                     "Diffuse opacity": (0.5, 0.4, 0.3, 0.9)}
            meshes = []
            for n in (1, 2):
                text = mao_text.format(n=n)
                mao = parse_mao(text)
                mat = ext.ui.build_material(f"M{n}", mao, images)
                for node in mat.node_tree.nodes:
                    if node.type != "GROUP":
                        continue
                    if not node.node_tree.name.startswith("DAO Tint Diffuse"):
                        continue
                    for key, colour in typed.items():
                        node.inputs[key].default_value = colour
                        if alpha_input(key):
                            node.inputs[alpha_input(key)].default_value = colour[3]
                obj = ext.ui.build_chunk_object(bpy.context, mesh, mesh.chunks[0],
                                                sraw, f"c_corspidr_{n}.msh")
                obj.data.materials.clear()
                obj.data.materials.append(mat)
                meshes.append(obj)
                remember(f"m{n}.mao", "mao", mao, text.encode("utf-8"))

            # _tint_by_material walks the mmh item's meshes
            ITEMS["c_corspidra_0.mmh"]["meshes"] = meshes

            # one shared group per side, whatever the material count
            groups = sorted(g.name for g in bpy.data.node_groups
                            if g.name.startswith("DAO Tint"))
            out = os.path.join(tmp, "out")
            export_all(out, tint=True)
            baked = {}
            for n in (1, 2):
                doc = parse_mao(open(os.path.join(out, f"m{n}.mao"), encoding="utf-8").read())
                array = [a for _, a in doc["extra"]
                         if a.get("Name") == "mml_vTintMaskColours"]
                flat = [float(x) for x in array[0]["value"].split()]
                baked[str(n)] = [round(v, 3)
                                 for v in flat[NAMES.index("Diffuse R") * 4:
                                               NAMES.index("Diffuse R") * 4 + 4]]
            return {"groups": groups, "baked": baked}
        """),
    ) == {
        "groups": ["DAO Tint Diffuse", "DAO Tint Specular"],
        "baked": {"1": [0.25, 0.5, 0.75, 0.9], "2": [0.25, 0.5, 0.75, 0.9]},
    }


def test_a_clip_that_matches_no_bones_leaves_the_old_action_alone():
    # build_action used to bind the fresh action before it knew whether the
    # clip drove anything, so a clip whose channel names match nothing left the
    # armature pointing at an empty action and the user's own at zero users.
    assert run(
        textwrap.dedent("""\
        import os
        import sys
        def main():
            sys.path.insert(0, "src")
            import bpy
            import thedas_io as ext
            ext.register()
            try:
                from thedas_io import ui
                from thedas_io.ani.description import ANIReader
                from thedas_io.ani.scene import build_action
                ui._import_row(bpy.context, {"package": None, "filename": "c_doga_0.mmh",
                    "ext": ".mmh", "path": os.path.abspath(
                        os.path.join("data", "c_doga_0.mmh"))},
                    None, True, lambda t, m: None, True)
                arm = next(o for o in bpy.context.scene.objects
                           if o.type == "ARMATURE")

                # something the user already had on the rig
                mine = bpy.data.actions.new("mine")
                arm.animation_data_create().action = mine

                # a clip whose channels name nothing this rig has
                anim = ANIReader(open(os.path.join("data", "c_dog.sit_p.ani"), "rb").read()).animation
                for node in anim.nodes:
                    node.name = "no_such_bone_" + node.name

                build_action(anim, arm, 30.0)
                still = arm.animation_data.action
                return {
                    "action_kept": still is mine,
                    "still_named": still.name,
                    "curves": len(list(still.fcurves)) if hasattr(still, "fcurves") else -1,
                }
            finally:
                ext.unregister()
        """),
    ) == {"action_kept": True, "still_named": "mine", "curves": -1}


def test_bone_order_is_stored_and_custom_group_exports():
    result = run(
        _MMH_SETUP
        + textwrap.dedent("""\
        def main():
            tmp, res = mmh_setup()
            import bpy
            from thedas_io.bone_map import (
                BONE_INDEX, BONE_ORDER, bone_labels, current_index, index_for_group,
            )
            from thedas_io.export import ITEMS, export_bytes
            from thedas_io.geometry import decode_chunk
            from thedas_io.msh.description import MSHReader

            item = ITEMS["c_corspidr_0.msh"]
            src = MSHReader(item["raw"]).mesh
            idx, obj = next((i, o) for i, (o, _) in enumerate(item["objects"])
                            if o.get("thedas_io_bone_index"))
            arm = next(m.object for m in obj.modifiers if m.type == "ARMATURE")
            labels = bone_labels(obj)
            group = next(g for g in obj.vertex_groups if g.name in labels)
            bone = group.name
            local = labels[bone]

            group.add([v.index for v in obj.data.vertices[:3]], 0.123, "REPLACE")
            mapping = dict(obj.get(BONE_INDEX) or {})
            mapping.pop(bone, None)
            obj[BONE_INDEX] = mapping
            bpy.context.view_layer.update()
            exported = MSHReader(export_bytes(item)).mesh
            groups = decode_chunk(exported, exported.chunks[idx])["groups"]

            other = next(b for b in labels if b != bone)
            bpy.context.view_layer.objects.active = obj
            obj.select_set(True)
            picked = sorted(bpy.ops.thedas_io.pick_group_bone(group=group.name, bone=other))

            out = {
                "order": len(obj.get(BONE_ORDER) or []),
                "globals": sum(pb.get("thedas_io_bone_global") is not None
                               for pb in arm.pose.bones),
                "resolved": index_for_group(obj, bone) == local,
                "exported": local in groups,
                "weights": len(groups.get(local, [])),
                "picked": picked,
                "picked_ok": current_index(obj, group.name) == labels[other],
            }
            mmh_cleanup()
            return out
        """)
    )
    assert result["order"] == 64
    assert result["globals"] >= 60
    assert result["resolved"] is True
    assert result["exported"] is True
    assert result["weights"] >= 3
    assert result["picked"] == ["FINISHED"]
    assert result["picked_ok"] is True


def test_reopening_after_disk_import_restores_registry():
    """The reported bug, disk flavour: a file imported from disk, with no
    database involved, must still export after the .blend is reopened.

    Each item records its source row, so the restore resolves the file from its
    own folder instead of requiring the asset database.
    """
    first = run(
        textwrap.dedent("""\
        import os
        import shutil
        import sys
        import tempfile
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            try:
                ext.unregister()
            except Exception:
                pass
            ext.register()
            import bpy
            from thedas_io.export import ITEMS
            tmp = tempfile.mkdtemp()
            for name in ("c_corspidra_0.mmh", "c_corspidr_0.msh"):
                shutil.copy(os.path.join("data", name), os.path.join(tmp, name))
            sc = bpy.context.scene
            sc.thedas_io_disk_file = os.path.join(tmp, "c_corspidra_0.mmh")
            sc.thedas_io_disk_local = True
            res = sorted(bpy.ops.thedas_io.import_file())
            bpy.ops.wm.save_as_mainfile(filepath=os.path.join(tmp, "scene.blend"))
            return {"blend": os.path.join(tmp, "scene.blend"),
                    "items": sorted(ITEMS), "res": res}
        """)
    )
    assert first["res"] == ["FINISHED"]
    assert "c_corspidra_0.mmh" in first["items"]
    assert "c_corspidr_0.msh" in first["items"]

    again = run(
        textwrap.dedent("""\
        import os
        import sys
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            ext.register()
            import bpy
            bpy.ops.wm.open_mainfile(filepath=r"%s")
            from thedas_io.export import ITEMS, export_all
            scene = bpy.context.scene
            out = os.path.join(os.path.dirname(bpy.data.filepath), "out")
            written, errors = export_all(out, scene.thedas_io_export_tint,
                                        scene.thedas_io_tint_name)
            return {"items": sorted(ITEMS), "written": sorted(written),
                    "errors": errors, "notes": scene.thedas_io_registry_notes}
        """)
        % first["blend"].replace("\\", "\\\\")
    )
    assert "c_corspidra_0.mmh" in again["items"]
    assert "c_corspidr_0.msh" in again["items"]
    assert "c_corspidra_0.mmh" in again["written"]
    assert again["errors"] == []
    assert again["notes"] == ""


def test_reopening_with_missing_db_diagnoses_instead_of_lying():
    """When the database is gone, the export button must name the files it
    could not restore, not claim nothing was imported."""
    first = run(
        _MMH_SETUP
        + textwrap.dedent("""\
        def main():
            tmp, res = mmh_setup()
            try:
                import os
                import bpy
                from thedas_io.export import ITEMS
                from thedas_io.ui import _store_registry
                _store_registry(bpy.context.scene)
                bpy.ops.wm.save_as_mainfile(
                    filepath=os.path.join(tmp, "scene.blend"))
                return {"blend": os.path.join(tmp, "scene.blend"),
                        "db": bpy.context.scene.thedas_io_db_path,
                        "items": sorted(ITEMS)}
            finally:
                mmh_cleanup()
        """)
    )
    assert first["items"], "the import should have registered something"

    again = run(
        textwrap.dedent("""\
        import os
        import sys
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            ext.register()
            import bpy
            os.remove(r"%s")  # the database moved away
            bpy.ops.wm.open_mainfile(filepath=r"%s")
            from thedas_io.export import ITEMS
            from thedas_io.export_registry import import_gate_message
            scene = bpy.context.scene
            res = sorted(bpy.ops.thedas_io.export_assets())
            return {"items": sorted(ITEMS),
                    "rows": len(scene.thedas_io_export_items),
                    "msg": import_gate_message(scene),
                    "notes": scene.thedas_io_registry_notes,
                    "res": res}
        """)
        % (first["db"].replace("\\", "\\\\"), first["blend"].replace("\\", "\\\\"))
    )
    assert again["items"] == []  # nothing could be restored
    assert again["rows"] > 0  # but the export list still lists the files
    assert again["res"] == ["CANCELLED"]
    assert "Could not restore" in again["msg"]
    assert "c_corspidra_0.mmh" in again["msg"]
    assert again["notes"], "the failure must be recorded for the buttons"


def test_reopening_survives_one_bad_entry():
    """One unrestorable entry must not take the rest of the registry down."""
    assert run(
        textwrap.dedent("""\
        import json
        import os
        import shutil
        import sys
        import tempfile
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            ext.register()
            import bpy
            from thedas_io.export import ITEMS
            from thedas_io.export_registry import rebuild_registry
            tmp = tempfile.mkdtemp()
            shutil.copy(os.path.join("data", "c_corspidr_0.msh"),
                        os.path.join(tmp, "good.msh"))
            scene = bpy.context.scene
            scene.thedas_io_registry = json.dumps([
                {"f": "good.msh", "k": "msh", "objs": [], "arm": "", "meshes": [],
                 "row": {"package": None, "filename": "good.msh", "ext": ".msh",
                         "path": os.path.join(tmp, "good.msh")}},
                {"f": "gone.msh", "k": "msh", "objs": [], "arm": "", "meshes": [],
                 "row": {"package": None, "filename": "gone.msh", "ext": ".msh",
                         "path": os.path.join(tmp, "gone.msh")}},
            ])
            notes = rebuild_registry(scene)
            return {"items": sorted(ITEMS), "notes": notes}
        """)
    ) == {
        "items": ["good.msh"],
        "notes": ["gone.msh: not found in the asset database"],
    }


def test_new_mesh_survives_reopen():
    """A New Mesh copy is in no database; reopening must still export it."""
    first = run(
        _MMH_SETUP
        + textwrap.dedent("""\
        def main():
            tmp, res = mmh_setup()
            try:
                import os
                import bpy
                from thedas_io.export import ITEMS
                scene = bpy.context.scene
                mesh = next(o for o in scene.objects if o.type == "MESH")
                bpy.context.view_layer.objects.active = mesh
                scene.thedas_io_new_mesh_name = "corspidr_copy"
                made = sorted(bpy.ops.thedas_io.new_mesh())
                bpy.ops.wm.save_as_mainfile(
                    filepath=os.path.join(tmp, "scene.blend"))
                return {"blend": os.path.join(tmp, "scene.blend"),
                        "made": made, "items": sorted(ITEMS)}
            finally:
                mmh_cleanup()
        """)
    )
    assert first["made"] == ["FINISHED"]
    assert "corspidr_copy.msh" in first["items"]

    again = run(
        textwrap.dedent("""\
        import os
        import sys
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            ext.register()
            import bpy
            bpy.ops.wm.open_mainfile(filepath=r"%s")
            from thedas_io.export import ITEMS, export_all
            scene = bpy.context.scene
            out = os.path.join(os.path.dirname(bpy.data.filepath), "out")
            written, errors = export_all(out, scene.thedas_io_export_tint,
                                        scene.thedas_io_tint_name)
            return {"items": sorted(ITEMS), "written": sorted(written),
                    "errors": errors}
        """)
        % first["blend"].replace("\\", "\\\\")
    )
    assert "corspidr_copy.msh" in again["items"]
    assert "corspidr_copy.msh" in again["written"]
    assert again["errors"] == []


def test_save_stores_items_added_after_import():
    """The registry blob is refreshed on save, so a late item rides along."""
    assert run(
        textwrap.dedent("""\
        import json
        import os
        import sys
        import tempfile
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            ext.register()
            import bpy
            from thedas_io.export import remember
            tmp = tempfile.mkdtemp()
            scene = bpy.context.scene
            remember("late.msh", "msh", None, b"x")  # e.g. a collision cook
            before = sorted(e["f"] for e in json.loads(scene.thedas_io_registry or "[]"))
            bpy.ops.wm.save_as_mainfile(filepath=os.path.join(tmp, "scene.blend"))
            after = sorted(e["f"] for e in json.loads(scene.thedas_io_registry or "[]"))
            return {"before": before, "after": after}
        """)
    ) == {"before": [], "after": ["late.msh"]}


def test_reopened_mmh_export_sees_a_bone_rename():
    """A reopened hierarchy must still notice edits, not re-write stock bytes.

    hosts and mesh_nodes are recorded in the registry blob; without them the
    export silently writes the source .mmh even after a bone was renamed.
    """
    first = run(
        _MMH_SETUP
        + textwrap.dedent("""\
        def main():
            tmp, res = mmh_setup()
            try:
                import os
                import bpy
                from thedas_io.ui import _store_registry
                _store_registry(bpy.context.scene)
                bpy.ops.wm.save_as_mainfile(
                    filepath=os.path.join(tmp, "scene.blend"))
                return {"blend": os.path.join(tmp, "scene.blend")}
            finally:
                mmh_cleanup()
        """)
    )

    again = run(
        textwrap.dedent("""\
        import os
        import sys
        def main():
            sys.path.insert(0, "src")
            import thedas_io as ext
            ext.register()
            import bpy
            bpy.ops.wm.open_mainfile(filepath=r"%s")
            from thedas_io.export import export_all
            scene = bpy.context.scene
            arm = next(o for o in scene.objects if o.type == "ARMATURE")
            bpy.context.view_layer.objects.active = arm
            bpy.ops.object.mode_set(mode="EDIT")
            arm.data.edit_bones[0].name = "renamed_node"
            bpy.ops.object.mode_set(mode="OBJECT")
            out = os.path.join(os.path.dirname(bpy.data.filepath), "out")
            written, errors = export_all(out, scene.thedas_io_export_tint,
                                        scene.thedas_io_tint_name)
            stock = open(os.path.join("data", "c_corspidra_0.mmh"), "rb").read()
            made = open(os.path.join(out, "c_corspidra_0.mmh"), "rb").read()
            return {"errors": errors, "differs": made != stock,
                    "written": sorted(written)}
        """)
        % first["blend"].replace("\\", "\\\\")
    )
    assert "c_corspidra_0.mmh" in again["written"]
    assert again["errors"] == []
    assert again["differs"], "the renamed bone should have changed the .mmh"
