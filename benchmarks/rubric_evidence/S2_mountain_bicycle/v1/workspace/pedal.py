# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "pedal"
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
    pedal_len = 98.0
    return (pedal_len,)


@app.cell
def _():
    pedal_w = 56.0
    return (pedal_w,)


@app.cell
def _(pedal_len, pedal_w, scad):
    # ---- datum: 局部原点=踏板贴曲柄端面中心, 踏板沿 +Y 向外伸出 ----
    solids = []
    solids.append(
        scad.make_box_rsolid(
            pedal_len, pedal_w, 18.0, bottom_face_center=(0.0, pedal_w / 2.0, -9.0)
        )
    )
    # 防滑齿条 (上下各两道)
    for dy in (pedal_w * 0.28, pedal_w * 0.72):
        solids.append(
            scad.make_box_rsolid(pedal_len * 0.7, 3.0, 4.0, bottom_face_center=(0.0, dy, 8.0))
        )
        solids.append(
            scad.make_box_rsolid(pedal_len * 0.7, 3.0, 4.0, bottom_face_center=(0.0, dy, -12.0))
        )
    body = scad.union_rsolid(*solids)
    part = scad.make_part_rpart("pedal", body, name="脚踏板")
    part = scad.set_body_appearance_rpart(part, color=(0.12, 0.12, 0.14), name="脚踏板")
    return (part,)


if __name__ == "__main__":
    app.run()
