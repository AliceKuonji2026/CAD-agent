# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "frame"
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
    bb_x = 430.0
    return (bb_x,)


@app.cell
def _():
    bb_z = 285.0
    return (bb_z,)


@app.cell
def _():
    seat_angle_deg = 73.0
    return (seat_angle_deg,)


@app.cell
def _():
    head_angle_deg = 67.0
    return (head_angle_deg,)


@app.cell
def _():
    seat_tube_len = 470.0
    return (seat_tube_len,)


@app.cell
def _(
    bb_x,
    bb_z,
    head_angle_deg,
    math,
    scad,
    seat_angle_deg,
    seat_tube_len,
    wheel_r,
    wheelbase,
):
    # ---- datum: 全局坐标, +X=前进方向, +Z=向上, Y=0 为对称面 ----
    def tube(p0, p1, r):
        d = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
        ln = math.sqrt(sum(c * c for c in d))
        return scad.make_cylinder_rsolid(
            radius=r,
            height=ln,
            bottom_face_center=p0,
            axis=(d[0] / ln, d[1] / ln, d[2] / ln),
        )

    bb = (bb_x, 0.0, bb_z)
    front_hub = (wheelbase, 0.0, wheel_r)
    st_a = math.radians(seat_angle_deg)
    st_dir = (-math.cos(st_a), 0.0, math.sin(st_a))
    ht_a = math.radians(head_angle_deg)
    ht_dir = (-math.cos(ht_a), 0.0, math.sin(ht_a))

    st_top = tuple(bb[i] + seat_tube_len * st_dir[i] for i in range(3))
    st_mid = tuple(bb[i] + 440.0 * st_dir[i] for i in range(3))

    # 后三角末端: 立管/后下叉在后钩爪处张至 y=±72, 明确位于链条(chainline=45±4)外侧
    stay_y = 72.0
    drop_y = 71.0

    def ht_pt(t):
        return tuple(front_hub[i] + t * ht_dir[i] for i in range(3))

    solids = []
    # 立管
    solids.append(tube(bb, st_top, 17.0))
    # 上管
    solids.append(tube(ht_pt(490.0), st_top, 14.0))
    # 下管
    solids.append(tube(ht_pt(415.0), bb, 16.0))
    # 头管 (空心)
    ht_out = tube(ht_pt(400.0), ht_pt(520.0), 22.0)
    ht_in = tube(ht_pt(398.0), ht_pt(522.0), 18.6)
    solids.append(scad.cut_rsolid(ht_out, ht_in))
    # 五通壳 (空心, 内壁与中轴配合)
    shell = scad.make_cylinder_rsolid(
        radius=24.0, height=70.0, bottom_face_center=(bb_x, -35.0, bb_z), axis=(0.0, 1.0, 0.0)
    )
    shell_in = scad.make_cylinder_rsolid(
        radius=15.6, height=80.0, bottom_face_center=(bb_x, -40.0, bb_z), axis=(0.0, 1.0, 0.0)
    )
    solids.append(scad.cut_rsolid(shell, shell_in))
    # 后下叉 (自五通壳外侧引出, 避开牙盘平面) / 后上叉 / 钩爪
    for sy in (1.0, -1.0):
        solids.append(tube((bb_x - 30.0, sy * 22.0, bb_z + 2.0), (6.0, sy * stay_y, wheel_r), 10.0))
        solids.append(tube((st_mid[0], sy * 16.0, st_mid[2]), (6.0, sy * stay_y, wheel_r), 9.0))
        solids.append(
            scad.make_box_rsolid(
                20.0, 18.0, 24.0, bottom_face_center=(4.0, sy * drop_y, 318.0)
            )
        )

    body = scad.union_rsolid(*solids)
    part = scad.make_part_rpart("frame", body, name="车架")
    part = scad.set_body_appearance_rpart(part, color=(0.12, 0.35, 0.72), name="车架")
    return (part,)


if __name__ == "__main__":
    app.run()
