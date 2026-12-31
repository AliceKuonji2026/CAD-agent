"""Parametric mechanism motion engine (rigid-body Placement & mesh-keyframe fallback)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from .cadlib import ops
from .compiler import compile_plan
from .config import console_python_executable
from .glb import build_highlighted_glb
from .sandbox import execute
from .sca_workspace import _expand_overrides_for_notebook
from .schemas import ModelPlan

_EXPLICIT_DRIVE_ANGLE = (
    "crank_angle",
    "drive_angle",
    "pedal_angle",
    "wheel_angle",
    "gear_angle",
    "joint_angle",
    "theta",
    "phase",
    "spin",
    "steer",
)

_BROAD_ANGLE_KEYWORDS = (
    "angle",
    "rot",
    "tilt",
    "swing",
)

_EXPLICIT_DRIVE_LINEAR = (
    "stroke",
    "piston",
    "travel",
)

_BROAD_LINEAR_KEYWORDS = (
    "slide",
    "lift",
    "open",
)


def _sub_env() -> dict[str, str]:
    env = {
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
        "PYTHONPATH": str(Path(__file__).resolve().parent.parent),
    }
    for key in ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "USERPROFILE", "HOME"):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


_STATIC_ANGLE_EXCLUDES = (
    "head_angle",
    "seat_angle",
    "rake_angle",
    "chamfer_angle",
    "draft_angle",
    "taper_angle",
    "bevel_angle",
    "cone_angle",
)


def detect_motion_candidates(
    params: dict[str, Any] | None,
    *,
    part_count: int = 0,
) -> list[dict[str, Any]]:
    """Return ordered list of kinematic motion drivers (empty for static models)."""
    if not isinstance(params, dict) or not params:
        return []
    explicit_angles: list[dict[str, Any]] = []
    broad_angles: list[dict[str, Any]] = []
    explicit_linears: list[dict[str, Any]] = []
    broad_linears: list[dict[str, Any]] = []

    for key, raw_val in params.items():
        try:
            val = float(raw_val)
        except (TypeError, ValueError):
            continue
        k_low = str(key).lower()
        if any(ex in k_low for ex in _STATIC_ANGLE_EXCLUDES):
            continue
        tokens = set(re.split(r"[^a-z0-9]+", k_low))
        is_exp_angle = any(
            (tok in k_low if "_" in tok or tok in {"theta", "phase"} else tok in tokens)
            for tok in _EXPLICIT_DRIVE_ANGLE
        )
        is_broad_angle = part_count >= 2 and any(tok in tokens or tok in {"rotate", "rotation"} and tok in tokens for tok in (*_BROAD_ANGLE_KEYWORDS, "rotate", "rotation"))
        is_exp_linear = any(tok in tokens for tok in _EXPLICIT_DRIVE_LINEAR)
        is_broad_linear = part_count >= 2 and any(tok in tokens for tok in _BROAD_LINEAR_KEYWORDS)
        if is_exp_angle or is_broad_angle:
            entry = {
                "param": str(key),
                "kind": "angle",
                "unit": "deg",
                "current": val,
                "default_start": 0.0,
                "default_end": 360.0,
                "loop": True,
            }
            (explicit_angles if is_exp_angle else broad_angles).append(entry)
        elif is_exp_linear or is_broad_linear:
            lo = 0.0 if val >= 0 else round(val * 1.5, 2)
            hi = round(max(val * 1.5, val + 20.0), 2)
            entry = {
                "param": str(key),
                "kind": "linear",
                "unit": "mm",
                "current": val,
                "default_start": lo,
                "default_end": hi,
                "loop": False,
            }
            (explicit_linears if is_exp_linear else broad_linears).append(entry)
    return explicit_angles + explicit_linears + broad_angles + broad_linears


def _placement_to_matrix4(pl: Any) -> list[list[float]]:
    """Convert SimpleCADAPI Placement(origin, x_axis, y_axis, z_axis) to 4x4 row-major."""
    ox, oy, oz = (float(v) for v in pl.origin)
    xx, xy, xz = (float(v) for v in pl.x_axis)
    yx, yy, yz = (float(v) for v in pl.y_axis)
    zx, zy, zz = (float(v) for v in pl.z_axis)
    return [
        [xx, yx, zx, ox],
        [xy, yy, zy, oy],
        [xz, yz, zz, oz],
        [0.0, 0.0, 0.0, 1.0],
    ]


def _delta_matrix_col_major(t0: list[list[float]], tk: list[list[float]]) -> list[float]:
    """Compute column-major 4x4 delta transform ``Delta = T_k @ inv(T_0)`` for Three.js."""
    r0 = [[t0[r][c] for c in range(3)] for r in range(3)]
    o0 = [t0[0][3], t0[1][3], t0[2][3]]
    rk = [[tk[r][c] for c in range(3)] for r in range(3)]
    ok = [tk[0][3], tk[1][3], tk[2][3]]

    rd = [
        [sum(rk[i][m] * r0[j][m] for m in range(3)) for j in range(3)]
        for i in range(3)
    ]
    td = [
        ok[i] - sum(rd[i][j] * o0[j] for j in range(3))
        for i in range(3)
    ]
    return [
        round(rd[0][0], 6), round(rd[1][0], 6), round(rd[2][0], 6), 0.0,
        round(rd[0][1], 6), round(rd[1][1], 6), round(rd[2][1], 6), 0.0,
        round(rd[0][2], 6), round(rd[1][2], 6), round(rd[2][2], 6), 0.0,
        round(td[0], 6),    round(td[1], 6),    round(td[2], 6),    1.0,
    ]


def _rot_delta_col_major(t0: list[list[float]], tk: list[list[float]]) -> list[float]:
    """Compute pure column-major 4x4 rotation delta ``R_k @ R_0^T`` (zero translation)."""
    r0 = [[t0[r][c] for c in range(3)] for r in range(3)]
    rk = [[tk[r][c] for c in range(3)] for r in range(3)]
    rd = [
        [sum(rk[i][m] * r0[j][m] for m in range(3)) for j in range(3)]
        for i in range(3)
    ]
    return [
        round(rd[0][0], 6), round(rd[1][0], 6), round(rd[2][0], 6), 0.0,
        round(rd[0][1], 6), round(rd[1][1], 6), round(rd[2][1], 6), 0.0,
        round(rd[0][2], 6), round(rd[1][2], 6), round(rd[2][2], 6), 0.0,
        0.0,                0.0,                0.0,                1.0,
    ]


def _sample_values(start: float, end: float, steps: int, loop: bool) -> list[float]:
    if steps <= 1:
        return [float(start)]
    if loop:
        span = float(end) - float(start)
        return [round(float(start) + span * i / steps, 6) for i in range(steps)]
    span = float(end) - float(start)
    return [round(float(start) + span * i / (steps - 1), 6) for i in range(steps)]


_RIGID_PROBE_RUNNER = r"""
import json, math, sys
from pathlib import Path
import simplecadapi as scad
from simplecadapi.runtime import run_notebook
from simplecadapi.inspect.brep import inspect_shape_rbrepinspection
from cadagent.cadlib.ops import _compose_placements

# Memoize scad.use() inside this warm process so static sub-parts aren't rebuilt per frame
_orig_use = scad.use
_use_cache = {}
def _cached_use(path, **kwargs):
    key = (str(path), tuple(sorted((k, repr(v)) for k, v in kwargs.items())))
    if key not in _use_cache:
        _use_cache[key] = _orig_use(path, **kwargs)
    return _use_cache[key]
scad.use = _cached_use

ws = Path(sys.argv[1]).resolve()
entry = ws / sys.argv[2]
base_overrides = json.loads(sys.argv[3])
param = sys.argv[4]
values = json.loads(sys.argv[5])
probe_values = json.loads(sys.argv[6])
end_check_val = json.loads(sys.argv[7]) if len(sys.argv) > 7 else None

def flatten_placements(shape, prefix="", parent_pl=None, with_bbox=False, _bb_cache=None):
    if _bb_cache is None:
        _bb_cache = {}
    out = {}
    bboxes = {}
    if isinstance(shape, scad.Assembly):
        if parent_pl is None:
            parent_pl = scad.identity_placement_rplacement()
        for comp in getattr(shape, "components", []):
            cid = f"{prefix}{comp.component_id}"
            pl = _compose_placements(parent_pl, comp.placement)
            if isinstance(comp.item, scad.Assembly):
                sub_out, sub_bb = flatten_placements(comp.item, prefix=f"{cid}.", parent_pl=pl, with_bbox=with_bbox, _bb_cache=_bb_cache)
                out.update(sub_out)
                bboxes.update(sub_bb)
            elif isinstance(comp.item, scad.Part):
                out[cid] = {
                    "origin": [float(v) for v in pl.origin],
                    "x_axis": [float(v) for v in pl.x_axis],
                    "y_axis": [float(v) for v in pl.y_axis],
                    "z_axis": [float(v) for v in pl.z_axis],
                }
                if with_bbox:
                    try:
                        sol = getattr(comp.item.body, "solid", comp.item.body)
                        key_s = id(comp.item)
                        if key_s not in _bb_cache:
                            insp = inspect_shape_rbrepinspection(sol.wrapped)
                            _bb_cache[key_s] = [float(v) for v in insp.bounding_box]
                        bboxes[cid] = _bb_cache[key_s]
                    except Exception:
                        pass
    return out, bboxes

def to_m4(p):
    ox, oy, oz = p["origin"]
    xx, xy, xz = p["x_axis"]
    yx, yy, yz = p["y_axis"]
    zx, zy, zz = p["z_axis"]
    return [[xx, yx, zx, ox], [xy, yy, zy, oy], [xz, yz, zz, oz], [0.0, 0.0, 0.0, 1.0]]

def _max_mat_diff(m_a, m_b):
    d = 0.0
    for cid, ma in m_a.items():
        mb = m_b.get(cid)
        if not mb:
            continue
        for r in range(4):
            for c in range(4):
                d = max(d, abs(ma[r][c] - mb[r][c]))
    return d

def _max_bbox_diff(bb_a, bb_b):
    d = 0.0
    for cid, ba in bb_a.items():
        bb = bb_b.get(cid)
        if not bb or len(ba) != 6 or len(bb) != 6:
            continue
        for i in range(6):
            d = max(d, abs(ba[i] - bb[i]))
    return d

def _vsub(a, b):
    return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]

def _vadd(a, b):
    return [a[0] + b[0], a[1] + b[1], a[2] + b[2]]

def _vdot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]

def _vcross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]

def _vnorm(a):
    return math.sqrt(_vdot(a, a))

def _rot_aa(axis, angle):
    ux, uy, uz = axis
    c, s = math.cos(angle), math.sin(angle)
    t = 1.0 - c
    return [
        [c + ux * ux * t, ux * uy * t - uz * s, ux * uz * t + uy * s],
        [uy * ux * t + uz * s, c + uy * uy * t, uy * uz * t - ux * s],
        [uz * ux * t - uy * s, uz * uy * t + ux * s, c + uz * uz * t],
    ]

def _rot_vec(R, v):
    return [R[0][0] * v[0] + R[0][1] * v[1] + R[0][2] * v[2],
            R[1][0] * v[0] + R[1][1] * v[1] + R[1][2] * v[2],
            R[2][0] * v[0] + R[2][1] * v[1] + R[2][2] * v[2]]

def _rmul(A, B):
    return [[sum(A[i][k] * B[k][j] for k in range(3)) for j in range(3)] for i in range(3)]

def _rmulT(A, B):
    return [[sum(A[i][k] * B[j][k] for k in range(3)) for j in range(3)] for i in range(3)]

def _axis_angle(R):
    tr = R[0][0] + R[1][1] + R[2][2]
    cos_t = max(-1.0, min(1.0, 0.5 * (tr - 1.0)))
    th = math.acos(cos_t)
    if th < 1e-6:
        return [0.0, 0.0, 1.0], 0.0
    vx = R[2][1] - R[1][2]
    vy = R[0][2] - R[2][0]
    vz = R[1][0] - R[0][1]
    n = _vnorm([vx, vy, vz])
    if n < 1e-7:
        return [0.0, 0.0, 1.0], 0.0
    return [vx / n, vy / n, vz / n], th

def _mat3_to_quat(R):
    tr = R[0][0] + R[1][1] + R[2][2]
    if tr > 0.0:
        s = math.sqrt(tr + 1.0) * 2.0
        qw = 0.25 * s
        qx = (R[2][1] - R[1][2]) / s
        qy = (R[0][2] - R[2][0]) / s
        qz = (R[1][0] - R[0][1]) / s
    elif R[0][0] > R[1][1] and R[0][0] > R[2][2]:
        s = math.sqrt(max(1e-12, 1.0 + R[0][0] - R[1][1] - R[2][2])) * 2.0
        qw = (R[2][1] - R[1][2]) / s
        qx = 0.25 * s
        qy = (R[0][1] + R[1][0]) / s
        qz = (R[0][2] + R[2][0]) / s
    elif R[1][1] > R[2][2]:
        s = math.sqrt(max(1e-12, 1.0 + R[1][1] - R[0][0] - R[2][2])) * 2.0
        qw = (R[0][2] - R[2][0]) / s
        qx = (R[0][1] + R[1][0]) / s
        qy = 0.25 * s
        qz = (R[1][2] + R[2][1]) / s
    else:
        s = math.sqrt(max(1e-12, 1.0 + R[2][2] - R[0][0] - R[1][1])) * 2.0
        qw = (R[1][0] - R[0][1]) / s
        qx = (R[0][2] + R[2][0]) / s
        qy = (R[1][2] + R[2][1]) / s
        qz = 0.25 * s
    n = math.sqrt(qx * qx + qy * qy + qz * qz + qw * qw) or 1.0
    return [qx / n, qy / n, qz / n, qw / n]

def _quat_slerp(qa, qb, t):
    ax, ay, az, aw = qa
    bx, by, bz, bw = qb
    dot = ax * bx + ay * by + az * bz + aw * bw
    if dot < 0.0:
        dot = -dot
        bx, by, bz, bw = -bx, -by, -bz, -bw
    if dot > 0.9995:
        out = [ax + (bx - ax) * t, ay + (by - ay) * t, az + (bz - az) * t, aw + (bw - aw) * t]
    else:
        th0 = math.acos(max(-1.0, min(1.0, dot)))
        th = th0 * t
        s0 = math.cos(th) - dot * math.sin(th) / math.sin(th0)
        s1 = math.sin(th) / math.sin(th0)
        out = [s0 * ax + s1 * bx, s0 * ay + s1 * by, s0 * az + s1 * bz, s0 * aw + s1 * bw]
    n = math.sqrt(sum(c * c for c in out)) or 1.0
    return [c / n for c in out]

def _catmull_rom_vec3(p0, p1, p2, p3, t):
    t2 = t * t
    t3 = t2 * t
    return [
        0.5 * ((2.0 * p1[k]) + (-p0[k] + p2[k]) * t + (2.0 * p0[k] - 5.0 * p1[k] + 4.0 * p2[k] - p3[k]) * t2 + (-p0[k] + 3.0 * p1[k] - 3.0 * p2[k] + p3[k]) * t3)
        for k in range(3)
    ]

def _classify_tracks(moving_cids, analytic, probe_mats, probe_values):
    import re
    if len(probe_mats) < 5:
        return {}
    dq = float(probe_values[1]) - float(probe_values[0])
    if abs(dq) < 1e-9:
        return {}
    remaining = [cid for cid in sorted(moving_cids) if cid not in analytic]
    groups = {}
    for cid in remaining:
        m = re.match(r"^(.+?)[_.-](\d+)$", cid)
        if m:
            groups.setdefault(m.group(1), []).append((int(m.group(2)), cid))

    def _project_u(pt, O, n):
        best_d2 = float("inf")
        best_u = 0.0
        for j in range(n):
            a = O[j]
            b = O[(j + 1) % n]
            ab = _vsub(b, a)
            ab2 = _vdot(ab, ab)
            t = max(0.0, min(1.0, _vdot(_vsub(pt, a), ab) / ab2)) if ab2 > 1e-9 else 0.0
            proj = [a[c] + ab[c] * t for c in range(3)]
            d2 = sum((pt[c] - proj[c]) ** 2 for c in range(3))
            if d2 < best_d2:
                best_d2 = d2
                best_u = j + t
        return best_u

    tracks = {}
    mats0 = probe_mats[0]
    mats1 = probe_mats[1]
    for prefix, items in groups.items():
        items.sort(key=lambda pair: (pair[0], pair[1]))
        n = len(items)
        if n < 6:
            continue
        cids = [cid for _, cid in items]
        if any(cid not in mats0 or cid not in mats1 for cid in cids):
            continue
        O = [[mats0[cid][0][3], mats0[cid][1][3], mats0[cid][2][3]] for cid in cids]
        Q = [_mat3_to_quat([[mats0[cid][r][c] for c in range(3)] for r in range(3)]) for cid in cids]
        dists = [_vnorm(_vsub(O[(i + 1) % n], O[i])) for i in range(n)]
        pitch = sorted(dists)[n // 2]
        if pitch < 1e-3 or max(dists) > 2.4 * pitch or min(dists) < 0.35 * pitch:
            continue
        # Multi-link median rate from probe 1
        sample_init = sorted(set((i * n) // min(n, 12) for i in range(min(n, 12))))
        du_samples = []
        for idx in sample_init:
            p1 = [mats1[cids[idx]][0][3], mats1[cids[idx]][1][3], mats1[cids[idx]][2][3]]
            u1 = _project_u(p1, O, n)
            du = (u1 - idx) % n
            if du > 0.5 * n:
                du -= n
            du_samples.append(du)
        du_samples.sort()
        rate = du_samples[len(du_samples) // 2] / dq
        if abs(rate) < 1e-6:
            continue
        # Refine rate against widest probe to eliminate curved chord bias
        dk_wide = float(probe_values[-1]) - float(probe_values[0])
        if abs(dk_wide) > abs(dq):
            mats_w = probe_mats[-1]
            err_u_list = []
            for idx in sample_init:
                pw = [mats_w[cids[idx]][0][3], mats_w[cids[idx]][1][3], mats_w[cids[idx]][2][3]]
                u_act = _project_u(pw, O, n)
                u_pred = (idx + rate * dk_wide) % n
                eu = (u_act - u_pred) % n
                if eu > 0.5 * n:
                    eu -= n
                err_u_list.append(eu)
            err_u_list.sort()
            rate += err_u_list[len(err_u_list) // 2] / dk_wide
        # Global multi-probe validation across evenly spaced sample links
        sample_idxs = sorted(set((i * n) // min(n, 16) for i in range(min(n, 16))))
        pos_tol = max(0.75, 0.16 * pitch)
        rot_tol = 0.20
        ok_track = True
        for k in range(1, len(probe_mats)):
            mk = probe_mats[k]
            q_val = float(probe_values[k])
            dk = q_val - float(probe_values[0])
            for idx in sample_idxs:
                cid_s = cids[idx]
                act_m = mk.get(cid_s)
                if not act_m:
                    ok_track = False
                    break
                u = (idx + rate * dk) % n
                i0 = int(math.floor(u)) % n
                frac = u - math.floor(u)
                ip = (i0 - 1) % n
                i1 = (i0 + 1) % n
                i2 = (i0 + 2) % n
                pred_o = _catmull_rom_vec3(O[ip], O[i0], O[i1], O[i2], frac)
                act_o = [act_m[0][3], act_m[1][3], act_m[2][3]]
                if _vnorm(_vsub(pred_o, act_o)) > pos_tol:
                    ok_track = False
                    break
                pred_q = _quat_slerp(Q[i0], Q[i1], frac)
                act_q = _mat3_to_quat([[act_m[r][c] for c in range(3)] for r in range(3)])
                dot_q = min(1.0, abs(sum(pred_q[c] * act_q[c] for c in range(4))))
                if 2.0 * math.acos(dot_q) > rot_tol:
                    ok_track = False
                    break
            if not ok_track:
                break
        if not ok_track:
            continue
        tracks[prefix] = {
            "count": n,
            "origins": [[round(v, 5) for v in pt] for pt in O],
            "quats": [[round(v, 7) for v in qt] for qt in Q],
        }
        for k, cid in enumerate(cids):
            analytic[cid] = {
                "type": "track",
                "track_id": prefix,
                "index": k,
                "rate": rate,
                "q0": float(probe_values[0]),
            }
    return tracks

def _classify_part(mats, p_vals):
    q0 = float(p_vals[0])
    dq = float(p_vals[1]) - q0
    if abs(dq) < 1e-9 or len(mats) < 5:
        return None
    origs = [[m[0][3], m[1][3], m[2][3]] for m in mats]
    rots = [[[m[r][c] for c in range(3)] for r in range(3)] for m in mats]
    o0 = origs[0]
    step_rots = [_axis_angle(_rmulT(rots[k + 1], rots[k])) for k in range(2)]

    def _rot_is_steady():
        ax0, th0 = step_rots[0]
        if max(s[1] for s in step_rots) < 1e-5:
            return [0.0, 0.0, 1.0], 0.0, True
        for ax, th in step_rots[1:]:
            if abs(th - th0) > 5e-4 or _vdot(ax0, ax) < 0.99995:
                return [0.0, 0.0, 1.0], 0.0, False
        return ax0, th0 / dq, True

    ax_self, rate_self, ok_rot = _rot_is_steady()
    max_o_disp_local = max(_vnorm(_vsub(o, o0)) for o in origs[1:3])
    desc = None
    if max_o_disp_local < 1e-3:
        if abs(rate_self) < 1e-7 or not ok_rot:
            return None
        desc = {
            "type": "spin",
            "pivot": [round(v, 6) for v in o0],
            "axis": [round(v, 8) for v in ax_self],
            "rate": rate_self,
            "q0": q0,
        }
    else:
        if not ok_rot:
            return None
        u0 = _vsub(origs[1], o0)
        u1 = _vsub(origs[2], o0)
        m = _vcross(u0, u1)
        m2 = _vdot(m, m)
        if m2 < 1e-8:
            return None
        u0_2 = _vdot(u0, u0)
        u1_2 = _vdot(u1, u1)
        m_x_u0 = _vcross(m, u0)
        u1_x_m = _vcross(u1, m)
        rel_c = [
            (u1_2 * m_x_u0[i] + u0_2 * u1_x_m[i]) / (2.0 * m2)
            for i in range(3)
        ]
        center = _vadd(o0, rel_c)
        mn = math.sqrt(m2)
        n_ax = [m[0] / mn, m[1] / mn, m[2] / mn]
        r0 = _vsub(o0, center)
        r1 = _vsub(origs[1], center)
        r_len = _vnorm(r0)
        if r_len < 1e-3:
            return None
        phi = math.atan2(_vdot(_vcross(r0, r1), n_ax), _vdot(r0, r1))
        orbit_rate = phi / dq
        desc = {
            "type": "orbit",
            "center": [round(v, 6) for v in center],
            "axis": [round(v, 8) for v in n_ax],
            "r0": [round(v, 6) for v in r0],
            "orbit_rate": orbit_rate,
            "base_origin": [round(v, 6) for v in o0],
            "self_axis": [round(v, 8) for v in ax_self],
            "self_rate": rate_self,
            "q0": q0,
        }

    # Global multi-point verification against wide-span probes (k=3: +span/4, k=4: +span/2)
    rot_tol = 1e-3 if desc["type"] == "spin" else 2e-3
    pos_tol = 1e-3 if desc["type"] == "spin" else 2e-2
    for k in (2, 3, 4):
        pred = _synth_m4(mats[0], desc, p_vals[k])
        act = mats[k]
        r_diff = max(abs(pred[r][c] - act[r][c]) for r in range(3) for c in range(3))
        p_diff = _vnorm([pred[r][3] - act[r][3] for r in range(3)])
        if r_diff > rot_tol or p_diff > pos_tol:
            return None
    return desc

def _synth_m4(base_m, desc, q):
    r0 = [[base_m[r][c] for c in range(3)] for r in range(3)]
    dq = float(q) - float(desc["q0"])
    if desc["type"] == "spin":
        Rd = _rot_aa(desc["axis"], float(desc["rate"]) * dq)
        ok = desc["pivot"]
    else:
        Rd = _rot_aa(desc["self_axis"], float(desc["self_rate"]) * dq) if abs(float(desc["self_rate"])) > 1e-9 else [[1.0,0.0,0.0],[0.0,1.0,0.0],[0.0,0.0,1.0]]
        Ro = _rot_aa(desc["axis"], float(desc["orbit_rate"]) * dq)
        ok = _vadd(desc["center"], _rot_vec(Ro, desc["r0"]))
    rk = _rmul(Rd, r0)
    return [
        [rk[0][0], rk[0][1], rk[0][2], ok[0]],
        [rk[1][0], rk[1][1], rk[1][2], ok[1]],
        [rk[2][0], rk[2][1], rk[2][2], ok[2]],
        [0.0, 0.0, 0.0, 1.0],
    ]

base_res = run_notebook(entry, overrides=base_overrides or None, cache=False)
base_raw, base_bboxes = flatten_placements(base_res.product, with_bbox=True)
base_mats = {cid: to_m4(p) for cid, p in base_raw.items()}
base_origins = {cid: [round(float(v), 6) for v in p["origin"]] for cid, p in base_raw.items()}

# Run 4 probe steps (step 0 is already base_mats at probe_values[0])
probe_mats = [base_mats]
for idx_p, pv in enumerate(probe_values[1:], start=1):
    ov_p = dict(base_overrides)
    ov_p[param] = float(pv)
    try:
        pres = run_notebook(entry, overrides=ov_p, cache=False)
        praw, p_bboxes = flatten_placements(pres.product, with_bbox=(idx_p == 1))
        pmats = {cid: to_m4(p) for cid, p in praw.items()}
        if idx_p == 1 and (_max_mat_diff(base_mats, pmats) <= 1e-4 or _max_bbox_diff(base_bboxes, p_bboxes) > 1e-2):
            print(json.dumps({"base_mats": base_mats, "frames": [], "non_rigid": True}, ensure_ascii=False))
            sys.exit(0)
        probe_mats.append(pmats)
    except Exception:
        break

moving_cids = set()
for cid, m0 in base_mats.items():
    for pm in probe_mats[1:]:
        mk = pm.get(cid)
        if mk and any(abs(m0[r][c] - mk[r][c]) > 1e-4 for r in range(4) for c in range(4)):
            moving_cids.add(cid)
            break

analytic = {}
tracks = {}
if len(probe_mats) == len(probe_values) and len(probe_mats) >= 5:
    tracks = _classify_tracks(moving_cids, analytic, probe_mats, probe_values)
    for cid in sorted(moving_cids):
        if cid in analytic:
            continue
        seq_m = [pm.get(cid) for pm in probe_mats]
        if all(seq_m):
            desc = _classify_part(seq_m, probe_values)
            if desc is not None:
                analytic[cid] = desc

analytic_all = bool(moving_cids) and all(cid in analytic for cid in moving_cids)

frames = []
loop_closed = True
if analytic_all:
    sample_vals = values
    if len(base_mats) > 25 and len(values) > 12:
        sample_vals = [values[(i * len(values)) // 12] for i in range(12)]
    for v in sample_vals:
        fv = float(v)
        cur_mats = {}
        dq_v = fv - float(probe_values[0])
        for cid in base_mats:
            desc = analytic.get(cid)
            if desc is None:
                cur_mats[cid] = base_mats[cid]
            elif desc.get("type") == "track":
                tr = tracks[desc["track_id"]]
                n_tr = tr["count"]
                u = (desc["index"] + desc["rate"] * dq_v) % n_tr
                i0 = int(math.floor(u)) % n_tr
                frac = u - math.floor(u)
                O_tr = tr["origins"]
                Q_tr = tr["quats"]
                ip, i1, i2 = (i0 - 1) % n_tr, (i0 + 1) % n_tr, (i0 + 2) % n_tr
                co = _catmull_rom_vec3(O_tr[ip], O_tr[i0], O_tr[i1], O_tr[i2], frac)
                qt = _quat_slerp(Q_tr[i0], Q_tr[i1], frac)
                qx, qy, qz, qw = qt
                cur_mats[cid] = [
                    [1.0 - 2.0 * (qy * qy + qz * qz), 2.0 * (qx * qy - qw * qz), 2.0 * (qx * qz + qw * qy), co[0]],
                    [2.0 * (qx * qy + qw * qz), 1.0 - 2.0 * (qx * qx + qz * qz), 2.0 * (qy * qz - qw * qx), co[1]],
                    [2.0 * (qx * qz - qw * qy), 2.0 * (qy * qz + qw * qx), 1.0 - 2.0 * (qx * qx + qy * qy), co[2]],
                    [0.0, 0.0, 0.0, 1.0],
                ]
            else:
                cur_mats[cid] = _synth_m4(base_mats[cid], desc, fv)
        frames.append({"value": fv, "ok": True, "mats": cur_mats})
else:
    probe_cache = {round(float(probe_values[i]), 6): {"value": float(probe_values[i]), "ok": True, "mats": probe_mats[i]} for i in range(len(probe_mats))}
    for v in values:
        fv = float(v)
        key_v = round(fv, 6)
        if key_v in probe_cache:
            frames.append(probe_cache[key_v])
            continue
        ov = dict(base_overrides)
        ov[param] = fv
        try:
            res = run_notebook(entry, overrides=ov, cache=False)
            cur_raw, _ = flatten_placements(res.product, with_bbox=False)
            cur_mats = {cid: to_m4(p) for cid, p in cur_raw.items()}
            frames.append({"value": fv, "ok": True, "mats": cur_mats})
        except Exception as exc:
            frames.append({"value": fv, "ok": False, "error": str(exc)})
    if end_check_val is not None and frames and frames[0].get("ok"):
        try:
            ev = float(end_check_val)
            ek = round(ev, 6)
            if ek in probe_cache:
                end_mats = probe_cache[ek]["mats"]
            else:
                ov_e = dict(base_overrides)
                ov_e[param] = ev
                eres = run_notebook(entry, overrides=ov_e, cache=False)
                eraw, _ = flatten_placements(eres.product, with_bbox=False)
                end_mats = {cid: to_m4(p) for cid, p in eraw.items()}
            if _max_mat_diff(frames[0]["mats"], end_mats) > 2e-2:
                loop_closed = False
                frames.append({"value": ev, "ok": True, "mats": end_mats})
        except Exception:
            pass

print(json.dumps({
    "base_mats": base_mats,
    "base_origins": base_origins,
    "q_baked": float(probe_values[0]),
    "analytic": analytic,
    "tracks": tracks,
    "analytic_all": analytic_all,
    "loop_closed": loop_closed,
    "frames": frames,
}, ensure_ascii=False))
"""


_MESH_NOTEBOOK_RUNNER = r"""
import json, sys, tempfile
from pathlib import Path
from simplecadapi.runtime import run_notebook
from cadagent.cadlib.ops import _normalize_export_target
from cadagent.glb import build_highlighted_glb
from simplecadapi.kernel.ocp_export import export_stl_shape

ws = Path(sys.argv[1]).resolve()
entry = ws / sys.argv[2]
base_overrides = json.loads(sys.argv[3])
param = sys.argv[4]
values = json.loads(sys.argv[5])
out_dir = Path(sys.argv[6]).resolve()
out_dir.mkdir(parents=True, exist_ok=True)

results = []
with tempfile.TemporaryDirectory() as tmp:
    tmp_dir = Path(tmp)
    for idx, v in enumerate(values):
        ov = dict(base_overrides)
        ov[param] = float(v)
        try:
            res = run_notebook(entry, overrides=ov)
            _, entries, _, _ = _normalize_export_target(res.product)
            part_stls = []
            for j, e in enumerate(entries):
                stl_p = tmp_dir / f"f{idx}_p{j}.stl"
                export_stl_shape(e["solid"].wrapped, str(stl_p))
                part_stls.append((e["id"], stl_p, e.get("color")))
            glb_name = f"frame_{idx:02d}.glb"
            built = build_highlighted_glb(part_stls, "", out_dir / glb_name)
            if built is not None and built.exists():
                results.append({"value": float(v), "file": glb_name, "ok": True})
        except Exception as exc:
            results.append({"value": float(v), "ok": False, "error": str(exc)})

print(json.dumps({"frames": results}, ensure_ascii=False))
"""


def _try_rigid_notebook_motion(
    workspace_dir: Path,
    entry_name: str,
    base_overrides: dict[str, Any],
    param: str,
    values: list[float],
    timeout_s: int,
    *,
    end_check_val: float | None = None,
) -> dict[str, Any] | None:
    entry_path = workspace_dir / entry_name
    exp_base = _expand_overrides_for_notebook(entry_path, base_overrides)
    if param not in exp_base and param in base_overrides:
        exp_base[param] = base_overrides[param]
    q_baked = float(base_overrides.get(param, values[0] if values else 0.0))
    span = abs(values[-1] - values[0]) if len(values) >= 2 else 10.0
    if end_check_val is not None:
        span = max(span, abs(float(end_check_val) - q_baked))
    dq = min(5.0, max(0.5, span / 12.0)) if span >= 1.0 else max(0.05, span / 6.0)
    w1 = round(q_baked + span * 0.25, 6)
    w2 = round(q_baked + span * 0.5, 6)
    if abs(w1 - (q_baked + 2.0 * dq)) < 1e-3:
        w1 = round(q_baked + 3.0 * dq, 6)
    if abs(w2 - w1) < 1e-3:
        w2 = round(w1 + dq, 6)
    probe_values = [round(q_baked, 6), round(q_baked + dq, 6), round(q_baked + 2.0 * dq, 6), w1, w2]
    try:
        sub_kwargs: dict[str, Any] = {}
        if sys.platform == "win32":
            sub_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        proc = subprocess.run(
            [
                console_python_executable(),
                "-c",
                _RIGID_PROBE_RUNNER,
                str(workspace_dir),
                entry_name,
                json.dumps(exp_base),
                param,
                json.dumps(values),
                json.dumps(probe_values),
                json.dumps(end_check_val),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(30, min(timeout_s, 120)),
            env=_sub_env(),
            **sub_kwargs,
        )
    except subprocess.TimeoutExpired:
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    try:
        payload = json.loads(proc.stdout.strip().splitlines()[-1])
    except Exception:
        return None
    base_mats: dict[str, list[list[float]]] = payload.get("base_mats") or {}
    if not base_mats:
        return None
    base_origins: dict[str, list[float]] = payload.get("base_origins") or {
        cid: [round(float(t0[0][3]), 6), round(float(t0[1][3]), 6), round(float(t0[2][3]), 6)]
        for cid, t0 in base_mats.items()
    }

    valid_frames: list[dict[str, Any]] = []
    valid_values: list[float] = []
    moving_parts: set[str] = set()
    max_delta = 0.0

    for fr in payload.get("frames") or []:
        if not fr.get("ok"):
            continue
        cur_mats = fr.get("mats") or {}
        transforms: dict[str, list[float]] = {}
        origins: dict[str, list[float]] = {}
        rotations: dict[str, list[float]] = {}
        for cid, t0 in base_mats.items():
            tk = cur_mats.get(cid)
            if not tk:
                continue
            delta = _delta_matrix_col_major(t0, tk)
            ident = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
            diff = max(abs(a - b) for a, b in zip(delta, ident))
            if diff > 1e-4:
                moving_parts.add(cid)
                max_delta = max(max_delta, diff)
            transforms[cid] = delta
            origins[cid] = [round(float(tk[0][3]), 6), round(float(tk[1][3]), 6), round(float(tk[2][3]), 6)]
            rotations[cid] = _rot_delta_col_major(t0, tk)
        if transforms:
            valid_values.append(float(fr["value"]))
            valid_frames.append(
                {
                    "value": float(fr["value"]),
                    "transforms": transforms,
                    "origins": origins,
                    "rotations": rotations,
                }
            )

    if len(valid_frames) >= 2 and max_delta > 1e-4:
        return {
            "mode": "rigid",
            "format": "rigid_v3",
            "q_baked": float(payload.get("q_baked", q_baked)),
            "base_origins": base_origins,
            "analytic": payload.get("analytic") or {},
            "tracks": payload.get("tracks") or {},
            "analytic_all": bool(payload.get("analytic_all", False)),
            "loop_closed": bool(payload.get("loop_closed", True)),
            "values": valid_values,
            "frames": valid_frames,
            "moving_parts": sorted(moving_parts),
        }
    return None


def _bake_mesh_frames_script(
    plan: ModelPlan,
    param: str,
    values: list[float],
    cache_dir: Path,
    run_dir: Path,
) -> list[dict[str, Any]]:
    frames: list[dict[str, Any]] = []
    project_root = Path(__file__).resolve().parent.parent
    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = Path(tmp)
        for idx, val in enumerate(values):
            p_copy = plan.model_copy(deep=True)
            p_copy.params[param] = float(val)
            frame_dir = tmp_root / f"f_{idx}"
            frame_dir.mkdir(parents=True, exist_ok=True)
            try:
                comp = compile_plan(p_copy, frame_dir)
                res = execute(comp.model_py, frame_dir, project_root, timeout_s=60)
                if res.returncode != 0:
                    continue
                metrics_p = frame_dir / "metrics.json"
                part_stls: list[tuple[str, Path, list[float] | None]] = []
                if metrics_p.is_file():
                    mdata = json.loads(metrics_p.read_text(encoding="utf-8"))
                    for pinfo in mdata.get("parts") or []:
                        sp = Path(str(pinfo.get("stl") or ""))
                        if sp.is_file():
                            part_stls.append((str(pinfo["id"]), sp, pinfo.get("color")))
                if not part_stls and (frame_dir / "model.stl").is_file():
                    part_stls.append(("part_1", frame_dir / "model.stl", None))
                if not part_stls:
                    continue
                glb_name = f"frame_{idx:02d}.glb"
                built = build_highlighted_glb(part_stls, "", cache_dir / glb_name)
                if built is not None and built.exists():
                    frames.append({"value": float(val), "file": glb_name, "ok": True})
            except Exception:
                continue
    return frames


def bake_motion_sequence(
    plan: ModelPlan,
    session_dir: Path,
    run_dir: Path,
    *,
    param: str,
    start: float,
    end: float,
    steps: int = 24,
    loop: bool | None = None,
    timeout_s: int = 120,
) -> dict[str, Any]:
    """Bake rigid-body Placement keyframes (or mesh GLB keyframes fallback) for a parameter sweep."""
    t0 = time.perf_counter()
    if param not in plan.params:
        raise ValueError(f"参数 {param!r} 不在当前模型参数表中。")
    steps = max(4, min(96, int(steps)))
    if loop is None:
        span = abs(float(end) - float(start))
        loop = span >= 1.0 and abs((float(end) - float(start)) % 360.0) < 1e-6

    values = _sample_values(float(start), float(end), steps, bool(loop))
    is_notebook = len(plan.features) == 1 and plan.features[0].op == "sca_notebook"
    safe_param = re.sub(r"[^a-zA-Z0-9_-]+", "_", param)
    motion_root = run_dir / "motion"
    rigid_cache = motion_root / f"rigid_v3c_{safe_param}_{float(start):g}_{float(end):g}_{steps}.json"
    if rigid_cache.is_file():
        try:
            cached_rigid = json.loads(rigid_cache.read_text(encoding="utf-8"))
            if isinstance(cached_rigid, dict) and cached_rigid.get("frames"):
                cached_rigid["cached"] = True
                cached_rigid["latency_ms"] = int((time.perf_counter() - t0) * 1000)
                return cached_rigid
        except Exception:
            pass

    mesh_steps = min(steps, 12)
    mesh_values = _sample_values(float(start), float(end), mesh_steps, bool(loop))
    rel_folder = f"{safe_param}_{float(start):g}_{float(end):g}_{mesh_steps}"
    cache_dir = motion_root / rel_folder
    manifest_path = cache_dir / "manifest.json"
    if manifest_path.is_file():
        try:
            cached = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and cached.get("frame_files"):
                cached["cached"] = True
                cached["latency_ms"] = int((time.perf_counter() - t0) * 1000)
                return cached
        except Exception:
            pass

    if is_notebook:
        from .compiler import resolve_notebook_workspace

        args = plan.features[0].args
        ws_dir = Path(resolve_notebook_workspace(args, run_dir, session_dir)).resolve()
        entry_name = str(args.get("entry") or "product.py")
        rigid = _try_rigid_notebook_motion(
            ws_dir,
            entry_name,
            dict(plan.params),
            param,
            values,
            timeout_s,
            end_check_val=float(end) if bool(loop) else None,
        )
        if rigid is not None:
            eff_loop = bool(loop) and (bool(rigid["analytic_all"]) or bool(rigid.get("loop_closed", True)))
            out_rigid = {
                "mode": "rigid",
                "format": rigid["format"],
                "param": param,
                "start": float(start),
                "end": float(end),
                "loop": eff_loop,
                "q_baked": rigid["q_baked"],
                "base_origins": rigid["base_origins"],
                "analytic": rigid["analytic"],
                "tracks": rigid.get("tracks") or {},
                "analytic_all": rigid["analytic_all"],
                "values": rigid["values"],
                "frames": rigid["frames"],
                "moving_parts": rigid["moving_parts"],
                "latency_ms": int((time.perf_counter() - t0) * 1000),
            }
            try:
                motion_root.mkdir(parents=True, exist_ok=True)
                rigid_cache.write_text(json.dumps(out_rigid, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass
            return out_rigid

    # Mesh-keyframe fallback (with disk cache)
    cache_dir.mkdir(parents=True, exist_ok=True)
    ok_frames: list[dict[str, Any]] = []
    if is_notebook:
        from .compiler import resolve_notebook_workspace

        args = plan.features[0].args
        ws_dir = Path(resolve_notebook_workspace(args, run_dir, session_dir)).resolve()
        entry_name = str(args.get("entry") or "product.py")
        exp_base = _expand_overrides_for_notebook(ws_dir / entry_name, dict(plan.params))
        if param not in exp_base:
            exp_base[param] = plan.params[param]
        sub_kwargs_m: dict[str, Any] = {}
        if sys.platform == "win32":
            sub_kwargs_m["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        proc = subprocess.run(
            [
                console_python_executable(),
                "-c",
                _MESH_NOTEBOOK_RUNNER,
                str(ws_dir),
                entry_name,
                json.dumps(exp_base),
                param,
                json.dumps(mesh_values),
                str(cache_dir),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            **sub_kwargs_m,
            timeout=max(40, min(timeout_s, 180)),
            env=_sub_env(),
        )
        if proc.returncode == 0 and proc.stdout.strip():
            payload = json.loads(proc.stdout.strip().splitlines()[-1])
            ok_frames = [f for f in (payload.get("frames") or []) if f.get("ok")]
    else:
        ok_frames = _bake_mesh_frames_script(plan, param, mesh_values, cache_dir, run_dir)

    if len(ok_frames) < 2:
        raise ValueError(f"无法为参数 {param} 生成足够的运动关键帧（成功 {len(ok_frames)} 帧）。")

    manifest = {
        "mode": "mesh",
        "param": param,
        "start": float(start),
        "end": float(end),
        "loop": bool(loop),
        "values": [float(f["value"]) for f in ok_frames],
        "frame_files": [f"{rel_folder}/{f['file']}" for f in ok_frames],
        "latency_ms": int((time.perf_counter() - t0) * 1000),
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest
