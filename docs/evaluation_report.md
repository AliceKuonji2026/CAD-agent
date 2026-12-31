# Project 3 CAD 智能体评测与可核查交付报告

> 对应《Project 3 CAD 智能体评分标准》逐项核查索引。全部核心案例均由**真实在线大模型（DeepSeek `deepseek-v4-flash`）+ SimpleCADAPI (`2.3.0.post1`) + OpenAI Agents SDK Harness** 实测产出，轻量可核查证据包位于 [`benchmarks/rubric_evidence/`](../benchmarks/rubric_evidence/)（总计 **2.88 MB**，含完整对话日志、`meta.json`、`plan.json`、`model.py`、`workspace/*.py`、`metrics.json`、`validation.json` 与四视图 PNG）。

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
| 四.1–4.3 实体质量 / 尺寸定位 / 通孔盲孔完整性 | 15 | [`E1`](../benchmarks/rubric_evidence/E1_clarify_holes_multiturn/)、[`E2`](../benchmarks/rubric_evidence/E2_coupled_shaft_bushing/)、[`S1`](../benchmarks/rubric_evidence/S1_four_bar_linkage/)、[`S2`](../benchmarks/rubric_evidence/S2_mountain_bicycle/)（4 类不同结构） |
| 四.4 建模复杂度（**10 分档：关联约束联动**） | 10 | [`E2_coupled_shaft_bushing`](../benchmarks/rubric_evidence/E2_coupled_shaft_bushing/)（`shaft_d: 20 → 28 mm` 后法兰外径同步 `48.4 → 56.4 mm` 且零干涉） |
| 五.1 参数化建模 | 5 | 全部 `vN/model.py` + `params.json` + E2 **0 Token** 改参重建 |
| 五.2 多轮修改（改尺寸 + 增局部特征 + 保留原条件） | 6 | E1（T2→T3 新增 4 盲孔并保留外形与通孔）+ S1（曲柄长度改成 34mm） |
| 五.3 文件交付（零依赖独立重建 + STEP 重开一致） | 4 | [`docs/deliverables_verify.md`](deliverables_verify.md) + 前端导出 **`parametric_source.zip`** |
| 六、测试与提交材料 | 5 | 本报告 + [`docs/framework.md`](framework.md) + [`docs/infra_ab_report.md`](infra_ab_report.md) |
| 七、加分项：Infra 优化（+5） | +5 | [`docs/infra_ab_report.md`](infra_ab_report.md)（同任务真实 DeepSeek 配对复测） |

---

## 二、多结构实测汇总表（覆盖 ≥4 类结构 + 澄清 + 多轮修改 + 失败停止）

| 案例 / 会话目录 | 类别与目标 | 版本 | 结果 | 耗时 (s) | 修复次数 | 体积 (mm³) | 通孔 / 盲孔 | 总 Token | 独立重建偏差 |
|---|---|---:|:---:|---:|---:|---:|---|---:|---|
| `E1_clarify_holes_multiturn` (`s_20261231_104013_d4d80d`) | 方形安装板：冲突追问 → `100×100×16` 中心 `Ø30` 通孔 → 增 4×`Ø8×8` 盲孔 | v3 | ✅ | 34.1 | 0 | 147081.77 | 1 / 4 | 52,889 | `0.0% / 0.0 mm` |
| `E2_coupled_shaft_bushing` (`s_20261231_104109_8097a5`) | 阶梯轴 + 法兰轴套同轴装配（`shaft_d: 20 → 28 mm`） | v2 | ✅ | 125.0 | 0 | 86725.55 | 1 / 2 | 185,006 | `0.0% / 0.0 mm` |
| `S1_four_bar_linkage` (`s_20261227_162736_605a95`) | 平面四连杆机构（纯自然语言 + 改曲柄长 34 mm，8 实体零穿模） | v3 | ✅ | 508.5 | 1 | 29855.99 | 14 / 6 | 737,713 | `0.0% / 0.0 mm` |
| `S2_mountain_bicycle` (`s_20261227_161229_1a3a7f`) | 26 寸山地自行车（纯自然语言，108 实体含 93 节闭环链条） | v1 | ✅ | 891.1 | 0 | 14944623.65 | — | 2,655,061 | —（大装配 `model.step` 留本地） |
| `E3_max_repairs_stop` (`s_20261231_104329_21d750`) | 执行限制验证：`max_repairs=1` 不可满足目标 | v2 | ❌（预期停止） | 10.0 | 1 | — | — | 8,173 | 达上限优雅停止 |

### 关键几何精度核验
1. **E1 通孔/盲孔理论对比**：
   - `v2`（仅中心 `Ø30` 通孔）：理论体积 $100\times 100\times 16 - \pi\times 15^2\times 16 = 148690.266\ \text{mm}^3$，实测 `148690.27 mm³`（误差 `<0.01 mm³`），`through_hole_count=1, blind_hole_count=0`。
   - `v3`（保留外形和通孔，四角增 4 个 `Ø8×8` 盲孔）：理论体积 $148690.266 - 4\times\pi\times 4^2\times 8 = 147081.771\ \text{mm}^3$，实测 `147081.77 mm³`（误差 `<0.01 mm³`），`through_hole_count=1, blind_hole_count=4`。
2. **E2 复杂度 10 分档关联约束改参前后对比**：
   - `v1`（`shaft_d = 20.0`, `clearance = 0.4`, `bushing_wall = 8.0`）：包围盒 `[-24.2, -24.2, 0.0, 24.2, 24.2, 68.0]`（法兰外径 **48.4 mm**），零干涉通过。
   - `v2`（**0 Token** `apply_params({"shaft_d": 28.0})`）：包围盒 `[-28.2, -28.2, 0.0, 28.2, 28.2, 68.0]`（法兰外径 **56.4 mm**，恰好随轴径同步联动 **+8.0 mm**），轴向总高保持 `68.0 mm` 不变，零干涉通过。
3. **零 `cadagent` 依赖独立重建**：[`scripts/verify_deliverables.py`](../scripts/verify_deliverables.py) 在 **`PYTHONPATH=""`** 干净环境下独立执行 `E1/v3`、`E2/v2`、`S1/v3` 的 `model.py`，全部重新生成有效 `model.step`，体积偏差 **`0.0%`**、包围盒偏差 **`0.0 mm`**。

---

## 三、失败案例与根因分析

1. **`E3_max_repairs_stop`（刻意触发执行限制）**：设定 `max_repairs=1` 与不可满足的 `bbox_x=999mm` 约束后，第 1 轮触发自动修复并在修复脚本未成功导出有效 `STEP/STL` 时立即达到重试上限，系统按预期停止并返回 `status=failed` 与完整诊断（`exit code 1; 未生成非空 STEP 文件; 未生成非空 STL 文件`），未出现死循环。
2. **历史开发阶段遇到的典型失败与已落地的工程修复**：
   - **OCCT 布尔求交 C++ 挂死**（自行车车架+前叉）：改为隔离硬超时子进程 `check_notebook_interference_safe`，避免单对求交挂死整个任务。
   - **四连杆销轴运动穿模**：增加高密 72 帧 Catmull-Rom 关键帧插值，并将固定销轴大头下置到机架底板下方、顶部平齐截断不突入连杆层。
   - **无控制台启动（`pythonw.exe`）闪退**：`marimo._messaging.streams` 在导入期读取 `sys.stdin/stdout.encoding`，现已在入口最顶部初始化 UTF-8 标准流并弹出秒开加载页。

---

## 四、加分项实测说明（上限 +5 分）

### 1. Infra 优化 A/B 对照复测（`docs/infra_ab_report.md`）
- **评测脚本**：[`scripts/eval_infra_ab.py`](../scripts/eval_infra_ab.py)，真实 DeepSeek (`deepseek-v4-flash`)，相同中性任务（`100×80×12` 四孔安装板 → 改厚 `18 mm`），配对 2 轮（共 4 次）：
  - **整体平均**：总 Token 下降 **20.05%**（`137,208 → 109,698`），输入 Token 下降 **22.15%**（`128,481 → 100,021`），平均耗时缩短 **9.15%**（`64.66s → 58.74s`）。
  - **第 2 轮配对表现**：`baseline` `160,095 tok / 66.6s` vs `optimized` **`60,053 tok / 36.2s`**（Token **-62.5%**、耗时 **-45.7%**）。
  - **诚实说明**：第 1 轮 `optimized` 因大模型偶发多轮重试未通过导致均值波动（`159,343 tok / 81.3s`），完整原始数据已记录于 [`docs/infra_ab_report.md`](infra_ab_report.md)。

### 2. 图文联合建模（代码与单测已完备，受网络地区限制）
- 代码入口（`orchestrator.py` + `llm.py` + `static/app.js`）支持上传/粘贴/拖入参考图并在换图后改变几何，自动化单测 `test_multimodal_image_chat_endpoint_and_swapped_image_changes_geometry` 已通过。
- 本机直连 Gemini API 返回 `400 FAILED_PRECONDITION: User location is not supported for the API use.`（网络地区限制），故未将该受限调用冒充在线证据；在允许访问 Gemini 的网络环境下运行 `python scripts/run_rubric_suite.py --case B1` 即可直接产出实测对比。
