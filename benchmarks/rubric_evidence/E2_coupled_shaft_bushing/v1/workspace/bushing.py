# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "bushing"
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
    # ---- datum: 轴线 = +Z，轴套下端面(朝向轴肩端面的一侧)位于 z=0 ----
    shaft_d = 20.0
    return (shaft_d,)


@app.cell
def _():
    clearance = 0.4
    return (clearance,)


@app.cell
def _():
    bushing_len = 36.0
    return (bushing_len,)


@app.cell
def _():
    bushing_wall = 8.0
    return (bushing_wall,)


@app.cell
def _():
    flange_extra = 12.0
    return (flange_extra,)


@app.cell
def _():
    flange_t = 6.0
    return (flange_t,)


@app.cell
def _(
    bushing_len,
    bushing_wall,
    clearance,
    flange_extra,
    flange_t,
    scad,
    shaft_d,
):
    # ---- feature: sleeve_body (base) ---- 内径 = shaft_d + clearance, 外径 = 内径 + 2*壁厚
    bushing_id = shaft_d + clearance
    bushing_od = bushing_id + 2.0 * bushing_wall
    sleeve = scad.make_cylinder_rsolid(
        radius=bushing_od / 2.0,
        height=bushing_len,
        bottom_face_center=(0.0, 0.0, 0.0),
    )
    # ---- feature: flange (additive) ----
    flange = scad.make_cylinder_rsolid(
        radius=(bushing_od + flange_extra) / 2.0,
        height=flange_t,
        bottom_face_center=(0.0, 0.0, 0.0),
    )
    body = scad.union_rsolid(sleeve, flange)
    # ---- feature: bore_through (subtractive, 刀具两端超出面 2mm) ----
    bore = scad.make_cylinder_rsolid(
        radius=bushing_id / 2.0,
        height=bushing_len + 4.0,
        bottom_face_center=(0.0, 0.0, -2.0),
    )
    bushing_solid = scad.cut_rsolid(body, bore)
    return (bushing_solid,)


@app.cell
def _(bushing_solid, scad):
    part = scad.make_part_rpart(part_id="bushing", body=bushing_solid, name="法兰轴套")
    part = scad.set_body_appearance_rpart(
        part, color=(0.85, 0.55, 0.15), name="法兰轴套"
    )
    return (part,)


if __name__ == "__main__":
    app.run()
