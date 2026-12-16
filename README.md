# CAD Agent（Project 3 基本任务骨架）

基于 SimpleCADAPI（SCA）的自然语言 CAD 建模智能体。当前版本已经可以离线跑通
**需求澄清 → 规划 → 生成参数化脚本 → 受限执行 → STEP/STL/截图 → 三维校验 → 多轮参数修改** 的最小闭环。

Phase 1 已把几何层从“零件宏”迁移为**通用 FeatureGraph**：

- 通用操作：`box` / `cylinder` / `sphere` / `cone` / `extrude_polyline` /
  `extrude_rectangle` / `revolve_polyline` / `union` / `cut` /
  `translate` / `rotate` / `scale`；
- 新零件只需组合这些特征，不再新增 `xxx_body()` 宏；
- 当前示例：手机支架、鼠标、L 型支架、法兰盘、开口收纳盒；
- `phone_stand` / `mouse` 的澄清与参数编辑逻辑保留，但编译时也走通用特征图；
- **接真实模型后不再限制为这 5 类**：垫圈、齿轮、六角螺母、杯子等任意零件都会
  由 LLM 写成通用特征图后编译执行（`part` 使用自由字符串）。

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
| FastAPI + Uvicorn | AI-CAD Studio Web 后端与静态资源服务 |
| Three.js（本地 vendored） | 离线 WebGL 预览、分部件选中高亮、剖切面、3D 测量 |
| Gradio | 6.x（可选，旧版网页前端 `cad-agent-gradio`） |
| 平台 | Windows x64、Linux x64 / ARM64、macOS 14+（Apple Silicon）有对应的 SimpleCADAPI 安装包 |

## 启动工作室

各平台建议使用 Python 3.12。克隆仓库后，在仓库根目录执行。

| 系统 | 独立桌面窗口 |
|---|---|
| Windows x64 | 安装 [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)，双击 `run_desktop.cmd`。脚本会创建虚拟环境并安装所需依赖。 |
| Linux | 在有图形桌面的环境中安装桌面依赖，再运行 `python desktop.py`。桌面安装项会同时安装 Qt WebEngine。 |
| macOS 14+（Apple Silicon） | 安装桌面依赖后运行 `python desktop.py`。窗口使用系统的 WKWebView。 |

Linux 和 macOS 安装命令：

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[ui,desktop]"
python desktop.py
```

三个系统都可以用现代浏览器打开同一个工作室。安装 `python -m pip install -e ".[ui]"`，运行 `python app.py`，再打开终端打印的本地地址。Windows 已通过 `run_desktop.cmd` 建好环境时，可直接运行 `.venv\Scripts\python.exe app.py`。

桌面窗口可加 `--debug` 开启调试工具。运行测试时安装 `.[ui,dev]`，再执行 `python -m pytest -q`。

安装后也可以用 console script：

```bash
cad-agent demo
cad-agent chat
cad-agent-desktop     # 独立桌面窗口（pywebview）
cad-agent-ui          # 浏览器 FastAPI + Three.js 工作室
cad-agent-gradio      # 旧版 Gradio 前端（可选）
```

> 给前端同学：请直接阅读 [UI 交接与分工指南](docs/ui_handoff.md)，包含独立窗口调试、CORS、API 契约和前后端文件边界。

## 网页前端（FastAPI + Three.js AI-CAD Studio）

```bash
python app.py
# 或
cad-agent-ui
```

按终端输出打开 `http://127.0.0.1:<port>`。当前工作台支持：

- **对话与连续迭代**：左侧聊天直连 `AgentSession.handle()`；在用户已手动拖动参数修改之后继续对话，LLM 会基于最新 `params` 增量迭代而非覆盖回初始默认值；
- **模型切换**：点击顶部模型名称，选择服务商和模型预设，也可以手动输入模型 ID。点击「测试连接」检查当前账号或 API 项目能否使用该模型，点击「应用模型」切换当前会话。
- **三维视图** 工作台使用雾港背景和本地 Three.js，支持部件高亮、上下／左右／四周爆炸拆解、X／Y／Z 轴剖切与反向剖切、两点测距。可将测量结果插入对话。
- **部件与参数** 在右侧点「全选」高亮同类部件。以磁轴键盘为例，选中键帽组后，可一次调整整组的高度、间隙等共用参数。独立磁轴也可以整组选择，统一调整磁轴边长、高度等参数。单独点某个键帽可以查看它的位置，共用参数仍会影响整组。悬停在参数名上可查看原始变量名。点「应用参数」一次重建所有待应用的修改。
- **调整布局** 拖动 3D 视图左右的竖条，分别调整对话区和右栏的宽度。上下拖动右栏横条可调整部件表和参数面板的高度。浏览器会记住比例。用 Tab 聚焦分隔条后可以按方向键微调，双击或按 Enter 恢复该处的默认比例。
- **执行轨迹与校验** 在左侧查看建模进度、校验报告和生成的 Python 代码。
- **版本对比** 从顶部打开「版本对比」，选择同一会话的任意两个可预览版本，支持并排、叠影及参数差异。选择 A、B 只改变预览。
- **从历史版本继续** 点击「从 v1 继续编辑」可恢复第一版并接着对话或调参。已有四版时，再次成功建模会生成 v5（基于 v1），原有四版全部保留。缺少建模方案的旧版本只能预览。
- **打开历史模型** 在「聊天记录」里选中会话，点底部「打开模型并继续」恢复本机仍保存的模型。
- **导出下载** 点 STEP 或 STL 后核对文件名、格式和模型版本，点「确认下载」才会下载。点「取消」或按 Esc 可退出。

前端只通过 FastAPI HTTP 接口调用 `AgentSession`，不直接 import SCA；离线 vendored Three.js 位于 `cadagent/static/vendor/three/`，无外网也能正常渲染。

Codex 的两种选项都使用本机 Codex CLI。找不到 CLI 时，可以通过 `CADAGENT_CODEX_BIN` 指定路径。

- **Codex（ChatGPT 登录）** 使用本机已有的 Codex 登录。先在本机运行 `codex login`，然后在网页里选择模型。
- **Codex（OpenAI API Key）** 使用 OpenAI API 项目额度。可以在网页填 Key，也可以在本机配置 `CODEX_API_KEY` 或 `OPENAI_API_KEY`。网页填写的 Key 保存在当前服务进程，重启后需要重新输入。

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

## 多模型支持（DeepSeek / OpenAI / GLM / Qwen / Kimi / Ollama / 自定义）

默认是 **MockLLM**（本地离线规则），所以仓库 clone 下来不需要任何 key 就能跑 demo。
所有真实模型都走同一个 OpenAI-compatible `/chat/completions` 适配器，
服务商预设集中在 `cadagent/providers.py`：

| provider | 预设模型 | 默认 Base URL | 密钥环境变量 |
|---|---|---|---|
| `deepseek` | `deepseek-chat` / `deepseek-reasoner` | `https://api.deepseek.com` | `DEEPSEEK_API_KEY` |
| `openai` | `gpt-4o-mini` / `gpt-4o` / `gpt-4.1-*` | `https://api.openai.com/v1` | `OPENAI_API_KEY` |
| `zhipu` | `glm-4-flash` / `glm-4-air` / `glm-4-plus` | `https://open.bigmodel.cn/api/paas/v4` | `ZHIPU_API_KEY` |
| `dashscope` | `qwen-plus` / `qwen-max` / `qwen-turbo` | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `DASHSCOPE_API_KEY` |
| `moonshot` | `moonshot-v1-8k/32k/128k` | `https://api.moonshot.cn/v1` | `MOONSHOT_API_KEY` |
| `ollama` | `qwen2.5:7b` / `llama3.1:8b` … | `http://localhost:11434/v1` | 无需 |
| `custom` | 任意模型 ID | 自填 | `CUSTOM_API_KEY`（可选） |

两种切换方式：

**1）网页里随时切换（推荐）**

打开 UI → 右侧 **⚙️ 模型** 标签页 → 选服务商 / 模型（也可手输任意模型 ID）→
填 Key / Base URL → 点 **应用模型**。当前会话立即换模型，已生成的模型和参数不会丢；
点 **测试连接** 可以在不切换的情况下先 ping 一次。密钥只留在进程内，不写磁盘。

**2）`.env` 固定默认值**

```bash
cp .env.example .env
```

```bash
LLM_PROVIDER=deepseek
LLM_MODEL=deepseek-chat
LLM_API_KEY=sk-你的key
# 也可以不写 key，直接从文件读（一行，引号可选）：
# LLM_API_KEY_FILE=C:\Users\A\Desktop\key.txt
LLM_BASE_URL=https://api.deepseek.com
# 按服务商分别放 key，UI/CLI 切过去时自动复用：
# OPENAI_API_KEY=sk-...
# ZHIPU_API_KEY=...
```

测连通性（可临时指定服务商，不写盘）：

```bash
python -m cadagent.cli check-llm
python -m cadagent.cli check-llm --provider deepseek --model deepseek-chat
python -m cadagent.cli check-llm --provider ollama --model qwen2.5:7b
```

再跑对话：

```bash
python -m cadagent.cli chat
```

说明：

- `.env` 已在 `.gitignore` 里，**不要把 key 提交到 GitHub**。
- 代码使用 OpenAI-compatible `/chat/completions`，没有引入 agent 框架。
  `cadagent/llm.py` 里的 `OpenAICompatClient` 就是全部网络层；
  `cadagent/providers.py` 只放服务商元数据（URL、推荐模型、环境变量名）。
- DeepSeek / OpenAI 会自动带 `response_format=json_object`；`deepseek-reasoner`
  会自动跳过 temperature 和 JSON 模式。缺少 Key 或 Base URL 时会回退到 MockLLM，
  并在 UI 状态栏说明原因。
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
│  ├─ providers.py        # 多服务商预设（URL / 模型 / 环境变量名）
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

- MockLLM 只覆盖 5 类内置零件；任意新零件需要真实 LLM + 通用特征图。
- 自定义零件的自动校验只覆盖 STEP 可测量：`solid_valid` / `volume_positive` /
  `volume` / `surface_area` / `bbox_x/y/z`，以及与 `params` 同名的键；
  其它 check id 会被跳过并在 `assumptions` 里注明。
- 自定义零件的几何精度取决于 LLM：复杂阵列可能一次不通过，修复循环会带着
  SCA 的 stderr（如“实体分离”“布尔失败”）重试；必要时换个描述或补关键尺寸。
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
