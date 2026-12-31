# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "four_bar_pin_fixed"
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
    plate_thickness = 6.0
    return (plate_thickness,)


@app.cell
def _():
    pivot_hole_diameter = 6.0
    return (pivot_hole_diameter,)


@app.cell
def _(pivot_hole_diameter, plate_thickness, scad):
    # Fixed pivot pin, local origin on its axis (used at both fixed pivots O2 / O4).
    # Hat sits BELOW the frame base plate; the shank is flush-cut at the top of the
    # mid layer so nothing protrudes into the upper coupler layer.
    pin_r = pivot_hole_diameter / 2.0
    base_z0 = -22.0            # frame base plate bottom
    hat_r = 6.0
    hat_h = 4.0
    col_top = plate_thickness / 2.0 - 0.1        # +2.9
    col_bot = base_z0 - hat_h + 1.0              # -25 -> overlaps the hat by 1 mm

    hat = scad.make_cylinder_rsolid(
        hat_r, hat_h, bottom_face_center=(0.0, 0.0, base_z0 - hat_h)
    )
    column = scad.make_cylinder_rsolid(
        pin_r, col_top - col_bot, bottom_face_center=(0.0, 0.0, col_bot)
    )
    body = scad.union_rsolid(hat, column)

    part = scad.make_part_rpart("four_bar_pin_fixed", body, name="固定销轴")
    part = scad.set_body_appearance_rpart(
        part, color=(0.62, 0.64, 0.68), name="固定销轴"
    )
    return (part,)


if __name__ == "__main__":
    app.run()
