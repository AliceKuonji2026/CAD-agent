# CAD Agent Studio（Project 3）

基于 **SimpleCADAPI (`simplecadapi==2.3.0.post1`)**、**OpenAI Agents SDK Harness (`openai-agents`)** 与 **Marimo 多文件工作区** 的自然语言参数化 3D CAD 智能体。支持需求澄清与冲突检测、几何建模/装配规划、受限执行、STEP/B-Rep 独立多维度校验、多轮对话与零 Token 滑条改参，以及基于 FastAPI + Three.js + pywebview 的四主题独立桌面工作台。

---

## 一、核心架构与流程

```text
用户自然语言 / 历史会话 / 参数编辑
  ↓  Clarify & Conflict Guard (orchestrator.py + clarify_v1.md)
结构、尺寸/单位、位置关系抽取 & 物理冲突拦截（缺失/矛盾则先追问）
  ↓  Agent Harness (openai-agents SDK + Tool Calling / Cell Cache / VLM 视觉审图)
     ├─ read_doc / list_ops      （按需查阅 SimpleCADAPI 文档与 Skill）
     ├─ write_file / run_notebook（编写零件与总装 Marimo .py，含静态/动态干涉检查与实时预览）
     └─ render_preview / submit  （四视图 BREP 渲染 + 视觉自检 + 中途反馈注入）
  ↓  Compiler & Execution Boundary (compiler.py + sandbox.py)
快照保存工作区至 vN/workspace/ + 生成可独立重建的 model.py + 受限子进程执行
  ↓  Independent 3-Layer Validation (validator.py)
进程退出检查 → AP242DIS STEP/STL/B-Rep 实测（尺寸、通孔/盲孔、分件位置/中心距、干涉） → 自动修复/报错停止
  ↓  AI-CAD Studio Workbench (server.py + cadagent/static/ + desktop.py)
实时部件与源码追踪 · 中途反馈干预 · 四套极简主题 · 3D 点选高亮 · 爆炸图/剖切/测距 · rigid_v3 机构运动仿真
```

---

## 二、快速安装与启动（Windows / Linux / macOS）

### 1. Windows 推荐启动方式（独立桌面窗口）

确保已安装 Python 3.12（及系统自带 Edge WebView2 Runtime）：

- **方式 A（无命令行一键启动，推荐）**：首次安装双击根目录 [`run_desktop.cmd`](run_desktop.cmd)（自动创建 `.venv` 并安装 `.[ui,desktop,dev]`）；之后直接双击 [`启动 CAD Agent Studio.vbs`](启动%20CAD%20Agent%20Studio.vbs) 或桌面快捷方式 **CAD Agent Studio**（可在 **设置 → 界面与存储** 一键创建）即可秒开加载页并进入原生桌面窗口。
- **方式 B（命令行与调试模式）**：

```powershell
# 创建虚拟环境并安装全量依赖（开发 + UI + 桌面）
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[ui,desktop,dev]"

# 启动桌面工作台（--debug 可开启右键审查元素 / F12）
.\.venv\Scripts\python.exe desktop.py --debug

# 或仅启动本地 Web 服务（浏览器打开终端输出的地址）
.\.venv\Scripts\python.exe app.py
```

### 2. Linux / macOS 启动方式

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[ui,desktop,dev]"
python desktop.py          # 独立桌面窗口
# 或 python app.py         # 浏览器访问 http://127.0.0.1:7860
```

### 3. CLI 演示、对话与评测命令

```powershell
# 离线 MockLLM 三轮演示（无需 API Key）
$env:LLM_PROVIDER = "mock"
.\.venv\Scripts\python.exe -m cadagent.cli demo

# 真实大模型连通性检测与命令行对话
.\.venv\Scripts\python.exe -m cadagent.cli check-llm --provider deepseek --model deepseek-chat
.\.venv\Scripts\python.exe -m cadagent.cli chat

# 运行前端纯 JS 单元测试 & 后端全量 pytest（请顺序运行，勿并发）
node --test tests\*.test.mjs
.\.venv\Scripts\python.exe -m pytest -q
```

---

## 三、大模型配置（支持按任务独立配置 API）

支持 **DeepSeek**、**Gemini**、**OpenAI**、**智谱 GLM**、**通义千问 DashScope**、**Moonshot Kimi**、**Ollama 本地模型**、**Codex CLI** 与任意 **OpenAI 兼容接口**（定义于 [`cadagent/providers.py`](cadagent/providers.py)）。

1. **工作台弹窗配置（推荐）**：点击左上角模型胶囊按钮，分别配置 **主建模**、**视觉审图（VLM）** 与 **需求澄清**，支持在线「测试连接」并持久化保存到本地 `.cadagent_api_config.json`（已被 `.gitignore` 忽略）。
2. **`.env` 环境变量配置**：复制 [`.env.example`](.env.example) 为 `.env` 并填入 `LLM_PROVIDER`、`LLM_MODEL`、`LLM_API_KEY`（严禁将 `.env` / `key.txt` / `.cadagent_api_config.json` 提交到 Git）。

---

## 四、工作台功能特性

- **实时建模反馈与中途反馈（Steering）**：生成期间实时展示大模型 `THINKING` 流、工具执行步骤、`workspace/*.py` 模块构建状态与带 CSS 行号的实时源码，每完成一个零件/装配即增量渲染到 3D 视口；生成过程中可随时在聊天框发送**中途改进意见**（无锁注入 Harness，提交前自动采纳）。
- **四套简约主题与 3D 视口联动**：内置 `mist`（雾港浅灰）、`obsidian`（暗夜工作室）、`paper`（极简宣纸）、`blueprint`（工程蓝图）四套主题，自动联动 3D 网格线、模型轮廓边线与剖切面色彩；支持 **3D 画布直接点击零件反选高亮**、三向爆炸视图、自适应步长剖切、两点测距及结果引用。
- **零 Token 改参 + 多轮结构迭代**：对现有模型仅修改数值参数时走零 Token 快速重编；若同时提出增删特征（如打孔、开槽、加盖）则保留已有上下文交由 LLM 结构重规划；支持基于任意历史版本（如 `v1`）分支继续编辑。
- **机构运动仿真（`rigid_v3`）**：针对机械臂、齿轮啮合、四连杆、自行车传动等装配体，解耦静态 `scad.use(...)` 与驱动参数并通过 `Placement` 求解与验证运动轨迹，内置多姿态动态碰撞干涉检测。
- **可独立重跑的交付产物**：每次运行产物按版本保存在 `runs/<session_id>/vN/` 下：
  - `workspace/`（该版本冻结的 Marimo 源模块快照）+ `model.py`（通过相对路径独立重建，不依赖原始工作区或本机绝对路径）
  - `model.step`（AP242DIS 装配体）、`model.stl`、`model.scadpkg`、`views_4panel.png`、`viewport.png`
  - `params.json`、`metrics.json`（含 `brep_features` 孔特征与干涉诊断）、`validation.json`、`stdout.log` / `stderr.log`
  - 会话级 `conversation.jsonl`（含每轮 LLM 耗时与 Token 统计）、`session.json`、`meta.json`（含 `versions` 与 `sca_invocation` 调用元信息）

---

## 五、项目结构与技术边界

| 路径 | 职责 | 边界与说明 |
|---|---|---|
| `cadagent/schemas.py` | 核心 Pydantic 数据契约（`v0`） | 前后端与用例共用契约（冻结） |
| `cadagent/orchestrator.py` | 状态机、冲突拦截、多轮编辑、Token/Trace/Steering | 自研核心流程控制 |
| `cadagent/agents_harness.py` / `harness.py` | Tool Calling 循环、Verify-First、VLM 自检与干预 | 对接 `openai-agents` 与多模型 |
| `cadagent/sca_workspace.py` / `sca_docs.py` | Marimo Notebook 执行与缓存、文档检索、动态干涉与增量 GLB | 自研 SCA 工具封装与预览管线 |
| `cadagent/compiler.py` / `sandbox.py` | 参数化编译、AST 允许列表、独立工作区快照、子进程超时边界 | 受限执行（非 OS 级安全沙箱） |
| `cadagent/validator.py` / `cadlib/ops.py` | 三层校验与独立 STEP B-Rep 几何实测（尺寸、通/盲孔、位置、干涉） | 独立几何复测，不信任自报数值 |
| `cadagent/motion.py` / `glb.py` | `rigid_v3` 刚体运动解析与平滑法线 GLB 打包 | 三维可视与机构仿真增强 |
| `cadagent/server.py` / `desktop.py` / `cadagent/static/` | FastAPI 后端、pywebview 桌面壳、Three.js 多主题前端工作台 | 纯 REST API + WebGL 解耦 |

> 前端协作规范与全部 18 个 REST API 契约详见 [`docs/ui_handoff.md`](docs/ui_handoff.md)；系统架构与工具定义见 [`docs/framework.md`](docs/framework.md)；对照评分标准的完整评测报告与可核查证据包见 [`docs/evaluation_report.md`](docs/evaluation_report.md) 与 [`benchmarks/rubric_evidence/`](benchmarks/rubric_evidence/)。
