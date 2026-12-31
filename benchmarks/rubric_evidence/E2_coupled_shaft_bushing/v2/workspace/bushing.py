# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "flange_bushing"
# revision = "1.0.0"
# ///
import marimo

app = marimo.App()


# ---- datum & layout ----
# 与台阶轴同轴（+Z 轴线）：法兰位于最下 z in [-flange_t, 0]，套筒本体 z in [0, body_len]，
# 内孔贯通 whole part，内径 = inner_d（由轴的 journal_d + clearance 联动推导）。
@app.cell
def _():
    import simplecadapi as scad
    import simplecadapi.ql as ql

    return scad, ql


@app.cell
def _():
    inner_d = 20.4
    return (inner_d,)


@app.cell
def _():
    outer_d = 36.4
    return (outer_d,)


@app.cell
def _():
    flange_d = 60.4
    return (flange_d,)


@app.cell
def _():
    flange_t = 8.0
    return (flange_t,)


@app.cell
def _():
    body_len = 59.5
    return (body_len,)


@app.cell
def _(scad, inner_d, outer_d, flange_d, flange_t, body_len):
    # ---- feature: sleeve-outer (base) ----
    overlap = 0.5
    sleeve = scad.make_cylinder_rsolid(
        radius=outer_d / 2.0,
        height=body_len + overlap,
        bottom_face_center=(0.0, 0.0, -overlap),
    )

    # ---- feature: flange-disc (additive) ----
    flange = scad.make_cylinder_rsolid(
        radius=flange_d / 2.0, height=flange_t, bottom_face_center=(0.0, 0.0, -flange_t)
    )

    blank = scad.union_rsolid(sleeve, flange)

    # ---- feature: through-bore (subtractive, overshoot 2mm each side) ----
    bore = scad.make_cylinder_rsolid(
        radius=inner_d / 2.0,
        height=flange_t + body_len + 4.0,
        bottom_face_center=(0.0, 0.0, -flange_t - 2.0),
    )
    solid = scad.cut_rsolid(blank, bore)
    return (solid,)


@app.cell
def _(scad, ql, solid, flange_t, outer_d, flange_d):
    # ---- feature: flange-corner chamfer (detail, last) ----
    edges = ql.edges().resolve(solid)
    target = [
        e
        for e in edges
        if abs(e.get_center().z + flange_t) < 1e-4
        and abs(e.get_center().x) > (flange_d / 2.0 * 0.5)
    ]
    result = solid
    if target:
        try:
            result = scad.chamfer_rsolid(solid, target, 0.06 * (flange_d - outer_d) / 2.0 + 0.6)
        except Exception:
            result = solid
    return (result,)


@app.cell
def _(scad, result):
    part = scad.set_body_appearance_rpart(
        scad.make_part_rpart("flange_bushing", result, name="法兰轴套"),
        color=(0.72, 0.52, 0.25),
        name="法兰轴套",
    )
    return (part,)


if __name__ == "__main__":
    app.run()
