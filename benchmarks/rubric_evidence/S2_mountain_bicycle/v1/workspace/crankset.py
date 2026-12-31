# /// script
# requires-python = ">=3.10"
# dependencies = ["simplecadapi"]
#
# [tool.simplecadapi]
# id = "crankset"
# revision = "1.1.0"
# ///
import marimo

app = marimo.App()


@app.cell
def _():
    import simplecadapi as scad

    return (scad,)


@app.cell
def _():
    crank_len = 170.0
    return (crank_len,)


@app.cell
def _():
    gear_module = 4.0
    return (gear_module,)


@app.cell
def _():
    z_front = 32
    return (z_front,)


@app.cell
def _():
    chainline = 45.0
    return (chainline,)


@app.cell
def _(chainline, crank_len, gear_module, scad, z_front):
    # ---- datum: 局部原点=中轴中心, 轴线沿 +Y; 右曲柄沿 +X, 左曲柄沿 -X ----
    # 链条外侧面 y = chainline + 4.14 (链板), 曲柄臂内侧面取 y = 52 → 2.9mm 侧隙
    arm_t = 12.0        # 曲柄臂厚度
    arm_y = 58.0        # 曲柄臂中心 (内侧面 52, 外侧面 64, 与踏板内端面 64.5 对接)
    solids = []
    # 中轴
    solids.append(
        scad.make_cylinder_rsolid(
            radius=15.6, height=124.0, bottom_face_center=(0.0, -62.0, 0.0), axis=(0.0, 1.0, 0.0)
        )
    )
    # 右曲柄 (驱动侧)
    solids.append(
        scad.make_box_rsolid(
            crank_len, arm_t, 22.0, bottom_face_center=(crank_len / 2.0, arm_y - arm_t / 2.0, -11.0)
        )
    )
    # 左曲柄 (180° 相位)
    solids.append(
        scad.make_box_rsolid(
            crank_len, arm_t, 22.0, bottom_face_center=(-crank_len / 2.0, -arm_y - arm_t / 2.0, -11.0)
        )
    )
    # 前牙盘 (标准渐开线齿轮, 中心面 y = chainline, 位于曲柄臂内侧)
    ring = scad.std.gear.make_spur_gear_rsolid(
        n_teeth=int(z_front), module=float(gear_module), gear_height=4.0
    )
    ring = scad.rotate_shape(ring, -90.0, axis=(1.0, 0.0, 0.0))
    ring = scad.translate_shape(ring, (0.0, chainline - 2.0, 0.0))
    solids.append(ring)
    # 盘爪 (自牙盘平面伸至曲柄臂内侧面, 与二者均有实体重叠)
    solids.append(
        scad.make_cylinder_rsolid(
            radius=40.0,
            height=8.5,
            bottom_face_center=(0.0, chainline, 0.0),
            axis=(0.0, 1.0, 0.0),
        )
    )

    body = scad.union_rsolid(*solids)
    part = scad.make_part_rpart("crankset", body, name="牙盘曲柄组")
    part = scad.set_body_appearance_rpart(part, color=(0.70, 0.72, 0.76), name="牙盘曲柄组")
    return (part,)


if __name__ == "__main__":
    app.run()
