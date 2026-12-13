# CAD Agent（Project 3 基本任务骨架）

基于 SimpleCADAPI（SCA）的自然语言 CAD 建模智能体。当前版本已经可以离线跑通
**需求澄清 → 规划 → 生成参数化脚本 → 受限执行 → STEP/STL/截图 → 三维校验 → 多轮参数修改** 的最小闭环。

Phase 1 已把几何层从“零件宏”迁移为**通用 FeatureGraph**：

- 通用操作：`box` / `cylinder` / `sphere` / `cone` / `extrude_polyline` /
  `extrude_rectangle` / `revolve_polyline` / `union` / `cut` /
  `translate` / `rotate` / `scale`；
- 新零件只需组合这些特征，不再新增 `xxx_body()` 宏；
- 当前示例：手机支架、鼠标、L 型支架、法兰盘、开口收纳盒；
- `phone_stand` / `mouse` 的澄清与参数编辑逻辑保留，但编译时也走通用特征图。

## 一步启动（Windows）

直接双击项目根目录的 **`run.cmd`**。它会：

1. 如果 `.venv` 不存在，自动创建并安装依赖；
2. 检查 `simplecadapi` / `pydantic` / `gradio`；
3. 启动网页 UI：<http://127.0.0.1:7860>。

也可以在 PowerShell 里：

```powershell
cd C:\Users\A\Desktop\cad-agent-project3
.\run.cmd                # 打开网页 UI
.\run.cmd demo           # 离线三轮回放
.\run.cmd test           # 跑全部测试
.\run.cmd case cases\case07_flange_plate
```

## 项目流程

**LLM 只负责把用户的话变成一张 JSON 特征图；你的代码把它翻译成 `model.py`，在子进程里让 SCA 画图，再量尺寸；不合格就回去改特征图。**

```text
用户的话
  ↓  LLM（只填 JSON，不直接画图）
FeatureGraph（params + features + checks）
  ↓  compiler.py（拓扑排序 + 参数引用/表达式）
model.py
  ↓  sandbox（子进程 + 超时）
SCA 画图 → STEP / PNG
  ↓  validator
通过 / 不通过 → 让 LLM 改特征图重来
```

| 项目里的东西 | 你熟悉的概念 |
|---|---|
| `ModelPlan` / `FeatureGraph` | AST / 中间表示（IR） |
| `compiler.py` | 编译器：特征图 → Python |
| `feature_graphs.py` | 可复用的特征图示例 / 旧零件迁移 |
| `sandbox.py` | `subprocess` + timeout |
| `validator.py` | autograder：跑完检查输出 |
| `orchestrator.py` | 状态机 / 控制流 |
| `cadlib/ops.py` | 通用几何操作封装 |
| SCA | 真正画 3D 模型的库 |

## 当前环境

| 组件 | 版本 |
|---|---|
| Python | 3.12.16（conda env `cadagent`） |
| simplecadapi | 2.3.0.post1 |
| pydantic | 2.14.4 |
| Gradio | 6.x（可选，网页前端） |
| 平台 | WSL2 / Linux 已验证；PyPI 提供 `cp312-win_amd64` wheel，Windows 原生也可运行 |

Windows 和 WSL 都能跑；代码使用 `pathlib`，不依赖特定系统。

## 从 GitHub 克隆后

```bash
git clone <你的仓库地址>
cd cad-agent

# Windows（Git Bash / PowerShell）
py -3.12 -m venv .venv
source .venv/Scripts/activate        # PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -e ".[ui,dev]"

# 验证
python -m cadagent.cli check-llm
python -m cadagent.cli demo
python -m pytest -q

# 启动网页前端
python app.py
# 浏览器打开 http://127.0.0.1:7860
```

安装后也可以用 console script：

```bash
cad-agent demo
cad-agent chat
cad-agent-ui          # 网页前端
```

## 网页前端（Gradio）

```bash
python app.py
# 或
cad-agent-ui
```

浏览器打开 `http://127.0.0.1:7860`。当前前端支持：

- **对话**：左侧聊天，走 `AgentSession.handle()`；
- **实时 3D 预览**：右侧 `Model3D` 直接加载 `model.stl`，可旋转/缩放；
- **参数修改**：支架（角度/底座宽/支撑高/托唇高/缺口宽）和鼠标（长度/宽度/高度/滚轮槽宽）滑条，点应用后确定性重跑，不经过 LLM；
- **前后对比**：修改前/修改后截图并排；
- **校验与计划**：查看 `ValidationReport` 和 `ModelPlan`；
- **下载**：STEP、STL 和运行目录。

前端只依赖 `AgentSession` 的两个方法，不直接 import SCA；以后换 Streamlit/React 不会动核心逻辑。

如果 pip 试图从源码编译 SCA，强制用 wheel：

```bash
python -m pip install --only-binary=:all: -e ".[dev]"
```

WSL 下若已有 conda 环境：

```bash
conda activate cadagent
cd "/mnt/c/Users/A/Desktop/Lab/L01/projects/project3/cad-agent"
python -m pip install -e ".[dev]"
python -m cadagent.cli demo
```

默认使用 `MockLLM`（离线规则模式），**不需要 API key**。MockLLM 覆盖手机支架、鼠标和常见中文表达，目的是保证演示可复现；真实泛化需要接大模型并继续调 prompt。

## 输出在哪里

每次运行会在 `runs/<session_id>/` 下按版本保存：

```
runs/<session_id>/
├─ conversation.jsonl      # 用户消息、LLM 调用、校验、Agent 回复
├─ session.json            # 当前槽位 / plan / params / 版本
├─ meta.json               # Python / SCA / 模型 / git 版本
└─ v1/
   ├─ model.py             # 参数化建模源文件（由 ModelPlan 编译）
   ├─ params.json          # 关键尺寸
   ├─ model.step           # STEP 交付物
   ├─ model.stl            # 用于独立几何检查
   ├─ viewport.png         # SCA 渲染截图
   ├─ metrics.json         # STEP 复测 + 特征自报值
   ├─ validation.json      # 三层校验报告
   └─ stdout.log / stderr.log  # 子进程执行日志
```

`v1`、`v2` 对应修改前后的模型；`viewport_before` / `viewport_after` 在
`AgentResponse.artifacts` 中可直接拿来做前后对比。

## 接真实大模型（DeepSeek / GLM / 其他 OpenAI 兼容服务）

默认是 **MockLLM**（本地离线程序简易模拟），所以仓库 clone 下来不需要任何 key 就能跑 demo。
要用你自己的 DeepSeek：

```bash
cp .env.example .env
```

编辑 `.env`：

```bash
LLM_PROVIDER=deepseek
LLM_MODEL=deepseek-chat
LLM_API_KEY=sk-你的key
LLM_BASE_URL=https://api.deepseek.com
```

然后先测连通性：

```bash
python -m cadagent.cli check-llm
```

再跑对话：

```bash
python -m cadagent.cli chat
```

说明：

- `.env` 已在 `.gitignore` 里，**不要把 key 提交到 GitHub**。
- 代码使用 OpenAI-compatible `/chat/completions`，没有引入 agent 框架。
  `cadagent/llm.py` 里的 `OpenAICompatClient` 就是全部网络层。
- 接真实模型后，`clarify` / `plan` / `repair` 的 prompt 需要按实际输出继续调；
  MockLLM 只是保证 demo 可复现，不是最终方案。

真实模型的 prompt 在 `cadagent/prompts/`：

- `clarify_v1.md`：槽位抽取与追问规则
- `plan_v1.md`：输出 `ModelPlan`
- `repair_v1.md`：根据 `ValidationReport` 做最小修复

MockLLM 不读 prompt；接真实模型后需要按实际输出继续调 prompt。

## 目录结构

```
cad-agent/
├─ app.py                 # Gradio 网页入口
├─ cadagent/
│  ├─ schemas.py          # 5 个契约（Pydantic）
│  ├─ config.py           # 环境变量 / 版本记录
│  ├─ llm.py              # LLM 接口 + MockLLM + OpenAI 兼容客户端
│  ├─ prompts/            # 澄清/规划/修复提示词
│  ├─ cadlib/ops.py       # 自研 SCA 工具封装（stand_body / cut_charging_notch / export）
│  ├─ compiler.py         # ModelPlan -> model.py
│  ├─ sandbox.py          # subprocess + timeout + AST 允许列表
│  ├─ validator.py        # 进程 / 几何 / 需求三层校验
│  ├─ orchestrator.py     # 状态机与多轮修改
│  ├─ web.py              # Gradio 聊天 / 参数面板 / 3D 预览
│  ├─ cases.py            # case 运行器与 metrics
│  └─ cli.py              # demo / chat / case 入口
├─ cases/case01_phone_stand/
├─ cases/case05_mouse/
├─ tests/
├─ docs/
├─ runs/                  # gitignore
├─ requirements.txt
└─ .env.example
```

## 设计边界（写报告时直接用）

- **自研部分**：工具封装 `cadlib/ops.py`、流程状态机 `orchestrator.py`、结果校验
  `validator.py`、受限执行 `sandbox.py`、参数化编译 `compiler.py`。
- **SCA 只做几何内核**：实体创建、布尔、拉伸、STEP/STL 导出、STEP 复测和截图。
- **LLM 只做**：需求澄清、`ModelPlan` 规划、根据校验报告修复。参数修改不经过 LLM。
- **受限执行**：独立 `runs/<id>/` 工作目录、60 s 超时、AST 允许列表、最小环境变量
  （不传 API key）。这是“受限执行”，不是安全沙箱，报告中会如实说明。

## Phase 1 重构说明

- `Feature` 增加 `id` / `target` / `inputs` / `when` / `args` 引用能力；
- `compiler.py` 支持拓扑排序、`$param` 引用、编译期 `=表达式`；
- `cadlib/ops.py` 增加 12 个通用操作（基础体、拉伸/旋转、布尔、变换）；
- 新增 `feature_graphs.py`：L 支架、法兰盘、开口盒，以及手机支架/鼠标的通用等价图；
- 新增 `cases/case06_l_bracket`、`case07_flange_plate`、`case08_open_box`。

## 当前限制

- MockLLM 只覆盖 5 类零件；任意新零件需要真实 LLM + 通用特征图。
- 鼠标仍是“缩放球体 + 平底”的近似模型，不是工业级人机工学曲面。
- 圆角/倒角/线性/圆周阵列留到 Phase 2；Phase 1 用多个 `cut` 工具或多次布尔实现。
- 截图来自 SCA 官方渲染，不是自研渲染器。
- 角度/缺口宽度由建模脚本写入 `metrics.json`，报告里标为“自报值”；`bbox`、`volume`、
  `solid_valid` 由 STEP 独立复测。

## 两人分工（当前建议）

| 人 | 负责 |
|---|---|
| 组长 | `schemas.py`、`orchestrator.py`、`cadlib/`、`compiler.py`、`sandbox.py`、`validator.py`、集成与答辩 |
| 组员 | `cadagent/prompts/`、`cadagent/web.py` / `app.py` 的展示层、`cases/` 的输入与验收条件、`docs/`、演示视频脚本 |

组员不需要改核心代码；先对着 `AgentResponse` 和 `case.json` 工作即可。
详细接口见 `docs/interface_v0.md`。
