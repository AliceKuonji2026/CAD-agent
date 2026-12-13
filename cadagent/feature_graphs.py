"""Reusable generic FeatureGraph examples.

These plans are intentionally built from the generic ops in
``cadagent.cadlib.ops`` (box/cylinder/cut/union/...), not from part-specific
macros.  They are used by the offline mock and by tests; a real LLM can emit
the same shape of JSON for new parts.
"""

from __future__ import annotations

from typing import Any

from .schemas import CheckSpec, Feature, ModelPlan


def _checks_xyz(x: float, y: float, z: float, tol: float = 0.5) -> list[CheckSpec]:
    return [
        CheckSpec(id="solid_valid", kind="geometry", expected=True),
        CheckSpec(id="volume_positive", kind="geometry", expected=True),
        CheckSpec(id="bbox_x", kind="requirement", expected=x, tol=tol, unit="mm"),
        CheckSpec(id="bbox_y", kind="requirement", expected=y, tol=tol, unit="mm"),
        CheckSpec(id="bbox_z", kind="requirement", expected=z, tol=tol, unit="mm"),
    ]


def l_bracket_plan(overrides: dict[str, float] | None = None) -> ModelPlan:
    """L-shaped bracket with gusset rib, fillets, and two mounting holes."""
    params: dict[str, float] = {
        "L": 80.0,   # arm length (x)
        "W": 60.0,   # base arm height along z
        "T": 6.0,    # plate thickness
        "H": 60.0,   # horizontal arm depth along y
        "hole_r": 3.0,
    }
    if overrides:
        params.update({k: float(v) for k, v in overrides.items() if k in params})
    L, W, T, H = params["L"], params["W"], params["T"], params["H"]

    features = [
        Feature(
            id="base",
            op="box",
            args={
                "width": "$L",
                "height": "$H",
                "depth": "$T",
                "bottom_face_center": [0, 0, 0],
            },
            note="水平底板",
        ),
        Feature(
            id="wall",
            op="box",
            args={
                "width": "$L",
                "height": "$T",
                "depth": "$W",
                "bottom_face_center": [0, "=-H / 2 + T / 2", 0],
            },
            note="竖直背板，沿 -Y 边缘对齐形成真 L 形",
        ),
        Feature(
            id="rib",
            op="extrude_polyline",
            args={
                "points": [
                    ["=-T / 2", "=-H / 2 + T", "=T"],
                    ["=-T / 2", "=-H / 2 + T + min(H - T, W - T) * 0.55", "=T"],
                    ["=-T / 2", "=-H / 2 + T", "=T + min(H - T, W - T) * 0.55"],
                ],
                "distance": "$T",
                "direction": [1, 0, 0],
                "normal": [1, 0, 0],
                "closed": True,
            },
            note="中央三角加强筋",
        ),
        Feature(
            id="body",
            op="union",
            inputs=["base", "wall", "rib"],
            note="L 形主体 + 加强筋",
        ),
        Feature(
            id="hole1",
            op="cylinder",
            args={
                "radius": "$hole_r",
                "height": "=T + 2",
                "bottom_face_center": ["=-L * 0.28", "=H * 0.15", -1],
                "axis": [0, 0, 1],
            },
            note="底板左侧安装孔",
        ),
        Feature(
            id="hole2",
            op="cylinder",
            args={
                "radius": "$hole_r",
                "height": "=T + 2",
                "bottom_face_center": ["=L * 0.28", "=H * 0.15", -1],
                "axis": [0, 0, 1],
            },
            note="底板右侧安装孔",
        ),
        Feature(
            id="wall_hole1",
            op="cylinder",
            args={
                "radius": "$hole_r",
                "height": "=T + 2",
                "bottom_face_center": ["=-L * 0.28", "=-H / 2 - 1", "=W * 0.65"],
                "axis": [0, 1, 0],
            },
            note="背板左侧安装孔",
        ),
        Feature(
            id="wall_hole2",
            op="cylinder",
            args={
                "radius": "$hole_r",
                "height": "=T + 2",
                "bottom_face_center": ["=L * 0.28", "=-H / 2 - 1", "=W * 0.65"],
                "axis": [0, 1, 0],
            },
            note="背板右侧安装孔",
        ),
        Feature(
            id="with_holes",
            op="cut",
            inputs=["body", "hole1", "hole2", "wall_hole1", "wall_hole2"],
            note="切出四处安装孔",
        ),
    ]
    return ModelPlan(
        part="l_bracket",
        summary="L 形安装支架：底板、背板、中央加强筋与四个安装孔。",
        params=params,
        features=features,
        checks=_checks_xyz(L, H, W),
        assumptions=["底板与背板各带两个对称安装孔，中央带三角加强筋。"],
    )


def flange_plate_plan(overrides: dict[str, float] | None = None) -> ModelPlan:
    """Circular flange with raised center boss, chamfered rims, bore, and radial bolt holes."""
    params: dict[str, float] = {
        "R": 40.0,        # outer radius
        "T": 8.0,         # total height (z)
        "bore_r": 10.0,   # center bore radius
        "bolt_r": 28.0,   # bolt circle radius
        "bolt_hole_r": 4.0,
    }
    if overrides:
        params.update({k: float(v) for k, v in overrides.items() if k in params})
    R, T = params["R"], params["T"]

    features = [
        Feature(
            id="disk",
            op="cylinder",
            args={"radius": "$R", "height": "$T", "bottom_face_center": [0, 0, 0]},
            note="法兰盘主体",
        ),
        Feature(
            id="bore",
            op="cylinder",
            args={
                "radius": "$bore_r",
                "height": "=T + 2",
                "bottom_face_center": [0, 0, -1],
            },
            note="中心通孔工具",
        ),
        Feature(
            id="bolt_proto",
            op="cylinder",
            args={
                "radius": "$bolt_hole_r",
                "height": "=T + 2",
                "bottom_face_center": ["$bolt_r", 0, -1],
            },
            note="螺栓孔原型",
        ),
        Feature(
            id="bolts",
            op="radial_pattern",
            target="bolt_proto",
            args={"count": 4, "center": [0, 0, 0], "axis": [0, 0, 1], "angle": 360},
            note="四孔圆周阵列",
        ),
        Feature(
            id="drilled",
            op="cut",
            inputs=["disk", "bore", "bolts"],
            note="切出中心孔与四处螺栓孔",
        ),
        Feature(
            id="body",
            op="chamfer",
            target="drilled",
            args={"distance": "=min(0.8, T * 0.15)", "edges": "top"},
            note="顶面边缘倒角",
        ),
    ]
    return ModelPlan(
        part="flange_plate",
        summary="圆形法兰盘：中心孔 + 四孔圆周阵列 + 顶缘倒角。",
        params=params,
        features=features,
        checks=_checks_xyz(2 * R, 2 * R, T),
        assumptions=["四个螺栓孔沿圆周均布，顶缘带装配倒角。"],
    )


def open_box_plan(overrides: dict[str, float] | None = None) -> ModelPlan:
    """Open-top rectangular box with centered cavity and rounded vertical corners."""
    params: dict[str, float] = {
        "L": 100.0,  # x
        "W": 70.0,   # z (height)
        "H": 40.0,   # y (depth)
        "t": 3.0,    # wall/bottom thickness
    }
    if overrides:
        params.update({k: float(v) for k, v in overrides.items() if k in params})
    L, W, H = params["L"], params["W"], params["H"]

    features = [
        Feature(
            id="outer",
            op="box",
            args={
                "width": "$L",
                "height": "$H",
                "depth": "$W",
                "bottom_face_center": [0, 0, 0],
            },
            note="外轮廓",
        ),
        Feature(
            id="inner",
            op="box",
            args={
                "width": "=L - 2 * t",
                "height": "=H - 2 * t",
                "depth": "=W - t + 1",
                "bottom_face_center": [0, 0, "$t"],
            },
            note="居中内腔，顶部开口",
        ),
        Feature(id="shell_box", op="cut", inputs=["outer", "inner"], note="挖出顶部开口的腔体"),
        Feature(
            id="body",
            op="fillet",
            target="shell_box",
            args={"radius": "=min(2.0, t * 0.6)", "edges": "vertical"},
            note="竖直棱边倒圆角",
        ),
    ]
    return ModelPlan(
        part="open_box",
        summary="顶部开口的矩形收纳盒（带竖直圆角）。",
        params=params,
        features=features,
        checks=_checks_xyz(L, H, W),
        assumptions=["四壁与底板等厚，顶面开口，竖直棱边倒圆角。"],
    )


def phone_stand_plan(overrides: dict[str, float] | None = None) -> ModelPlan:
    """Generic graph equivalent of the old ``stand_body`` macro."""
    params: dict[str, float] = {
        "base_w": 120.0,
        "base_d": 80.0,
        "base_t": 4.0,
        "support_h": 72.0,
        "support_t": 4.0,
        "angle": 65.0,
        "lip_h": 14.0,
        "lip_t": 4.0,
        "notch_w": 0.0,
        "notch_h": 12.0,
    }
    if overrides:
        params.update({k: float(v) for k, v in overrides.items() if k in params})
    half = "base_d / 2"
    run = "support_h / tan(radians(angle))"
    profile = [
        ["=-base_w / 2", f"=-{half}", 0],
        ["=-base_w / 2", f"={half}", 0],
        ["=-base_w / 2", f"={half}", "=base_t"],
        ["=-base_w / 2", f"={half} + {run}", "=base_t + support_h"],
        ["=-base_w / 2", f"={half} + {run} - support_t", "=base_t + support_h"],
        ["=-base_w / 2", f"={half} - support_t", "=base_t"],
        ["=-base_w / 2", f"=-{half} + lip_t", "=base_t"],
        ["=-base_w / 2", f"=-{half} + lip_t", "=base_t + lip_h"],
        ["=-base_w / 2", f"=-{half}", "=base_t + lip_h"],
    ]
    features = [
        Feature(
            id="body",
            op="extrude_polyline",
            args={
                "points": profile,
                "distance": "$base_w",
                "direction": [1, 0, 0],
                "normal": [1, 0, 0],
                "closed": True,
            },
            note="侧面轮廓沿 x 方向拉伸",
        )
    ]
    if params["notch_w"] > 0:
        features.append(
            Feature(
                id="notch_tool",
                op="box",
                args={
                    "width": "$notch_w",
                    "height": "=lip_t + 2",
                    "depth": "=notch_h + 2",
                    "bottom_face_center": [
                        0,
                        f"=-{half} - lip_t / 2",
                        "=base_t",
                    ],
                },
                note="充电缺口工具",
            )
        )
        features.append(
            Feature(id="notched", op="cut", inputs=["body", "notch_tool"], note="切出充电缺口")
        )
    checks = _checks_xyz(params["base_w"], params["base_t"] + params["support_h"], 0)
    checks = checks[:2] + [
        CheckSpec(id="bbox_x", kind="requirement", expected=params["base_w"], tol=0.5, unit="mm"),
        CheckSpec(
            id="bbox_z",
            kind="requirement",
            expected=round(params["base_t"] + params["support_h"], 1),
            tol=0.5,
            unit="mm",
        ),
        CheckSpec(id="support_angle", kind="requirement", expected=params["angle"], tol=2.0, unit="deg"),
    ]
    if params["notch_w"] > 0:
        checks.append(
            CheckSpec(id="notch_width", kind="requirement", expected=params["notch_w"], tol=0.5, unit="mm")
        )
    return ModelPlan(
        part="phone_stand",
        summary="桌面手机支架：侧面轮廓拉伸 + 可选充电缺口。",
        params=params,
        features=features,
        checks=checks,
        assumptions=["侧面轮廓决定支撑角度与托唇形状。"],
    )


def mouse_plan(overrides: dict[str, float] | None = None) -> ModelPlan:
    """Generic graph equivalent of the old ``mouse_body`` macro."""
    params: dict[str, float] = {
        "length": 115.0,
        "width": 62.0,
        "height": 38.0,
        "slot_w": 10.0,
        "slot_l": 8.0,
        "slot_d": 12.0,
    }
    if overrides:
        params.update({k: float(v) for k, v in overrides.items() if k in params})
    features = [
        Feature(id="unit_sphere", op="sphere", args={"radius": 1.0}, note="单位球"),
        Feature(
            id="scaled",
            op="scale",
            target="unit_sphere",
            args={"factors": ["=length / 2", "=width / 2", "=height * 0.6"]},
            note="缩放到鼠标外形",
        ),
        Feature(
            id="raised",
            op="translate",
            target="scaled",
            args={"vector": [0, 0, "=height * 0.4"]},
            note="抬高到平底位置",
        ),
        Feature(
            id="bottom_cutter",
            op="box",
            args={
                "width": "=length * 2",
                "height": "=width * 2",
                "depth": "=height * 2",
                "bottom_face_center": [0, 0, "=-height * 2"],
            },
            note="平底切削工具",
        ),
        Feature(id="body", op="cut", inputs=["raised", "bottom_cutter"], note="切出平底"),
    ]
    if params["slot_w"] > 0:
        features.append(
            Feature(
                id="slot_tool",
                op="box",
                args={
                    "width": "=max(slot_w * 1.4, 14)",
                    "height": "$slot_l",
                    "depth": "$slot_d",
                    "bottom_face_center": [
                        "=length * 0.22",
                        0,
                        "=height - slot_d * 0.65",
                    ],
                },
                note="滚轮槽工具",
            )
        )
        features.append(
            Feature(id="slotted", op="cut", inputs=["body", "slot_tool"], note="切出滚轮槽")
        )
        features.append(
            Feature(
                id="wheel",
                op="cylinder",
                args={
                    "radius": "=min(slot_d * 0.36, 4.5)",
                    "height": "=max(slot_w * 0.55, 3.0)",
                    "bottom_face_center": [
                        "=length * 0.22",
                        "=-max(slot_w * 0.55, 3.0) / 2",
                        "=height - slot_d * 0.58",
                    ],
                    "axis": [0, 1, 0],
                },
                note="滚轮实体",
            )
        )
        features.append(
            Feature(id="with_wheel", op="union", inputs=["slotted", "wheel"], note="合入滚轮")
        )
    return ModelPlan(
        part="mouse",
        summary="圆润鼠标外壳 + 平底 + 滚轮槽与滚轮。",
        params=params,
        features=features,
        checks=_checks_xyz(params["length"], params["width"], params["height"]),
        assumptions=["用缩放球体近似鼠标外壳，前部内置滚轮槽与滚轮。"],
    )


GENERIC_PLAN_BUILDERS = {
    "l_bracket": l_bracket_plan,
    "flange_plate": flange_plate_plan,
    "open_box": open_box_plan,
}

# Legacy parts keep their existing clarification/slot logic but compile through
# a generic graph, so the geometry core no longer needs part-specific macros.
PART_GRAPH_BUILDERS = {
    "phone_stand": phone_stand_plan,
    "mouse": mouse_plan,
}

