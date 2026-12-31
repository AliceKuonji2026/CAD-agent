# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "chain_link"
# revision = "1.3.0"
# ///
import marimo

app = marimo.App()


@app.cell
def _():
    import math
    import simplecadapi as scad

    return math, scad


@app.cell
def _():
    gear_module = 4.0
    return (gear_module,)


@app.cell
def _():
    chainline = 45.0
    return (chainline,)


@app.cell
def _(chainline, gear_module, math, scad):
    # ---- datum: 局部原点=本链节销轴中心(链节中点), +X=链条切向, +Y=链条线方向, -Z=链环外侧(半径外) ----
    p = math.pi * gear_module      # 节距
    h = 5.5                        # 链板半高 (径向)
    pt = 1.6                       # 链板厚
    half = 0.5 * p                 # 链节半长 (与相邻链节端面对接)
    end_c = half - h               # 圆头圆心偏移
    yo, yi = 4.1, 2.5              # 链板外侧/内侧 y 偏移 (中间 5mm 让出齿轮齿片)

    def boxy(xa, xb, ya, yb, za, zb):
        return scad.make_box_rsolid(
            xb - xa,
            yb - ya,
            zb - za,
            bottom_face_center=(0.5 * (xa + xb), 0.5 * (ya + yb), za),
        )

    solids = []
    # 两片链板 (跑道圆头形, 板厚 1.6, y = chainline+2.5..4.1 / -2.5..-4.1)
    for sy in (-1.0, 1.0):
        y_in = chainline + sy * yi
        y_out = chainline + sy * yo
        ya, yb = min(y_in, y_out), max(y_in, y_out)
        solids.append(boxy(-end_c, end_c, ya, yb, -h, h))
        for sx in (-1.0, 1.0):
            solids.append(
                scad.make_cylinder_rsolid(
                    radius=h,
                    height=pt,
                    bottom_face_center=(sx * end_c, ya, 0.0),
                    axis=(0.0, 1.0, 0.0),
                )
            )
        # 销轴 (仅在链板所在侧, 与链板外表面齐平)
        solids.append(
            scad.make_cylinder_rsolid(
                radius=2.0,
                height=yo - yi,
                bottom_face_center=(0.0, y_in, 0.0),
                axis=(0.0, 1.0, 0.0),
            )
        )
    # 外侧连筋 (位于齿顶圆之外, 把两片链板连成一个实体)
    solids.append(boxy(-end_c, end_c, chainline - 2.6, chainline + 2.6, -6.4, -4.9))

    body = scad.union_rsolid(*solids)
    part = scad.make_part_rpart("chain_link", body, name="链节")
    part = scad.set_body_appearance_rpart(part, color=(0.36, 0.37, 0.41), name="链节")
    return (part,)


if __name__ == "__main__":
    app.run()
