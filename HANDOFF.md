# CAD Agent 交接文档

> 生成时间：2026-12-13
> 项目路径：`C:\Users\A\Desktop\cad-agent-project3`（WSL：`/mnt/c/Users/A/Desktop/cad-agent-project3`）
> 当前状态：核心闭环 + 多模型 + 任意零件 + 美化前端均可用；**改动尚未提交 git**。
> 给接手的模型：先读完第 1、2、6、10 节，再动手。

---

## 1. 项目是什么

计算机图形学（ZJU，唐敏）期末项目 3：**自然语言 CAD 建模智能体**。

- 输入一句中文需求（如“做一个外径 60、厚 10、中心孔 10 的直齿轮”）；
- LLM 只负责输出 JSON `ModelPlan`（参数 + 特征图 + 校验项）；
- 自研编译器把它翻译成参数化 `model.py`；
- 在受限子进程里调用 **SimpleCADAPI（SCA）** 生成 STEP / STL / PNG；
- 用 STEP 独立复测尺寸并做三层校验；失败则让 LLM 修特征图重来；
- Gradio 前端支持对话、3D 预览、参数滑条、模型切换、下载。

课程要求：单零件、单智能体；不训练模型、不自研几何内核、不做复杂装配。
项目占期末 40%，两人小组，用户是组长。

权威设计文档（部分内容已落后于本次改动，见第 7 节）：

- `docs/framework.md`：系统框架与状态机
- `docs/interface_v0.md`：接口契约
- `README.md`：使用说明（已同步本次改动）

---

## 2. 当前可运行状态（2026-12-13）

已验证：

| 能力 | 状态 | 证据 |
|---|---|---|
| 离线 Mock 三轮回放 | ✅ | `python -m cadagent.cli demo` |
| 真实 DeepSeek 模型 | ✅ | `check-llm` 返回 `{"ok": true}` |
| 任意零件（不再限 5 类） | ✅ | 真实模型实测：垫圈 / 齿轮 / 六角螺母 / 杯子 |
| 多服务商运行时切换 | ✅ | 网页「⚙️ 模型」标签，`session.set_llm()` 热替换 |
| 3D 预览 / 前后对比 / 参数滑条 | ✅ | `web.py` + `runs/<session>/vN/model.stl` |
| 自动修复循环（带 stderr） | ✅ | 六角螺母 v2 修复 1 次后通过 |
| pytest | ✅ | 13 passed |

最近的真实模型跑通记录（`runs/` 被 gitignore，仅本机有）：

| 需求 | 结果 | 会话目录 |
|---|---|---|
| 平垫圈 外40/内20/厚4 | v1 通过 | `runs/s_20261213_184457_c06c1e` |
| 直齿轮 外60/厚10/孔10 | v1 通过 | `runs/s_20261213_184612_766cdf` |
| 六角螺母 对边19/厚10/孔10 | v2 通过（修 1 次） | `runs/s_20261213_184720_2afd85` |
| 杯子 外80/高100/壁3 | v1 通过 | `runs/s_20261213_184632_e76237` |

> 注意：代码改动后必须**重启网页进程**才生效（prompt 是每次读取，orchestrator 代码不是）。

---

## 3. 环境与启动

### Windows（用户日常使用）

```powershell
cd C:\Users\A\Desktop\cad-agent-project3
.\run.cmd            # 启动网页 UI: http://127.0.0.1:7860
.\run.cmd demo       # 离线三轮回放
.\run.cmd test       # pytest
.\run.cmd case cases\case07_flange_plate
```

`run.cmd` 会自动创建 `.venv` 并安装 `.[ui,dev]`。
当前 `.venv` 里 Gradio 为 **6.33.0**。

### WSL（本机验证环境）

```bash
cd /mnt/c/Users/A/Desktop/cad-agent-project3
~/miniforge3/envs/cadagent/bin/python -m pytest -q
~/miniforge3/envs/cadagent/bin/python -m cadagent.cli demo
~/miniforge3/envs/cadagent/bin/python app.py
```

conda 环境 `cadagent`：Python 3.12、simplecadapi 2.3.0.post1、pydantic 2.14.4、gradio 6.33.0。

### 模型密钥（重要，不要把 key 写进任何提交）

本机 `.env`（已被 `.gitignore`）当前配置：

```bash
LLM_PROVIDER=deepseek
LLM_MODEL=deepseek-chat
LLM_API_KEY=
LLM_API_KEY_FILE=C:\Users\A\Desktop\key.txt
LLM_BASE_URL=https://api.deepseek.com
LLM_TEMPERATURE=0.2
SCA_TIMEOUT_S=60
MAX_REPAIRS=2
```

- `key.txt` 是一行纯文本 key，位于用户桌面，**不在仓库里**。
- 代码在 `config.py` 的 `_read_secret_file()` 中读取；WSL 下会自动把
  `C:\...` 转成 `/mnt/c/...`。
- 密钥只留在进程内存，不写入 runs、不传给沙箱子进程、不打印。
- 没有 key 时会回退 MockLLM，并在 UI/CLI 说明原因。

---

## 4. 架构与代码地图

### 主流程

```
用户输入
  → AgentSession.handle()
  → Clarify（槽位）→ Plan（ModelPlan JSON）→ Normalize
  → compiler.py（拓扑排序，支持 $param / =表达式）
  → sandbox.py（子进程 + 60s 超时 + 最小环境）
  → SCA 导出 STEP/STL/PNG + STEP 复测
  → validator.py（进程 / 几何 / 需求三层）
  → 失败且未超次数 → Repair（LLM 修 plan）→ 回到 compiler
  → AgentResponse(status, plan, validation, artifacts)
```

### 关键文件

| 文件 | 作用 | 本次是否改过 |
|---|---|---|
| `cadagent/schemas.py` | 全部 Pydantic 契约（ModelPlan / Feature / CheckSpec / AgentResponse…） | ✅ `params` 允许 `float \| str` |
| `cadagent/config.py` | `.env` / 环境变量 / 版本记录；密钥文件读取；模型切换 | ✅ |
| `cadagent/providers.py` | 服务商预设（DeepSeek/OpenAI/GLM/Qwen/Kimi/Ollama/custom） | 🆕 |
| `cadagent/llm.py` | `LLMClient` 抽象、MockLLM、OpenAI 兼容客户端 | ✅ |
| `cadagent/orchestrator.py` | 状态机、槽位、任意零件规范化、修复循环 | ✅ 大改 |
| `cadagent/compiler.py` | ModelPlan → `model.py`；`eval_expression()` | 未改 |
| `cadagent/cadlib/ops.py` | SCA 通用操作封装（box/cylinder/extrude/union/cut/…） | 未改 |
| `cadagent/sandbox.py` | 子进程执行、超时、AST 允许列表、最小环境 | 未改 |
| `cadagent/validator.py` | STEP 复测与三层校验 | 未改 |
| `cadagent/prompts/*.md` | clarify / plan / repair 提示词 | ✅ 大改 |
| `cadagent/web.py` | Gradio 界面、模型切换、浅色主题、CSS | ✅ 大改 |
| `cadagent/cli.py` | demo/chat/check-llm/case | ✅ check-llm 支持切服务商 |
| `tests/` | 契约、特征图、流程、provider、自定义零件 | ✅ 新增 2 个文件 |
| `cases/case01,05,06,07,08` | 验收用例 | 未改 |
| `docs/` | 框架、接口、分工、里程碑 | 部分内容需同步 |

### 任意零件支持（本次核心修复）

之前“只认支架和鼠标”的原因和现在的实现：

1. `AgentSession._part_type()` 现在返回**任意非空字符串**；不再白名单过滤。
2. `_normalize_plan()` 对非内置零件调用 `_normalize_custom_plan()`，**保留 LLM 的
   通用特征图**，只补 `solid_valid` / `volume_positive` 两个结构检查。
3. 自定义检查只保留 STEP 可测项：
   `solid_valid`、`volume_positive`、`volume`、`surface_area`、`bbox_x/y/z`、
   `support_angle`、`notch_width`，或者与 `params` **同名**的键；其余 id 会跳过并
   写进 `assumptions`。
4. `_resolve_params()` 支持 `params` 里写 `"=19 / sqrt(3)"`、`"$T"` 等表达式。
5. `_normalize_custom_plan()` 会把 checks 里的 `"=表达式"` / `"$param"` 解析成数值。
6. `_build()` 把失败时的 **SCA stderr 尾部** 放进 `last_error_log`，repair prompt 能看到
   “实体分离 / 布尔失败”等真实原因。
7. 提示词已改为“任意零件都接受”，并补充：
   - 坐标约定（z 向上、`box(width=x, height=y, depth=z)`、径向特征放 XY 平面）；
   - 齿轮示例（8 齿，径向 box + rotate 绕 z）；
   - 多边形/棱柱（六角螺母）优先 `extrude_polyline`，不要用多个 box 切圆柱。

---

## 5. 契约速查（详见 `docs/interface_v0.md`）

```python
ModelPlan(
    part: str,                      # 自由字符串：gear/cup/hex_nut/...
    summary: str,
    params: dict[str, float | str], # 字符串可以是 "$x" / "=表达式" / 数字
    features: list[Feature],        # op + args + target/inputs + when
    checks: list[CheckSpec],        # solid_valid/volume/bbox_*/params 同名键
    assumptions: list[str],
)

Feature(id, op, args, target, inputs, when, note)

AgentResponse(status, message, questions, slots, plan, validation,
              artifacts, run_id, version, repair_count)

Artifacts(step, stl, model_py, params_json,
          viewport_before, viewport_after, log_dir)
```

通用操作（`compiler.py` 支持）：

- 创建：`box` / `cylinder` / `sphere` / `cone` / `extrude_polyline` /
  `extrude_rectangle` / `revolve_polyline`
- 变换：`translate` / `rotate` / `scale`
- 布尔：`union` / `cut`

`args` 值支持数字、`"$param"`、`"=表达式"`（可引用 params 与前序参数；
函数白名单：sin/cos/tan/radians/sqrt/abs/min/max/round，常量 pi/e）。

---

## 6. 本次未提交改动清单

`git status` 预期：

```
 M .env.example
 M README.md
 M cadagent/cli.py
 M cadagent/config.py
 M cadagent/llm.py
 M cadagent/orchestrator.py
 M cadagent/prompts/clarify_v1.md
 M cadagent/prompts/plan_v1.md
 M cadagent/prompts/repair_v1.md
 M cadagent/schemas.py
 M cadagent/web.py
 M pyproject.toml
 M requirements.txt
?? cadagent/providers.py
?? tests/test_custom_part.py
?? tests/test_providers.py
```

最后一条 commit 是 `632d32d chore: add one-step Windows launcher`。
建议接手后先 `git diff` 通读，再按逻辑拆分提交（模型支持 / 任意零件 / UI / 文档）。

### 多模型支持

- `providers.py` 预设：mock / deepseek / openai / zhipu / dashscope / moonshot /
  ollama / custom。
- `Settings.with_model()` 在运行时切换 provider/model/key/base_url/temperature。
- `build_llm()`：
  - `mock` → MockLLM；
  - 必需 key 但缺失 / base_url 为空 → 回退 Mock 并给出 `fallback_reason`；
  - 否则 OpenAI 兼容客户端。
- DeepSeek / OpenAI 自动带 `response_format=json_object`；
  `deepseek-reasoner` 自动跳过 temperature 和 JSON 模式。
- UI「⚙️ 模型」：服务商下拉、模型下拉（可手输）、Key、Base URL、温度、
  **测试连接**、**应用模型**；应用后当前会话 `set_llm()` 立即生效，新会话继承。
- CLI：`check-llm --provider deepseek --model deepseek-chat --base-url ... --api-key ...`
  （临时参数不落盘）。
- 想新增服务商：只在 `providers.py` 加一个 `ProviderPreset`，其余无需改。

### 前端美化

- Gradio 6 + `gr.themes.Soft`，自定义 CSS：渐变 Hero、卡片、气泡聊天、状态栏。
- **Gradio 6 注意**：`theme` / `css` / `js` 要传给 `launch()`，不是 `Blocks()`。
- 深色系统主题会把 `.bubble-wrap` 和空图槽压黑，已用 `FORCE_LIGHT_JS` 强制浅色 +
  作用域 CSS 变量兜底。不要随意删。
- 已删除「手机支架示例 / 鼠标示例」两个按钮（用户要求）。

---

## 7. 已知限制与技术债（接手重点）

1. **内置 5 类零件仍然走确定性 builder**：`phone_stand`、`mouse`、`l_bracket`、
   `flange_plate`、`open_box` 的 LLM 特征图会被 `GENERIC_PLAN_BUILDERS` 覆盖。
   因此“带 8 个孔的法兰盘”这类**基于预设名的定制**仍然做不出来。
   如果要支持，建议：当 plan 的 features 全是 `GENERIC_OPS` 时优先使用 LLM 特征图，
   只有 legacy 宏（`stand_body`/`mouse_body`）才回退 builder；需要同步补测试。
2. **MockLLM 仍只覆盖 5 类**：离线演示可复现，但不是通用能力。UI 顶部显示
   `Mock（离线）` 时不要期待任意零件。
3. **自定义零件没有参数滑条**：右侧只对 phone_stand / mouse 开放。
   可考虑根据 `plan.params` 动态生成通用滑条。
4. **自定义零件的“需求检查”覆盖有限**：只测 STEP 可测量或 params 同名键；
   孔径/角度等衍生量暂无独立测量。若要做，需在 `cadlib/ops.py` 的
   `export_model` 里补 metrics，并在 `validator._actual_value` 加映射。
5. **几何精度依赖 LLM**：复杂阵列可能失败；修复预算 `MAX_REPAIRS=2`，可用 `.env`
   调整。失败时先看 `runs/<id>/vN/stderr.log`。
6. **文档落后**：`docs/framework.md` 仍写“当前示例 5 类”，需要同步第二节的任意零件说明。
7. **没有提交/推送**：仓库尚未 push 到 GitHub；`.venv`、`runs/`、`.env` 都已 ignore。
8. **Windows/WSL 双环境**：Windows 用 `.venv`，WSL 用 conda `cadagent`；
   路径用 pathlib，密钥文件读取做了盘符转换。
9. **沙箱是“受限执行”不是安全沙箱**：子进程 + 超时 + AST 允许列表 + 最小环境，
   报告中要如实说明，不要声称是强隔离。
10. **run.cmd 依赖 Gradio 6**：`pyproject.toml` / `requirements.txt` 已改为
    `gradio>=6`；不要在 `Blocks()` 里传 theme/css（Gradio 6 已废弃）。

---

## 8. 验证与调试命令

```bash
# 全部测试（WSL）
~/miniforge3/envs/cadagent/bin/python -m pytest -q

# 真实模型连通性（不会打印 key）
~/miniforge3/envs/cadagent/bin/python -m cadagent.cli check-llm
~/miniforge3/envs/cadagent/bin/python -m cadagent.cli check-llm --provider ollama --model qwen2.5:7b

# 跑一个验收用例
~/miniforge3/envs/cadagent/bin/python -m cadagent.cli case cases/case01_phone_stand

# 只构建前端（不启动服务）
~/miniforge3/envs/cadagent/bin/python -c "from cadagent.web import build_demo; build_demo(); print('ok')"
```

一次生成失败时按顺序看：

```
runs/<session_id>/
├─ conversation.jsonl   # 用户消息、LLM 调用、校验、错误
├─ session.json
├─ meta.json            # 版本/模型
└─ vN/
   ├─ plan.json         # 实际用于编译的 ModelPlan（含规范化后的 checks）
   ├─ model.py          # 生成的建模脚本
   ├─ params.json
   ├─ metrics.json      # STEP 复测 + params
   ├─ validation.json   # 三层校验报告
   └─ stderr.log        # SCA / OCC 报错，修复循环也会读它
```

常用定位：

- `part` 被改成 phone_stand → 检查 `_part_type` / clarify 输出。
- `bbox` 偏小 → 看 `model.py` 里径向特征是否真的伸到 R。
- `exit code 1` + “separated solids” → 布尔部件没接触/重叠。
- “无法取得检查项 X 的实测值” → 该 id 既不在 STEP 可测集合、也不在 params 里。
- UI 顶部是 Mock → key 没读到，检查 `.env` 的 `LLM_API_KEY_FILE` 和 `key.txt`。

---

## 9. 建议的下一步（按优先级）

### P0（先做）

1. `git diff` 通读本次改动，按逻辑拆分 commit；跑一次全量 `pytest`。
2. 把仓库 push 到 GitHub（用户之前还没建/推远程）；确认 `.env`、`key.txt` 不在提交里。
3. 用真实模型跑一遍 5 个内置 case，记录通过率到 `runs/metrics.csv`：
   ```bash
   for c in cases/case0*; do python -m cadagent.cli case "$c"; done
   ```
4. 更新 `docs/framework.md` 的“当前示例 5 类”与校验说明，和 README 对齐。

### P1（提升通用性）

5. 解决第 7.1 节：内置零件也优先用 LLM 的通用特征图（保留 legacy 回退）。
   需要补：Flange with holes、定制 L 支架孔的端到端测试。
6. 自定义零件参数滑条：从 `plan.params` 动态生成 `gr.Slider`，或提供一个
   “参数 JSON 编辑器”。注意 apply 时走 `apply_params`（不经过 LLM）。
7. 给 repair 循环补测试：构造一个 v1 失败、v2 成功的 ScriptedLLM。
8. 前端错误展示：把 `last_error_log` / `assumptions` 展示在“校验 / 计划”标签页，
   而不是只放在 JSON 里。

### P2（交付与打磨）

9. 增加一个 benchmark：10~15 条自然语言需求，统计真实模型一次通过率 / 平均修复次数；
   这是报告里最有说服力的数据。
10. 依赖与兼容：确认 Windows `.venv` 能直接跑新代码；`pip install -e ".[ui,dev]"` 复现。
11. 报告 / 演示视频：固定 `case01` 作为 golden demo，另录一个“任意零件”演示
    （杯子 / 齿轮），强调不再限 5 类。
12. 组员任务：cases 验收表、演示脚本、docs 同步；组员不碰几何内核和沙箱。

---

## 10. 接手规则（请其他模型遵守）

1. **不要提交 `.env`、`key.txt`、`runs/`、`.venv/`**；key 只在用户桌面。
2. **不要随意改契约**：`schemas.py` 被所有模块依赖；改字段要全链路搜索并补测试。
3. **保持 MockLLM 可离线跑**：`python -m cadagent.cli demo` 和 case01 必须仍通过。
4. **不要破坏“LLM 只输出 JSON 特征图、不直接写 Python”的边界**。
5. **不要放开沙箱**：保持子进程、超时、最小环境；API key 不传入子进程。
6. Gradio 6：theme/css/js 传 `launch()`；保留 `FORCE_LIGHT_JS`，否则深色系统下 UI 发黑。
7. 改 prompt 后至少手测：手机支架、鼠标、垫圈、齿轮，确认没有回归。
8. 每次改完跑 `pytest`；新增功能补测试，不要只靠手测。
9. 中文 UI / 文档保持中文；代码注释与现有风格一致。
10. 有问题先看 `runs/<session>/vN/stderr.log` 和 `conversation.jsonl`，再改代码。

---

## 11. 可直接粘给接手模型的提示词

```text
你在接手 /mnt/c/Users/A/Desktop/cad-agent-project3 的 CAD Agent 项目。
先完整阅读根目录 HANDOFF.md，再按第 9 节的 P0 任务开始。
工作环境：WSL 用 ~/miniforge3/envs/cadagent/bin/python；Windows 用 .venv + run.cmd。
不要提交 .env / key.txt / runs/.venv；不要改 schemas 契约；
不要破坏 MockLLM 离线 demo（python -m cadagent.cli demo）和 pytest。
当前验收标准：pytest 13 passed；真实 DeepSeek 能生成垫圈/齿轮/六角螺母/杯子。
每次修改后运行 pytest，并在回复里说明改了哪些文件、测试结果、剩余风险。
```
