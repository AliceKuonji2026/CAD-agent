# 系统框架 v0

## 1. 目标与边界

将自然语言需求变成**可查看、可改参、可校验、可导出**的单零件 CAD 模型。
基本任务限定为单零件、单智能体；不训练模型、不自研几何内核、不做复杂装配。

当前内置示例：`phone_stand`、`mouse`、`l_bracket`、`flange_plate`、`open_box`；
接真实模型后**不限于这 5 类**，`part` 为自由字符串（如 `gear`、`cup`、`hex_nut`、`washer` 等），
全部通过通用 FeatureGraph（基础体、放样 `loft`、扫掠 `sweep`、圆周/线性阵列 `radial_pattern`/`linear_pattern`、
倒圆角/倒角/抽壳 `fillet`/`chamfer`/`shell`、布尔与变换）从零组合生成。
MockLLM 用于离线演示与回归测试；真实大模型启用时，即使对内置零件名称也优先保留模型生成的通用特征图。
用户说“正常大小”时使用常见尺寸，不再追问长宽高；鼠标默认 115×62×38 mm，
手机支架默认 160×78×12 mm、65°。

自主实现的部分：

| 模块 | 作用 | 文件 |
|---|---|---|
| 工具封装 | 把 SCA 调用收束成可复用 op 与 Assembly/Compound 导出 | `cadagent/cadlib/ops.py` |
| Agent Harness | 按需读取完整 SCA API 文档（`read_doc`）与沙箱试算（`probe`） | `cadagent/harness.py` |
| 流程控制 | Clarify → Plan(Harness) → Compile → Execute → Validate → Repair | `cadagent/orchestrator.py` |
| 结果校验 | 进程 / 几何 / 需求 / 装配约束四层检查 | `cadagent/validator.py` |
| 受限执行 | 子进程、超时、AST 允许列表、最小环境 | `cadagent/sandbox.py` |
| 参数化编译 | ModelPlan → `model.py` + `params.json` | `cadagent/compiler.py` |
| 工作室前端 | FastAPI + 离线 Three.js 工作台（GLB 分色/高亮、剖切、测量、Trace） | `cadagent/server.py`, `cadagent/static/*` |

SCA 作为几何与装配内核；LLM 负责澄清、Harness 探针、规划和修复；零 token 参数滑条修改直接覆盖用户已调参数并确定性重编译。

## 2. 数据流

```
用户
 │
 ▼
CLI / FastAPI + Three.js AI-CAD Studio（`cadagent/server.py`）
 │  AgentSession.handle(text) / apply_params(patch)
 ▼
Clarify ──► RequirementState（槽位 + 来源 + 状态）
 │
Plan ────► Agent Harness（`read_doc` + 沙箱 `probe`）→ FeatureGraph / `sca_script`
 │
Compile ─► 拓扑排序 → model.py + params.json
 │
Execute ─► 子进程执行 model.py（60 s 超时）
 │            └─ SCA：拉伸/布尔/导出 STEP/STL/PNG
Validate ─► ValidationReport（进程/几何/需求）
 │
 ├─ 通过 ─► AgentResponse(model_ready) + artifacts
 └─ 失败且 < 2 次 ─► Repair（LLM 改 ModelPlan）→ Compile
      └─ 超限 ─► AgentResponse(failed)
```

## 3. 状态机

| 状态 | 触发 | 出口 | 失败处理 |
|---|---|---|---|
| INTAKE | 用户输入 | 提取槽位 | 解析失败 → 重问 |
| CLARIFY | 缺必填/冲突 | 用户确认 | 单轮最多 2–3 问 |
| PLAN | `ready_to_plan` | ModelPlan | JSON 无效 → 重试 1 次 |
| COMPILE | plan 有效 | model.py | op 未注册 → 回 PLAN |
| EXECUTE | model.py | ExecutionResult | 超时/异常 → REPAIR |
| VALIDATE | 执行成功 | ValidationReport | 失败 → REPAIR |
| REPAIR | 失败且 < 2 次 | 新 plan | 超限 → FAILED |
| MODIFY | 用户改参数 | 直接重编译（不走 LLM） | 越界 → 拒绝并提示 |
| DONE | 校验通过 | 导出/记录 | — |

## 4. 三个关键决策

1. **通用 FeatureGraph 编译，而不是让 LLM 直接写任意 Python。**
   LLM 输出 `params + features`，每个 feature 是 `box`/`cylinder`/`cut` 等通用操作，
   可引用参数（`$L`）、前序特征（`target`/`inputs`）和编译期表达式（`=L/2`）。
   编译器做拓扑排序并生成参数化 `model.py`。好处：新零件只需组合特征、可校验、可复现、
   修复只改图、沙箱风险小。

2. **参数修改走确定性路径。**
   用户说“角度改成 70°”或在网页“参数微调”面板调整任意零件参数 → 直接更新 `params.json`、
   重算 checks 表达式并重编译，不经过 LLM；只有结构变化才回 PLAN。
   这样多轮修改快、稳定，也不会覆盖未修改的需求。

3. **校验不能只看 exit code。**
   进程层：exit code、STEP/STL 存在且非空。
   几何层：STEP 独立复测 `solid_valid`、`volume`、`bbox`、面/边计数。
   需求层：关键尺寸/角度 vs 容差。
   角度/缺口宽度来自建模脚本写入的 `metrics.json`，报告中标注为“自报值”。

## 5. 两人分工

| 人 | 主责 | 交付 |
|---|---|---|
| 组长 | `schemas.py`、`orchestrator.py`、`cadlib/`、`compiler.py`、`sandbox.py`、`validator.py`、集成 | 可运行闭环 + 接口 v0 + 测试 |
| 组员 | `prompts/`、Gradio 展示层、`cases/` 输入与验收、`docs/`、演示视频 | prompt v1、case 验收表、演示脚本、报告素材 |

组员不碰几何内核和沙箱；所有工作对着 `AgentResponse` 和 `case.json` 的契约做。

## 6. 里程碑

| 时间 | 目标 | 出口 |
|---|---|---|
| T0+2 天 | 环境、repo、接口 v0、mock | 两人都能跑 `demo` |
| T+7 天 | 单轮手机支架 MVP | 一条命令出 STEP + 校验 + 截图 |
| T+14 天 | 校验 + 修复 + 澄清 | 2 个 case 通过 |
| T+21 天 | 多轮修改 + 3 个 case + UI | 3/3 通过或失败原因清楚 |
| T+28 天 | 报告、视频、buffer | 提交清单核对 |

## 7. 风险与兜底

| 风险 | 兜底 |
|---|---|
| SCA 安装/内核问题 | 固定 2.3.0.post1 + Python 3.12；保留官方 example 作演示兜底 |
| 真实 LLM 输出不稳定 | Pydantic 校验 + 一次 JSON 重试 + MockLLM 可复现演示 |
| 模型过于复杂 | 先保证“拉伸 + 布尔缺口”，圆角/阵列按周加 |
| 组员被卡住 | 先给 mock、`AgentResponse` 示例和 `case.json` 模板 |
| 演示翻车 | 预录 backup 视频；固定 case01 作 golden demo |
