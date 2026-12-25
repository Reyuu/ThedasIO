# standalone export of loaded resources, untouched ones go out byte-identical

import base64
import io
import math
import struct
import tempfile
from pathlib import Path
from typing import Any, TypedDict

import bpy
import numpy as np
from nvtt.compression import CompressionOptions
from nvtt.context import Context
from nvtt.enums import Format, Quality
from nvtt.output import OutputOptions
from nvtt.surface import Surface
from PIL import Image

from . import tnt
from .asset_db.scanner import leaf_name
from .bone_map import bone_labels
from .fsio import write_bytes_atomic
from .geometry import (
    COLOR_ATTRIBUTE as _COLOR_ATTRIBUTE,
)
from .geometry import (
    COLOR_DTYPES as _COLOR_DTYPES,
)
from .geometry import (
    FORMATS,
    IDENTITY_QUAT,
    INDEX_FORMAT_U32,
    _decode_row,
    chunk_index_format,
    chunk_index_width,
    compose,
    decode_chunk,
    flatten,
    node_local,
    node_paths,
    quat_mul,
    quat_rotate,
    triangulate_loops,
)
from .geometry import (
    USAGE_BINORMAL as _USAGE_BINORMAL,
)
from .geometry import (
    USAGE_BLENDINDICES as _USAGE_INDICES,
)
from .geometry import (
    USAGE_BLENDWEIGHT as _USAGE_WEIGHT,
)
from .geometry import (
    USAGE_COLOR as _USAGE_COLOR,
)
from .geometry import (
    USAGE_NORMAL as _USAGE_NORMAL,
)
from .geometry import (
    USAGE_POSITION as _USAGE_POSITION,
)
from .geometry import (
    USAGE_TANGENT as _USAGE_TANGENT,
)
from .geometry import (
    USAGE_TEXCOORD as _USAGE_TEXCOORD,
)
from .geometry import (
    chunk_blob as _chunk_blob,
)
from .geometry import (
    decl_components as _decl_components,
)
from .geometry import (
    frame_name as _frame_name,
)
from .geometry import (
    split_texcoords as _split_texcoords,
)
from .geometry import (
    uv_pairs as _uv_pairs,
)
from .gff40.description import GFFReader, GFFWriter
from .materials import (
    blender_to_pil,
    resize_rgba,
    role_of,
    slot_roles,
    swizzle_for_encode,
    thedas_io_normals_to_rgba,
    write_mao,
    write_mao_binary,
)
from .msh.description import MSHReader, MSHWriter
from .tnt import NAMES, SIDES, alpha_input, group_name

Item = TypedDict(
    "Item",
    {
        "file": str,
        "kind": str,
        "model": Any,
        "raw": bytes,
        "objects": list,
        "armature": Any,
        "meshes": list,
        "hosts": dict,
        "as": str,
        "as_tnt": str,
        "mesh_nodes": list,
        "split_materials": bool,
        "phy_raw": bytes,
        "phy_name": str,
        "phy_shapes": list,
        "phy_additions": list,
        "phy_removals": list,
        "collision": list,
        "row": dict,
    },
    total=False,
)

ITEMS: dict[str, Item] = {}
_LOADED_ITEMS: list[Item] = []

# the resolving row keys worth persisting: everything else is per-import state
_ROW_KEYS = ("package", "filename", "ext", "path", "name_hash", "resource")


def _row_subset(row: Any) -> dict:
    # keep the row JSON-safe so it can ride in the scene registry blob. every
    # key the resolver reads must be present even when empty: resolve() tests
    # row["package"] directly, so dropping a None package breaks the restore
    if not row:
        return {}
    return {k: row[k] for k in _ROW_KEYS if k in row}


def remember(filename: str, kind: str, model: Any, raw: bytes, row: Any = None) -> Item:
    # fresh import replaces the old one so edits export, not first-read bytes
    source = _row_subset(row)
    item = ITEMS.get(filename)
    if item is None:
        item = ITEMS[filename] = {
            "file": filename,
            "kind": kind,
            "model": model,
            "raw": raw,
            "objects": [],
            "row": source,
        }
        _LOADED_ITEMS.append(item)
    elif model is not None:
        if item.get("model") is not model:
            item["kind"] = kind
            item["model"] = model
            item["raw"] = raw
            item["objects"] = []
            if source:
                item["row"] = source
    else:
        # textures carry no model so just clear, newest image wins
        item["kind"] = kind
        item["raw"] = raw
        item["objects"] = []
        if source:
            item["row"] = source
    return item


def reset() -> None:
    ITEMS.clear()
    _LOADED_ITEMS.clear()


def _why(name: str, exc: Exception) -> str:
    # one failed file, never a failed batch; keep the plain text for the
    # failure modes users act on (edit mode, missing MAO) and name the type
    # for everything else so a traceback is one click away
    if isinstance(exc, (OSError, ValueError)):
        return f"{name}: {exc}"
    return f"{name}: {type(exc).__name__}: {exc}"


def export_bytes(item: Item, tint: dict | None = None, renames: dict | None = None) -> bytes:
    # source bytes unless edited, then kind-specific re-encode
    check = _DIRTY.get(item["kind"])
    edited = None
    if check is not None:
        edited = check(item, tint, renames)
    if edited is None:
        return item["raw"]
    return edited


def export_all(
    dest: Any, tint: bool = False, tint_name: str = "", only: set | None = None
) -> tuple[list, list]:
    # tint goes two places, a .tnt plus baked into the mao, and 6340 gets cleared
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    written, errors = [], []
    ani_written: set = set()
    keys = [k for k in ITEMS if only is None or k in only]

    renames = {}
    for k in keys:
        name = (ITEMS[k].get("as") or "").strip()
        if name and name.lower() != k.lower():
            renames[k.lower()] = name

    taken: dict = {}
    for k in keys:
        taken.setdefault((renames.get(k.lower()) or k).lower(), []).append(k)
    for out, ks in taken.items():
        if len(ks) > 1:
            errors.append(f"{out}: renamed twice ({', '.join(ks)}); skipping extras")
    skip = {k for ks in taken.values() if len(ks) > 1 for k in ks[1:]}

    # headless runs have no scene; the flag defaults on, so read it defensively
    scene = getattr(getattr(bpy, "context", None), "scene", None)
    split = bool(getattr(scene, "thedas_io_split_multi_mesh", True))
    for k in keys:
        item = ITEMS.get(k)
        if item is None or item.get("kind") != "mmh":
            continue
        item["split_materials"] = split

    model_tints: dict = {}  # id(mmh item) -> its merged values
    mao_tints: dict = {}  # MAO MaterialObject name -> that material's values
    if tint:
        for k in keys:
            item = ITEMS[k]
            if item["kind"] != "mmh":
                continue
            merged: dict = {}
            try:
                found = _tint_by_material(item)
            except (AttributeError, ReferenceError, RuntimeError) as e:
                errors.append(_why(item["file"], e))
                continue
            if not found:
                errors.append(
                    f"{item['file']}: no DAO Tint group on the imported "
                    "meshes (no tint mask texture?)"
                )
                continue
            for values in found.values():
                merged.update(values)
            model_tints[id(item)] = merged
            mao_tints.update(found)
            name = ""
            try:
                name = item.get("as_tnt") or _tnt_name(item, tint_name)
                write_bytes_atomic(dest / name, _tnt_bytes(merged))
                written.append(name)
            except Exception as e:  # noqa: BLE001 - one tint must not sink the batch
                errors.append(_why(name or item["file"], e))

    for k in keys:
        if k in skip:
            continue
        item = ITEMS[k]
        out_name = renames.get(k.lower()) or item["file"]
        if not tint:
            values = None
        elif item["kind"] == "mmh":
            values = model_tints.get(id(item))
        else:
            model = item.get("model")
            values = mao_tints.get(model.get("name")) if isinstance(model, dict) else None
        try:
            write_bytes_atomic(dest / out_name, export_bytes(item, values, renames))
            written.append(out_name)
        except Exception as e:  # noqa: BLE001 - a re-encoder may raise anything
            # a mesh, mao or image that explodes must not take the batch with
            # it; the file is named and the rest still lands
            errors.append(_why(out_name, e))

        # every clip this armature loaded rides along, and only when its keys
        # moved: an unedited clip re-encodes to its source bytes and is left
        # out, so exporting an untouched model writes nothing new
        if item["kind"] == "mmh":
            for action in _ani_clips(item):
                ani_name = Path(str(action.name)).name
                try:
                    patched = _ani_bytes(item, action)
                    if patched is None:
                        continue
                    if ani_name in ani_written:
                        errors.append(f"{ani_name}: two clips write one file; keeping the first")
                        continue
                    write_bytes_atomic(dest / ani_name, patched)
                    ani_written.add(ani_name)
                    written.append(ani_name)
                except Exception as e:  # noqa: BLE001
                    errors.append(_why(ani_name or item["file"], e))

        # a .phy rides along with the .mmh that owns it, but only when the
        # shapes actually changed: an untouched file is left out entirely so it
        # stays byte-identical on disk and never shows up as a diff
        if item["kind"] == "mmh" and item.get("phy_raw") and phy_enabled():
            phy_name = item.get("phy_name") or ""
            try:
                patched = _phy_bytes(item)
                if patched is not None:
                    write_bytes_atomic(dest / phy_name, patched)
                    written.append(phy_name)
            except Exception as e:  # noqa: BLE001
                # the write is inside the guard too: a full disk or a read-only
                # folder here must not take the batch down and lose every
                # other file this run already reported
                errors.append(_why(phy_name, e))

    return written, errors


def _ani_clips(item: Item) -> list:
    # every clip the load operator brought in for this armature: it stamps the
    # armature's name on the action, so clips loaded on another rig stay there
    arm = item.get("armature")
    if arm is None:
        return []
    try:
        arm_name = arm.name
    except ReferenceError:
        return []
    return [
        action
        for action in bpy.data.actions
        if str(action.get("thedas_io_ani_armature") or "") == arm_name
        and action.get("thedas_io_ani_base64") is not None
    ]


def _ani_bytes(item: Item, action: Any) -> "bytes | None":
    # None when nothing in the clip moved. the clip has to be the active action
    # while it re-encodes, so put the armature's own back afterwards.
    from .ani.channels import load_table
    from .ani.export import export_action

    arm = item["armature"]
    data = arm.animation_data
    previous = data.action
    data.action = action
    try:
        raw = base64.b64decode(action["thedas_io_ani_base64"])
        patched = export_action(
            bpy.context, arm, raw, float(action["thedas_io_ani_fps"]), load_table()
        )
    finally:
        data.action = previous
    return None if patched == raw else patched


def _phy_bytes(item: Item) -> "bytes | None":
    # None means nothing changed, so the caller leaves the file out entirely.
    # order: edits (path-addressed, no structure), removals, then additions.
    from .phy.export import add_shapes, phy_bytes, remove_shapes
    from .phy.scene import adopted_specs, edits_for

    if not phy_enabled():
        return None
    raw = item["phy_raw"]
    out = phy_bytes(raw, edits_for(item))
    removals = list(item.get("phy_removals") or [])
    if removals:
        out = remove_shapes(out or raw, removals) or out
    additions = list(item.get("phy_additions") or [])
    additions.extend(adopted_specs(item))
    additions = _cooked_additions(additions)
    if additions:
        out = add_shapes(out or raw, additions) or out
    return out


def _cooked_additions(additions: Any) -> list:
    # mesh collision stores a cooked PhysX stream, so cook new/moved geometry first
    from .phy.cooker import cook_in_context

    prepared = []
    for spec in additions:
        if not isinstance(spec, dict):
            continue
        kind = str(spec.get("kind") or "").lower()
        if kind in ("mesh", "mshs") and not spec.get("cooked"):
            verts, tris = spec.get("verts") or [], spec.get("tris") or []
            if not verts or not tris:
                raise ValueError("mesh collision needs vertices and triangles")
            spec = {**spec, "kind": "mesh", "cooked": cook_in_context(verts, tris, bpy.context)}
        prepared.append(spec)
    return prepared


def phy_enabled(context: Any = None) -> bool:
    # The "Enable PHY collision" switch in addon settings, on unless turned off.
    addons: Any = {}
    if context is not None:
        prefs = getattr(context, "preferences", None)
        if prefs is not None:
            addons = getattr(prefs, "addons", {}) or {}
    if not addons:
        try:
            prefs = bpy.context.preferences
            addons = prefs.addons if prefs is not None else {}
        except AttributeError:
            return False
    candidates = []
    get = getattr(addons, "get", None)
    if get is not None:
        for key in (__package__ or "", "thedas_io", "bl_ext.user_default.thedas_io"):
            try:
                candidates.append(get(key))
            except (KeyError, TypeError):
                continue
    values = getattr(addons, "values", None)
    if values is not None:
        candidates.extend(values())
    for addon in candidates:
        prefs = getattr(addon, "preferences", None)
        if prefs is None or not hasattr(prefs, "thedas_io_enable_phy"):
            continue
        if prefs.thedas_io_enable_phy:
            return True
    return False


def node_scale_enabled(context: Any = None) -> bool:
    # The "Export MMH node scale" switch in addon settings.
    addons: Any = {}
    if context is not None:
        prefs = getattr(context, "preferences", None)
        if prefs is not None:
            addons = getattr(prefs, "addons", {}) or {}
    if not addons:
        try:
            prefs = bpy.context.preferences
            addons = prefs.addons if prefs is not None else {}
        except AttributeError:
            return False
    candidates = []
    get = getattr(addons, "get", None)
    if get is not None:
        for key in (__package__ or "", "thedas_io", "bl_ext.user_default.thedas_io"):
            try:
                candidates.append(get(key))
            except (KeyError, TypeError):
                continue
    values = getattr(addons, "values", None)
    if values is not None:
        candidates.extend(values())
    for addon in candidates:
        prefs = getattr(addon, "preferences", None)
        if prefs is not None and getattr(prefs, "thedas_io_export_node_scale", True):
            return True
    return False


def _tnt_name(item: Item, tint_name: str = "") -> str:
    name = (tint_name or "").strip().lower()
    if name:
        return name if name.endswith(".tnt") else f"{name}.tnt"
    return f"{Path(item['file']).stem}.tnt"


def _tnt_bytes(values: dict) -> bytes:
    # the ten tint colours as a .tnt file
    return tnt.build(values)


def roots() -> list:
    # hierarchy roots, in import order: every mmh, plus every standalone msh
    referenced = set()
    for item in ITEMS.values():
        if item.get("kind") != "mmh":
            continue
        model = item.get("model")
        msh = getattr(model, "values", {}).get(6005) if model is not None else None
        if msh:
            # DA2 references a full internal path; the imported item is its leaf
            referenced.add(leaf_name(msh).lower())
    return [
        k
        for k, item in ITEMS.items()
        if item.get("kind") == "mmh"
        or (item.get("kind") == "msh" and leaf_name(k).lower() not in referenced)
    ]


def _short_list(values: Any, limit: int = 5) -> str:
    values = list(values)
    shown = ", ".join(str(v) for v in values[:limit])
    return shown if len(values) <= limit else f"{shown} (+{len(values) - limit} more)"


def check_model(only: set | None = None) -> list:
    # pre-export sanity notes for the checked hierarchies; [] means clean

    notes: list = []
    keys = [k for k in ITEMS if only is None or k in only]
    mao_by_material = {}
    for k in keys:
        item = ITEMS[k]
        if item.get("kind") != "mao":
            continue
        model = item.get("model")
        if isinstance(model, dict) and model.get("name"):
            mao_by_material[model["name"].lower()] = k

    for k in keys:
        item = ITEMS[k]
        kind = item.get("kind")
        try:
            if kind == "mmh":
                notes.extend(_check_mesh_multi_slot(item))
                notes.extend(_check_material_transparency(item))
                notes.extend(_check_tint_semantic_match(item))
            elif kind == "msh":
                notes.extend(_check_msh_item(item, mao_by_material))
            elif kind == "mao":
                notes.extend(_check_mao_item(item))
            elif kind == "texture":
                notes.extend(_check_texture_item(item))
        except Exception as e:  # noqa: BLE001 - a checker that dies is worse
            # a checker that dies is worse than one that complains; report and
            # carry on so the operator still reaches the rest of the model
            notes.append(_why(item.get("file") or k, e))
    return notes


def _live_polys(obj: Any) -> list | None:
    # blender polygons, or None when the object cannot be read headless
    try:
        data = obj.data
    except (AttributeError, ReferenceError):
        return None
    try:
        return list(data.polygons)
    except (AttributeError, ReferenceError):
        return None


def _objects_by_chunk(entries: Any) -> tuple[dict, dict]:
    # live object per source chunk
    by_chunk: dict = {}
    by_name: dict = {}
    for entry in entries:
        obj = entry[0] if isinstance(entry, (tuple, list)) else entry
        chunk = entry[1] if isinstance(entry, (tuple, list)) and len(entry) > 1 else None
        if chunk is None:
            continue
        by_chunk[id(chunk)] = obj
        name = getattr(chunk, "name", None)
        if name:
            by_name.setdefault(name, obj)
    return by_chunk, by_name


def _check_msh_item(item: Item, mao_by_material: dict) -> list:
    notes: list = []
    name = item.get("file") or "?"
    mesh = item.get("model")
    if mesh is None:
        return notes
    objects, objects_by_name = _objects_by_chunk(item.get("objects") or [])
    for ci, chunk in enumerate(mesh.chunks):
        try:
            decoded = decode_chunk(mesh, chunk)
        except (ValueError, struct.error, IndexError, KeyError) as e:
            # decode_chunk raises ValueError for known shapes and
            # struct.error for a blob it cannot read; both just mean
            # "this chunk is bad"
            notes.append(f"{name}: chunk {chunk.name or ci} unreadable ({type(e).__name__}: {e})")
            continue

        label = f"{name}/{chunk.name or ci}"
        skinned = any(not d.is_terminator and d.usage == _USAGE_WEIGHT for d in chunk.declarators)
        if skinned:
            weighted = {vertex for members in decoded["groups"].values() for vertex, _ in members}
            bare = [str(v) for v in range(decoded["vert_count"]) if v not in weighted]
            if bare:
                notes.append(
                    f"{label}: {len(bare)} verts have no weights "
                    f"({_short_list(bare)}); they stay rigid"
                )

        if decoded["triangles"]:
            bad = [
                str(t)
                for t, tri in enumerate(decoded["triangles"])
                if _tri_area([decoded["positions"][v] for v in tri]) <= 1e-12
            ]
            if bad:
                notes.append(f"{label}: {len(bad)} degenerate tris ({_short_list(bad)})")

        for layer, (_, coords) in enumerate(sorted(decoded["uvs"].items())):
            lo = min((c for p in coords for c in p), default=0.0)
            hi = max((c for p in coords for c in p), default=1.0)
            if lo < 0.0 or hi > 1.0:
                notes.append(
                    f"{label}: UV layer {layer} spans "
                    f"{lo:.3g}..{hi:.3g} (outside [0, 1]; atlases wrap)"
                )

        obj = objects.get(id(chunk))
        if obj is None and chunk.name:
            obj = objects_by_name.get(chunk.name)
        if obj is not None:
            notes.extend(_check_live_mesh(obj, label, chunk))
        for mat in _obj_materials(obj) if obj is not None else ():
            if mat.lower() not in mao_by_material:
                notes.append(f"{label}: material {mat!r} has no MAO (renders untextured in game)")
        if obj is not None and _is_blend_opaque_material(obj):
            notes.append(
                f"{label}: {obj.name or label} is a Blend material whose diffuse alpha varies; "
                "DAO treats Blend as opaque unless the material is marked transparent"
            )
    return notes


def _is_blend_opaque_material(obj: Any) -> bool:
    # a mesh object whose material uses a Blend shader group and a diffuse map with
    # varying alpha trips the "Blend is opaque" note.
    try:
        mats = obj.data.materials
    except (AttributeError, ReferenceError):
        return False
    wanted = {group_name(side) for side in SIDES}
    for mat in mats or []:
        if mat is None:
            continue
        try:
            tree = mat.node_tree
        except (AttributeError, ReferenceError):
            continue
        if tree is None:
            continue
        if not any(
            node.type == "GROUP" and node.node_tree is not None and node.node_tree.name in wanted
            for node in tree.nodes
        ):
            continue
        try:
            image = _diffuse_image(mat)
        except (AttributeError, ReferenceError, TypeError):
            continue
        if image is None:
            continue
        if _image_alpha_varies(image):
            return True
    return False


def _diffuse_image(mat: Any) -> Any | None:
    try:
        nodes = mat.node_tree.nodes
    except (AttributeError, ReferenceError):
        return None
    for node in nodes:
        if node.type != "TEX_IMAGE" or node.image is None:
            continue
        role = role_of(node.image.name)
        if role == "diffuse":
            return node.image
    return None


def _tri_area(points: Any) -> float:
    (ax, ay, az), (bx, by, bz), (cx, cy, cz) = points
    ux, uy, uz = bx - ax, by - ay, bz - az
    vx, vy, vz = cx - ax, cy - ay, cz - az
    return (
        0.5
        * ((uy * vz - uz * vy) ** 2 + (uz * vx - ux * vz) ** 2 + (ux * vy - uy * vx) ** 2) ** 0.5
    )


def _check_live_mesh(obj: Any, label: str, chunk: Any) -> list:
    # viewport-side checks: topology Blender edits may have introduced
    notes: list = []
    polys = _live_polys(obj)
    if polys is not None:
        quads = sum(1 for p in polys if len(p.vertices) != 3)
        if quads:
            notes.append(
                f"{label}: {quads} non-tri faces; export retriangulates them automatically"
            )

    try:
        mods = list(obj.modifiers)
    except (AttributeError, ReferenceError):
        mods = []
    for m in mods:
        if getattr(m, "type", "") != "ARMATURE" and getattr(m, "name", None):
            notes.append(f"{label}: modifier {m.name!r} is not applied on export")
            break

    try:
        has_shapes = obj.data.shape_keys is not None
    except (AttributeError, ReferenceError):
        has_shapes = False
    if has_shapes:
        notes.append(f"{label}: shape keys never export; apply them first")

    try:
        n_layers = len(obj.data.uv_layers)
    except (AttributeError, ReferenceError):
        n_layers = None
    if n_layers is not None:
        want = sum(
            1 for d in chunk.declarators if not d.is_terminator and d.usage == _USAGE_TEXCOORD
        )
        if n_layers < want:
            notes.append(
                f"{label}: {want - n_layers} UV layer(s) removed; "
                f"export keeps source bytes for those channels"
            )
        elif n_layers > want:
            notes.append(
                f"{label}: {n_layers - want} extra UV layer(s); only the declared {want} export"
            )
    return notes


def _check_mao_item(item: Item) -> list:
    notes: list = []
    name = item.get("file") or "?"
    model = item.get("model")
    if not isinstance(model, dict):
        return notes
    # a MAO names its textures by internal path; the registry keys are file names
    have = {leaf_name(k).lower() for k in ITEMS if ITEMS[k].get("kind") == "texture"}
    for res in (model.get("textures") or {}).values():
        if res and leaf_name(res).lower() not in have:
            notes.append(f"{name}: texture {res} not imported")
    return notes


def _check_texture_item(item: Item) -> list:
    notes: list = []
    name = item.get("file") or "?"
    try:
        with Image.open(io.BytesIO(item.get("raw") or b"")) as im:
            w, h = im.size
    except (OSError, ValueError):
        return [f"{name}: unreadable image bytes"]
    if w % 4 or h % 4:
        notes.append(f"{name}: {w}x{h} is not a multiple of 4; DXT compression requires it")
    if w & (w - 1) or h & (h - 1):
        notes.append(f"note: {name}: {w}x{h} is not power-of-two")
    if max(w, h) > 2048:
        notes.append(f"note: {name}: {w}x{h} is over the 2k budget for its category")
    return notes


def connected(seeds: Any) -> set:
    # ITEMS keys in the same hierarchy as any seed
    # leaves here too: a DA2 mmh names its msh by internal path, the item by leaf
    by_key = {leaf_name(k).lower(): k for k in ITEMS}
    mao_by_material = {}
    mmh_by_msh = {}

    for k, item in ITEMS.items():
        if item.get("kind") == "mao":
            model = item.get("model")
            if isinstance(model, dict) and model.get("name"):
                mao_by_material[model["name"].lower()] = k
        elif item.get("kind") == "mmh":
            model = item.get("model")
            msh = getattr(model, "values", {}).get(6005) if model is not None else None
            if msh:
                mmh_by_msh[leaf_name(msh).lower()] = k

    out: set = set()
    stack = [s for s in seeds if s in ITEMS]

    while stack:
        key = stack.pop()
        if key in out:
            continue
        out.add(key)
        item = ITEMS[key]
        kind = item.get("kind")
        if kind == "mmh":
            model = item.get("model")
            msh = getattr(model, "values", {}).get(6005) if model is not None else None
            if msh:
                hit = by_key.get(leaf_name(msh).lower())
                if hit is not None and hit not in out:
                    stack.append(hit)
            for obj in item.get("meshes") or []:
                for mat in _obj_materials(obj):
                    hit = mao_by_material.get(mat.lower())
                    if hit is not None and hit not in out:
                        stack.append(hit)
        elif kind == "msh":
            hit = mmh_by_msh.get(leaf_name(key).lower())
            if hit is not None and hit not in out:
                stack.append(hit)
            for entry in item.get("objects") or []:
                obj = entry[0] if isinstance(entry, (tuple, list)) else entry
                for mat in _obj_materials(obj):
                    hit = mao_by_material.get(mat.lower())
                    if hit is not None and hit not in out:
                        stack.append(hit)
        elif kind == "mao":
            model = item.get("model")
            if isinstance(model, dict):
                for res in (model.get("textures") or {}).values():
                    if res:
                        hit = by_key.get(leaf_name(res).lower())
                        if hit is not None and hit not in out:
                            stack.append(hit)
    return out


def _obj_materials(obj: Any) -> list:
    # blender material names on one object; [] when deleted or material-less
    try:
        mats = obj.data.materials
    except (AttributeError, ReferenceError):
        return []
    names = []
    for mat in mats or []:
        try:
            if mat is not None and getattr(mat, "name", None):
                names.append(mat.name)
        except ReferenceError:
            continue
    return names


def _is_live_mesh(obj: Any) -> bool:
    if obj is None:
        return False
    try:
        return getattr(obj, "type", "") == "MESH"
    except ReferenceError:
        return False


def _tint_by_material(item: Item) -> dict:
    # {MAO MaterialObject name: that material's ten tint colours}
    wanted = {group_name(side) for side in SIDES}
    by_material = {}
    for obj in item.get("meshes") or []:
        if not _is_live_mesh(obj):
            continue
        try:
            mats = obj.data.materials
        except (AttributeError, ReferenceError):
            continue
        for mat in mats:
            tree = getattr(mat, "node_tree", None)
            if tree is None:
                continue
            values = {}
            for node in tree.nodes:
                if node.type == "GROUP" and node.node_tree.name in wanted:
                    values.update(_group_tint(node))
            if values:
                by_material[mat.name] = values
    return by_material


def _group_tint(node: Any) -> dict:
    # the tnt values one DAO Tint group carries, splitting no socket in half
    values = {}
    for name in NAMES:
        socket = node.inputs.get(name)
        if socket is None:
            continue
        colour = tuple(float(v) for v in socket.default_value)
        alpha = node.inputs.get(alpha_input(name) or "")
        if alpha is not None:
            colour = colour[:3] + (float(alpha.default_value),)
        values[name] = colour
    return values


TINT_ARRAY = "mml_vTintMaskColours"


def _tint_extra(parsed: dict, tint: dict | None) -> list | None:
    # parsed MAO 'extra' children with the tint array set, or None to leave it
    if not tint:
        return None

    flat = " ".join(f"{v:.6g}" for name in NAMES for v in tint[name])
    extra = [
        (tag, attrs)
        for tag, attrs in (parsed.get("extra") or ())
        if attrs.get("Name") != TINT_ARRAY
    ]
    extra.append(("Vector4fArray", {"Name": TINT_ARRAY, "value": flat}))
    return extra


# kind -> re-encode hook: return None when untouched, new bytes when edited
# mao: material edits (texture swaps, vector tweaks) re-encode via write_mao
_DIRTY: dict = {}


def _mao_bytes(item: Item, tint: dict | None = None, renames: dict | None = None) -> bytes | None:
    # re-encode MAO when vectors, texture links or the tint were edited
    parsed = item.get("model")
    if not isinstance(parsed, dict):
        return None
    binary = bool(parsed.get("binary"))
    if binary and tint:
        # da2 keeps tint colours in a .tnt (tints.rim), not in the MAO; writing
        # the dao Vector4fArray into a binary MAO would invent a field the game
        # never stores, so refuse loudly instead of shipping an untinted file
        raise ValueError(
            f"{item.get('file') or 'mao'}: binary MAO tint export is not supported; "
            "DA2 tint colours live in tints.rim, not the MAO"
        )
    vectors = parsed.get("vectors") or {}
    textures = parsed.get("textures") or {}
    extra = None if binary else _tint_extra(parsed, tint)
    roles = slot_roles(textures)

    # one MAO backs every mesh material that uses it, so gather the edits from
    # all of them: returning on the first live material dropped a texture swap
    # or vector tweak made through any later one
    live_parsed = dict(parsed)
    changed = extra is not None
    swaps: dict = {}
    vectors_done = False
    for mat in item.get("objects") or []:
        try:
            state = _mao_mat_state(mat, vectors)
            live = _live_textures(mat)
        except ReferenceError:
            continue  # material deleted; leave raw bytes
        if state is None:
            continue
        if state["drift"] and not vectors_done:
            # first edited material wins; the values live on the shared MAO
            live_parsed["vectors"] = state["vectors"]
            vectors_done = True
            changed = True
        for semantic, res in textures.items():
            role = roles.get(semantic)
            if role is None or role not in live or live[role] == res:
                continue
            # two materials disagreeing on one slot cannot both be written;
            # the first swap wins and the conflict is left to the user
            swaps.setdefault(semantic, live[role])

    if swaps:
        live_parsed["textures"] = {**textures, **swaps}
        changed = True
    if not changed:
        return None
    if extra is not None:
        live_parsed["extra"] = extra
    if binary:
        return write_mao_binary(live_parsed, item.get("raw") or b"")
    return write_mao(live_parsed).encode("utf-8")


def _check_mesh_multi_slot(item: Item) -> list:
    # warn when an imported mshh node's Blender object has more material slots
    # than the engine will honour on one mshh node.
    notes: list = []
    for node, linked in item.get("mesh_nodes") or []:
        if not _is_live_mesh(linked):
            continue
        try:
            n_slots = len(linked.data.materials)
        except (AttributeError, ReferenceError):
            continue
        if n_slots <= 1:
            continue
        names = []
        for m in linked.data.materials:
            if m is not None:
                names.append(m.name)
        notes.append(
            f"{item.get('file') or '?'} > {node.name or '?'} ({linked.name or '?'}): "
            f"{n_slots} material slots; exporting as {n_slots} mshh nodes (one per slot)"
        )
        if not names:
            continue
        first = names[0]
        for extra in names[1:]:
            notes.append(
                f"note: {item.get('file') or '?'} > {linked.name or '?'}: "
                f"slot material {extra!r} (after {first!r}) only renders if the "
                f"export split is enabled"
            )
    return notes


def _check_material_transparency(item: Item) -> list:
    # DAO "Blend" materials are opaque unless a semantic/mark makes them
    # transparent. Flag a Blend shader whose diffuse alpha varies, because that
    # is the most common false-transparent case users hit.
    notes: list = []
    wanted = {group_name(side) for side in SIDES}
    for obj in item.get("meshes") or []:
        if not _is_live_mesh(obj):
            continue
        try:
            mats = obj.data.materials
        except (AttributeError, ReferenceError):
            continue
        for mat in mats or []:
            if mat is None:
                continue
            try:
                tree = mat.node_tree
            except (AttributeError, ReferenceError):
                continue
            if tree is None:
                continue
            has_group = any(
                node.type == "GROUP"
                and node.node_tree is not None
                and node.node_tree.name in wanted
                for node in tree.nodes
            )
            if not has_group:
                continue
            # only flag materials whose diffuse input came from a texture with
            # varying alpha, not a flat tint.
            diff_node = None
            for node in tree.nodes:
                if node.type != "TEX_IMAGE" or node.image is None:
                    continue
                role = role_of(node.image.name)
                if role == "diffuse":
                    diff_node = node
                    break
            if diff_node is None:
                continue
            if _image_alpha_varies(diff_node.image):
                notes.append(
                    f"{item.get('file') or '?'} > {mat.name}: Blend material has a "
                    f"diffuse map whose alpha varies; DAO treats Blend as opaque "
                    f"unless the material is marked transparent"
                )
    return notes


def _image_alpha_varies(image: Any) -> bool:
    try:
        pixels = image.pixels
        count = len(pixels)
    except (AttributeError, TypeError, ReferenceError):
        return False
    if not count:
        return False
    flat = np.empty(count, dtype=np.float32)
    try:
        pixels.foreach_get(flat)
    except (AttributeError, TypeError, ReferenceError):
        return False
    vals = flat[3::4]
    return bool(vals.size) and float(vals.max()) - float(vals.min()) > 1e-3


def _check_tint_semantic_match(item: Item) -> list:
    # a material whose prop.mat carries a tint but has no DAO DefaultSemantic is
    # reported, because the tint path wants the semantic to line up.
    notes: list = []
    wanted = {group_name(side) for side in SIDES}
    for obj in item.get("meshes") or []:
        if not _is_live_mesh(obj):
            continue
        try:
            mats = obj.data.materials
        except (AttributeError, ReferenceError):
            continue
        for mat in mats or []:
            if mat is None:
                continue
            try:
                tree = mat.node_tree
            except (AttributeError, ReferenceError):
                continue
            if tree is None:
                continue
            has_group = any(
                node.type == "GROUP"
                and node.node_tree is not None
                and node.node_tree.name in wanted
                for node in tree.nodes
            )
            if not has_group:
                continue
            try:
                semantic = mat.get("thedas_io_semantic") or ""
            except (AttributeError, ReferenceError, TypeError):
                semantic = ""
            if not semantic.strip():
                notes.append(
                    f"{item.get('file') or '?'} > {mat.name}: tint group present but "
                    f"no DefaultSemantic on the material; tint export may not bind"
                )
    return notes


def _mao_mat_state(mat: Any, vectors: dict) -> dict | None:
    # custom-prop vectors vs parsed; None when a prop is missing/not a list
    current = {}
    for key in vectors:
        cur = mat.get(key)
        if cur is None or isinstance(cur, (str, bytes)):
            return None
        try:
            cur = list(cur)
        except TypeError:
            return None
        current[key] = cur

    drift = any(current[k] != list(v) for k, v in vectors.items())
    return {"vectors": current, "drift": drift}


def _live_textures(mat: Any) -> dict:
    # role -> image name for every TexImage node carrying an image
    found: dict = {}
    try:
        nodes = mat.node_tree.nodes
    except (AttributeError, ReferenceError):
        return found

    for node in nodes:
        name = _tex_image_name(node)
        if name is None:
            continue

        role = role_of(name)
        if role is not None:
            found.setdefault(role, name)
    return found


def _tex_image_name(node: Any) -> str | None:
    # image name of a TexImage node; None when missing or dead
    try:
        if node.type != "TEX_IMAGE" or node.image is None:
            return None
        return node.image.name or None
    except (AttributeError, ReferenceError):
        return None


def _same_pixels(got: np.ndarray, source: Any) -> bool:
    # compare in 8-bit space a chunk at a time. pil_to_blender(source) would
    # hold a second full float buffer: 268MB more on one 4K texture.
    pixels = np.asarray(source.convert("RGBA"))
    flat = np.ascontiguousarray(pixels[::-1]).reshape(-1)
    if flat.size != got.size:
        return False
    step = 1 << 20
    for start in range(0, flat.size, step):
        ref = flat[start : start + step].astype(np.float32) / 255.0
        if not np.allclose(ref, got[start : start + step], atol=0.5 / 255.0):
            return False
    return True


def _texture_bytes(
    item: Item, tint: dict | None = None, renames: dict | None = None
) -> bytes | None:
    # re-encode only when Blender pixels differ from the decoded source
    objs = item.get("objects")
    if not objs:
        return None  # no live image to compare; the source bytes stand
    img = None
    for candidate in reversed(objs):  # latest live import wins when a name repeats
        try:
            _ = candidate.size
            img = candidate
            break
        except (AttributeError, ReferenceError):
            continue
    if img is None:
        return None
    pil = Image.open(io.BytesIO(item["raw"]))
    pil.load()
    role = role_of(item["file"])
    width, height = (int(img.size[0]), int(img.size[1]))
    got = np.empty(width * height * 4, dtype=np.float32)
    img.pixels.foreach_get(got)

    if tuple(pil.size) == (width, height):
        source = thedas_io_normals_to_rgba(pil) if role == "normal" else pil
        if _same_pixels(got, source):
            return None

    _warn_size(item["file"], width, height)
    edited = blender_to_pil(got, (width, height))
    return _encode_texture(item["raw"], edited, (width, height), role)


def _warn_size(name: Any, width: int, height: int) -> None:
    # warn-only oversize notice: export proceeds regardless
    biggest = max(width, height)
    if width & (width - 1) or height & (height - 1):
        print(f"DAO: {name}: {width}x{height} is not power-of-two")
    if biggest > 4096:
        print(f"DAO: {name}: {width}x{height} exceeds the 4096 build cap")


def _encode_texture(raw: bytes, pil: Any, size: Any, role: str | None) -> bytes:
    # source-compressed -> nvtt re-compress with matching format; else Pillow
    fmt, _ = _dds_format(raw)
    image = _swizzle_for_encode(_blender_image(pil, size), role)
    if getattr(image, "format", None) is None:
        image.format = "PNG"

    if fmt is None:
        buf = io.BytesIO()
        image.save(buf, "TGA")  # not DDS at all (a .tga source)
        return buf.getvalue()
    if fmt == "UNCOMPRESSED":
        buf = io.BytesIO()
        image.save(buf, "DDS")
        return buf.getvalue()
    if not hasattr(Format, fmt):
        raise ValueError(f"no encoder for DDS format {fmt}")

    surf = Surface(image)
    surf.normal_map = role == "normal"
    co = CompressionOptions()
    co.format(getattr(Format, fmt))
    co.quality(Quality.Normal)
    with tempfile.NamedTemporaryFile(suffix=".dds", delete=False) as f:
        out_path = f.name
    try:
        oo = OutputOptions()
        oo.filename(out_path)
        Context().compress_all(surf, co, oo)
        del oo  # releases the nvtt file handle before read (Windows sharing)
        return Path(out_path).read_bytes()
    finally:
        Path(out_path).unlink(missing_ok=True)


def _blender_image(pil: Any, size: Any) -> Any:
    # pillow image resampled to the Blender image size (crop/extend match)
    if pil.size == tuple(size):
        return pil.convert("RGBA")
    return resize_rgba(pil.convert("RGBA"), tuple(size))


def _swizzle_for_encode(image: Any, role: str | None) -> Any:
    # kept for compatibility; the implementation lives in materials
    return swizzle_for_encode(image, role)


def _dds_format(raw: bytes) -> tuple[str | None, bool]:
    # (fourcc family, has alpha) from a DDS header; None when not DDS
    if len(raw) < 128 or raw[:4] != b"DDS ":
        return None, False
    pf_flags = struct.unpack_from("<I", raw, 80)[0]
    fourcc = raw[84:88]
    if fourcc in (b"DXT1", b"DXT3", b"DXT5"):
        return fourcc.decode(), fourcc != b"DXT1" or bool(pf_flags & 0x1)
    if pf_flags & 0x40:  # DDPF_RGB: uncompressed
        return "UNCOMPRESSED", bool(pf_flags & 0x1)
    return fourcc.decode("ascii", "replace").strip("\x00") or "UNKNOWN", False


_DIRTY["texture"] = _texture_bytes

_DIRTY["mao"] = _mao_bytes


class _TopologyChanged(ValueError):
    # blender topology diverged past surgical patching; rebuild the chunk
    pass


def _chunk_identity(chunk: Any) -> tuple:
    # a name is not an identity: files repeat it
    return (chunk.name, chunk.cells.get(8006), chunk.cells.get(8002))


def _resolve_base_chunks(base: Any, planned: list) -> list:
    by_identity: dict = {}
    for candidate in base.chunks:
        by_identity.setdefault(_chunk_identity(candidate), []).append(candidate)

    out = []
    for obj, chunk, decoded, mode, state in planned:
        if mode == "raw":
            continue
        matches = by_identity.get(_chunk_identity(chunk)) or []
        if not matches:
            raise ValueError(f"chunk {chunk.name!r} is not in the source file")
        out.append((matches[0], obj, decoded, mode, state))
    return out


def _msh_bytes(item: Item, tint: dict | None = None, renames: dict | None = None) -> bytes | None:
    # re-encode when Blender geometry diverges from the decoded source
    mesh = item["model"]
    live_objects = []
    for entry in item.get("objects") or []:
        obj = entry[0] if isinstance(entry, (tuple, list)) else entry
        chunk = entry[1] if isinstance(entry, (tuple, list)) and len(entry) > 1 else None
        # a stored Object pointer can die after sculpt/undo/remesh; re-resolve
        # by the chunk name (which is the object name created at import) before
        # giving up, so an edit still exports instead of being reported SKIPPED
        try:
            _ = obj.name
        except ReferenceError:
            if chunk is not None and getattr(chunk, "name", None):
                obj = bpy.data.objects.get(chunk.name)
        try:
            _ = obj.name
        except (AttributeError, ReferenceError):
            continue
        if obj is None:
            continue
        live_objects.append((obj, chunk) if chunk is not None else obj)
    item["objects"] = live_objects
    states = _read_states(mesh, live_objects)
    fill = frame_vectors_enabled()
    planned = _plan_chunks(states)

    if not any(mode != "raw" for _, _, _, mode, _ in planned):
        return None

    # a rewritten chunk that lost its colour mask or its frame attributes gets
    # them back before the state is read, so nothing is exported empty
    ensured = False
    for obj, chunk, decoded, mode, _state in planned:
        if mode == "raw":
            continue
        ensured = _ensure_colours(obj, decoded) or ensured
        ensured = _ensure_frames(obj, chunk, mesh) or ensured
    if ensured:
        planned = _plan_chunks(_read_states(mesh, live_objects))
        if not any(mode != "raw" for _, _, _, mode, _ in planned):
            return None

    reader = MSHReader(item["raw"])  # pristine copy: untouched bytes stay verbatim
    base = reader.mesh
    # Built before anything below touches base: the writer snapshots the source
    # values to decide which cells to patch, and base is about to be overwritten
    # with the edited blobs.
    writer = MSHWriter(base, reader)
    vblob, iblob = bytearray(base.vertex_data), bytearray(base.index_data)  # type: ignore
    base_blob = bytes(vblob)
    targeted = _resolve_base_chunks(base, planned)

    for bc, obj, decoded, mode, state in targeted:
        if mode == "patch":
            blob = _chunk_blob(base, bc)
            _patch_chunk(bc, obj, state, decoded, base_blob, vblob, iblob, blob, fill)

    # 8009 is a mesh-wide *element* offset into one shared index blob, so every
    # chunk in a file has to agree on the width -- widening one chunk in place
    # would move every other chunk's start. Run the rebuilds first to find out
    # whether the mesh outgrew u16, then pack every chunk at one agreed width.
    rebuilt = []
    for bc, obj, decoded, mode, state in targeted:
        if mode == "rebuild":
            blob = _chunk_blob(base, bc)
            rebuilt.append((bc, obj, _rebuild_chunk(bc, obj, state, blob, fill)))

    widened = _widen_indices(base, rebuilt, iblob)

    for bc, obj, (vreg, indices, nrows, ncounts, bounds, rmap) in rebuilt:
        while len(vblob) % 4:  # appended regions start %4: offsets stay integral
            vblob.append(0)
        bc.cells[8006] = len(vblob)
        vblob += vreg + b"\x00" * 16  # 16B tail: stored list counts cover it, like source
        bc.cells.update({8001: nrows, 8002: ncounts, 8007: 0, 8008: nrows})
        if not widened:  # otherwise _widen_indices already packed every region
            _append_index_region(bc, iblob, indices, ncounts)
        bc.bounds = bounds
        try:
            obj["thedas_io_row_to_vert"] = rmap
        except (AttributeError, ReferenceError, TypeError):
            pass  # mapless blends still export; they just rebuild again next time

    base.vertex_data, base.index_data = list(vblob), list(iblob)  # type: ignore
    # 8032 is mesh-wide and the writer round-trips it verbatim, so it must
    # agree with the chunks: _widen_indices already set it, but only normalize
    # when they actually differ, so an untouched mesh keeps its source bytes
    widths = {chunk_index_width(c) for c in base.chunks}  # type: ignore
    if widths == {4}:
        base.index_format = INDEX_FORMAT_U32  # type: ignore
    elif widths == {2} and base.index_format != 0:  # type: ignore
        base.index_format = 0  # type: ignore
    return writer.write()


def _append_index_region(chunk: Any, iblob: bytearray, indices: Any, ncounts: int) -> None:
    # one chunk's index region appended to the shared blob, with 8009 left
    # pointing at it as an *element* offset at the chunk's own width
    width = chunk_index_width(chunk)
    while len(iblob) % 4:
        iblob.append(0)
    chunk.cells[8009] = len(iblob) // width
    code = "I" if width == 4 else "H"
    iblob += struct.pack(f"<{code * ncounts}", *indices) + b"\x00" * 16
    while len(iblob) % 4:
        iblob.append(0)
    # 8004/8032 must not contradict the bytes we just wrote
    chunk.cells[8004] = chunk_index_format(chunk, width=width)


def _widen_indices(base: Any, rebuilt: list, iblob: bytearray) -> bool:
    # promote the whole mesh to 32-bit indices if a rebuild outgrew u16
    if not any(result[2] > 0xFFFF for _chunk, _obj, result in rebuilt):
        return False

    # keyed by the chunk itself: it is the same object _msh_bytes resolved, so
    # no cell has to be read here that a rebuild might have changed
    fresh = {chunk: result for chunk, _obj, result in rebuilt}
    new_blob = bytearray()
    for chunk in base.chunks:  # type: ignore
        ncounts = chunk.cells.get(8002, 0)
        if chunk in fresh:
            indices = fresh[chunk][1]
            ncounts = fresh[chunk][3]
        else:
            # re-read this chunk's untouched indices at its current width
            width = chunk_index_width(chunk)
            off = chunk.cells.get(8009, 0) * width
            blob = bytes(iblob[off : off + ncounts * width])
            if len(blob) != ncounts * width:
                raise ValueError(
                    f"chunk {chunk.name}: cannot widen, index region is truncated "
                    f"({len(blob)}B of {ncounts * width}B)"
                )
            code = "I" if width == 4 else "H"
            indices = list(struct.unpack(f"<{ncounts}{code}", blob))

        # set 8004 *before* appending: _append_index_region reads it back to
        # learn the width, and this is what packs the region at u32
        chunk.cells[8004] = INDEX_FORMAT_U32  # every chunk follows the mesh
        _append_index_region(chunk, new_blob, indices, ncounts)

    iblob[:] = new_blob
    base.index_format = INDEX_FORMAT_U32  # type: ignore
    return True


def _evaluated_mesh(obj: Any) -> Any:
    # mesh as the depsgraph sees it (armature pose, modifiers, sculpt)
    try:
        ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    except (AttributeError, ReferenceError, RuntimeError):
        try:
            return obj.data
        except (AttributeError, ReferenceError):
            return None
    try:
        if len(ev.data.vertices) or not len(obj.data.vertices):
            return ev.data
    except (AttributeError, ReferenceError):
        return None
    return None


def _blender_state(obj: Any) -> dict:
    # current positions/triangles/uvs/normals/weights read back from Blender
    data = _evaluated_mesh(obj)
    if data is None:
        raise ValueError(f"{obj.name}: in Edit Mode — leave Edit Mode, then export")
    n = len(data.vertices)
    loops = [loop.vertex_index for loop in data.loops]

    def per_vertex(read: Any) -> list:
        first: dict = {}
        for i, lv in enumerate(loops):
            first.setdefault(lv, read(i))
        return [first.get(v) for v in range(n)]

    corners = getattr(data, "corner_normals", None)
    normals = None
    if corners is not None and len(corners) == len(loops):
        normals = per_vertex(lambda i: tuple(corners[i].vector)[:3])
    bone_map = dict(obj.get("thedas_io_bone_index") or {})
    rename_map = _bone_rename_map(obj, bone_map)
    fallback = bone_labels(obj)
    weights: list = [{} for _ in range(n)]
    for v in data.vertices:
        for g in v.groups:
            name = obj.vertex_groups[g.group].name
            bone = _bone_index(name, bone_map, rename_map)
            if bone is None:
                bone = fallback.get(name)
            if bone is None:
                raise ValueError(
                    f"{obj.name}: vertex group {name!r} has no bone; "
                    "pick one in Object Properties > ThedasIO Bone Map"
                )
            weights[v.index][bone] = g.weight

    return {
        "positions": [tuple(v.co)[:3] for v in data.vertices],
        "triangles": [tuple(p.vertices) for p in data.polygons],
        "uvs": [
            per_vertex(lambda i, layer=layer: tuple(layer.data[i].uv)) for layer in data.uv_layers
        ],
        "normals": normals,
        "weights": weights,
        "colors": _live_colors(data, per_vertex),
        "frames": _live_frames(obj, data),
    }


def _live_frame_channels(obj: Any) -> list:
    # usage indices this mesh stores a tangent frame in (set at import)
    try:
        channels = obj.get("thedas_io_frame_channels") or []
        return [int(c) for c in channels]
    except (AttributeError, ReferenceError, TypeError, ValueError):
        return []


def _live_frames(obj: Any, data: Any) -> Any:
    # {usage index: per-vertex (x, y, z, w)} from the Frame * attributes
    channels = _live_frame_channels(obj)
    attrs = getattr(data, "color_attributes", None)
    if not channels or attrs is None:
        return None
    out: dict = {}
    for index in channels:
        layer = attrs.get(_frame_name(index))
        if layer is None or getattr(layer, "domain", "POINT") != "POINT":
            continue
        try:
            out[index] = [tuple(c.color) for c in layer.data]
        except (AttributeError, ReferenceError, IndexError, TypeError):
            continue
    return out or None


def _regenerated_frames(data: Any) -> dict:
    # what the live mesh implies for each frame channel, per vertex
    loops = [loop.vertex_index for loop in data.loops]
    first_loop: dict = {}
    for i, v in enumerate(loops):
        first_loop.setdefault(v, i)
    corner_data = getattr(data, "corner_normals", None)
    normals: list = [None] * len(data.vertices)
    if corner_data is not None and len(corner_data) == len(loops):
        for v, i in first_loop.items():
            normals[v] = tuple(corner_data[i].vector)[:3]
    basis = _loop_tangents(data, first_loop) or {}
    out: dict = {0: [], 1: [], 3: []}
    for v in range(len(normals)):
        normal = normals[v]
        entry = basis.get(v)
        tangent, binormal = entry if entry is not None else (None, None)
        out[0].append(tuple(normal) + (1.0,) if normal is not None else None)
        if normal is not None and tangent is not None and binormal is not None:
            sign = 1.0 if _side(normal, tangent, binormal) > 0 else -1.0
            out[1].append((tangent[0], tangent[1], tangent[2], sign))
            out[3].append((binormal[0], binormal[1], binormal[2], 1.0))
        else:
            out[1].append(None)
            out[3].append(None)
    return out


def _ensure_frames(obj: Any, chunk: Any, mesh: Any) -> bool:
    # recreate the frame attributes a rewritten chunk needs, from the live mesh,
    # so a lost attribute never becomes zeros
    try:
        blob = _chunk_blob(mesh, chunk)
    except (AttributeError, IndexError, TypeError, ValueError):
        return False
    _real, frame_decls = _split_texcoords(chunk, blob)
    if not frame_decls:
        return False
    data = _evaluated_mesh(obj)
    target = getattr(obj, "data", None)
    if data is None or target is None:
        return False
    attrs = getattr(data, "color_attributes", None)
    have = {a.name for a in attrs} if attrs is not None else set()
    missing = [d for d in frame_decls if _frame_name(d.usage_index) not in have]
    if not missing:
        return False
    if len(target.vertices) != len(data.vertices):
        return False  # a modifier changed the vertex set: nothing to persist
    values = _regenerated_frames(data)
    created = False
    for d in missing:
        vectors = values.get(d.usage_index)
        if not vectors or any(v is None for v in vectors):
            continue
        layer = target.color_attributes.new(
            name=_frame_name(d.usage_index), type="FLOAT_COLOR", domain="POINT"
        )
        cells = getattr(layer, "data", None)
        if cells is None:
            continue
        cells.foreach_set("color", [c for vec in vectors for c in vec])
        created = True
    if created:
        try:
            channels = set(_live_frame_channels(obj))
            channels.update(d.usage_index for d in frame_decls)
            obj["thedas_io_frame_channels"] = sorted(channels)
        except (AttributeError, ReferenceError, TypeError):
            pass
    return created


def _ensure_colours(obj: Any, decoded: Any) -> bool:
    # recreate a lost colour mask from the source rows the row map still points
    # at; vertices with no source row get white rather than black
    source = decoded.get("colors")
    if not source:
        return False
    data = _evaluated_mesh(obj)
    target = getattr(obj, "data", None)
    if data is None or target is None:
        return False
    attrs = getattr(data, "color_attributes", None)
    if attrs is not None and attrs.get(_COLOR_ATTRIBUTE) is not None:
        return False
    if len(target.vertices) != len(data.vertices):
        return False
    count = len(data.vertices)
    values: list = [(1.0, 1.0, 1.0, 1.0)] * count
    try:
        row_map = [int(v) for v in (obj.get("thedas_io_row_to_vert") or [])]
    except (AttributeError, ReferenceError, TypeError, ValueError):
        row_map = []
    if len(row_map) == len(source):
        seen: set = set()
        for row, vert in enumerate(row_map):
            if 0 <= vert < count and vert not in seen:
                seen.add(vert)
                values[vert] = tuple(source[row])
    layer = target.color_attributes.new(name=_COLOR_ATTRIBUTE, type="FLOAT_COLOR", domain="POINT")
    cells = getattr(layer, "data", None)
    if cells is None:
        return False
    cells.foreach_set("color", [c for rgba in values for c in rgba])
    return True


def _live_colors(data: Any, per_vertex: Any) -> Any:
    attrs = getattr(data, "color_attributes", None)
    if attrs is None:
        return None
    layer = attrs.get(_COLOR_ATTRIBUTE)
    if layer is None:
        return None
    try:
        if layer.domain == "POINT":
            return [tuple(c.color) for c in layer.data]
        return per_vertex(lambda i, layer=layer: tuple(layer.data[i].color))
    except (AttributeError, ReferenceError, IndexError, TypeError):
        return None


def _read_states(mesh: Any, live_objects: Any) -> list:
    # decoded chunk + live Blender state for every object that still exists
    states = []
    for obj, chunk in live_objects:
        if chunk is None:
            continue
        try:
            states.append((obj, chunk, decode_chunk(mesh, chunk), _blender_state(obj)))
        except ReferenceError:
            continue
    return states


def _plan_chunks(states: list) -> list:
    # one row per chunk: patch when the live mesh diverged, rebuild when the
    # topology changed, raw when nothing did
    planned = []
    for obj, chunk, decoded, bstate in states:
        try:
            state = _expand_rows(decoded, obj, bstate)
            mode = "patch" if _chunk_edited(decoded, state, obj) else "raw"
            planned.append((obj, chunk, decoded, mode, state))
        except _TopologyChanged:
            planned.append((obj, chunk, decoded, "rebuild", bstate))
    return planned


def _row_map(obj: Any, n_rows: int, n_verts: int) -> Any:
    # MSH-row -> Blender-vert indices, or None for the legacy layout
    try:
        raw = obj.get("thedas_io_row_to_vert")
    except (AttributeError, ReferenceError):
        raw = None
    if raw is None:
        if n_verts != n_rows:
            raise _TopologyChanged(f"{obj.name}: vertex count changed")
        return None

    m = list(raw)
    if len(m) != n_rows or any(v < 0 or v >= n_verts for v in m):
        raise _TopologyChanged(f"{obj.name}: weld map stale")
    return m


def _live_row_loop(data: Any) -> dict:
    # vertex -> one representative loop index, for the per-loop reads
    out: dict = {}
    for poly in data.polygons:
        base = poly.loop_start
        for j, v in enumerate(poly.vertices):
            out.setdefault(v, base + j)
    return out


def _expand_rows(decoded: dict, obj: Any, bstate: dict) -> dict:
    # expand Blender-indexed state back to MSH-row indexing
    n = decoded["vert_count"]
    m = _row_map(obj, n, len(bstate["positions"]))

    data = _evaluated_mesh(obj)
    if data is None:
        raise ValueError(f"{obj.name}: in Edit Mode — leave Edit Mode, then export")

    if m is None:
        # No weld map, and _row_map only allows that when the counts match, so
        # MSH row == Blender vertex and the row indices _patch_chunk walks are
        # the Blender ones. The tangents still have to be refreshed for rows
        # that moved, keyed the same way; without this a moved vertex kept the
        # frame its old position implied and nothing said so.
        return {**bstate, "tangent_loops": _loop_tangents(data, _live_row_loop(data))}

    dtris = decoded["triangles"]
    btris = bstate["triangles"]
    if len(btris) != len(dtris):
        raise _TopologyChanged(f"{obj.name}: face count changed")
    for t, bt in zip(dtris, btris):
        if tuple(m[r] for r in t) != tuple(bt):
            raise _TopologyChanged(f"{obj.name}: face topology changed")

    try:
        have_layers = len(data.uv_layers)
    except (AttributeError, ReferenceError):
        have_layers = 0
    if have_layers < len(decoded["uvs"]):
        # a removed UV channel has no source bytes to keep; the rebuild
        # below re-raises this as the "UV layer N removed" error
        raise _TopologyChanged(f"{obj.name}: UV layer count changed")

    loops = data.loops
    polys = data.polygons
    row_loop: dict = {}
    for i, poly in enumerate(polys):
        base = poly.loop_start
        for j, r in enumerate(dtris[i]):
            row_loop.setdefault(r, base + j)

    expanded_uvs = []
    for layer_i, (_, dcoords) in enumerate(sorted(decoded["uvs"].items())):
        layer = data.uv_layers[layer_i]
        coords = []
        for r in range(n):
            li = row_loop.get(r)
            coords.append(tuple(layer.data[li].uv) if li is not None else dcoords[r])
        expanded_uvs.append(coords)

    corners = getattr(data, "corner_normals", None)
    normals = None
    # the live normals are needed even without a NORMAL declarator: a chunk can
    # keep its frame in texcoord channels and still want a tangent handedness
    if corners is not None and len(corners) == len(loops):
        dnorms = decoded["normals"]
        collapsed = _collapsed_rows(m, dtris)
        out = []
        for r in range(n):
            li = row_loop.get(r)
            if li is not None and r not in collapsed:
                out.append(tuple(corners[li].vector)[:3])
            else:
                out.append(dnorms[r] if r < len(dnorms) else (0.0, 0.0, 0.0))
        normals = out

    return {
        "positions": [bstate["positions"][m[r]] for r in range(n)],
        "triangles": [tuple(t) for t in dtris],
        "uvs": expanded_uvs,
        "normals": normals,
        "weights": [bstate["weights"][m[r]] for r in range(n)],
        "colors": ([bstate["colors"][m[r]] for r in range(n)] if bstate.get("colors") else None),
        "frames": (
            {usage: [values[m[r]] for r in range(n)] for usage, values in bstate["frames"].items()}
            if bstate.get("frames")
            else None
        ),
        "tangent_loops": _loop_tangents(data, row_loop),
    }


def _collapsed_rows(row_map: Any, triangles: Any) -> set:
    # rows whose Blender normal is meaningless, so trust the stored one
    # welding puts two source rows on one Blender vertex, which turns any
    # triangle carrying both into a zero-area one; Blender answers such a
    # corner with an arbitrary vector, changing between runs, so reading it
    # back would mark an untouched file as edited and then write the arbitrary
    # value out. those rows keep their source normal instead: no drift is
    # reported and the stored bytes survive a re-encode
    if row_map is None:
        return set()
    collapsed: set = set()
    for tri in triangles:
        counts: dict = {}
        for r in tri:
            v = row_map[r]
            counts[v] = counts.get(v, 0) + 1
        # only the corners sharing a vertex are unrepresentable; the third
        # corner of a zero-area triangle still carries a real normal
        collapsed.update(r for r in tri if counts[row_map[r]] > 1)
    return collapsed


def _triangulated_loops(data: Any) -> list:
    # Prefer Blender's own triangulator (ear-clipping/polyfill) so concave
    # n-gons and quads from Limited Dissolve match the viewport instead of
    # bridging outside the polygon with naive fan triangulation.
    if hasattr(data, "calc_loop_triangles"):
        data.calc_loop_triangles()
        return [tuple(zip(lt.vertices, lt.loops)) for lt in data.loop_triangles]
    faces = [
        [(v, poly.loop_start + k) for k, v in enumerate(poly.vertices)] for poly in data.polygons
    ]
    return triangulate_loops(faces)


def _loop_tangents(data: Any, row_loop: dict) -> dict | None:
    # per-row (tangent xyz, binormal xyz) via Blender's MikkTSpace
    try:
        layers = data.uv_layers
    except (AttributeError, ReferenceError):
        return None
    if not len(layers):
        return None

    has_ngons = any(len(p.vertices) > 4 for p in getattr(data, "polygons", ()))
    orig_to_tri: dict[int, int] | None = None
    work: Any = None
    try:
        if has_ngons and hasattr(data, "calc_loop_triangles"):
            data.calc_loop_triangles()
            lt_tris = list(data.loop_triangles)
            work = bpy.data.meshes.new("_thedas_io_tangents_tmp")
            work.from_pydata(
                [tuple(v.co)[:3] for v in data.vertices],
                [],
                [tuple(lt.vertices) for lt in lt_tris],
            )
            flat_loops = [li for lt in lt_tris for li in lt.loops]
            orig_to_tri = {}
            for tri_li, orig_li in enumerate(flat_loops):
                orig_to_tri.setdefault(orig_li, tri_li)
            corners = getattr(data, "corner_normals", None)
            if corners is not None and len(corners) == len(data.loops):
                work.normals_split_custom_set([tuple(corners[li].vector)[:3] for li in flat_loops])
            for src_layer in layers:
                dst_layer = work.uv_layers.new(name=src_layer.name)
                if dst_layer is None:
                    continue
                uvs: list[float] = []
                for li in flat_loops:
                    u, v = src_layer.data[li].uv
                    uvs.extend((u, 1.0 - v))
                dst_layer.data.foreach_set("uv", uvs)
        else:
            work = data.copy()
            for layer in work.uv_layers:
                for loop in work.loops:
                    u, v = layer.data[loop.index].uv
                    layer.data[loop.index].uv = (u, 1.0 - v)

        work.calc_tangents(uvmap=work.uv_layers[0].name)
        out: dict = {}
        for r, li in row_loop.items():
            idx = orig_to_tri.get(li) if orig_to_tri is not None else li
            if idx is not None:
                out[r] = (tuple(work.loops[idx].tangent)[:3], tuple(work.loops[idx].bitangent)[:3])
        return out
    except (AttributeError, ReferenceError, IndexError, TypeError, ValueError, RuntimeError):
        return None
    finally:
        if work is not None:
            try:
                bpy.data.meshes.remove(work)
            except (AttributeError, ReferenceError, RuntimeError, ValueError, NameError):
                pass


def _bone_rename_map(obj: Any, bone_map: dict) -> dict:
    # current bone name -> import bone index, via the pose-bone thedas_io_node tags
    try:
        mods = list(obj.modifiers)
    except (AttributeError, ReferenceError):
        return {}
    arm = next(
        (m.object for m in mods if getattr(m, "type", "") == "ARMATURE" and m.object is not None),
        None,
    )
    if arm is None:
        return {}

    try:
        pose_bones = list(arm.pose.bones)
    except (AttributeError, ReferenceError):
        return {}

    out = {}
    for pb in pose_bones:
        try:
            tag = pb.get("thedas_io_node")
        except ReferenceError:
            continue
        if tag in bone_map:
            out[pb.name] = bone_map[tag]
    return out


def _bone_index(name: str, bone_map: dict, rename_map: dict) -> Any:
    if name.startswith("bone_"):
        try:
            return int(name[5:])
        except ValueError:
            return None
    if name in bone_map:
        return bone_map[name]
    return rename_map.get(name)


def _chunk_edited(decoded: dict, state: dict, obj: Any) -> bool:
    n = decoded["vert_count"]
    if len(state["positions"]) != n:
        raise _TopologyChanged(f"{obj.name}: vertex count changed")
    if len(state["triangles"]) != len(decoded["triangles"]):
        raise _TopologyChanged(f"{obj.name}: face count changed")
    if len(state["uvs"]) != len(decoded["uvs"]):
        return True
    if any(_drift(a, b) for a, b in zip(state["positions"], decoded["positions"])):
        return True
    if any(len(t) != 3 for t in state["triangles"]):
        raise _TopologyChanged(f"{obj.name}: non-tri faces")
    if state["triangles"] != decoded["triangles"]:
        return True
    for layer, (_, coords) in enumerate(sorted(decoded["uvs"].items())):
        if any(_drift(a, b) for a, b in zip(state["uvs"][layer], coords)):
            return True
    if (
        state["normals"] is not None
        and decoded["normals"]
        and any(_normal_drift(a, b) for a, b in zip(state["normals"], decoded["normals"]))
    ):
        return True
    if (
        decoded.get("colors")
        and state.get("colors")
        and any(_drift(a, b, 1.5 / 255) for a, b in zip(state["colors"], decoded["colors"]))
    ):
        return True
    # a frame channel is derived while the fill switch is on, so a hand edit of
    # it is not what marks the chunk, and a stale attribute is not an edit either
    if not frame_vectors_enabled() and decoded.get("frames") and state.get("frames"):
        for usage, values in decoded["frames"]:
            live = state["frames"].get(usage)
            if live and any(_drift(a, b, 1.5 / 127) for a, b in zip(live, values)):
                return True

    return _weights_edited(decoded, state)


def _normal_drift(cur: Any, want: Any, tol: float = 0.02) -> bool:
    # blender can't hold a zero normal (it substitutes its own) and stores
    # near-unit normals a hair off
    #
    # it also cannot always represent ours: a zero for loops it could not
    # resolve, and occasionally a partial vector (one face-mesh row came back
    # at |n| 0.62). a stored normal is always unit length, so a live one that is
    # not carries no information and is not evidence of an edit -- and
    # _encode_row already declines to rewrite a stored zero, so nothing would
    # reach the file anyway
    return bool(any(want)) and 0.81 < sum(c * c for c in cur) < 1.21 and _drift(cur, want, tol)


def _weights_edited(decoded: dict, state: dict) -> bool:
    orig = _group_weights(decoded["groups"], decoded["vert_count"])
    for cur, want in zip(state["weights"], orig):
        if cur.keys() != want.keys() or any(abs(cur[b] - want[b]) > 1e-3 for b in cur):
            return True
    return False


def _group_weights(groups: dict, n: int) -> list:
    out: list = [{} for _ in range(n)]
    for bone, members in groups.items():
        for v, w in members:
            out[v][bone] = w
    return out


def _drift(a: Any, b: Any, tol: float = 1e-6) -> bool:
    return any(abs(x - y) > tol for x, y in zip(a, b))


def _patch_chunk(
    chunk: Any,
    obj: Any,
    state: Any,
    decoded: Any,
    base_blob: Any,
    vblob: Any,
    iblob: Any,
    blob: bytes,
    fill: bool,
) -> Any:
    # overwrite editable fields, indices and bounds in a copy of the source blobs
    verts = chunk.cells.get(8001, 0)
    width = chunk_index_width(chunk)
    vbase = chunk.cells.get(8006, 0)
    ibase = chunk.cells.get(8009, 0) * width
    weights = state["weights"]  # live mesh weights: the decoded ones would undo a repaint
    skin_untouched = not _weights_edited(decoded, state)
    uv_slots = _uv_slots(chunk, blob)
    frame_of = _frame_indices(chunk, blob)
    reframed = set()

    for d in chunk.declarators:
        if d.is_terminator or d.usage in (_USAGE_TANGENT, _USAGE_BINORMAL):
            continue
        if d.usage in (_USAGE_WEIGHT, _USAGE_INDICES) and skin_untouched:
            continue
        fmt = FORMATS.get(d.dtype)
        if fmt is None:
            raise ValueError(f"{obj.name}: no encoder for declarator type {d.dtype}")
        for v in range(verts):
            start = vbase + v * chunk.stride + d.offset
            vals, _ = _decode_row(d.dtype, base_blob, start)
            new = _encode_row(d, state, weights, vals, v, obj, uv_slots, frame_of.get(id(d)), fill)
            if new is None:
                continue
            blob = _pack(fmt, (new + list(vals))[: len(vals)], d.usage, d.dtype)
            vblob[start : start + len(blob)] = blob
            if d.usage == _USAGE_NORMAL or (
                d.usage == _USAGE_POSITION and _drift(state["positions"][v], vals[:3])
            ):
                reframed.add(v)
    _patch_tangents(chunk, obj, state, base_blob, vblob, reframed)
    ifmt = "I" if width == 4 else "H"
    for t, tri in enumerate(state["triangles"]):
        off = ibase + t * 3 * width
        iblob[off : off + 3 * width] = struct.pack(f"<{ifmt * 3}", *tri)

    chunk.bounds = _rebounds(state["positions"], chunk.bounds)


def _patch_tangents(
    chunk: Any, obj: Any, state: Any, base_blob: Any, vblob: Any, reframed: set
) -> None:
    # refresh tangent/binormal rows whose frame moved, keep the rest
    if not reframed:
        return
    tloops = state.get("tangent_loops") or {}
    decls = [
        d
        for d in chunk.declarators
        if not d.is_terminator and d.usage in (_USAGE_TANGENT, _USAGE_BINORMAL)
    ]
    if not decls:
        return

    vbase = chunk.cells.get(8006, 0)
    for d in decls:
        fmt = FORMATS.get(d.dtype)
        if fmt is None:
            raise ValueError(f"{obj.name}: no encoder for declarator type {d.dtype}")

        for v in sorted(reframed):
            entry = tloops.get(v)
            if entry is None:
                continue
            t, b = entry
            new = [t[0], t[1], t[2], 1.0] if d.usage == _USAGE_TANGENT else [b[0], b[1], b[2], 1.0]
            start = vbase + v * chunk.stride + d.offset
            vals, _ = _decode_row(d.dtype, base_blob, start)
            blob = _pack(fmt, (new + list(vals))[: len(vals)], d.usage, d.dtype)
            vblob[start : start + len(blob)] = blob


def _modelled_usages() -> set:
    # the vertex channels _encode_fresh can rebuild from Blender
    return {
        _USAGE_POSITION,
        _USAGE_NORMAL,
        _USAGE_TEXCOORD,
        _USAGE_WEIGHT,
        _USAGE_INDICES,
        _USAGE_TANGENT,
        _USAGE_BINORMAL,
        _USAGE_COLOR,
    }


def _unmodelled_usages(chunk: Any) -> list:
    # Channels we would have to zero after a topology change. A rebuilt row
    # starts as zeros and only the modelled usages get written over them, so
    # anything else in the chunk (PSIZE, fog, depth) silently became 0. Say so
    # instead. A colour channel counts as modelled only in a type we can encode.
    modelled = _modelled_usages()
    bad = set()
    for d in chunk.declarators:
        if d.is_terminator:
            continue
        if d.usage == _USAGE_COLOR:
            if d.dtype not in _COLOR_DTYPES:
                bad.add(d.usage)
        elif d.usage not in modelled:
            bad.add(d.usage)
    return sorted(bad)


def _uv_slots(chunk: Any, blob: bytes = b"") -> dict:
    # id(declarator) -> [(component offset, UV layer)] so a 4-value texcoord
    # writes both of its texture coordinate sets back
    slots: dict = {}
    for layer, d, offset in _uv_pairs(chunk, blob):
        slots.setdefault(id(d), []).append((offset, layer))
    return slots


def _frame_indices(chunk: Any, blob: bytes = b"") -> dict:
    # id(declarator) -> the frame channel it holds (0 normal, 1 tangent, 3 binormal)
    return {id(d): d.usage_index for d in _split_texcoords(chunk, blob)[1]}


def _rebuild_chunk(chunk: Any, obj: Any, bstate: Any, blob: bytes = b"", fill: bool = True) -> Any:
    # fresh vertex/index regions after a topology change (subdivide, quads)

    # a fresh vertex row starts zeroed, so anything we cannot re-encode has to
    # be refused rather than quietly written out as zeros
    unmodelled = _unmodelled_usages(chunk)
    if unmodelled:
        raise ValueError(
            f"{obj.name}: cannot rebuild this chunk, it stores vertex channels "
            f"this exporter does not model (usage {unmodelled}); make the edit "
            f"without changing the mesh topology"
        )
    odd_uv = [
        d
        for d in chunk.declarators
        if not d.is_terminator and d.usage == _USAGE_TEXCOORD and _decl_components(d.dtype) % 2
    ]
    if odd_uv:
        raise ValueError(
            f"{obj.name}: a UV channel stores {_decl_components(odd_uv[0].dtype)} values per "
            "vertex, so a rebuilt row cannot fill the extra one; make the edit without "
            "changing the mesh topology"
        )

    data = _evaluated_mesh(obj)
    if data is None:
        raise ValueError(f"{obj.name}: in Edit Mode — leave Edit Mode, then export")
    uv_slots = _uv_slots(chunk, blob)
    frame_of = _frame_indices(chunk, blob)
    ndecl_uv = len(_uv_pairs(chunk, blob))
    try:
        have_layers = len(data.uv_layers)
    except (AttributeError, ReferenceError):
        have_layers = 0
    if have_layers < ndecl_uv:
        raise ValueError(f"{obj.name}: UV layer {have_layers} removed")
    corners = getattr(data, "corner_normals", None)
    if corners is not None and len(corners) != len(data.loops):
        corners = None
    positions, weights = bstate["positions"], bstate["weights"]
    seen: dict = {}
    rows: list = []
    new_tris: list = []
    new_row_loop: dict = {}
    for a, b, c in _triangulated_loops(data):
        tri = []
        for v, li in (a, b, c):
            uvkey = tuple(tuple(data.uv_layers[i].data[li].uv) for i in range(ndecl_uv))
            nkey = tuple(corners[li].vector)[:3] if corners is not None else None
            r = seen.get((v, uvkey, nkey))
            if r is None:
                r = len(rows)
                seen[(v, uvkey, nkey)] = r
                rows.append((v, li))
                new_row_loop[r] = li
            tri.append(r)
        new_tris.append(tuple(tri))

    tloops = _loop_tangents(data, new_row_loop)
    enc = []
    for d in chunk.declarators:
        if d.is_terminator:
            continue
        fmt = FORMATS.get(d.dtype)
        if fmt is None:
            raise ValueError(f"{obj.name}: no encoder for declarator type {d.dtype}")
        enc.append((d, fmt, len(struct.unpack(fmt, bytes(struct.calcsize(fmt))))))
    vreg = bytearray()
    colors = bstate.get("colors")
    frames = bstate.get("frames")
    for ri, (v, li) in enumerate(rows):
        rec = {
            "pos": positions[v],
            "weights": weights[v],
            "uvs": [tuple(data.uv_layers[i].data[li].uv) for i in range(ndecl_uv)],
            "normal": (tuple(corners[li].vector)[:3] if corners is not None else None),
            "color": (colors[v] if colors else None),
            "frames": frames,
            "vert": v,
        }
        row = bytearray(chunk.stride)
        for d, fmt, ncomp in enc:
            vals = _encode_fresh(d, rec, tloops, ri, obj, uv_slots, frame_of.get(id(d)), fill)
            if vals is None:
                continue
            blob = _pack(fmt, (vals + [0.0] * ncomp)[:ncomp], d.usage, d.dtype)
            row[d.offset : d.offset + len(blob)] = blob
        vreg += row

    ncounts = 3 * len(new_tris)
    # the index width is the caller's decision: 8009 is a mesh-wide element
    # offset, so one chunk cannot widen alone. Return flat indices and let
    # _msh_bytes pack every chunk at one agreed width.
    return (
        bytes(vreg),
        [i for t in new_tris for i in t],
        len(rows),
        ncounts,
        _rebounds([positions[v] for v, _ in rows], chunk.bounds),
        [v for v, _ in rows],
    )


def _encode_fresh(
    d: Any,
    rec: Any,
    tloops: Any,
    ri: Any,
    obj: Any,
    uv_slots: Any = None,
    frame: Any = None,
    fill: bool = True,
) -> Any:
    # live values for one fresh row; None keeps the zeroed bytes
    if frame is not None:
        stored = (rec.get("frames") or {}).get(frame)
        return _frame_row(
            frame,
            rec.get("normal"),
            (tloops or {}).get(ri),
            stored[rec["vert"]] if stored else None,
            fill,
        )
    if d.usage == _USAGE_POSITION:
        return list(rec["pos"]) + [1.0]
    if d.usage == _USAGE_NORMAL:
        base = list(rec["normal"]) if rec["normal"] is not None else [0.0, 0.0, 0.0]
        return base + [1.0]
    if d.usage == _USAGE_TEXCOORD:
        read = _pair_reader(rec["uvs"])
        return _uv_row(d, (uv_slots or {}).get(id(d), []), read, obj)
    if d.usage == _USAGE_WEIGHT:
        return [w for _, w in _skin(rec["weights"])]
    if d.usage == _USAGE_INDICES:
        return [b for b, _ in _skin(rec["weights"])]
    if d.usage in (_USAGE_TANGENT, _USAGE_BINORMAL):
        entry = (tloops or {}).get(ri)
        if entry is None:
            return None
        v3 = entry[0] if d.usage == _USAGE_TANGENT else entry[1]
        return [v3[0], v3[1], v3[2], 1.0]
    if d.usage == _USAGE_COLOR:
        if rec["color"] is None:
            return None
        return _color_values(rec["color"], d.dtype)
    return None


def _uv_row(d: Any, slots: Any, read: Any, obj: Any, base: Any = None) -> list:
    # one texcoord row: every pair the declarator carries. base is the stored
    # row, so cells that are not part of a pair survive a patch untouched.
    out = list(base) if base is not None else [0.0] * _decl_components(d.dtype)
    for offset, layer in slots:
        u, w = read(layer, obj)
        out[offset] = u
        out[offset + 1] = 1.0 - w  # import flips V
    return out


def _pair_reader(layers: Any, index: Any = None) -> Any:
    # (u, v) lookup for a UV layer, either per row or for one live row index
    def read(layer: int, obj: Any) -> Any:
        if layer >= len(layers):
            raise ValueError(f"{obj.name}: UV layer {layer} removed")
        return layers[layer] if index is None else layers[layer][index]

    return read


def _encode_row(
    d: Any,
    state: Any,
    weights: Any,
    vals: Any,
    v: Any,
    obj: Any,
    uv_slots: Any = None,
    frame: Any = None,
    fill: bool = True,
) -> Any:
    if frame is not None:
        stored = (state.get("frames") or {}).get(frame)
        return _frame_row(
            frame,
            state["normals"][v] if state.get("normals") else None,
            (state.get("tangent_loops") or {}).get(v),
            stored[v] if stored else None,
            fill,
        )
    if d.usage == _USAGE_POSITION:
        return list(state["positions"][v]) + list(vals[3:])
    if d.usage == _USAGE_NORMAL:
        # rewrite only real normal edits: skip Blender's storage noise and
        # source-zero normals (Blender substituted its own there)
        if state["normals"] is None or not any(vals[:3]):
            return None
        if not _drift(state["normals"][v], vals[:3], 2e-3):
            return None
        return list(state["normals"][v]) + list(vals[3:])
    if d.usage == _USAGE_TEXCOORD:
        # start from the stored row so a 3-value texcoord keeps its extra cell
        read = _pair_reader(state["uvs"], v)
        return _uv_row(d, (uv_slots or {}).get(id(d), []), read, obj, base=vals)
    if d.usage == _USAGE_WEIGHT:
        return [w for _, w in _skin(weights[v])] + [0.0, 0.0, 0.0, 0.0]
    if d.usage == _USAGE_INDICES:
        return [b for b, _ in _skin(weights[v])] + [0, 0, 0, 0]
    if d.usage == _USAGE_COLOR:
        colors = state.get("colors")
        if colors is None or d.dtype not in _COLOR_DTYPES:
            return None
        new = _color_values(colors[v], d.dtype)
        # one unit of slack: the attribute holds the stored value exactly, so
        # this only fires on a real edit and keeps untouched rows byte-identical
        unit = 1.0 if d.dtype in (4, 5) else 1e-4
        if not any(abs(x - y) > unit for x, y in zip(new, vals[: len(new)])):
            return None
        return new
    return None


def _color_values(rgba: Any, dtype: int) -> list:
    # Blender RGBA -> the file's own column order: BGRA bytes, or raw floats that
    # DAO uses as shader data (a water plane's 4th column is not alpha)
    if dtype not in (4, 5):
        values = [float(c) for c in rgba[:4]]
        return values[:3] if dtype == 2 else values
    r, g, b, a = (min(max(float(c), 0.0), 1.0) for c in rgba[:4])
    return [round(b * 255), round(g * 255), round(r * 255), round(a * 255)]


def frame_vectors_enabled(context: Any = None) -> bool:
    # "Fill frame vectors" in the Export panel
    if context is None:
        try:
            context = bpy.context
        except AttributeError:
            return True
    scene = getattr(context, "scene", None)
    return bool(getattr(scene, "thedas_io_frame_vectors", True))


def _frame_bytes(vec: Any) -> list:
    # biased float -> the channel's normalized bytes. w is the direction sign the
    # shipped files use (0 or 255), not the bias the xyz components carry
    out = []
    for i, c in enumerate(list(vec)[:4]):
        value = float(c)
        if i == 3:
            out.append(0 if value < 0 else 255)
        else:
            out.append(_clamp(round(value * 127 + 128), 0, 255))
    return out


def _side(normal: Any, tangent: Any, binormal: Any) -> float:
    if normal is None:
        return 1.0
    cx = normal[1] * tangent[2] - normal[2] * tangent[1]
    cy = normal[2] * tangent[0] - normal[0] * tangent[2]
    cz = normal[0] * tangent[1] - normal[1] * tangent[0]
    return cx * binormal[0] + cy * binormal[1] + cz * binormal[2]


def _frame_row(index: Any, normal: Any, tangent: Any, stored: Any, fill: bool) -> Any:
    # one frame channel's bytes: rebuilt from the live mesh when the switch is
    # on, otherwise whatever the imported attribute holds
    if fill:
        if index == 0 and normal is not None:
            return _frame_bytes(list(normal)[:3] + [1.0])
        if index == 1 and tangent is not None:
            t, b = tangent
            return _frame_bytes(list(t)[:3] + [1.0 if _side(normal, t, b) > 0 else -1.0])
        if index == 3 and tangent is not None:
            b = tangent[1]
            return _frame_bytes(list(b)[:3] + [1.0])
    if stored is not None:
        return _frame_bytes(stored)
    return None


def _skin(vertex_weights: dict) -> list:
    # top-4 (bone, weight) desc, normalized: decode_chunk divides by the stored
    # sum, so writing an unnormalized repaint (0.9 on top of 0.5 + 0.1) would inflate
    # the pose
    pairs = sorted(vertex_weights.items(), key=lambda kv: -kv[1])[:4]
    total = sum(w for _, w in pairs) or 1.0
    return [(b, round(float(w / total), 3)) for b, w in pairs]


def _pack(fmt: str, values: Any, usage: int, dtype: int = 0) -> bytes:
    if "f" in fmt or "e" in fmt:
        return struct.pack(fmt, *(float(v) for v in values))
    unit = usage in (_USAGE_NORMAL, _USAGE_TANGENT, _USAGE_BINORMAL, _USAGE_WEIGHT)
    if not unit:
        low, high = (-32768, 32767) if dtype in (6, 7) else (0, 255)
        return struct.pack(fmt, *(_clamp(round(float(v)), low, high) for v in values))
    if dtype == 8:
        if usage == _USAGE_WEIGHT:
            return struct.pack(fmt, *(_clamp(round(float(v) * 255), 0, 255) for v in values))
        return struct.pack(fmt, *(_clamp(round(float(v) * 127 + 128), 0, 255) for v in values))
    return struct.pack(fmt, *(_clamp(round(float(v) * 32767), -32768, 32767) for v in values))


def _clamp(value: Any, low: int, high: int) -> int:
    return max(low, min(high, int(value)))


def _rebounds(positions: Any, bounds: Any) -> Any:
    # AABB min/max (w kept) + bounding sphere: center of box, half diagonal
    if bounds is None or not positions:
        return bounds
    mn = [min(p[i] for p in positions) for i in range(3)]
    mx = [max(p[i] for p in positions) for i in range(3)]
    half = [(mx[i] - mn[i]) / 2.0 for i in range(3)]
    return {
        8017: (*mn, bounds[8017][3]),
        8018: (*mx, bounds[8018][3]),
        8019: (
            mn[0] + half[0],
            mn[1] + half[1],
            mn[2] + half[2],
            math.sqrt(sum(h * h for h in half)),
        ),
    }


_DIRTY["msh"] = _msh_bytes


def _mmh_bytes(item: Item, tint: dict | None = None, renames: dict | None = None) -> bytes | None:
    # patch node names/transforms, plus the tint flag, when Blender diverges
    tree, hosts = item["model"], item.get("hosts") or {}
    rows = list(node_paths(tree))
    node_at = {path: node for node, path in rows}
    base_world = {id(n): (loc, q) for n, _, loc, q, _ in flatten(tree)}
    tag_maps: dict = {}
    edits: dict = {}

    for path, (kind, resolver, snap) in hosts.items():
        node = node_at.get(path)
        if node is None:
            continue
        try:
            if kind == "bone":
                live_name, live = _live_bone(tag_maps, resolver)
            else:
                live = resolver.matrix_world
                live_name = resolver.name
        except ReferenceError:
            # a host object/bone removed in Blender: skip its transform edit
            # rather than failing the whole file
            continue
        world = _live_world(live, snap, base_world[id(node)])
        name = live_name if node.name is not None and live_name != node.name else None
        if world is not None or name is not None:
            edits[path] = (world, name)

    raw = item["raw"]
    split_changed = False
    if item.get("split_materials"):
        split_raw = _apply_mmh_split(item)
        if split_raw is not None:
            raw, split_changed = split_raw, True

    gff = GFFReader(raw)
    # from_reader, not from_bytes: that builds a second GFFReader over the
    # same bytes, and an mmh's data-block copy is not small
    writer = GFFWriter.from_reader(gff)
    patched = _use_variation_tint(gff, writer) if tint else False
    renamed = _patch_msh_ref(gff, writer, item, renames or {}) if renames else False
    if not edits and not patched and not renamed and not split_changed:
        return None

    bases = {path: (si, base) for path, si, base in _gff_paths(gff, 0, 0)}
    # worlds by path: rows is flat pre-order, so a running parent world
    # would wrongly absorb sibling trsl/rota leaves; look up the parent
    out_world: dict = {}
    for node, path in rows:
        pw = out_world[path[:-1]] if path else ((0.0, 0.0, 0.0), IDENTITY_QUAT, (1.0, 1.0, 1.0))
        src = node_local(node.values)
        edit = edits.get(path)
        if edit is None:
            out_world[path] = compose(pw, src)
            continue

        world, new_name = edit
        local = src
        if world is not None:
            candidate = _inverse_compose(pw, world)
            if (
                _drift(candidate[0], src[0], 1e-5)
                or _drift(candidate[1], src[1], 1e-5)
                or _drift(candidate[2], src[2], 1e-5)
            ):
                base = bases.get(path)
                if base is None:
                    raise ValueError(f"node {node.name or path}: lost in source walk")
                _patch_node_xf(gff, writer, base, node, candidate)
                patched = True
                local = candidate
        if new_name is not None:
            base = bases.get(path)
            if base is None:
                raise ValueError(f"node {node.name or path}: lost in source walk")
            _patch_node_name(gff, writer, base, new_name, node.name)
            patched = True
        out_world[path] = compose(pw, local)

    return writer.write() if (patched or renamed or split_changed) else None


def _apply_mmh_split(item: Item) -> bytes | None:
    # one new mshh node per extra material slot on the imported object. The
    # first slot keeps the original node; each later slot becomes its own node
    # under the same parent, pointing at the same mesh and chunk refs, with the
    # slot's material and a disambiguated name/chunk name.
    from .mmh.description import MMHReader as Reader
    from .mmh.description import MMHWriter as Writer

    reader = Reader(item["raw"])
    writer = Writer(reader)
    # exports address a node by the name it was imported under; an mmh root can
    # share a name with its child, so every match is split
    offsets: dict = {}
    for name, offset in writer.node_offsets():
        offsets.setdefault(name, []).append(offset)

    changed = False
    for node, linked in item.get("mesh_nodes") or []:
        if linked is None or node is None:
            continue
        try:
            mats = [m.name for m in linked.data.materials if m is not None]
        except (AttributeError, ReferenceError):
            continue
        if len(mats) < 2:
            continue
        for offset in offsets.get(node.name) or ():
            changed = writer.split_multi_mesh(offset, mats) or changed

    return writer.write() if changed else None


def _live_bone(tag_maps: dict, resolver: Any) -> Any:
    # current (name, rest matrix) of an import-tagged bone; rename-proof
    arm_obj, tag = resolver
    key = id(arm_obj)
    names = tag_maps.get(key)
    if names is None:
        names = {
            pb.get("thedas_io_node"): pb.name
            for pb in arm_obj.pose.bones
            if pb.get("thedas_io_node") is not None
        }
        tag_maps[key] = names

    current = names.get(tag)
    bone = None if current is None else arm_obj.data.bones.get(current)
    if bone is None:
        raise ValueError(f"bone {tag}: deleted in Blender")
    return bone.name, bone.matrix_local


def _gff_paths(gff: Any, struct_index: int, base: int, path: Any = ()) -> Any:
    # parallel walk of the raw GFF: (path, struct index, instance base)
    yield path, struct_index, base
    i = 0

    for entry in _children(gff, struct_index, base):
        if entry is None or entry.get("value") is None:
            continue  # NULL_REF: MMHReader._node skips these too
        yield from _gff_paths(gff, entry["struct_index"], entry["offset"], path + (i,))
        i += 1


def _children(gff: Any, struct_index: int, base: int) -> list:
    # generic CHILDREN list of one instance; leaf structs have none
    if _field(gff, struct_index, 6999) is None:
        return []
    return gff.get_from_data_block(struct_index, base, 6999) or []


def _field(gff: Any, struct_index: int, label: int) -> Any:
    for field in gff.struct_defs[struct_index].field_instances:
        if field.label_id == label:
            return field
    return None


def _patch_msh_ref(gff: Any, writer: Any, item: Item, renames: dict) -> bool:
    # repoint the hierarchy at its renamed .msh; False when nothing to do
    field = _field(gff, 0, 6005)
    if field is None or field.flags != 0 or field.type_id != 14:
        return False
    try:
        current = gff.get_from_data_block(0, 0, 6005)
    except (ValueError, struct.error):
        return False
    if not current:
        return False
    target = renames.get(leaf_name(current).lower())
    if not target:
        return False
    if "/" in target or "\\" in target:
        renamed = target  # an explicit path in the rename field wins
    else:
        # DA2 stores a full internal path here; keep the directory it shipped in
        cut = max(current.rfind("/"), current.rfind("\\")) + 1
        renamed = current[:cut] + target
    if renamed == current:
        return False

    offset = writer.alloc_ecstring(renamed)
    struct.pack_into("<I", writer.data_block, 0 + field.data_index, offset)
    return True


def _use_variation_tint(gff: Any, writer: Any) -> bool:
    # clear 6340 USE_VARIATION_TINT on every mesh node
    fourcc = int.from_bytes(b"mshh", "little")
    changed = False
    for _, struct_index, base in _gff_paths(gff, 0, 0):
        if gff.struct_defs[struct_index].type_fourcc != fourcc:
            continue
        field = _field(gff, struct_index, 6340)
        if field is None:
            continue  # already 0 by default
        if gff.decode_scalar(field, base):
            struct.pack_into("<B", writer.data_block, base + field.data_index, 0)
            changed = True
    return changed


def _patch_node_name(gff: Any, writer: Any, base: Any, new_name: str, label: str) -> None:
    struct_index, instance = base
    field = _field(gff, struct_index, 6000)
    if field is None or field.flags & 0xE000:
        raise ValueError(f"node {label}: no inline name field")
    offset = writer.alloc_ecstring(new_name)
    struct.pack_into("<I", writer.data_block, instance + field.data_index, offset)


def _patch_node_xf(gff: Any, writer: Any, base: Any, node: Any, local: Any) -> None:
    struct_index, instance = base
    entries = _children(gff, struct_index, instance)
    label = node.name or "?"
    for kind, field_label, values, keep_w in (
        ("trsl", 6047, local[0], True),
        ("rota", 6048, local[1], False),
    ):
        fourcc = int.from_bytes(kind.encode("ascii"), "little")
        entry = next(
            (
                e
                for e in entries
                if e.get("value") is not None
                and gff.struct_defs[e["struct_index"]].type_fourcc == fourcc
            ),
            None,
        )
        if entry is None:
            raise ValueError(f"node {label}: no {kind} struct to patch")
        field = _field(gff, entry["struct_index"], field_label)
        if field is None or field.flags & 0xE000 or field.type_id not in (12, 13):
            raise ValueError(f"node {label}: no inline {field_label} field")
        pack = [float(v) for v in values]
        if keep_w:
            source = node.values.get(field_label) or (0.0, 0.0, 0.0, 1.0)
            pack.append(float(source[3]))
        struct.pack_into("<4f", writer.data_block, entry["offset"] + field.data_index, *pack)

    # patch scale if enabled and scale is present in the source
    if node_scale_enabled() and 6278 in node.values:
        fourcc = int.from_bytes(b"scal", "little")
        entry = next(
            (
                e
                for e in entries
                if e.get("value") is not None
                and gff.struct_defs[e["struct_index"]].type_fourcc == fourcc
            ),
            None,
        )
        if entry is not None:
            field = _field(gff, entry["struct_index"], 6278)
            if field is not None and field.flags == 0 and field.type_id == 12:
                # create scale pack from local[2] (scale)
                scale = local[2]
                pack = [float(scale[0]), float(scale[1]), float(scale[2]), 1.0]
                struct.pack_into(
                    "<4f", writer.data_block, entry["offset"] + field.data_index, *pack
                )


def _inverse_compose(parent: Any, world: Any) -> tuple:
    # exact inverse of geometry.compose: local such that compose(parent, local) == world
    (ploc, prot, pscale), (wloc, wrot, wscale) = parent, world
    conj = (-prot[0], -prot[1], -prot[2], prot[3])
    delta = (wloc[0] - ploc[0], wloc[1] - ploc[1], wloc[2] - ploc[2])
    return (
        quat_rotate(conj, delta),
        quat_mul(conj, wrot),
        (wscale[0] / pscale[0], wscale[1] / pscale[1], wscale[2] / pscale[2]),
    )


def _mat_state(matrix: Any) -> tuple:
    # blender matrix -> (xyz, xyzw quat) in geometry.py convention
    t, q = matrix.translation, matrix.to_quaternion()
    # extract scale if available
    if hasattr(matrix, "scale"):
        s = matrix.scale
        return (
            (float(t[0]), float(t[1]), float(t[2])),
            (q.x, q.y, q.z, q.w),
            (float(s[0]), float(s[1]), float(s[2])),
        )
    return (float(t[0]), float(t[1]), float(t[2])), (q.x, q.y, q.z, q.w), (1.0, 1.0, 1.0)


def _live_world(live: Any, snap: Any, base: Any) -> tuple | None:
    # edited world (loc, xyzw quat, scale), or None when the rest matrix is untouched
    live_loc, live_q, live_s = _mat_state(live)
    snap_loc, snap_q, snap_s = _mat_state(snap)
    if not (
        _drift(live_loc, snap_loc, 1e-4)
        or _drift(live_q, snap_q, 1e-4)
        or _drift(live_s, snap_s, 1e-4)
    ):
        return None
    conj = (-snap_q[0], -snap_q[1], -snap_q[2], snap_q[3])
    return live_loc, quat_mul(quat_mul(live_q, conj), base[1]), live_s


_DIRTY["mmh"] = _mmh_bytes
