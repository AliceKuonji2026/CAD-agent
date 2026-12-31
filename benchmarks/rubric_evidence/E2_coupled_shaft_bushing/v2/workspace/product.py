# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "shaft_bushing_asm"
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
    # ---- datum: 公共轴线 = +Z，轴肩底面 z=0，轴肩端面(配合基准面) z=shoulder_len ----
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
    axial_gap = 0.5
    return (axial_gap,)


@app.cell
def _():
    shoulder_len = 12.0
    return (shoulder_len,)


@app.cell
def _(bushing_len, bushing_wall, clearance, scad, shaft_d):
    # ---- static part loading (与装配定位解耦) ----
    shaft = scad.use("shaft.py", shaft_d=shaft_d, bushing_len=bushing_len)
    bushing = scad.use(
        "bushing.py",
        shaft_d=shaft_d,
        clearance=clearance,
        bushing_len=bushing_len,
        bushing_wall=bushing_wall,
    )
    return (shaft, bushing)


@app.cell
def _(axial_gap, bushing, scad, shaft, shoulder_len):
    # ---- assembly: 轴套下端面贴合轴肩端面并保留 axial_gap 轴向间隙，同轴 (x=y=0) ----
    asm = scad.make_assembly_rassembly("shaft_bushing_asm", name="阶梯轴-法兰轴套同轴装配")
    asm = scad.add_component_rassembly(
        asm,
        shaft,
        "shaft",
        scad.identity_placement_rplacement(),
        name="阶梯轴",
    )
    asm = scad.add_component_rassembly(
        asm,
        bushing,
        "bushing",
        scad.make_placement_rplacement(origin=(0.0, 0.0, shoulder_len + axial_gap)),
        name="法兰轴套",
    )
    asm = scad.ground_component_rassembly(asm, "shaft")
    return (asm,)


if __name__ == "__main__":
    app.run()
