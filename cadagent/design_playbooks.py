"""Automatic domain design playbooks injected for casual natural-language requests.

Human users write short prompts like "做一个自行车" or "生成一个手机支架".
This module expands those intents internally into proven SimpleCADAPI Marimo
workspace blueprints, exact verified API calls, Z-layer clearance budgets, and
kinematic Placement recipes without requiring expert prompting from the user.
"""

from __future__ import annotations

import re

_PLAYBOOKS: list[tuple[str, re.Pattern[str], str]] = [
    (
        "bicycle",
        re.compile(r"(自行车|山地车|公路车|单车|脚踏车|bike|bicycle|mountain_bike)", re.I),
        """### 自行车 / 山地车工程装配蓝图（高完成度与可动链条齿轮传动）
- **文件拆分（全部静态 `scad.use(...)` 放入独立 `@app.cell`，与 `crank_angle` 解耦）**：
  - `frame.py`（菱形前三角+后上下叉+五通壳+头管）、`fork.py`（山地避震前叉或双肩前叉+刹车桥+钩爪）、`handlebar.py`（把立+燕把）、`grip_l.py`/`grip_r.py`、`seatpost.py`、`saddle.py`（多截面光滑 `loft_rsolid` 人体工学坐垫）、`wheel_f.py`/`wheel_r.py`（轮廓轮胎+轮圈+花鼓+交叉辐条；山地车建议厚胎面外径≈660mm 并用独立环形花纹或加粗胎体）、`crankset.py`（中轴+左右曲柄+盘爪+前牙盘）、`cog.py`（后飞轮，山地车可设多片飞轮塔轮）、`pedal_l.py`/`pedal_r.py`、`chain_link.py`（单节可动滚子链条）、`product.py`。
- **齿轮标准件唯一正确签名**：必须调用 `scad.std.gear.make_spur_gear_rsolid(n_teeth=z, module=m, gear_height=4.0)`（**切勿调用 `scad.make_spur_gear_rsolid`**）。
- **真交互滚子链条（严禁做成一整块静止飘带！）**：
  1. 单独创建 `chain_link.py`：局部原点 `(0, 0, 0)`，`+X` 沿链条切向、`+Y` 为链条线（`chainline = 45.0`）、`+Z` 朝链环外侧；包含圆柱滚子（居中 `(0, chainline, 0)`，`axis=(0,1,0)`，`radius = 0.5*module` 附近 `~2.0mm` 落入齿谷）+ 左右双跨骑链板（位于 `y = chainline ± 3.3`，厚 `1.6mm`，内侧保留 `0.4~0.6mm` 轴向间隙避让 `y = chainline ± 2.0` 的齿轮齿片），导出 `make_part_rpart("chain_link", body, name="链节")`。
  2. 在 `product.py` 计算前牙盘 `(bb_x, bb_z)` 分度圆 `rp1 = 0.5*m*z1` 与后飞轮 `(0, wheel_r)` 分度圆 `rp2 = 0.5*m*z2` 的外公切线 + 包角闭环总长 `L`，取整数链节 `N = round(L / p_pitch)`（微调单节步距 `p_eff = L / N` 使首尾完美闭合）。
  3. 依据驱动角 `th = math.radians(crank_angle)` 计算链条弧长位移 `ds = rp1 * th`，将第 `k=0..N-1` 个链节按 `s_k = (k * p_eff + ds) % L` 沿着“下切段/上切段/前后圆弧”精确算出位置 `(px, pz)` 与切向 `(tx, tz)`，调用 `add_component_rassembly(asm, chain_link, f"chain_link_{k}", make_placement_rplacement(origin=(px, 0.0, pz), x_axis=(tx, 0.0, tz), y_axis=(0.0, 1.0, 0.0)), name=f"链节 {k+1}")`。
  4. **齿轮同步相位锁定**：`crankset` 使用 `x_axis=(cos(th), 0, -sin(th))` 顺时针推进，后飞轮与后轮旋转角 `tw = th * z_front / z_rear + rear_phase`（确保前后链节滚子同时落入齿谷，避免链条与齿尖严重穿模），前轮按同线速度旋转，脚踏位于曲柄末端保持水平 `Placement(origin=(bb_x ± crank_len*cos(th), ±63, bb_z ∓ crank_len*sin(th)))`。
- **防超时截断纪律**：每个零件编写后精简思考并直接写入；总装暴露 `crank_angle = 0.0`。""",
    ),
    (
        "four_bar",
        re.compile(r"(四连杆|连杆机构|曲柄摇杆|曲柄滑块|linkage|four[-_ ]?bar)", re.I),
        """### 平面四连杆机构装配蓝图（零穿模错层 + 运动不偏轴）
- **文件拆分**：`ground_frame.py`、`crank.py`、`coupler.py`、`rocker.py`、`pin_fixed.py`（固定铰链销轴）、`pin_moving.py`（活动铰链销轴）、`product.py`。
- **零穿模错层 Z 向布局（严格遵守）**：
  - `ground_frame`：底板 `z ∈ [-22, -12]`，两固定支座上升至 `post_top = -(crank_t/2 + 0.8)`（支座半径 `post_r <= 12`，且须满足 `crank_len > post_r + pin_r + 4.0` 与全转角连杆扫掠避让）。
  - `crank`（局部原点 `O2`）与 `rocker`（局部原点 `O4`）：中层 `z ∈ [-crank_t/2, +crank_t/2]`，铰孔半径 `pin_d/2 + 0.35`。
  - `coupler`（局部原点 `A`，`+X` 指向 `B`）：上层 `z ∈ [+crank_t/2 + 1.0, +crank_t/2 + 1.0 + coupler_t]`（与下层保留 `1.0mm` 轴向间隙）。
  - **`pin_fixed`（关键避让！）**：帽子/大头位于**底部**（贴机架底板下表面 `z < -22`），柱身只穿过机架与中层曲柄/摇杆并在 `z = +crank_t/2 - 0.1` 处**平头截断（严禁在顶部做大圆头突入 `coupler` 的 `z >= +crank_t/2 + 1.0` 层，否则连杆转过 `O2`/`O4` 上方必穿模！）**。
  - **`pin_moving`**：帽子位于**顶部**（压在 `coupler` 上方 `z > coupler_top + 0.3`），柱身向下终止于 `z = -(crank_t/2 + 0.5)`（不接触底板）。
- **Grashof 曲柄摇杆整周可转条件**：默认 `crank_len + ground_len < coupler_len + rocker_len`（如 `ground_len=120, crank_len=38, coupler_len=105, rocker_len=80`），保证 `crank_angle ∈ 0..360°` 连续可解无死点。
- **静态加载与纯 Placement 驱动**：所有 `scad.use(...)` 不接收 `crank_angle`，在 `product.py` 最后 cell 用闭环余弦定理求 `(ax, ay), (bx, by), th3, th4` 并通过 `make_placement_rplacement` 定位各连杆与 4 根销轴；随后用 `run_notebook` 检查静态及多姿态（如 `demo/crank_angle=120, 240`）零干涉。""",
    ),
    (
        "robot_arm",
        re.compile(r"(机械臂|机器人手臂|机械手|六轴|6轴|robot[-_ ]?arm|manipulator)", re.I),
        """### 多轴工业机械臂工程装配蓝图
- **7 个独立 Marimo 零件**：`arm_base.py`（带安装法兰孔）、`arm_turret.py`（回转腰座 J1）、`arm_upper.py`（双耳叉座大臂 J2）、`arm_forearm.py`（小臂 J3）、`arm_wrist_pitch.py`（腕部俯仰 J4/J5）、`arm_wrist_roll.py`（腕部旋转法兰 J6）、`arm_gripper.py`（双指平行夹爪）+ `product.py`。
- **局部原点与正运动学链**：每个连杆零件在自身 `.py` 内以**输入关节中心为 `(0,0,0)`** 建模，关节叉耳轴向两侧留 `>= 1.0mm` 装配间隙防止摆动刮擦。
- **双模式驱动参数**：在 `product.py` 暴露 `demo_phase = 0.0`（用正余弦平滑驱动 J1~J6 协调摆动演示）与 `j1_deg..j6_deg`、`gripper_open`，所有 `scad.use(...)` 放入独立静态 cell，末 cell 通过 `Placement` 矩阵级联组装。
- **零初相偏移铁律（严防静态错位穿模！）**：`demo_phase = 0.0` 时所有关节的演示附加角必须严格等于 `0.0`（只能用 `A * math.sin(math.radians(k * demo_phase))`，**严禁**写 `sin(radians(demo_phase + 55))` 或 `cos(radians(demo_phase))` 等在 `demo_phase=0` 处非零的相位偏移，否则默认姿态与零件建模基准角不一致必引发耳座/连杆穿模！）。
- **跨关节推杆/液压缸两点铰接定位**：若带升降液压缸或辅助推杆，缸筒后端耳环必须锚定在腰座旋转系 `r0` 的固定耳轴孔中心 `P_rear`，前端指向大臂系 `r2` 的耳轴孔中心 `P_front`，以 `unit(P_front - P_rear)` 作为液压缸局部 `+X` 轴方向（切勿把后端耳环绑进大臂 `r2` 坐标系随大臂绕肩轴公转！）。""",
    ),
    (
        "phone_stand",
        re.compile(r"(手机支架|平板支架|桌面支架|看视频.*支架|phone_stand|phone[-_ ]?stand|tablet[-_ ]?stand)", re.I),
        """### 桌面手机支架工业级多部件装配蓝图（禁止做成粗糙单块斜板）
- **多部件拆件（Marimo 工作区）**：至少拆分为 4 个协调实体零件（按阳极氧化铝合金 + 深灰防滑硅胶双色配色）：
  1. `base_plate.py`：配重底座板（圆角矩形或跑道形底座 + 上表面收边台阶或倒角 + 底部防滑垫槽），颜色 `(0.76, 0.78, 0.82)`；
  2. `support_arm.py`：倾斜铝制支撑主臂（按支撑角度 `angle` 后倾 `55°~75°`，两侧圆角加强轮廓 + 中部腰形理线走线孔），与底座底部/背板留装配嵌合余量；
  3. `backrest_cradle.py`：前侧手机背板与双侧弧形防掉托唇（倒圆角背板 + 左右对称圆润托钩，中间留清晰 `notch_w` 充电线避让缺口，托钩内深度适配带壳手机 `12~14mm` 厚度）；
  4. `silicone_pad.py`：深灰防滑硅胶垫片（嵌入背板正面贴合区、托唇内侧与底座底面），颜色 `(0.18, 0.20, 0.23)`；
  5. `product.py`：通过 `scad.use(...)` 组装为 `Assembly`，暴露关键尺寸参数 `base_w`, `base_d`, `base_t`, `support_h`, `angle`, `lip_h`, `notch_w`。
- **质感纪律**：所有可见外轮廓必须使用 `cad_helpers.rounded_box` 或样条拉伸并安全倒圆/倒角，各零件坐标严格贴合无悬浮。""",
    ),
    (
        "mouse",
        re.compile(r"(鼠标|mouse)", re.I),
        """### 人体工学无线鼠标多部件流线型装配蓝图
- **独立零件**：`bottom_shell.py`（仅占整高 10%~15% 的 `3~4mm` 贴地薄底盘，严禁厚黑砖裙边）、`top_shell.py`（俯视水滴样条 + 侧视前低后高光滑多截面 `loft_rsolid` 穹背，前端切出 `1.2mm` 左右按键分缝与圆角跑道形滚轮槽）、`scroll_wheel.py`（带防滑纹理凸缘的橡胶/金属滚轮，露出顶壳 `4~5mm`）、`side_buttons.py`（紧贴拇指侧弧面的双侧键）、`product.py`。
- **基准统一**：`+X=前端, -X=后端, +Z=上方, Y=0=对称面`，滚轮与分缝都在 `+X` 前端。""",
    ),
    (
        "gear_train",
        re.compile(r"(齿轮|减速器|减速箱|行星|齿条|gear|reducer|planetary)", re.I),
        """### 齿轮啮合与传动系统装配蓝图
- **标准件唯一签名**：使用 `scad.std.gear.make_spur_gear_rsolid(n_teeth=z, module=m, gear_height=h)` 或 `make_helical_gear_rsolid` / `make_spur_ring_gear_rsolid` / `make_spur_rack_rsolid`（切勿使用 `scad.make_*`）。
- **精确中心距与啮合相位**：外啮合中心距 `d = m * (z1 + z2) / 2.0`；主动轮转 `drive_angle`，从动轮转 `-drive_angle * z1 / z2 + 180.0 / z2`（外啮合齿峰对齿槽完美零干涉咬合；多对齿轮另加轴系支架和底座形成固定配合）。
- **静态解耦**：齿轮实体 `.py` 仅做轮体+轴孔+键槽，不依赖 `drive_angle`，全部旋转由 `product.py` `Placement` 驱动。""",
    ),
    (
        "mating_fit",
        re.compile(r"(轴.*套|轴套|轴承座|套在一起|带盖|盒.*盖|插销|活塞|配合)", re.I),
        """### 装配配合与关联约束联动蓝图（零穿模随动改参）
- **文件拆分**：按物理配合零件拆为独立 Marimo `.py` 文件（例如阶梯轴与法兰轴套拆为 `shaft.py`、`bushing.py`、`product.py`；带盖盒拆为 `box_body.py`、`lid.py`、`product.py`）。
- **唯一主配合参数驱动（禁止写死独立配合孔径！）**：
  - 总装 `product.py` 暴露主配合尺寸（如 `shaft_d` / `pin_d` / `box_w`）与配合间隙 `clearance`（默认 `0.4` mm，每侧单边间隙 `0.2` mm）及壁厚参数（如 `bushing_wall = 8.0`）。
  - 被配合件的内径必须由 `inner_d = shaft_d + clearance` 推导，外径由 `outer_d = inner_d + 2.0 * bushing_wall` 推导，法兰外径按 `outer_d + flange_margin` 随动，并通过 `scad.use(...)` 传入子零件。
  - 轴向定位保留明确贴合基准与小间隙（例如阶梯轴轴肩端面与轴套端面留 `0.5 mm` 轴向间隙），保证修改 `shaft_d` 后仍同轴、无悬浮、零干涉。
- **验收**：提交前用 `run_notebook` 检查静态与改大主配合尺寸（如 `shaft_d + 8`）时均零干涉。""",
    ),
    (
        "general_assembly",
        re.compile(r"(装配|机构|传[动输]|导轨|夹具|阀门|减速|泵|电机|发动机|涡轮|无人机|悬架|assembly|mechanism)", re.I),
        """### 通用多部件装配工程蓝图
- **工作区结构**：每个物理零件一个 `.py` Marimo Notebook（含 `# /// script` + `# [tool.simplecadapi]` 头，每个参数独立 `@app.cell`，零件以自身配合接口或转轴为局部原点），在 `product.py` 的独立静态 cell 用 `scad.use(...)` 加载，并在装配 cell 用精确定位坐标拼合，零悬浮、零严重干涉。
- **高效验证**：优先一次写完基础零件后即用 `run_notebook` 验证，避免长时间空想导致输出超长。""",
    ),
]


def match_design_playbook(user_text: str, part_type: str = "") -> tuple[str, str]:
    """Return ``(playbook_id, markdown_guidance)`` matching casual human wording."""
    haystack = f"{user_text or ''}\n{part_type or ''}"
    for pid, pattern, body in _PLAYBOOKS:
        if pattern.search(haystack):
            return pid, body.strip()
    return "", ""
