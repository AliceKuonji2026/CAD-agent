# CAD Agent 前端 UI 交接与两人分工指南

> 面向负责前端 UI / 桌面窗口 / Three.js 交互优化的同学。
> 当前后端、Agent Harness（`read_doc` / `probe` / `trace`）与三维内核已通过 REST API 完全解耦，**不需要懂 OpenCASCADE / SimpleCADAPI 建模细节即可独立迭代 UI**。

---

## 1. 环境准备与 3 种启动方式

先拉取最新分支（建议基于 `a/prompts` 拉出自己的 UI 分支，避免和后端改动互相覆盖）：

```bash
git fetch origin
git checkout a/prompts
git checkout -b feat/ui-studio
```

安装依赖（Windows `.venv` 下）：

```bash
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[ui,desktop,dev]"
```

### 方式一：独立桌面窗口模式（推荐日常运行与演示）
双击 `run_desktop.cmd`，或命令行运行：

```bash
# 正常独立桌面窗口
python desktop.py

# 调试模式：窗口内允许右键审查元素 / F12 DevTools
python desktop.py --debug
# 或用环境变量：
set CADAGENT_UI_DEBUG=1 && python desktop.py
```

- 原理：后台守护线程启动本地 `FastAPI`（`127.0.0.1` 自动选空闲端口），前台通过 `pywebview`（Windows Edge WebView2）弹出原生桌面窗口；关闭窗口时后端自动退出。
- **零缓存热刷新**：`cadagent/server.py` 对 `/` 和 `/static/*`（排除 `vendor/three/`）加了 `Cache-Control: no-store`，修改 `index.html` / `style.css` / `app.js` 后在桌面窗口按 `F5` 即可立即生效。

### 方式二：无 API Key 离线快速调 UI（MockLLM 模式）
调布局、样式、Three.js 相机、剖切、测量时，不需要消耗 LLM Token：

```powershell
$env:LLM_PROVIDER = "mock"
.\.venv\Scripts\python.exe desktop.py --debug
```
输入如 `做个正常大小的手机支架` 或 `做个鼠标`，1~2 秒即可出完整 `.stl` / 参数滑条 / 版本历史。

### 方式三：如果你更习惯 React / Vue + Vite 独立工程
后端 `cadagent/server.py` 已经默认内置了本地开发辅助能力，无需改后端代码即可对接：
1. **CORS 已放行**：允许 `http://localhost:*` 与 `http://127.0.0.1:*` 跨域请求所有 `/api/*`。
2. **自定义端口 & 静态目录**：
   - 先运行 `python app.py`（或指定端口 `set CADAGENT_PORT=7861 && python app.py`）作为纯 API 后端；
   - Vite 配代理 `/api -> http://127.0.0.1:7861`，或直接 `fetch("http://127.0.0.1:7861/api/...")`；
   - 打包后若想用 `desktop.py` 加载你的构建产物：设置 `CADAGENT_STATIC_DIR=你的dist目录` 启动，或直接把构建产物覆盖到 `cadagent/static/`。

---

## 2. 两人分工与代码边界

为减少 Git 合并冲突，推荐按如下边界分工：

### 你的主战场（前端 UI + Three.js + 桌面壳）

| 路径 | 职责 | 改动权限 |
|---|---|---|
| `cadagent/static/index.html` | 三栏布局、弹窗、Tabs DOM 结构 | **自由修改 / 重写** |
| `cadagent/static/style.css` | 视觉设计、主题、响应式布局 | **自由修改 / 重写** |
| `cadagent/static/app.js` | Three.js 场景、组件列表高亮、滑条、剖切/测量交互 | **自由修改 / 重写** |
| `cadagent/static/vendor/three/` | 离线 Three.js 0.170.0 模块（`GLTFLoader`、`STLLoader` 等） | 按需扩充（不要删现有文件） |
| `cadagent/desktop.py` / `desktop.py` / `run_desktop.cmd` | 桌面窗口尺寸、标题、打包、快捷键、保存对话框 | **可按需调整** |

### 后端同学主战场（Agent Harness + SimpleCADAPI 内核 + 校验）

| 路径 | 职责 | 协作约定 |
|---|---|---|
| `cadagent/orchestrator.py` | 对话状态机、`apply_params` 零 Token 守卫、连续迭代 | **不要直接改**，有新需求提给后端 |
| `cadagent/harness.py` / `prompts/` / `sca_docs.py` | LLM 按需读文档、沙箱 `probe`、提示词调优 | **不要直接改** |
| `cadagent/cadlib/ops.py` / `compiler.py` / `validator.py` / `glb.py` | 几何执行、装配体分色 GLB 生成、几何校验 | **不要直接改** |
| `cadagent/schemas.py` / `cadagent/sandbox.py` | 核心数据契约（`v0`）与 AST 沙箱安全边界 | **冻结，严禁破坏性修改** |

### 共同协商接口层
- `cadagent/server.py`：若前端需要新增字段（例如选面坐标回传给对话、SSE 流式推送 Harness 执行进度），双方先商定 JSON 结构再合入 `server.py`。

---

## 3. 后端 REST API 速查（给前端对接用）

启动后端后所有接口如下（默认无认证，本地回环 `127.0.0.1`）：

| 方法 & 路径 | 用途 | 请求体 / 返回关键字段 |
|---|---|---|
| `GET /api/health` | 健康检查 | `{"status": "ok", "version": "0.2.0", "provider": "...", "using_mock": bool}` |
| `GET /api/config` | 当前 LLM 配置与可选服务商列表 | `provider`, `model`, `using_mock`, `providers[]` |
| `POST /api/model/test` | 测试某服务商/Key 连通性 | body: `{provider, model, api_key, base_url, temperature}` -> `{ok, message, latency_ms}` |
| `POST /api/model/apply` | 切换当前服务商并同步给会话 | body 同上 + `session_id` -> 返回新 `/api/config` |
| `POST /api/session` | 创建新建模会话 | 返回完整 **SessionSnapshot**（见下） |
| `GET /api/session/{session_id}` | 读取已有会话快照 | 返回完整 **SessionSnapshot** |
| `POST /api/session/{session_id}/versions/{version}/edit` | 切换当前编辑版本，保留全部历史 | `{"expected_version": 4}` → 更新后的 **SessionSnapshot** |
| `POST /api/session/{session_id}/chat` | 发送自然语言消息 | body: `{"message": "..."}` -> 返回更新后 **SessionSnapshot** |
| `POST /api/session/{session_id}/params` | 零 Token 修改参数重生成 | body: `{"patch": {"param_name": 70.0}, "note": "..."}` -> **SessionSnapshot** |
| `GET /api/session/{session_id}/artifact/{ver_dir}/{filepath}` | 获取 `.glb` / `.stl` / `.step` / `.png` / `parts/*.stl` | 支持 `v1`、`v2` 等目录，已做路径穿越防护 |

### SessionSnapshot 核心字段说明

```json
{
  "session_id": "32位hex",
  "version": 1,
  "latest_version": 1,
  "versions": [
    {"version": 1, "editable": true, "parent_version": null, "model_url": "/api/session/{id}/artifact/v1/preview.glb", "summary": "手机支架", "params": {"angle": 65.0}}
  ],
  "prev_version": 0,
  "status": "model_ready | need_clarification | failed | idle",
  "message": "Agent 回复文本",
  "questions": [{"slot": "...", "prompt": "...", "choices": ["..."]}],
  "llm": {"provider": "deepseek", "label": "...", "model": "...", "using_mock": false},
  "plan": {"part": "...", "summary": "...", "params": {...}, "features": [...], "checks": [...]},
  "param_specs": [{"key": "angle", "value": 65.0, "min": 35.0, "max": 85.0, "step": 1.0}],
  "parts": [{"id": "frame", "name": "机架", "color": [0.35, 0.4, 0.48], "url": "/api/.../parts/frame.stl"}],
  "model_url": "/api/session/{id}/artifact/v1/preview.glb",
  "prev_model_url": null,
  "artifacts": {"step": "...", "stl": "...", "viewport": "...", "prev_viewport": "..."},
  "validation": {"passed": true, "summary": "...", "checks": [...]},
  "metrics_summary": {"volume": 60514.3, "surface_area": 25922.4, "bbox": [...], "counts": {...}, "constraint_solved": true},
  "error_log": "",
  "model_py": "...",
  "trace": [{"step": 1, "action": "read_doc|probe|submit_model|validate|repair|modify_params", "ok": true, "detail": "...", "latency_ms": 120}]
}
```

> **提示**：多部件 / 带颜色的模型 `model_url` 返回 `.glb`（内部 Mesh 名已对应 `parts[].id`，可做部件点击高亮与爆炸视图）；单件无分色时回退返回 `model.stl`。

**版本对比**　`versions` 按同一会话的版本号升序排列。列表跳过没有预览文件、文件为空或校验失败的版本，保留原编号。旧会话可以没有校验记录。恢复会话后使用新会话的预览地址。缺少建模方案的版本只能预览（`editable: false`）。

「版本对比」默认使用最近两个可预览的版本。A、B 可以任选、互换，支持同视角并排和叠影。下拉框显示相对来源版本（`parent_version`）的变化，旧记录缺少来源时与上个可预览版本比较。画布右下角展示 A 到 B 的数值参数差异。下拉选择只影响预览，编辑与下载仍使用当前模型。旧服务没有 `versions` 字段时，界面沿用 `prev_model_url` 和 `model_url`。

**从历史版本继续编辑**　已有 v1 至 v4 时，点击「从 v1 继续编辑」会在原会话里恢复 v1 的模型、参数和导出文件。此时 `version` 为 1，已分配的最大编号 `latest_version` 仍为 4。可以直接点「回到 v4」。切换本身不建模，同一页面会为当前会话的每一版分别暂存未应用的参数输入。

从 v1 应用参数或通过对话成功重建后，新模型记为 v5（基于 v1），v1 至 v4 的目录全部保留。若中间有失败或自动修复，编号可能跳过。服务端把版本来源和建模上下文保存在会话的 `studio/` 子目录。切换版本、发送对话和应用参数时，前端随请求发送当前的 `expected_version`。如果另一个窗口已切换版本，服务端返回 HTTP 409，重新打开会话即可同步。

---

## 4. UI 同学推荐改造清单（按优先级）

1. **P0 — 实机视觉走查与交互打磨**
   - 在 `python desktop.py --debug` 下测试不同尺度零件（20mm 螺母 vs 300mm 四连杆）的相机自动适配、`OrbitControls` 阻尼手感；
   - 优化参数面板：支持数值输入框直接回车提交、增加参数分组或“重置本轮参数”按钮、防抖滑条加 loading 反馈。
2. **P1 — Three.js 工具增强（项目演示高分项）**
   - 增加快捷视角按钮（前视图 / 顶视图 / 右视图 / 等轴测 + 线框切换）；
   - 优化剖切面（添加半透明辅助截面框、支持反向翻转剖切方向）；
   - 增加**点击零件 / 批注直达对话框**（例如选中 `coupler` 零件后点“引用到对话”，自动在输入框插入 `[针对部件 coupler] `）。
3. **P2 — 进度反馈与导出体验**
   - 与后端配合增加 SSE / 轮询，在模型生成期间实时滚动显示 Harness 步骤（正在查文档 / 正在探针试算 / 正在自动修复），避免“卡住等待”；
   - 优化前后版本对比：在 3D 视口支持 `prev` 与 `current` 半透明叠影切换，不只依赖缩略图。

---

## 5. Git 协作规范

- **严禁提交**：`.env`、`key.txt`、`runs/`、`.venv/`、`.simplecad/`（已在 `.gitignore` 中忽略，提交前请用 `git status -s` 再确认一遍）。
- 提交前至少跑通一次回归测试（不破坏后端 API 与静态资源路由）：
  ```bash
  .\.venv\Scripts\python.exe -m pytest -q
  ```
- 建议每次合入前先 `git pull --rebase origin a/prompts` 再提 PR 或合并。
