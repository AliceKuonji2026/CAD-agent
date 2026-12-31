# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "four_bar_frame"
# revision = "1.0.0"
# kind = "part"
# ///
import marimo

app = marimo.App()


@app.cell
def _():
    import simplecadapi as scad

    return (scad,)


@app.cell
def _():
    frame_len = 50.0
    return (frame_len,)


@app.cell
def _():
    plate_thickness = 6.0
    return (plate_thickness,)


@app.cell
def _():
    pivot_hole_diameter = 6.0
    return (pivot_hole_diameter,)


@app.cell
def _():
    pin_clearance = 0.2
    return (pin_clearance,)


@app.cell
def _(frame_len, pin_clearance, pivot_hole_diameter, plate_thickness, scad):
    # ---- feature: base-plate (additive) ----
    hole_r = pivot_hole_diameter / 2.0 + pin_clearance
    post_r = 6.0
    base_z0 = -22.0                       # base plate bottom
    plate_top = base_z0 + plate_thickness  # -16
    post_top = -(plate_thickness / 2.0 + 0.8)  # -3.8, clears the mid-layer bars

    plate = scad.make_box_rsolid(
        frame_len + 40.0,
        30.0,
        plate_thickness,
        bottom_face_center=(frame_len / 2.0, 0.0, base_z0),
    )

    # ---- feature: support-posts (additive) ----
    post_a = scad.make_cylinder_rsolid(
        post_r, post_top - plate_top, bottom_face_center=(0.0, 0.0, plate_top)
    )
    post_b = scad.make_cylinder_rsolid(
        post_r, post_top - plate_top, bottom_face_center=(frame_len, 0.0, plate_top)
    )
    body = scad.union_rsolid(plate, post_a, post_b)

    # ---- feature: pivot-through-holes (subtractive) ----
    tool_a = scad.make_cylinder_rsolid(
        hole_r, post_top - base_z0 + 3.0, bottom_face_center=(0.0, 0.0, base_z0 - 1.5)
    )
    tool_b = scad.make_cylinder_rsolid(
        hole_r,
        post_top - base_z0 + 3.0,
        bottom_face_center=(frame_len, 0.0, base_z0 - 1.5),
    )
    body = scad.cut_rsolid(body, tool_a, tool_b)

    part = scad.make_part_rpart("four_bar_frame", body, name="机架")
    part = scad.set_body_appearance_rpart(
        part, color=(0.30, 0.34, 0.40), name="机架"
    )
    return (part,)


if __name__ == "__main__":
    app.run()
