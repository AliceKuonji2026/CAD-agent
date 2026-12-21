"""Convert per-part STL meshes into a single colored/highlightable GLB (glTF 2.0)."""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path
from typing import Any

import numpy as np


def read_stl_triangles(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Read ASCII or binary STL into float32 (positions, normals) arrays."""
    data = path.read_bytes()
    if data[:5].lower() == b"solid" and b"facet normal" in data[:512]:
        text = data.decode("utf-8", errors="replace")
        normals: list[list[float]] = []
        verts: list[list[float]] = []
        cur_n = [0.0, 0.0, 1.0]
        for line in text.splitlines():
            s = line.strip()
            if s.startswith("facet normal"):
                parts = s.split()
                if len(parts) >= 5:
                    cur_n = [float(parts[2]), float(parts[3]), float(parts[4])]
            elif s.startswith("vertex"):
                parts = s.split()
                if len(parts) >= 4:
                    verts.append([float(parts[1]), float(parts[2]), float(parts[3])])
                    normals.append(cur_n)
        if not verts:
            return np.zeros((0, 3), dtype=np.float32), np.zeros((0, 3), dtype=np.float32)
        return np.array(verts, dtype=np.float32), np.array(normals, dtype=np.float32)

    if len(data) < 84:
        return np.zeros((0, 3), dtype=np.float32), np.zeros((0, 3), dtype=np.float32)
    n_tri = struct.unpack_from("<I", data, 80)[0]
    dt = np.dtype(
        [
            ("normal", "<f4", (3,)),
            ("v0", "<f4", (3,)),
            ("v1", "<f4", (3,)),
            ("v2", "<f4", (3,)),
            ("attr", "<u2"),
        ]
    )
    arr = np.frombuffer(data, dtype=dt, count=n_tri, offset=84)
    pos = np.stack([arr["v0"], arr["v1"], arr["v2"]], axis=1).reshape(-1, 3).astype(np.float32)
    nrm = np.repeat(arr["normal"], 3, axis=0).astype(np.float32)
    return pos, nrm


def _smooth_crease_normals(
    pos: np.ndarray,
    face_nrm: np.ndarray,
    crease_deg: float = 42.0,
) -> np.ndarray:
    """Compute crease-angle-aware area-weighted smooth vertex normals from flat STL triangles."""
    n_corners = len(pos)
    if n_corners < 3 or n_corners % 3 != 0:
        return face_nrm

    tris = pos.reshape(-1, 3, 3).astype(np.float64)
    cross = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    tri_areas = np.maximum(0.5 * np.linalg.norm(cross, axis=1), 1e-12)
    weights = np.repeat(tri_areas, 3)

    fn = face_nrm.astype(np.float64)
    fn_len = np.linalg.norm(fn, axis=1, keepdims=True)
    fn = np.where(fn_len > 1e-12, fn / np.maximum(fn_len, 1e-12), np.array([0.0, 0.0, 1.0]))

    q = np.round(pos.astype(np.float64) * 1e4).astype(np.int64)
    _, inv = np.unique(q, axis=0, return_inverse=True)
    order = np.argsort(inv, kind="mergesort")
    inv_s = inv[order]
    breaks = np.flatnonzero(np.diff(inv_s)) + 1
    starts = np.concatenate(([0], breaks))
    ends = np.concatenate((breaks, [n_corners]))

    cos_thresh = math.cos(math.radians(crease_deg))
    out = fn.copy()
    for s, e in zip(starts, ends):
        if e - s <= 1:
            continue
        idx = order[s:e]
        g_fn = fn[idx]
        g_w = weights[idx]
        dots = g_fn @ g_fn.T
        mask = dots >= cos_thresh
        acc = (mask * g_w[None, :]) @ g_fn
        norms = np.linalg.norm(acc, axis=1, keepdims=True)
        valid = norms[:, 0] > 1e-12
        out[idx[valid]] = acc[valid] / norms[valid]
    return out.astype(np.float32)


def build_highlighted_glb(
    part_stls: list[tuple[str, Path, list[float] | None]],
    selected_id: str,
    out_glb: Path,
    *,
    translations: dict[str, list[float]] | None = None,
) -> Path | None:
    """Combine per-part STLs into one GLB with real part colors, optional highlight, and optional node translation."""
    bin_chunks: list[bytes] = []
    buffer_views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    meshes: list[dict[str, Any]] = []
    nodes: list[dict[str, Any]] = []
    materials: list[dict[str, Any]] = [
        {
            "name": "default",
            "pbrMetallicRoughness": {
                "baseColorFactor": [0.72, 0.77, 0.85, 1.0],
                "metallicFactor": 0.18,
                "roughnessFactor": 0.35,
            },
        },
        {
            "name": "dimmed",
            "alphaMode": "BLEND",
            "pbrMetallicRoughness": {
                "baseColorFactor": [0.75, 0.78, 0.84, 0.30],
                "metallicFactor": 0.1,
                "roughnessFactor": 0.7,
            },
        },
        {
            "name": "highlight",
            "pbrMetallicRoughness": {
                "baseColorFactor": [0.15, 0.48, 0.98, 1.0],
                "metallicFactor": 0.3,
                "roughnessFactor": 0.3,
            },
        },
    ]
    byte_offset = 0

    for pid, stl_path, color in part_stls:
        if not stl_path.exists():
            continue
        pos, nrm = read_stl_triangles(stl_path)
        if len(pos) == 0:
            continue
        nrm = _smooth_crease_normals(pos, nrm)
        pos_bytes = pos.tobytes()
        nrm_bytes = nrm.tobytes()

        bv_pos = len(buffer_views)
        buffer_views.append(
            {"buffer": 0, "byteOffset": byte_offset, "byteLength": len(pos_bytes), "target": 34962}
        )
        bin_chunks.append(pos_bytes)
        byte_offset += len(pos_bytes)

        bv_nrm = len(buffer_views)
        buffer_views.append(
            {"buffer": 0, "byteOffset": byte_offset, "byteLength": len(nrm_bytes), "target": 34962}
        )
        bin_chunks.append(nrm_bytes)
        byte_offset += len(nrm_bytes)

        acc_pos = len(accessors)
        accessors.append(
            {
                "bufferView": bv_pos,
                "componentType": 5126,
                "count": len(pos),
                "type": "VEC3",
                "min": pos.min(axis=0).tolist(),
                "max": pos.max(axis=0).tolist(),
            }
        )
        acc_nrm = len(accessors)
        accessors.append(
            {"bufferView": bv_nrm, "componentType": 5126, "count": len(nrm), "type": "VEC3"}
        )

        if selected_id == "__all__":
            if color and len(color) == 3:
                mat_idx = len(materials)
                materials.append(
                    {
                        "name": f"part_{pid}",
                        "pbrMetallicRoughness": {
                            "baseColorFactor": [float(color[0]), float(color[1]), float(color[2]), 1.0],
                            "metallicFactor": 0.18,
                            "roughnessFactor": 0.35,
                        },
                    }
                )
            else:
                mat_idx = 0
        elif pid == selected_id:
            mat_idx = 2
        else:
            mat_idx = 1

        meshes.append(
            {
                "name": pid,
                "primitives": [
                    {"attributes": {"POSITION": acc_pos, "NORMAL": acc_nrm}, "material": mat_idx}
                ],
            }
        )
        node_obj: dict[str, Any] = {"mesh": len(meshes) - 1, "name": pid}
        if translations and pid in translations:
            tr = translations[pid]
            if isinstance(tr, (list, tuple)) and len(tr) == 3 and any(abs(float(v)) > 1e-6 for v in tr):
                node_obj["translation"] = [float(tr[0]), float(tr[1]), float(tr[2])]
        nodes.append(node_obj)

    if not nodes:
        return None

    bin_blob = b"".join(bin_chunks)
    while len(bin_blob) % 4 != 0:
        bin_blob += b"\x00"

    gltf = {
        "asset": {"version": "2.0", "generator": "cadagent-smooth-v2"},
        "scene": 0,
        "scenes": [{"nodes": list(range(len(nodes)))}],
        "nodes": nodes,
        "meshes": meshes,
        "materials": materials,
        "buffers": [{"byteLength": len(bin_blob)}],
        "bufferViews": buffer_views,
        "accessors": accessors,
    }
    json_bytes = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    while len(json_bytes) % 4 != 0:
        json_bytes += b" "

    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_blob)
    header = struct.pack("<III", 0x46546C67, 2, total_len)
    c0 = struct.pack("<II", len(json_bytes), 0x4E4F534A) + json_bytes
    c1 = struct.pack("<II", len(bin_blob), 0x004E4942) + bin_blob
    out_glb.parent.mkdir(parents=True, exist_ok=True)
    tmp_glb = out_glb.with_suffix(".glb.tmp")
    tmp_glb.write_bytes(header + c0 + c1)
    tmp_glb.replace(out_glb)
    return out_glb
