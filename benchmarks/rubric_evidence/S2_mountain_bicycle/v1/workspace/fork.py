# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "fork"
# revision = "1.2.0"
# ///
import marimo

app = marimo.App()


@app.cell
def _():
    import math
    import simplecadapi as scad

    return math, scad


@app.cell
def _():
    wheel_r = 330.0
    return (wheel_r,)


@app.cell
def _():
    wheelbase = 1050.0
    return (wheelbase,)


@app.cell
def _():
    head_angle_deg = 67.0
    return (head_angle_deg,)


@app.cell
def _(head_angle_deg, math, scad, wheel_r, wheelbase):
    # ---- datum: 全局坐标, +X=前进方向, +Z=向上 ----
    def tube(p0, p1, r):
        d = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
        ln = math.sqrt(sum(c * c for c in d))
        return scad.make_cylinder_rsolid(
            radius=r,
            height=ln,
            bottom_face_center=p0,
            axis=(d[0] / ln, d[1] / ln, d[2] / ln),
        )

    front_hub = (wheelbase, 0.0, wheel_r)
    ht_a = math.radians(head_angle_deg)
    ht_dir = (-math.cos(ht_a), 0.0, math.sin(ht_a))

    def ht_pt(t):
        return tuple(front_hub[i] + t * ht_dir[i] for i in range(3))

    crown_b = ht_pt(370.0)
    crown_t = ht_pt(400.0)
    cross_c = ht_pt(354.0)
    blade_end = (wheelbase, 0.0, 335.0)
    blade_y = 74.0      # 叉腿平面 (位于花鼓外端面 y=62 外侧)
    drop_y = 71.0       # 钩爪中心 (内侧面 y=62 与花鼓端面贴合)

    solids = []
    # 叉肩 (顶面与头管底面贴合)
    solids.append(tube(crown_b, crown_t, 26.0))
    # 横向叉桥 (贯穿两侧叉腿)
    solids.append(
        scad.make_cylinder_rsolid(
            radius=22.0,
            height=150.0,
            bottom_face_center=(cross_c[0], -75.0, cross_c[2]),
            axis=(0.0, 1.0, 0.0),
        )
    )
    # 双叉腿 + 钩爪
    for sy in (1.0, -1.0):
        solids.append(
            tube(
                (cross_c[0], sy * blade_y, cross_c[2]),
                (blade_end[0], sy * blade_y, blade_end[2]),
                11.0,
            )
        )
        solids.append(
            scad.make_box_rsolid(
                20.0, 18.0, 24.0, bottom_face_center=(wheelbase + 4.0, sy * drop_y, 318.0)
            )
        )
    # 刹车桥
    frac = (cross_c[2] - 470.0) / (cross_c[2] - blade_end[2])
    bx = cross_c[0] + frac * (blade_end[0] - cross_c[0])
    solids.append(tube((bx, -blade_y, 470.0), (bx, blade_y, 470.0), 6.0))

    body = scad.union_rsolid(*solids)
    part = scad.make_part_rpart("fork", body, name="前叉")
    part = scad.set_body_appearance_rpart(part, color=(0.15, 0.15, 0.18), name="前叉")
    return (part,)


if __name__ == "__main__":
    app.run()
