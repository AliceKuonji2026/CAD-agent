# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "four_bar_linkage_asm"
# revision = "1.0.0"
# kind = "assembly"
# ///
import marimo

app = marimo.App()


@app.cell
def _():
    import math

    import simplecadapi as scad

    return (math, scad)


@app.cell
def _():
    frame_len = 50.0
    return (frame_len,)


@app.cell
def _():
    crank_len = 34.0
    return (crank_len,)


@app.cell
def _():
    coupler_len = 60.0
    return (coupler_len,)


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
def _():
    # 驱动角（度）。crank=34 时 34+60 > 50+40 ⇒ 非 Grashof，曲柄不能在死点区间
    # (约 -16.7°~+16.7°) 内装配；本 cell 把 0~360° 的驱动量线性映射到可解摆角
    # 区间 [th_min, 360-th_min]，保证任何驱动值都能算出合法闭环姿态。
    crank_angle = 90.0
    return (crank_angle,)


@app.cell
def _(
    bar_width,
    coupler_len,
    crank_len,
    frame_len,
    pin_clearance,
    pivot_hole_diameter,
    plate_thickness,
    rocker_len,
    scad,
):
    # ---- static part loading (independent of crank_angle) ----
    frame = scad.use(
        "ground_frame.py",
        frame_len=frame_len,
        plate_thickness=plate_thickness,
        pivot_hole_diameter=pivot_hole_diameter,
        pin_clearance=pin_clearance,
    )
    crank = scad.use(
        "crank.py",
        crank_len=crank_len,
        bar_width=bar_width,
        plate_thickness=plate_thickness,
        pivot_hole_diameter=pivot_hole_diameter,
        pin_clearance=pin_clearance,
    )
    rocker = scad.use(
        "rocker.py",
        rocker_len=rocker_len,
        bar_width=bar_width,
        plate_thickness=plate_thickness,
        pivot_hole_diameter=pivot_hole_diameter,
        pin_clearance=pin_clearance,
    )
    coupler = scad.use(
        "coupler.py",
        coupler_len=coupler_len,
        bar_width=bar_width,
        plate_thickness=plate_thickness,
        pivot_hole_diameter=pivot_hole_diameter,
        pin_clearance=pin_clearance,
    )
    pin_fixed = scad.use(
        "pin_fixed.py",
        plate_thickness=plate_thickness,
        pivot_hole_diameter=pivot_hole_diameter,
    )
    pin_moving = scad.use(
        "pin_moving.py",
        plate_thickness=plate_thickness,
        pivot_hole_diameter=pivot_hole_diameter,
    )
    return (frame, crank, rocker, coupler, pin_fixed, pin_moving)


@app.cell
def _(
    coupler,
    coupler_len,
    crank,
    crank_angle,
    crank_len,
    frame,
    frame_len,
    math,
    pin_fixed,
    pin_moving,
    rocker,
    rocker_len,
    scad,
):
    # ---- datum: O2 = (0,0,0), O4 = (frame_len,0,0), Y=0 对称面, +Z 向上 ----
    r2, r3, r4 = crank_len, coupler_len, rocker_len

    # 非 Grashof 时的可解驱动区间（d = |A-O4| 须 >= |r3-r4|）
    cos_min = (frame_len**2 + r2**2 - (r3 - r4) ** 2) / (2.0 * frame_len * r2)
    cos_min = min(max(cos_min, -1.0), 1.0)
    th_min = math.degrees(math.acos(cos_min)) if abs(r3 - r4) > 0 else 0.0
    sweep = 360.0 - 2.0 * th_min
    th_eff = th_min + (crank_angle % 360.0) / 360.0 * sweep
    th2 = math.radians(th_eff)

    ax = r2 * math.cos(th2)
    ay = r2 * math.sin(th2)

    # closed-loop circle-circle intersection for the coupler / rocker joint B
    dx = frame_len - ax
    dy = 0.0 - ay
    d = math.hypot(dx, dy)
    a = (r3 * r3 - r4 * r4 + d * d) / (2.0 * d)
    h = math.sqrt(max(r3 * r3 - a * a, 0.0))
    ux, uy = dx / d, dy / d
    mx, my = ax + a * ux, ay + a * uy
    bx = mx + h * (-uy)
    by = my + h * ux

    th3 = math.atan2(by - ay, bx - ax)
    th4 = math.atan2(by, bx - frame_len)

    def bar_placement(ox, oy, oz, ang):
        return scad.make_placement_rplacement(
            origin=(ox, oy, oz),
            x_axis=(math.cos(ang), math.sin(ang), 0.0),
            y_axis=(-math.sin(ang), math.cos(ang), 0.0),
        )

    asm = scad.make_assembly_rassembly("four_bar_linkage_asm", name="四连杆机构")
    asm = scad.add_component_rassembly(
        asm, frame, "frame", scad.identity_placement_rplacement(), name="机架"
    )
    asm = scad.add_component_rassembly(
        asm, crank, "crank", bar_placement(0.0, 0.0, 0.0, th2), name="曲柄"
    )
    asm = scad.add_component_rassembly(
        asm,
        rocker,
        "rocker",
        bar_placement(frame_len, 0.0, 0.0, th4),
        name="摇杆",
    )
    asm = scad.add_component_rassembly(
        asm, coupler, "coupler", bar_placement(ax, ay, 0.0, th3), name="连杆"
    )
    asm = scad.add_component_rassembly(
        asm,
        pin_fixed,
        "pin_o2",
        scad.make_placement_rplacement(origin=(0.0, 0.0, 0.0)),
        name="固定销轴O2",
    )
    asm = scad.add_component_rassembly(
        asm,
        pin_fixed,
        "pin_o4",
        scad.make_placement_rplacement(origin=(frame_len, 0.0, 0.0)),
        name="固定销轴O4",
    )
    asm = scad.add_component_rassembly(
        asm,
        pin_moving,
        "pin_a",
        scad.make_placement_rplacement(origin=(ax, ay, 0.0)),
        name="活动销轴A",
    )
    asm = scad.add_component_rassembly(
        asm,
        pin_moving,
        "pin_b",
        scad.make_placement_rplacement(origin=(bx, by, 0.0)),
        name="活动销轴B",
    )
    return (asm,)


if __name__ == "__main__":
    app.run()
