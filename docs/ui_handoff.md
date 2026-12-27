# CAD Agent Studio 前端 UI 优化与交接开发文档

> **读者**：负责前端 UI 美化、多主题切换、交互体验与 Three.js 视口优化的协作同学。
> 当前 **后端 FastAPI + SimpleCADAPI 工作区内核 + 运动仿真 + 实时流式反馈/中途干预** 已全部就绪并与前端通过 REST API 完全解耦，**无需了解 OpenCASCADE / Marimo 几何建模细节，即可安全地重设视觉风格、主题配色与交互体验**。

---

## 1. 环境启动、热刷新与测试方法

先基于当前主工作分支拉出你自己的 UI 分支：

```bash
git fetch origin
git checkout a/prompts
git checkout -b feat/ui-themes
```

### 方式一：独立桌面窗口热刷新（日常调 UI 首选）

双击根目录 `run_desktop.cmd`，或命令行运行：

```powershell
# 正常桌面窗口
.\.venv\Scripts\python.exe desktop.py

# 带 DevTools 调试模式（允许右键检查 / F12）
.\.venv\Scripts\python.exe desktop.py --debug
```

- **零缓存热刷新**：`cadagent/server.py` 已对 `/` 与 `/static/*`（排除 `vendor/three/`）强制添加 `Cache-Control: no-store`。修改 `index.html`、`style.css`、`workspace.css`、`app.js` 后在桌面窗口直接按 **`F5`** 即可即时生效。

### 方式二：无 Key 离线 Mock 模式调 UI

调试布局、组件高亮、参数滑条、主题切换时无需消耗真实 LLM Token：

```powershell
$env:LLM_PROVIDER = "mock"
.\.venv\Scripts\python.exe desktop.py --debug
```

发送 `"做个手机支架"` 或 `"做个鼠标"`，1~2 秒即可返回完整模型、参数表与多部件列表。若要调试 **实时模块流 / 运动仿真 / 复杂装配体**，可直接点击顶部「聊天记录」打开本地 `runs/` 下已生成的真实模型（自动同步，无需联网）。

### 方式三：如果你偏好浏览器 / React / Vue + Vite 独立前端

1. 启动纯 API 服务：`.\.venv\Scripts\python.exe app.py`（或 `$env:CADAGENT_PORT="7861"`）。
2. `server.py` 已开启 `http://localhost:*` 与 `http://127.0.0.1:*` 的全量 CORS 放行。
3. 构建后的静态包可通过环境变量 `CADAGENT_STATIC_DIR=你的dist目录` 直接由 `desktop.py` 加载，或直接覆盖到 `cadagent/static/`。

### 提交前必跑的两条快速测试

> **注意**：不要同时并发运行多个 `pytest`（OpenCASCADE 对内存并发敏感），请逐条顺序执行：

```powershell
# 1. 前端纯 JS 模块单元测试（约 0.5 秒，改完布局/部件分组/爆炸/对比模块必跑）
node --test tests\*.test.mjs

# 2. 后端 + 接口全量回归测试
.\.venv\Scripts\python.exe -m pytest -q
```

---

## 2. 代码所有权与前端模块地图

### 你的可自由修改区域（`cadagent/static/`）

| 文件 | 当前职责 | 改造建议 |
|---|---|---|
| `cadagent/static/index.html` | 三栏布局、顶部工具栏、模态框 DOM | **保留现有 `id` 挂钩**，可加主题切换下拉/气泡与紧凑布局结构 |
| `cadagent/static/style.css` | 基础色彩 Token、栅格骨架、弹窗样式 | 将写死颜色收敛为 CSS Variables，支撑多主题皮肤 |
| `cadagent/static/workspace.css` | 工业风细节样式、实时卡片、代码 Tab、流式状态徽章 | 与 `style.css` 统一 Token 体系（去掉零散硬编码 `#fff`） |
| `cadagent/static/app.js` | Three.js 视口、轮询渲染、实时预览、参数滑条、中途反馈 | 可将相机/主题/材质同步逻辑进一步模块化 |
| `cadagent/static/workspace.js` | 雾港背景挂载、模型中文标题、Range `--fill` 联动 | **重要**：主题切换时应动态更新 `#scenery` 显示与 Three.js 背景色 |
| `cadagent/static/mist.js` | 程序化生成「雾港」底层 Canvas 插画 | 浅色默认主题使用；暗色/极简主题可隐藏或切换网格底纹 |
| `cadagent/static/chat-history.js` | 本地浏览器 + 服务端 `runs/` 历史会话自动同步与搜索恢复 | 接口已稳定，按需统一对话框风格 |
| `cadagent/static/pane-layout.js` | 三栏可拖拽分隔条逻辑 | 已覆盖 `tests/pane-layout.test.mjs`，改尺寸规则同步改单测 |
| `cadagent/static/model-inspector.js` | 参数分组/中文标签映射、部件聚合高亮 | 已覆盖 `tests/model-inspector.test.mjs` |
| `cadagent/static/exploded-view.js` | 装配体爆炸拆解方向与位移计算 | 已覆盖 `tests/exploded-view.test.mjs` |
| `cadagent/static/version-comparison.js` | 双版本并排/半透明叠影对比控制器 | 已覆盖 `tests/version-comparison.test.mjs` |
| `cadagent/static/vendor/three/` | 离线 Three.js 0.170.0 (`OrbitControls`, `GLTFLoader`, `STLLoader`) | 请勿删除现有文件 |

### 后端只读区（请勿直接修改）

- `cadagent/schemas.py`：**核心数据契约（`v0`）冻结，严禁修改**。
- `cadagent/orchestrator.py`、`cadagent/agents_harness.py`、`cadagent/harness.py`、`cadagent/sca_workspace.py`、`cadagent/motion.py`、`cadagent/glb.py`：建模 Harness 与三维内核。如需要额外字段，先与后端约定并在 `server.py` 扩展。

---

## 3. 后端全部 REST API 接口契约（18 个接口）

> 所有接口默认监听 `http://127.0.0.1:<port>`，无鉴权。实时接口均对 `GET` / `steer` 做了**无锁读取优化**（不阻塞于正在执行的 LLM/OCCT 建模锁）。

### 3.1 健康检查与模型/任务级 API 配置

| 方法 & 路径 | 用途 | 请求体 / 返回核心字段 |
|---|---|---|
| `GET /api/health` | 服务健康检查 | `{"status": "ok", "version": "0.2.0", "provider": "...", "using_mock": bool}` |
| `GET /api/config` | 读取当前配置及可选服务商 | `provider`, `model`, `temperature`, `using_mock`, `vision_enabled`, `tasks.{modeling,vision,clarify}`, `providers[]` |
| `POST /api/model/test` | 测试某服务商与 Key 连通性 | body: `{provider, model, api_key, base_url, temperature, session_id, task}` → `{ok, using_mock, model, latency_ms, message}` |
| `POST /api/model/apply` | 保存并切换建模/视觉/澄清 API | body 同上 + `{vision: {enabled, provider, model, api_key, base_url}, clarify: {...}}` → 返回更新后 `/api/config` |

### 3.2 会话、历史记录与版本管理

| 方法 & 路径 | 用途 | 请求体 / 返回核心字段 |
|---|---|---|
| `POST /api/session` | 创建新建模会话 | 返回完整 `SessionSnapshot` |
| `GET /api/session/{session_id}` | 获取会话最新快照 | 返回完整 `SessionSnapshot` |
| `GET /api/history/runs?limit=100` | 扫描本地 `runs/s_*` 已有会话 | `{"runs": [{"id": "s_...", "messages": [...], "has_model": bool, "version_count": int, "updated_at": epoch_ms}]}` |
| `POST /api/session/resume` | 从本地 `runs/` 恢复历史会话 | body: `{"run_id": "s_..."}` → `SessionSnapshot` |
| `POST /api/session/{session_id}/versions/{version}/edit` | 切换当前编辑基准版本（保留历史） | body: `{"expected_version": int}` → `SessionSnapshot`（版本冲突返回 HTTP 409） |

### 3.3 对话建模、实时进度流与中途反馈干预（核心重点）

| 方法 & 路径 | 用途 | 请求体 / 返回核心字段 |
|---|---|---|
| `POST /api/session/{session_id}/chat` | 发送建模/图文/结构修改需求 | body: `{"message": "...", "images": [{"name": "ref.png", "data_url": "data:image/png;base64,..."}], "operation_id": "uuid", "expected_version": int}` → `SessionSnapshot`（支持仅传图不写字，前端对应 `#attachImageBtn` / `#chatImageInput` / `#chatImagePreview`） |
| `POST /api/session/{session_id}/steer` | **建模中途提出改进意见（不阻塞）** | body: `{"message": "把底座加厚到 20mm"}` → `{"ok": true, "queued": {"id", "text", "ts", "applied"}}`。仅在建模运行中有效；空闲状态调用返回 HTTP `409`。 |
| `GET /api/session/{session_id}/progress` | **轮询实时思考、轨迹、部件、代码与增量 3D 预览** | 建议 350~400ms 轮询一次，返回 `Cache-Control: no-store` JSON（结构见下）。 |
| `GET /api/session/{session_id}/workspace/{filepath}` | **无锁实时读取工作区 `.py` 源码** | 返回 `{"path": "arm_base.py", "content": "...", "size": 2612}`，路径越界返回 `403`。 |
| `GET /api/session/{session_id}/live/{filepath}` | **无锁获取建模中的增量 3D 预览** | 如 `/api/session/{id}/live/live_preview.glb`，带 `Cache-Control: no-store`。 |

#### `GET /api/session/{session_id}/progress` 返回结构示例

```json
{
  "operation_id": "前端生成的 UUID",
  "stage": "received | clarify | plan | read_doc | list_ops | write_file | run_notebook | render_preview | submit_workspace | user_steer | steer_applied | build | validate | visual_review | repair | preview | null",
  "elapsed_ms": 14820,
  "thinking": "最近 1200 字流式推理内容...",
  "stream_chars": 2048,
  "trace": [
    {"step": 1, "ts": "...", "version": 0, "action": "write_file", "detail": "arm_base.py (2612B)", "ok": true, "latency_ms": 12}
  ],
  "live_workspace_files": [
    {"path": "arm_base.py", "kind": "part", "size": 2612, "status": "passed", "volume": 3041796.0, "part_count": 1, "error": "", "updated_at": "..."},
    {"path": "product.py", "kind": "assembly", "size": 5210, "status": "running", "volume": null, "part_count": 0, "error": "", "updated_at": "..."}
  ],
  "live_code_file": "product.py",
  "live_code": "# 最近一次 write_file 的源码（最多 16000 字符）",
  "live_preview_rev": 3,
  "live_model_url": "/api/session/{sid}/live/live_preview.glb",
  "live_parts": [
    {"id": "arm_base", "name": "四孔安装底座", "stl": "parts/arm_base_0_arm_base.stl", "color": [0.22, 0.24, 0.27], "volume": 3041796.0}
  ],
  "steering_messages": [
    {"id": "a1b2c3d4", "text": "底座加厚到 20mm", "ts": "...", "applied": true}
  ]
}
```

> **前端接入提示**：
> 1. 当 `live_preview_rev` 递增且 `live_model_url` 非空时，拼接 `?rev=${live_preview_rev}` 传给 `mainView.loadUrl(...)` 即可在 3D 视口增量展示已验证完成的零件与装配体；若模型包含多个尚在单测阶段的 `Part`，后端已自动按非重叠间距排布。
> 2. 建模期间 `#sendBtn` 在 `state.canSteer === true` 时保持可用并切换为「中途反馈」，回车或点击即可通过 `POST /steer` 注入指令，Agent 会在当前工具完成后立即读取并在提交前落实。

### 3.4 零 Token 改参、运动仿真与文件下载

| 方法 & 路径 | 用途 | 请求体 / 返回核心字段 |
|---|---|---|
| `POST /api/session/{session_id}/params` | 修改数值参数并零 Token 重建 | body: `{"patch": {"param_name": 70.0}, "note": "...", "expected_version": int}` → `SessionSnapshot` |
| `POST /api/session/{session_id}/motion/bake` | 求解并缓存机构运动序列 | body: `{"param": "demo_phase", "start": 0, "end": 360, "steps": 18}` → `{format: "rigid_v3" | "mesh", start, end, loop, analytic, frames | frame_urls}` |
| `GET /api/session/{session_id}/motion/{rel_path}` | 读取网格帧 `.glb`（仅 `mode === "mesh"`） | 二进制 `model/gltf-binary` |
| `GET /api/session/{session_id}/artifact/{ver_dir}/{filepath}` | 获取版本产物（`.glb`/`.stl`/`.step`/`.scadpkg`/`.png`） | 注意前端显示前需判断版本有效性 |

### 3.5 `SessionSnapshot` 完整字段一览

```json
{
  "session_id": "32位hex",
  "run_id": "s_20261220_204155_2be96b",
  "version": 1,
  "latest_version": 1,
  "versions": [{"version": 1, "editable": true, "parent_version": null, "model_url": "...", "summary": "...", "params": {}}],
  "prev_version": 0,
  "repair_count": 0,
  "status": "idle | need_clarification | model_ready | failed",
  "message": "Agent 回复文本",
  "questions": [{"slot": "...", "text": "...", "options": ["..."]}],
  "llm": {"provider": "deepseek", "label": "DeepSeek", "model": "deepseek-chat", "using_mock": false, "fallback_reason": ""},
  "plan": {"part": "...", "summary": "...", "params": {}, "features": [], "checks": [], "assumptions": []},
  "param_specs": [{"key": "j2_deg", "value": -12.0, "min": -90.0, "max": 90.0, "step": 1.0}],
  "motion_candidates": [{"param": "demo_phase", "unit": "deg", "current": 0.0, "default_start": 0.0, "default_end": 360.0}],
  "parts": [{"id": "arm_base", "name": "四孔安装底座", "kind": "独立部件", "op": "sca_part", "note": "...", "params": [], "stl": "...", "color": [0.2, 0.22, 0.25], "url": "..."}],
  "workspace_files": [{"path": "arm_base.py", "size": 2612, "id": "arm_base", "kind": "part", "uses": [], "params": []}],
  "model_url": "/api/session/{id}/artifact/v1/preview.glb",
  "prev_model_url": null,
  "artifacts": {"scadpkg": "...", "step": "...", "stl": "...", "viewport": "...", "views_4panel": "...", "prev_viewport": "..."},
  "validation": {"passed": true, "runtime_ms": 1240, "checks": []},
  "metrics_summary": {"volume": 11178519, "surface_area": 320100, "bbox": [], "counts": {}, "constraint_solved": true, "step_schema": "AP242DIS", "interference_pairs": []},
  "error_log": "",
  "model_py": "...",
  "trace": []
}
```

### 3.6 重构 HTML/CSS 时必须保留的关键 DOM ID

如果你要大改 DOM 结构或卡片样式，请保持以下核心 ID 存在（或同步修改 `app.js` 绑定）：
- **顶部 & 状态**：`#versionPill`, `#modelBtn`, `#compareBtn`, `#downloadStep`, `#downloadStl`, `#openHistoryBtn`, `#newSessionBtn`, `#statusText`, `#busyIndicator`, `#busyText`, `#busyHint`
- **左栏（对话 / 轨迹 / 校验 / 代码）**：`#chatPane`, `#chatMessages`, `#recoveryBar`, `#chatInput`, `#sendBtn`, `#traceList`, `#validationBox`, `#codeFileTabs`, `#codePre`
- **中栏（Three.js 视口与工具条）**：`#viewportPane`, `#scenery`, `#mainBox`, `#prevBox`, `#comparisonBox`, `#emptyOverlay`, `#viewportStatus`, `#mainLabel`, `#hudBox`, `#clearSelection`, `#measureBanner`, `#measureText`, `#sendMeasureBtn`, `#clearMeasureBtn`, `#explodeRange`, `#explodeValue`, `#collapseAssembly`, `#motionBar`, `#motionParam`, `#motionStart`, `#motionEnd`, `#motionPlayBtn`, `#motionScrub`, `#motionValue`, `#motionSpeed`, `#motionResetBtn`, `#clipEnable`, `#clipAxis`, `#clipRange`, `#clipFlipBtn`, `#showGrid`
- **右栏（部件与参数）**：`#partsPane`, `#partsList`, `#citePartBtn`, `#dimensions`, `#paramCount`, `#paramFeedback`, `#paramScroll`, `#paramHint`, `#paramsList`, `#resetParamsBtn`, `#applyParamsBtn`
- **分隔条 & 弹窗**：`#chatDivider`, `#sidebarDivider`, `#inspectorDivider`, `#historyDialog`, `#downloadDialog`, `#modelModal`

---

## 4. 多风格简约美观 UI 架构设计规范（推荐落地）

### 4.1 视觉设计原则（Minimalist CAD Studio）

1. **视口绝对主角**：3D 画布占比 ≥ 55%，左右栏与底部工具条保持克制（低饱和中性灰底面 + 1px 细分隔线），**避免大面积高饱和渐变或重投影**。
2. **数据等宽对齐**：版本号、体积、包围盒坐标、参数数值框、运行计时、Trace 耗时统一 `font-variant-numeric: tabular-nums` 与等宽字体栈，消除数值跳动。
3. **统一圆角与层级**：主面板/输入框 `8px~10px`，微按钮/徽章 `5px~6px`，用「面对比（Surface Shift）」和 `1px solid var(--border)` 代替多层重叠边框。
4. **完全 Token 化**：所有面板背景、文字、边框、滑条轨道、高亮色、甚至 Three.js 场景底色与网格线颜色，全部由根元素 `html[data-theme="..."]` 的 CSS Variables 驱动，零硬编码。

### 4.2 四套内置简约主题 Token 方案

建议在 `topbar-actions` 增加一个主题切换器（`#themeBtn` 或 `<select id="themeSelect">`），将选择写入 `localStorage.getItem('cadagent.theme.v1')` 并挂载到 `document.documentElement.dataset.theme`：

| Token | `mist` 雾港浅灰（默认） | `obsidian` 暗夜工作室（对标 SimpleCAD） | `paper` 极简宣纸（Dieter Rams） | `blueprint` 工业蓝图 |
|---|---|---|---|---|
| 定位描述 | 清新雾港底图 + 海洋青 | 深炭黑极客感，聚焦模型材质高光 | 极简纯白/暖米白，无干扰工程美学 | 深普鲁士蓝底 + 制图亮青线框 |
| `--bg` | `#e8eff3` | `#0d1117` | `#f5f5f3` | `#0b192c` |
| `--panel` | `#ffffff` | `#161b22` | `#ffffff` | `#10243e` |
| `--panel-alt` | `#f4f8fa` | `#1c222b` | `#fafaf8` | `#152e4f` |
| `--border` | `#d2dfe6` | `#2b333e` | `#e4e4e0` | `#224168` |
| `--text` | `#192f40` | `#e6edf3` | `#18181b` | `#e2edf8` |
| `--muted` | `#536e7e` | `#8b949e` | `#71717a` | `#8aa6c8` |
| `--accent` | `#086e99` | `#3b82f6` | `#18181b` | `#38bdf8` |
| `--accent-soft` | `#e4f3fa` | `#17253a` | `#f4f4f5` | `#133454` |
| `--viewport-bg` | 雾港 `#scenery` | `#090c10` 纯净网格 | `#f8f8f6` 柔和摄影棚 | `#091526` 细点阵网格 |
| `--grid-major` | `#779fb4` | `#334155` | `#d4d4d8` | `#1e4976` |
| `--grid-minor` | `#9fb9c9` | `#1e293b` | `#e4e4e7` | `#153254` |

### 4.3 主题与 Three.js 视口联动参考代码

在 `style.css` 中定义 `[data-theme="obsidian"] { ... }` 后，前端只需一个轻量的 `applyTheme(name)` 即可让 2D DOM 与 3D WebGL 无缝一致：

```javascript
// 建议放在 cadagent/static/theme.js 并由 app.js 导入调用
export function applyStudioTheme(themeName, views = []) {
  const allowed = new Set(['mist', 'obsidian', 'paper', 'blueprint']);
  const theme = allowed.has(themeName) ? themeName : 'mist';
  document.documentElement.dataset.theme = theme;
  try { localStorage.setItem('cadagent.theme.v1', theme); } catch {}

  const scenery = document.getElementById('scenery');
  if (scenery) scenery.hidden = theme !== 'mist';

  const cs = getComputedStyle(document.documentElement);
  const gridMajor = cs.getPropertyValue('--grid-major').trim() || '#779fb4';
  const gridMinor = cs.getPropertyValue('--grid-minor').trim() || '#9fb9c9';
  const edgeHex = theme === 'obsidian' || theme === 'blueprint' ? '#cbd5e1' : '#1e293b';

  for (const view of views) {
    // 动态更新 GridHelper 与模型轮廓线颜色
    view.grid?.traverse((obj) => {
      if (obj.isGridHelper) {
        // 如需零重建换色，可在初始化 GridHelper 时保存材质引用或重建一个小 GridHelper
      }
    });
    view.partMeshes?.forEach((p) => {
      if (p.edges?.material) p.edges.material.color.set(edgeHex);
    });
  }
}
```

> **暗色主题特别提醒**：`workspace.css` 里目前有少量写死的 `#fff`（如 `.tab-btn.active`、`button.part-row`、`.run-step-pill`）。做多主题切换时，请务必全部替换为 `var(--panel)` 或 `var(--panel-alt)`，否则切到深色皮肤会出现白块刺眼问题。

---

## 5. 推荐的分阶段 UI 优化清单

### P0 — 多风格主题与暗黑/极简视觉统一（立即可见收益）
- [ ] 将 `style.css` 与 `workspace.css` 中剩余写死的 `#fff` / `#ffffff` 替换为语义化变量 `var(--panel)`、`var(--panel-alt)`、`var(--surface-hover)`。
- [ ] 实现 4 套极简主题（`mist` / `obsidian` / `paper` / `blueprint`），顶栏加入简洁的主题切换按钮，暗黑模式下自动隐藏 `#scenery` 雾港底图并调亮三维网格与边线反差。
- [ ] 为代码标签 `#codePre` 补充轻量语法高亮或行号（纯前端零依赖即可，注意防止 XSS：保持 `textContent` 或 `escapeHtml`）。

### P1 — 老师网站同款交互细腻度打磨
- [ ] **对话/运行流体验**：为 `.run-card` 的多轮 `write_file` / `run_notebook` 卡片增加折叠与耗时总计；在「中途反馈」消息旁增加一键重发/追加快捷短语（如“保留外观比例”“加厚壁厚”）。
- [ ] **工作区文件树美化**：将右栏实时生成模块列表与顶部标签联动，显示部件缩略色块、体积、成功/报错状态，报错行悬浮或展开直接显示精简 `stderr` 摘要。
- [ ] **参数面板效率提升**：增加搜索过滤框（针对机器人/自行车等 10+ 参数模型）、按组件分组折叠/展开、以及数值输入回车直达预览（或带防抖自动预览开关）。

### P2 — 3D 视口高级检查工具（演示加分项）
- [ ] 增加**模型点击反选**（直接点击 3D 画布上的零件即可在右侧部件表高亮并过滤该零件参数，利用已有的 `raycaster` 即可实现）。
- [ ] 剖切面（Clip）升级：增加「自动适配零件厚度的步长」与剖切端盖提示，优化暗黑模式下的半透明辅助平面配色。
- [ ] 导出面板美化：下载按钮整合为一个清晰的导出下拉菜单（`.step` / `.stl` / `.scadpkg` / 四视图 `.png`），同时保留 `#downloadStep`、`#downloadStl` 的功能入口。

---

## 6. Git 协作与安全提交规范

1. **严禁提交敏感与运行时产物**（已在 `.gitignore` 中配置，每次 `git add` 前仍请执行 `git status -s` 复核）：
   - `.env`、`key.txt`、`.cadagent_api_config.json`（含个人 API Key）
   - `runs/`、`.simplecad/`、`.venv/`、`__pycache__/`
2. **合入前校验顺序**：
   - `node --test tests\*.test.mjs`（全部通过）
   - `.\.venv\Scripts\python.exe -m pytest -q`（全部通过）
   - `git pull --rebase origin a/prompts` 后再提交并推送。
