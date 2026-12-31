# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "handlebar"
# revision = "1.1.0"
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

    ht_top = ht_pt(520.0)
    bar_c = (930.0, 0.0, 950.0)

    solids = []
    # 把立立管 (底面贴头管顶面)
    solids.append(tube(ht_top, ht_pt(575.0), 21.0))
    # 把立前伸段
    solids.append(tube(ht_pt(560.0), bar_c, 16.0))
    # 把夹
    solids.append(
        scad.make_cylinder_rsolid(
            radius=22.0, height=52.0, bottom_face_center=(bar_c[0], -26.0, bar_c[2]), axis=(0.0, 1.0, 0.0)
        )
    )
    # 横把中段
    solids.append(tube((930.0, -80.0, 950.0), (930.0, 80.0, 950.0), 12.0))
    # 横把两侧后掠段
    for sy in (1.0, -1.0):
        solids.append(tube((930.0, sy * 80.0, 950.0), (905.0, sy * 240.0, 950.0), 11.0))

    body = scad.union_rsolid(*solids)
    part = scad.make_part_rpart("handlebar", body, name="车把把立")
    part = scad.set_body_appearance_rpart(part, color=(0.16, 0.16, 0.19), name="车把把立")
    return (part,)


if __name__ == "__main__":
    app.run()
