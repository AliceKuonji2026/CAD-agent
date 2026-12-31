# Project 3 CAD 智能体评测与可核查交付报告

> 对应《Project 3 CAD 智能体评分标准》逐项核查索引。全部核心案例均由**真实在线大模型（DeepSeek `deepseek-v4-flash` + Gemini `gemini-3.8-flash` 视觉模型）+ SimpleCADAPI (`2.3.0.post1`) + OpenAI Agents SDK Harness** 实测产出，且**全部采用纯日常自然语言输入**（无任何专业 API 名、`.py` 文件名或数学公式提示）。轻量可核查证据包位于 [`benchmarks/rubric_evidence/`](../benchmarks/rubric_evidence/)（总计 **3.54 MB**）。

---

## 一、评分表逐项证据索引

| 评分项 | 分值 | 对应证据目录 / 文件 |
|---|---:|---|
| 一、平台运行（部署、新任务建模、状态反馈） | 15 | [`README.md`](../README.md)、[`CAD_Studio.pyw`](../CAD_Studio.pyw)、[`启动 CAD Agent Studio.vbs`](../启动%20CAD%20Agent%20Studio.vbs)、全部 `benchmarks/rubric_evidence/*/meta.json` |
| 二.1 需求澄清（提取尺寸/单位 + 冲突先追问） | 4 | [`E1_clarify_holes_multiturn`](../benchmarks/rubric_evidence/E1_clarify_holes_multiturn/conversation.jsonl)（T1 拦截 `50×50` 板开 `Ø68` 通孔） |
| 二.2 任务编排（Harness / Skill 按需路由） | 4 | [`docs/framework.md`](framework.md)、`cadagent/agents_harness.py`、`cadagent/sca_docs.py` |
| 二.3 自主开发（工具封装 / 流程控制 / 结果校验） | 6 | [`docs/framework.md`](framework.md) 第 4 节 |
| 二.4 检查与修正（实测、修复与复查） | 7 | [`S1_four_bar_linkage`](../benchmarks/rubric_evidence/S1_four_bar_linkage/meta.json)（1 次自动修复后通过）与 [`E1`](../benchmarks/rubric_evidence/E1_clarify_holes_multiturn/) |
| 二.5 执行限制（受限环境、超时、达上限停止） | 4 | `cadagent/sandbox.py`、[`E3_max_repairs_stop`](../benchmarks/rubric_evidence/E3_max_repairs_stop/conversation.jsonl)（`max_repairs=1` 优雅停止） |
| 三、SimpleCADAPI 建模（实际调用、操作、可复现） | 15 | `simplecadapi==2.3.0.post1`，全部 `meta.json` 含 `sca_invocation` 与 `versions` |
| 四.1–4.3 实体质量 / 尺寸定位 / 通孔盲孔完整性 | 15 | `E1`、`E2`、`S1`、`S2`、`B1-A`、`B1-B`（共 5 类以上不同结构） |
| 四.4 建模复杂度（**10 分档：纯口语关联约束联动**） | 10 | [`E2_coupled_shaft_bushing`](../benchmarks/rubric_evidence/E2_coupled_shaft_bushing/)（`把轴加粗到 28 毫米` → 法兰外径同步 `60.4 → 68.4 mm` 且零干涉） |
| 五.1 参数化建模 | 5 | 全部 `vN/model.py` + `params.json` + E2 **0 Token** 口语改参重建 |
| 五.2 多轮修改（改尺寸 + 增局部特征 + 保留原条件） | 6 | E1（T2→T3 新增 4 盲孔并保留外形与通孔）+ E2（口语加粗轴径）+ S1（曲柄长度改成 34mm） |
| 五.3 文件交付（零依赖独立重建 + STEP 重开一致） | 4 | [`docs/deliverables_verify.md`](deliverables_verify.md) + 前端导出 **`parametric_source.zip`** |
| 六、测试与提交材料 | 5 | 本报告 + [`docs/framework.md`](framework.md) + [`docs/infra_ab_report.md`](infra_ab_report.md) |
| 七、加分项：**图文联合建模（+5）** | +5 | [`B1_vision_round_2holes`](../benchmarks/rubric_evidence/B1_vision_round_2holes/) + [`B1_vision_rect_4holes_boss`](../benchmarks/rubric_evidence/B1_vision_rect_4holes_boss/)（同句口语换图几何剧变） |
| 七、加分项：**Infra 优化（+5）** | +5 | [`docs/infra_ab_report.md`](infra_ab_report.md)（同任务真实 DeepSeek 配对复测） |

---

## 二、多结构实测汇总表（全纯自然语言输入）

| 案例 / 会话目录 | 自然语言输入与目标 | 版本 | 结果 | 耗时 (s) | 修复次数 | 体积 (mm³) | 通孔 / 盲孔 | 总 Token | 独立重建偏差 |
|---|---|---:|:---:|---:|---:|---:|---|---:|---|
| `E1_clarify_holes_multiturn` (`s_20261231_104013_d4d80d`) | 冲突追问 → `100×100×16` 中心 `Ø30` 通孔 → 增 4×`Ø8×8` 盲孔 | v3 | ✅ | 34.1 | 0 | 147,081.77 | 1 / 4 | 52,889 | `0.0% / 0.0 mm` |
| `E2_coupled_shaft_bushing` (`s_20261231_111443_67855f`) | `"做一根带台阶的轴和配套的法兰轴套，套在一起，轴粗 20 毫米"` → `"把轴加粗到 28 毫米"` | v2 | ✅ | 89.2 | 0 | 130,747.17 | 1 / 2 | 85,476 | `0.0% / 0.0 mm` |
| `S1_four_bar_linkage` (`s_20261227_162736_605a95`) | `"做一个工作中的四连杆机构"` → `"把曲柄长度改成 34 毫米"`（8 实体零穿模） | v3 | ✅ | 508.5 | 1 | 29,855.99 | 14 / 6 | 737,713 | `0.0% / 0.0 mm` |
| `S2_mountain_bicycle` (`s_20261227_161229_1a3a7f`) | `"帮我建一辆自行车模型"`（108 实体含 93 节闭环链条） | v1 | ✅ | 891.1 | 0 | 14,944,623.65 | — | 2,655,061 | —（大装配 `model.step` 留本地） |
| `B1_vision_round_2holes` (`s_20261231_111629_564890`) | `"照着这张图帮我做个宽 10 厘米、厚 1 厘米左右的金属安装件"` + **图 A（圆盘双孔）** | v2 | ✅ | 64.5 | 0 | 73,316.20 | 2 / 0 | 87,265 | `0.0% / 0.0 mm` |
| `B1_vision_rect_4holes_boss` (`s_20261231_111735_56ecc9`) | **同一句大白话** + **图 B（圆角方板四孔+中央凸台）** | v2 | ✅ | 133.9 | 0 | 80,204.31 | 4（目视贯通） | 235,705 | `0.0% / 0.0 mm` |
| `E3_max_repairs_stop` (`s_20261231_104329_21d750`) | 执行限制验证：`max_repairs=1` 不可满足目标 | v2 | ❌（预期停止） | 10.0 | 1 | — | — | 8,173 | 达上限优雅停止 |

### 关键几何精度核验
1. **E1 通孔/盲孔理论对比**：
   - `v2`（仅中心 `Ø30` 通孔）：理论体积 $100\times 100\times 16 - \pi\times 15^2\times 16 = 148690.266\ \text{mm}^3$，实测 `148690.27 mm³`（误差 `<0.01 mm³`）。
   - `v3`（增 4 个 `Ø8×8` 盲孔）：理论体积 $148690.266 - 4\times\pi\times 4^2\times 8 = 147081.771\ \text{mm}^3$，实测 `147081.77 mm³`（误差 `<0.01 mm³`），`through_hole_count=1, blind_hole_count=4`。
2. **E2 纯日常口语复杂度 10 分档关联约束改参前后对比**：
   - `v1`（`"做一根带台阶的轴和配套的法兰轴套，套在一起，轴粗 20 毫米"`）：`flange_bushing` + `stepped_shaft`，包围盒 `[-30.2, -30.2, -8.0, 30.2, 30.2, 98.0]`（法兰外径 **60.4 mm**），零干涉通过。
   - `v2`（`"把轴加粗到 28 毫米"`，命中 **0 Token** 确定性重编译）：包围盒 `[-34.2, -34.2, -8.0, 34.2, 34.2, 98.0]`（法兰外径 **68.4 mm**，恰好随轴径同步联动 **+8.0 mm**），轴向总高保持 `[-8.0, 98.0]` 不变，零干涉通过。

---

## 三、加分项实测（两项均已完成真实在线验证，合计上限 +5 分）

### 1. 图文联合建模（+5 分，真实 `gemini-3.8-flash` + `deepseek-v4-flash`）
同一句完全不含外形、孔数和凸台描述的纯大白话：`"照着这张图帮我做个宽 10 厘米、厚 1 厘米左右的金属安装件"`：

| 组别 | 参考图（文字未说明的特征） | VLM 提取结果（`gemini-3.8-flash`） | 实际生成 3D 几何（`bbox` / 体积 / 特征） | 四视图 |
|---|---|---|---|---|
| 图 A | [`img_a_round_2holes.png`](../benchmarks/vision_inputs/img_a_round_2holes.png)（正圆盘 + 水平对称 2 通孔） | `圆形板件 + 沿水平中心线对称2个圆形通孔`，估 `Ø100×10mm` | `[-50..50, -50..50, 0..10]`，`73,316.20 mm³`，**2 个贯通圆孔** | [`views_4panel.png`](../benchmarks/rubric_evidence/B1_vision_round_2holes/v2/views_4panel.png) |
| 图 B | [`img_b_rect_4holes_boss.png`](../benchmarks/vision_inputs/img_b_rect_4holes_boss.png)（圆角方板 + 四角 4 通孔 + 中央阶梯凸台） | `圆角矩形底板 + 四角4通孔 + 正中同心阶梯凸台`，估 `100×80×10mm，凸台总高15mm` | `[-50..50, -40..40, 0..15]`，`80,204.31 mm³`，**四角 4 孔目视贯通 + 中央阶梯凸台** | [`views_4panel.png`](../benchmarks/rubric_evidence/B1_vision_rect_4holes_boss/v2/views_4panel.png) |

> 注：图 B 中 `metrics.json` 的启发式 `through_hole_count` 因顶面中央凸台抬高了总高（`15mm > 板厚 10mm`）而返回 `0`，但四视图 `top / X-Y` 清晰可见四角 4 孔完全贯通底板；`v2` 的 `model.step` 独立重建偏差同样为 `0.0% / 0.0 mm`。

### 2. Infra 优化 A/B 对照复测（+5 分，真实 `deepseek-v4-flash`）
- 详见 [`docs/infra_ab_report.md`](infra_ab_report.md)：中性四孔安装板配对 2 轮（共 4 次），整体平均总 Token **-20.05%**（输入 **-22.15%**）、平均耗时 **-9.15%**；第 2 轮配对中 `optimized` 实现 **Token -62.5%**、**耗时 -45.7%**。

---

## 四、失败案例与根因分析

- **`E3_max_repairs_stop`（刻意触发执行限制）**：设定 `max_repairs=1` 与不可满足的 `bbox_x=999mm` 约束后，达到重试上限即停止并返回 `status=failed` 与完整诊断（`exit code 1; 未生成非空 STEP 文件; 未生成非空 STL 文件`）。
- **历史关键修复**：OCCT C++ 布尔求交挂死（改为隔离硬超时子进程）、四连杆销轴运动穿模（高密 Catmull-Rom + 固定销大头下置平头截断）、`pythonw.exe` 无控制台下 `marimo` 导入崩溃（入口顶层初始化 UTF-8 `stdin`/`stdout`/`stderr` + 秒开加载页）。
