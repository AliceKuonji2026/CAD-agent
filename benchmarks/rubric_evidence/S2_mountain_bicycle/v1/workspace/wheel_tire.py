# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "wheel_tire"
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
    wheel_r = 330.0
    return (wheel_r,)


@app.cell
def _():
    tire_minor = 26.0
    return (tire_minor,)


@app.cell
def _(math, scad, tire_minor, wheel_r):
    # ---- datum: 局部原点=轮心, 轮轴沿 +Y, 轮面为 XZ 平面 ----
    major = wheel_r - tire_minor
    pts = []
    for i in range(32):
        t = i * 2.0 * math.pi / 32.0
        pts.append((major + tire_minor * math.cos(t), tire_minor * math.sin(t), 0.0))
    wire = scad.make_polyline_rwire(points=pts, closed=True)
    face = scad.make_face_from_wire_rface(wire=wire, normal=(0.0, 0.0, 1.0))
    body = scad.revolve_rsolid(
        profile=face, axis=(0.0, 1.0, 0.0), angle=360.0, origin=(0.0, 0.0, 0.0)
    )
    part = scad.make_part_rpart("wheel_tire", body, name="轮胎")
    part = scad.set_body_appearance_rpart(part, color=(0.07, 0.07, 0.08), name="轮胎")
    return (part,)


if __name__ == "__main__":
    app.run()
