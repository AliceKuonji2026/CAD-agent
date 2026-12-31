# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "seatpost"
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
    st_top = tuple(bb[i] + seat_tube_len * st_dir[i] for i in range(3))
    post_top = tuple(st_top[i] + seatpost_len * st_dir[i] for i in range(3))

    d = (post_top[0] - st_top[0], post_top[1] - st_top[1], post_top[2] - st_top[2])
    ln = math.sqrt(sum(c * c for c in d))
    post = scad.make_cylinder_rsolid(
        radius=15.5, height=ln, bottom_face_center=st_top, axis=(d[0] / ln, d[1] / ln, d[2] / ln)
    )
    cp = tuple(st_top[i] + (seatpost_len - 5.0) * st_dir[i] for i in range(3))
    clamp = scad.make_cylinder_rsolid(
        radius=12.0, height=44.0, bottom_face_center=(cp[0], -22.0, cp[2]), axis=(0.0, 1.0, 0.0)
    )
    body = scad.union_rsolid(post, clamp)
    part = scad.make_part_rpart("seatpost", body, name="座管")
    part = scad.set_body_appearance_rpart(part, color=(0.26, 0.26, 0.29), name="座管")
    return (part,)


if __name__ == "__main__":
    app.run()
