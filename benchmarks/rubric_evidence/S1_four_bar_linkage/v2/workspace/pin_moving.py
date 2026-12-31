# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "four_bar_pin_moving"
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
    # Moving pivot pin (used at A and B). Local origin on its axis.
    # Hat sits ABOVE the upper coupler layer; the shank runs down through the
    # coupler and the mid layer, ending just below the mid layer (clear of the base).
    pin_r = pivot_hole_diameter / 2.0
    t = plate_thickness
    coupler_top = t / 2.0 + 1.0 + t        # 10.0
    hat_r = 6.0
    hat_h = 3.0
    hat_bot = coupler_top + 0.3            # 10.3
    col_top = hat_bot + 0.7                # 11.0 -> 0.7 mm overlap with the hat
    col_bot = -(t / 2.0 + 0.5)             # -3.5

    hat = scad.make_cylinder_rsolid(
        hat_r, hat_h, bottom_face_center=(0.0, 0.0, hat_bot)
    )
    column = scad.make_cylinder_rsolid(
        pin_r, col_top - col_bot, bottom_face_center=(0.0, 0.0, col_bot)
    )
    body = scad.union_rsolid(hat, column)

    part = scad.make_part_rpart("four_bar_pin_moving", body, name="活动销轴")
    part = scad.set_body_appearance_rpart(
        part, color=(0.95, 0.62, 0.18), name="活动销轴"
    )
    return (part,)


if __name__ == "__main__":
    app.run()
