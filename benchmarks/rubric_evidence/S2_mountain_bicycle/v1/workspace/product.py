# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "bicycle_asm"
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
    crank_angle = 0.0
    return (crank_angle,)


@app.cell
def _():
    crank_phase_deg = 90.0
    return (crank_phase_deg,)


@app.cell
def _():
    wheel_r = 330.0
    wheelbase = 1050.0
    bb_x = 430.0
    bb_z = 285.0
    chainline = 45.0
    gear_module = 4.0
    z_front = 32
    z_rear = 16
    crank_len = 170.0
    seat_angle_deg = 73.0
    head_angle_deg = 67.0
    seat_tube_len = 470.0
    seatpost_len = 170.0
    tire_minor = 26.0
    n_spokes_side = 8
    grip_len = 100.0
    pedal_len = 98.0
    pedal_w = 56.0
    pedal_y = 64.5
    return (
        bb_x,
        bb_z,
        chainline,
        crank_len,
        gear_module,
        grip_len,
        head_angle_deg,
        n_spokes_side,
        pedal_len,
        pedal_w,
        pedal_y,
        seat_angle_deg,
        seat_tube_len,
        seatpost_len,
        tire_minor,
        wheel_r,
        wheelbase,
        z_front,
        z_rear,
    )


@app.cell
def _(
    bb_x,
    bb_z,
    chainline,
    crank_len,
    gear_module,
    grip_len,
    head_angle_deg,
    n_spokes_side,
    pedal_len,
    pedal_w,
    scad,
    seat_angle_deg,
    seat_tube_len,
    seatpost_len,
    tire_minor,
    wheel_r,
    wheelbase,
    z_front,
    z_rear,
):
    # ---- 静态零件加载 (与 crank_angle 解耦) ----
    frame = scad.use(
        "frame.py",
        wheel_r=wheel_r,
        wheelbase=wheelbase,
        bb_x=bb_x,
        bb_z=bb_z,
        seat_angle_deg=seat_angle_deg,
        head_angle_deg=head_angle_deg,
        seat_tube_len=seat_tube_len,
    )
    fork = scad.use("fork.py", wheel_r=wheel_r, wheelbase=wheelbase, head_angle_deg=head_angle_deg)
    handlebar = scad.use(
        "handlebar.py", wheel_r=wheel_r, wheelbase=wheelbase, head_angle_deg=head_angle_deg
    )
    grip = scad.use("grip.py", grip_len=grip_len)
    seatpost = scad.use(
        "seatpost.py",
        bb_x=bb_x,
        bb_z=bb_z,
        seat_angle_deg=seat_angle_deg,
        seat_tube_len=seat_tube_len,
        seatpost_len=seatpost_len,
    )
    saddle = scad.use(
        "saddle.py",
        bb_x=bb_x,
        bb_z=bb_z,
        seat_angle_deg=seat_angle_deg,
        seat_tube_len=seat_tube_len,
        seatpost_len=seatpost_len,
    )
    wheel_rim = scad.use(
        "wheel_rim.py", wheel_r=wheel_r, tire_minor=tire_minor, n_spokes_side=n_spokes_side
    )
    wheel_tire = scad.use("wheel_tire.py", wheel_r=wheel_r, tire_minor=tire_minor)
    crankset = scad.use(
        "crankset.py",
        crank_len=crank_len,
        gear_module=gear_module,
        z_front=z_front,
        chainline=chainline,
    )
    cog = scad.use("cog.py", gear_module=gear_module, z_rear=z_rear)
    pedal = scad.use("pedal.py", pedal_len=pedal_len, pedal_w=pedal_w)
    chain_link = scad.use("chain_link.py", gear_module=gear_module, chainline=chainline)
    return (
        chain_link,
        cog,
        crankset,
        fork,
        frame,
        grip,
        handlebar,
        pedal,
        saddle,
        seatpost,
        wheel_rim,
        wheel_tire,
    )


@app.cell
def _(bb_x, bb_z, gear_module, math, wheel_r, z_front, z_rear):
    # ---- 链条闭环几何: 前后分度圆外公切线 + 包角弧 ----
    cr = (0.0, wheel_r)
    cf = (bb_x, bb_z)
    rr = 0.5 * gear_module * z_rear
    rf = 0.5 * gear_module * z_front
    dx, dz = cf[0] - cr[0], cf[1] - cr[1]
    d = math.hypot(dx, dz)
    ux, uz = dx / d, dz / d
    vx, vz = -uz, ux
    kk = (rr - rf) / d
    ss = math.sqrt(max(0.0, 1.0 - kk * kk))
    nux, nuz = kk * ux + ss * vx, kk * uz + ss * vz
    ndx, ndz = kk * ux - ss * vx, kk * uz - ss * vz
    Tr_u = (cr[0] + rr * nux, cr[1] + rr * nuz)
    Tf_u = (cf[0] + rf * nux, cf[1] + rf * nuz)
    Tr_d = (cr[0] + rr * ndx, cr[1] + rr * ndz)
    Tf_d = (cf[0] + rf * ndx, cf[1] + rf * ndz)
    a_ru = math.atan2(nuz, nux)
    a_rd = math.atan2(ndz, ndx)
    while a_rd <= a_ru:
        a_rd += 2.0 * math.pi
    a_fd = math.atan2(ndz, ndx)
    a_fu = math.atan2(nuz, nux)
    while a_fu <= a_fd:
        a_fu += 2.0 * math.pi
    L1 = math.hypot(Tr_u[0] - Tf_u[0], Tr_u[1] - Tf_u[1])
    L2 = rr * (a_rd - a_ru)
    L3 = math.hypot(Tf_d[0] - Tr_d[0], Tf_d[1] - Tr_d[1])
    L4 = rf * (a_fu - a_fd)
    L = L1 + L2 + L3 + L4
    n_links = int(round(L / (math.pi * gear_module)))
    p_eff = L / n_links
    return (
        L1, L2, L3, L, Tf_d, Tf_u, Tr_d, Tr_u,
        a_fd, a_fu, a_rd, a_ru, cr, cf, n_links, p_eff, rf, rr,
    )


@app.cell
def _(
    L, L1, L2, L3, Tf_d, Tf_u, Tr_d, Tr_u, a_fd, a_fu, a_rd, a_ru, cf, cr, math, rf, rr
):
    # s 增大 = 沿"上弦(前→后) → 后弧 → 下弦(后→前) → 前弧"的环路方向
    def chain_at(s):
        s = s % L
        if s <= L1:
            t = s / L1
            px = Tf_u[0] + t * (Tr_u[0] - Tf_u[0])
            pz = Tf_u[1] + t * (Tr_u[1] - Tf_u[1])
            tx, tz = (Tr_u[0] - Tf_u[0]) / L1, (Tr_u[1] - Tf_u[1]) / L1
        elif s <= L1 + L2:
            a = a_ru + (s - L1) / rr
            px, pz = cr[0] + rr * math.cos(a), cr[1] + rr * math.sin(a)
            tx, tz = -math.sin(a), math.cos(a)
        elif s <= L1 + L2 + L3:
            t = (s - L1 - L2) / L3
            px = Tr_d[0] + t * (Tf_d[0] - Tr_d[0])
            pz = Tr_d[1] + t * (Tf_d[1] - Tr_d[1])
            tx, tz = (Tf_d[0] - Tr_d[0]) / L3, (Tf_d[1] - Tr_d[1]) / L3
        else:
            a = a_fd + (s - L1 - L2 - L3) / rf
            px, pz = cf[0] + rf * math.cos(a), cf[1] + rf * math.sin(a)
            tx, tz = -math.sin(a), math.cos(a)
        n = math.hypot(tx, tz)
        return px, pz, tx / n, tz / n

    return (chain_at,)


@app.cell
def _(
    bb_x,
    bb_z,
    chain_at,
    chain_link,
    chainline,
    cog,
    crank_angle,
    crank_len,
    crank_phase_deg,
    crankset,
    fork,
    frame,
    grip,
    handlebar,
    math,
    n_links,
    p_eff,
    pedal,
    pedal_y,
    rf,
    saddle,
    scad,
    seatpost,
    wheel_r,
    wheel_rim,
    wheel_tire,
    wheelbase,
    z_front,
    z_rear,
):
    # ---- 装配 (运动学) ----
    # 基准: +X=前进方向, +Z=向上, Y=横向(驱动侧在 +Y);
    # th>0 = 向前踩踏(绕 +Y 正转)。crank_phase_deg 为静止姿态相位:
    # 取 90° 使 rest pose 下曲柄竖直(右曲柄朝下、左曲柄朝上),
    # 避免左曲柄/脚踏停在后三角内与后下叉、链条下弦在投影上混淆。
    th = math.radians(crank_angle + crank_phase_deg)
    tw = th * z_front / z_rear          # 后飞轮/轮组转动角
    ds = -rf * th                        # 链条沿 s 反方向推进(上弦向前走)
    rot_y = lambda a: (math.cos(a), 0.0, -math.sin(a))   # 绕 +Y 正转 a 的 x 轴
    ident = scad.make_placement_rplacement(origin=(0.0, 0.0, 0.0))

    asm = scad.make_assembly_rassembly("bicycle_asm", name="自行车总成")
    asm = scad.add_component_rassembly(asm, frame, "frame", ident, name="车架")
    asm = scad.add_component_rassembly(asm, fork, "fork", ident, name="前叉")
    asm = scad.add_component_rassembly(asm, handlebar, "handlebar", ident, name="车把把立")
    asm = scad.add_component_rassembly(asm, seatpost, "seatpost", ident, name="座管")
    asm = scad.add_component_rassembly(asm, saddle, "saddle", ident, name="坐垫")

    # 把套 (沿车把两端后掠段切向, 关于 X-Z 平面对称)
    bx, by = -25.0 / 161.9, 160.0 / 161.9
    asm = scad.add_component_rassembly(
        asm,
        grip,
        "grip_r",
        scad.make_placement_rplacement(
            origin=(905.0, 240.0, 950.0), x_axis=(by, -bx, 0.0), y_axis=(bx, by, 0.0)
        ),
        name="右把套",
    )
    asm = scad.add_component_rassembly(
        asm,
        grip,
        "grip_l",
        scad.make_placement_rplacement(
            origin=(905.0, -240.0, 950.0), x_axis=(by, bx, 0.0), y_axis=(bx, -by, 0.0)
        ),
        name="左把套",
    )

    # 前后轮组 (随传动同向滚动)
    wpl = lambda wx: scad.make_placement_rplacement(
        origin=(wx, 0.0, wheel_r), x_axis=rot_y(tw), y_axis=(0.0, 1.0, 0.0)
    )
    for cid, wx in (("wheel_r_rim", 0.0), ("wheel_f_rim", wheelbase)):
        asm = scad.add_component_rassembly(asm, wheel_rim, cid, wpl(wx), name="轮圈轮组")
    for cid, wx in (("wheel_r_tire", 0.0), ("wheel_f_tire", wheelbase)):
        asm = scad.add_component_rassembly(asm, wheel_tire, cid, wpl(wx), name="轮胎")

    # 传动: 牙盘曲柄组 (驱动角 th) + 后飞轮 (齿数比同步 tw)
    asm = scad.add_component_rassembly(
        asm,
        crankset,
        "crankset",
        scad.make_placement_rplacement(
            origin=(bb_x, 0.0, bb_z), x_axis=rot_y(th), y_axis=(0.0, 1.0, 0.0)
        ),
        name="牙盘曲柄组",
    )
    asm = scad.add_component_rassembly(
        asm,
        cog,
        "cog",
        scad.make_placement_rplacement(
            origin=(0.0, chainline, wheel_r), x_axis=rot_y(tw), y_axis=(0.0, 1.0, 0.0)
        ),
        name="后飞轮",
    )

    # 左右脚踏 (位于曲柄末端, 保持水平, 相差 180° 相位)
    asm = scad.add_component_rassembly(
        asm,
        pedal,
        "pedal_r",
        scad.make_placement_rplacement(
            origin=(bb_x + crank_len * math.cos(th), pedal_y, bb_z - crank_len * math.sin(th))
        ),
        name="右踏板",
    )
    asm = scad.add_component_rassembly(
        asm,
        pedal,
        "pedal_l",
        scad.make_placement_rplacement(
            origin=(bb_x - crank_len * math.cos(th), -pedal_y, bb_z + crank_len * math.sin(th)),
            x_axis=(-1.0, 0.0, 0.0),
            y_axis=(0.0, -1.0, 0.0),
        ),
        name="左踏板",
    )

    # 分节可动链条 (链节沿环路随驱动角同步推进)
    for k in range(n_links):
        px, pz, tx, tz = chain_at(k * p_eff + ds)
        asm = scad.add_component_rassembly(
            asm,
            chain_link,
            f"chain_link_{k}",
            scad.make_placement_rplacement(
                origin=(px, 0.0, pz), x_axis=(tx, 0.0, tz), y_axis=(0.0, 1.0, 0.0)
            ),
            name=f"链节{k + 1}",
        )

    return (asm,)


if __name__ == "__main__":
    app.run()
