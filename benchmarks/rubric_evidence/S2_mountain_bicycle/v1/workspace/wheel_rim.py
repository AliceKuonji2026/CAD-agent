# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "wheel_rim"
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
    tire_minor = 26.0
    return (tire_minor,)


@app.cell
def _():
    n_spokes_side = 8
    return (n_spokes_side,)


@app.cell
def _(math, n_spokes_side, scad, tire_minor, wheel_r):
    # ---- datum: 局部原点=轮心, 轮轴沿 +Y, 轮面为 XZ 平面 ----
    def tube(p0, p1, r):
        d = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
        ln = math.sqrt(sum(c * c for c in d))
        return scad.make_cylinder_rsolid(
            radius=r,
            height=ln,
            bottom_face_center=p0,
            axis=(d[0] / ln, d[1] / ln, d[2] / ln),
        )

    rim_out = wheel_r - 2.0 * tire_minor   # 278
    rim_in = rim_out - 26.0                # 252
    solids = []
    # 车圈 (矩形截面回转)
    prof = [
        (rim_in, -13.0, 0.0),
        (rim_out, -13.0, 0.0),
        (rim_out, 13.0, 0.0),
        (rim_in, 13.0, 0.0),
    ]
    wire = scad.make_polyline_rwire(points=prof, closed=True)
    face = scad.make_face_from_wire_rface(wire=wire, normal=(0.0, 0.0, 1.0))
    solids.append(
        scad.revolve_rsolid(profile=face, axis=(0.0, 1.0, 0.0), angle=360.0, origin=(0.0, 0.0, 0.0))
    )
    # 花鼓 (轴端伸至 y=±62, 端面与车架/前叉钩爪内侧面贴合)
    solids.append(
        scad.make_cylinder_rsolid(
            radius=20.0, height=124.0, bottom_face_center=(0.0, -62.0, 0.0), axis=(0.0, 1.0, 0.0)
        )
    )
    # 两侧花鼓盘
    for sy in (1.0, -1.0):
        solids.append(
            scad.make_cylinder_rsolid(
                radius=30.0,
                height=4.0,
                bottom_face_center=(0.0, sy * 31.0 if sy > 0 else -35.0, 0.0),
                axis=(0.0, 1.0, 0.0),
            )
        )
    # 交叉辐条 (内端插入花鼓盘, 外端插入车圈壁)
    r_tip = rim_in + 6.0
    for sy in (1.0, -1.0):
        yfl = sy * 33.0
        for i in range(int(n_spokes_side)):
            a = math.radians(i * 360.0 / n_spokes_side + (22.5 if sy < 0 else 0.0))
            b = a + math.radians(18.0 if sy > 0 else -18.0)
            p0 = (28.0 * math.cos(a), yfl, 28.0 * math.sin(a))
            p1 = (r_tip * math.cos(b), 0.0, r_tip * math.sin(b))
            solids.append(tube(p0, p1, 1.8))

    body = scad.union_rsolid(*solids)
    part = scad.make_part_rpart("wheel_rim", body, name="轮圈轮组")
    part = scad.set_body_appearance_rpart(part, color=(0.72, 0.74, 0.78), name="轮圈轮组")
    return (part,)


if __name__ == "__main__":
    app.run()
