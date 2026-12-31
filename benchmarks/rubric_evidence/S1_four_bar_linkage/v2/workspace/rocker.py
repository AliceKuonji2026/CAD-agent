# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "four_bar_rocker"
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
    rocker_len = 40.0
    return (rocker_len,)


@app.cell
def _():
    bar_width = 10.0
    return (bar_width,)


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
def _(bar_width, pin_clearance, pivot_hole_diameter, plate_thickness, rocker_len, scad):
    # local frame: origin at the fixed pivot O4, +X toward the moving pin
    hole_r = pivot_hole_diameter / 2.0 + pin_clearance
    end_r = bar_width / 2.0
    t = plate_thickness
    z0 = -t / 2.0  # mid layer

    end_a = scad.make_cylinder_rsolid(end_r, t, bottom_face_center=(0.0, 0.0, z0))
    end_b = scad.make_cylinder_rsolid(
        end_r, t, bottom_face_center=(rocker_len, 0.0, z0)
    )
    web = scad.make_box_rsolid(
        rocker_len, bar_width, t, bottom_face_center=(rocker_len / 2.0, 0.0, z0)
    )
    body = scad.union_rsolid(end_a, web, end_b)

    tool_a = scad.make_cylinder_rsolid(
        hole_r, t + 3.0, bottom_face_center=(0.0, 0.0, z0 - 1.5)
    )
    tool_b = scad.make_cylinder_rsolid(
        hole_r, t + 3.0, bottom_face_center=(rocker_len, 0.0, z0 - 1.5)
    )
    body = scad.cut_rsolid(body, tool_a, tool_b)

    part = scad.make_part_rpart("four_bar_rocker", body, name="摇杆")
    part = scad.set_body_appearance_rpart(
        part, color=(0.24, 0.55, 0.78), name="摇杆"
    )
    return (part,)


if __name__ == "__main__":
    app.run()
