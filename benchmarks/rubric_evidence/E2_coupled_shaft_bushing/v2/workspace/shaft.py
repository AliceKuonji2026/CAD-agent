# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "shaft"
# revision = "1.0.0"
# ///
import marimo

app = marimo.App()


@app.cell
def _():
    import simplecadapi as scad
    return (scad,)


@app.cell
def _():
    # ---- datum: 轴线 = +Z，轴肩底面位于 z=0，配合面(轴肩端面)位于 z=shoulder_len ----
    shaft_d = 20.0
    return (shaft_d,)


@app.cell
def _():
    bushing_len = 36.0
    return (bushing_len,)


@app.cell
def _():
    shoulder_len = 12.0
    return (shoulder_len,)


@app.cell
def _():
    shoulder_step = 10.0
    return (shoulder_step,)


@app.cell
def _(bushing_len, scad, shaft_d, shoulder_len, shoulder_step):
    # ---- feature: shoulder_body (base) ----
    shoulder = scad.make_cylinder_rsolid(
        radius=shaft_d / 2.0 + shoulder_step / 2.0,
        height=shoulder_len,
        bottom_face_center=(0.0, 0.0, 0.0),
    )
    # ---- feature: journal (additive) ----
    journal = scad.make_cylinder_rsolid(
        radius=shaft_d / 2.0,
        height=bushing_len + 20.0,
        bottom_face_center=(0.0, 0.0, shoulder_len),
    )
    shaft_solid = scad.union_rsolid(shoulder, journal)
    return (shaft_solid,)


@app.cell
def _(scad, shaft_solid):
    part = scad.make_part_rpart(part_id="shaft", body=shaft_solid, name="阶梯轴")
    part = scad.set_body_appearance_rpart(
        part, color=(0.62, 0.66, 0.72), name="阶梯轴"
    )
    return (part,)


if __name__ == "__main__":
    app.run()
