# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "saddle"
# revision = "1.0.0"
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
    seat_tube_len = 470.0
    return (seat_tube_len,)


@app.cell
def _():
    seatpost_len = 170.0
    return (seatpost_len,)


@app.cell
def _(bb_x, bb_z, math, scad, seat_angle_deg, seat_tube_len, seatpost_len):
    # ---- datum: 全局坐标, +X=前进方向, +Z=向上 ----
    bb = (bb_x, 0.0, bb_z)
    st_a = math.radians(seat_angle_deg)
    st_dir = (-math.cos(st_a), 0.0, math.sin(st_a))
    post_top = tuple(bb[i] + (seat_tube_len + seatpost_len) * st_dir[i] for i in range(3))

    # 与座管顶面贴合的座夹座
    base_end = tuple(post_top[i] + 26.0 * st_dir[i] for i in range(3))
    d = (base_end[0] - post_top[0], base_end[1] - post_top[1], base_end[2] - post_top[2])
    ln = math.sqrt(sum(c * c for c in d))
    base = scad.make_cylinder_rsolid(
        radius=15.5, height=ln, bottom_face_center=post_top, axis=(d[0] / ln, d[1] / ln, d[2] / ln)
    )

    # 多截面光滑放样坐垫 (超椭圆截面)
    sections = [
        (150.0, 62.0, 912.0, 946.0),
        (180.0, 72.0, 908.0, 948.0),
        (215.0, 73.0, 906.0, 948.0),
        (250.0, 58.0, 906.0, 945.0),
        (290.0, 38.0, 910.0, 941.0),
        (340.0, 26.0, 914.0, 936.0),
        (385.0, 20.0, 918.0, 931.0),
        (408.0, 12.0, 923.0, 928.0),
    ]
    wires = []
    for (x, half_w, zb, zt) in sections:
        zc = 0.5 * (zb + zt)
        h = 0.5 * (zt - zb)
        pts = []
        for i in range(20):
            t = i * 2.0 * math.pi / 20.0
            cy, sz = math.cos(t), math.sin(t)
            y = half_w * math.copysign(abs(cy) ** (2.0 / 2.4), cy)
            z = zc + h * math.copysign(abs(sz) ** (2.0 / 2.4), sz)
            pts.append((float(x), float(y), float(z)))
        wires.append(scad.make_polyline_rwire(points=pts, closed=True))
    shell = scad.loft_rsolid(wires)

    body = scad.union_rsolid(base, shell)
    part = scad.make_part_rpart("saddle", body, name="坐垫")
    part = scad.set_body_appearance_rpart(part, color=(0.09, 0.09, 0.10), name="坐垫")
    return (part,)


if __name__ == "__main__":
    app.run()
