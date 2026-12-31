# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "cog"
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
    gear_module = 4.0
    return (gear_module,)


@app.cell
def _():
    z_rear = 16
    return (z_rear,)


@app.cell
def _(gear_module, scad, z_rear):
    # ---- datum: 局部原点=后飞轮中心, 轴线沿 +Y ----
    gear = scad.std.gear.make_spur_gear_rsolid(
        n_teeth=int(z_rear), module=float(gear_module), gear_height=4.0
    )
    bore = scad.make_cylinder_rsolid(
        radius=20.0, height=12.0, bottom_face_center=(0.0, 0.0, -4.0), axis=(0.0, 0.0, 1.0)
    )
    cog = scad.cut_rsolid(gear, bore)
    cog = scad.rotate_shape(cog, -90.0, axis=(1.0, 0.0, 0.0))
    cog = scad.translate_shape(cog, (0.0, -2.0, 0.0))
    part = scad.make_part_rpart("cog", cog, name="后飞轮")
    part = scad.set_body_appearance_rpart(part, color=(0.56, 0.58, 0.62), name="后飞轮")
    return (part,)


if __name__ == "__main__":
    app.run()
