# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "grip"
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
    grip_len = 100.0
    return (grip_len,)


@app.cell
def _(grip_len, scad):
    # ---- datum: 局部原点=把套内端面中心, 沿 +Y 向外 ----
    solids = []
    solids.append(
        scad.make_cylinder_rsolid(
            radius=15.5, height=grip_len, bottom_face_center=(0.0, 0.0, 0.0), axis=(0.0, 1.0, 0.0)
        )
    )
    for k in (0.18, 0.5, 0.82):
        solids.append(
            scad.make_cylinder_rsolid(
                radius=17.0,
                height=7.0,
                bottom_face_center=(0.0, grip_len * k - 3.5, 0.0),
                axis=(0.0, 1.0, 0.0),
            )
        )
    body = scad.union_rsolid(*solids)
    part = scad.make_part_rpart("grip", body, name="把套")
    part = scad.set_body_appearance_rpart(part, color=(0.07, 0.07, 0.08), name="把套")
    return (part,)


if __name__ == "__main__":
    app.run()
