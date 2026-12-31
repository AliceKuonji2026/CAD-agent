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


# ---- datum & layout ----
# 全局基准：轴线 = +Z，轴颈底面在 z = 0；+Z 为轴向。
# 主动配合尺寸：shaft_d（轴粗，用户指定 20mm）与 clearance（单边/双边配合间隙）。
# 轴套内孔内径 = shaft_d + clearance  →  外径 = inner_d + 2*bushing_wall
#                                      →  法兰外径 = outer_d + 2*flange_margin
# 套筒长度 = journal_len - axial_gap（保证轴肩与套筒端面留 0.5mm 轴向间隙）
@app.cell
def _():
    import simplecadapi as scad

    return (scad,)


@app.cell
def _():
    shaft_d = 20.0
    return (shaft_d,)


@app.cell
def _():
    clearance = 0.4
    return (clearance,)


@app.cell
def _():
    bushing_wall = 8.0
    return (bushing_wall,)


@app.cell
def _():
    flange_margin = 12.0
    return (flange_margin,)


@app.cell
def _():
    flange_t = 8.0
    return (flange_t,)


@app.cell
def _():
    journal_len = 60.0
    return (journal_len,)


@app.cell
def _():
    shoulder_d = 28.0
    return (shoulder_d,)


@app.cell
def _():
    shoulder_len = 18.0
    return (shoulder_len,)


@app.cell
def _():
    tail_d = 16.0
    return (tail_d,)


@app.cell
def _():
    tail_len = 20.0
    return (tail_len,)


@app.cell
def _():
    axial_gap = 0.5
    return (axial_gap,)


@app.cell
def _(
    shaft_d,
    clearance,
    bushing_wall,
    flange_margin,
    flange_t,
    journal_len,
    shoulder_d,
    shoulder_len,
    tail_d,
    tail_len,
    axial_gap,
):
    inner_d = shaft_d + clearance
    outer_d = inner_d + 2.0 * bushing_wall
    flange_d = outer_d + 2.0 * flange_margin
    body_len = journal_len - axial_gap
    return inner_d, outer_d, flange_d, body_len


@app.cell
def _(
    scad,
    shaft_d,
    journal_len,
    shoulder_d,
    shoulder_len,
    tail_d,
    tail_len,
    inner_d,
    outer_d,
    flange_d,
    flange_t,
    body_len,
):
    shaft = scad.use(
        "shaft.py",
        journal_d=shaft_d,
        journal_len=journal_len,
        shoulder_d=shoulder_d,
        shoulder_len=shoulder_len,
        tail_d=tail_d,
        tail_len=tail_len,
    )
    bushing = scad.use(
        "bushing.py",
        inner_d=inner_d,
        outer_d=outer_d,
        flange_d=flange_d,
        flange_t=flange_t,
        body_len=body_len,
    )
    return shaft, bushing


@app.cell
def _(scad, shaft, bushing):
    asm = scad.make_assembly_rassembly("shaft_bushing_asm", name="台阶轴法兰轴套装配")
    asm = scad.add_component_rassembly(
        asm, bushing, "flange_bushing", scad.identity_placement_rplacement(), name="法兰轴套"
    )
    asm = scad.add_component_rassembly(
        asm, shaft, "stepped_shaft", scad.identity_placement_rplacement(), name="台阶轴"
    )
    return (asm,)


if __name__ == "__main__":
    app.run()
