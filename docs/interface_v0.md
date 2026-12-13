# 接口约定 v0

> 变更规则：破坏性改动必须 bump `SCHEMA_VERSION`，并在群里通知 A。
> 当前版本：`SCHEMA_VERSION = "v0"`（`cadagent/schemas.py`）。

## 1. 数据契约

### Slot

| 字段 | 类型 | 说明 |
|---|---|---|
| `name` | str | 槽位名 |
| `value` | Any | 值；缺失时为 null |
| `unit` | str \| null | `mm` / `deg` / null |
| `source` | `user` / `agent` / `default` | 谁给的值 |
| `status` | `missing` / `suggested` / `confirmed` / `conflicting` | 当前状态 |
| `note` | str \| null | 备注 |

### RequirementState

| 字段 | 类型 | 说明 |
|---|---|---|
| `slots` | dict[str, Slot] | 所有槽位 |
| `missing_required` | list[str] | 还缺的必填项 |
| `conflicts` | list[str] | 冲突项 |
| `ready_to_plan` | bool | 是否可进入规划 |

### ModelPlan

| 字段 | 类型 | 说明 |
|---|---|---|
| `part` | str | 零件类型：`phone_stand` / `mouse` |
| `summary` | str | 一句话说明 |
| `params` | dict[str, float] | 关键尺寸，参数化源 |
| `features` | list[Feature] | 工具调用序列，如 `stand_body`、`cut_charging_notch`、`mouse_body`、`cut_scroll_slot` |
| `checks` | list[CheckSpec] | 自检项 |
| `assumptions` | list[str] | Agent 假设 |

### ValidationReport

| 字段 | 类型 | 说明 |
|---|---|---|
| `passed` | bool | 全部检查通过 |
| `checks` | list[CheckResult] | 每项检查的 expected/actual/tol |
| `failures` | list[CheckResult] | 未通过项 |
| `suggested_fix` | str \| null | 给 LLM 的修复提示 |
| `runtime_ms` | int | 执行耗时 |

### AgentResponse（UI 唯一需要读的结构）

| 字段 | 类型 | 说明 |
|---|---|---|
| `status` | `need_clarification` / `model_ready` / `failed` | 本轮状态 |
| `message` | str | 给用户看的话 |
| `questions` | list[Question] | 追问；`Question = {slot, text, options}` |
| `slots` | dict[str, Slot] | 当前槽位，用于参数面板 |
| `plan` | ModelPlan \| null | 当前方案 |
| `validation` | ValidationReport \| null | 最近一次校验 |
| `artifacts` | Artifacts | 文件路径 |
| `run_id` | str | 本次版本 ID |
| `version` | int | 会话内版本号 |
| `repair_count` | int | 本轮修复次数 |

`Artifacts` 字段：`step, stl, model_py, params_json, viewport_before, viewport_after, log_dir`。
UI 不要自己拼路径。

## 2. 模块 API

```python
# orchestrator.py
AgentSession(settings, llm=None, acceptance=None)
AgentSession.handle(text: str) -> AgentResponse
AgentSession.apply_params(patch: dict[str, float]) -> AgentResponse

# llm.py
LLMClient.complete(messages, *, task, context=None, temperature=0.2) -> LLMResult

# compiler.py
compile_plan(plan: ModelPlan, run_dir: Path) -> CompileResult

# sandbox.py
execute(model_py: Path, run_dir: Path, project_root: Path, timeout_s=60) -> ExecutionResult

# validator.py
validate(plan, execution, acceptance=None) -> ValidationReport
max_dim_error(report) -> float | None

# cases.py
load_case(path) -> CaseSpec
run_case(case, settings=None, llm=None) -> CaseResult
```

依赖方向：`schemas` 无内部依赖；`cadlib` 只依赖 SCA；`compiler/sandbox/validator`
只依赖 `schemas`；`orchestrator` 依赖全部；`cli/app` 只依赖 `orchestrator`。

## 3. case.json

```json
{
  "id": "case01_phone_stand",
  "turns": ["...", "..."],
  "required_slots": ["device_size", "orientation"],
  "acceptance": [
    {"id": "solid_valid", "kind": "geometry", "expected": true},
    {"id": "bbox_x", "kind": "requirement", "expected": 120.0, "tol": 0.5, "unit": "mm"}
  ],
  "max_repairs": 2,
  "max_runtime_s": 120
}
```

负例（只考察澄清）：

```json
{
  "id": "case04_ambiguous",
  "turns": ["做个小支架"],
  "expect_status": "need_clarification",
  "questions_include": ["device_size"]
}
```

验收项由 `acceptance`（最终交付）与 `plan.checks`（每轮动态）合并；同名 id 以 acceptance 为准。
多轮 case 中，acceptance 只在最后一轮应用，避免中间状态误判。

## 4. 运行产物

```
runs/<session_id>/
├─ conversation.jsonl      # user / llm / validation / modify / agent 事件
├─ session.json            # 槽位、plan、版本、最近校验
├─ meta.json               # Python/SCA/LLM/git 版本
├─ metrics.csv             # case 运行指标（全局追加）
└─ v1/
   ├─ model.py
   ├─ params.json
   ├─ model.step
   ├─ model.stl
   ├─ viewport.png
   ├─ metrics.json
   ├─ validation.json
   └─ stdout.log / stderr.log
```

`meta.json` 记录软件与模型版本，对应 proj3 的“记录软件及模型版本”。

## 5. 错误与失败分类

| 分类 | 含义 |
|---|---|
| `clarification_missing` | 该追问却没有追问 |
| `plan_invalid` | LLM 返回的 plan 不合法 |
| `compile_error` | op/参数缺失或生成失败 |
| `runtime_error` | 子进程非零退出 / 超时 |
| `geometry_invalid` | STEP 不是有效实体 |
| `dimension_out_of_tol` | 尺寸/角度超差 |
| `unsupported_feature` | 当前 op 不支持该结构 |
| `validation_failed` | 其他校验失败 |

## 6. 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| v0 | 2026-11-28 | 初始契约：Slot / RequirementState / ModelPlan / ValidationReport / AgentResponse |
