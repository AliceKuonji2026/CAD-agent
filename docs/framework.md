# 系统框架与技术说明（CAD Agent Studio）

## 1. 目标与能力边界

将自然语言需求（以及可选的参考图片）转化为**可查看、可改参、可运动仿真、可校验、可零依赖独立重建与导出**的参数化 3D CAD 零件与复杂多部件装配体。

核心架构围绕 **SimpleCADAPI (`simplecadapi==2.3.0.post1`)**、**Marimo 多文件参数化工作区** 与 **OpenAI Agents SDK Harness (`openai-agents`)** 构建，不再局限于早期单零件脚本：

- **日常自然语言输入**：内置领域工程设计蓝图（`cadagent/design_playbooks.py`），用户只需输入“帮我建一辆自行车模型”“做一个工作中的四连杆机构”“生成一个手机支架”等短句即可自动展开零件拆分、Z 层避让与运动学约束。
- **多模态图文联合建模**：支持上传/粘贴/拖入参考图，经独立视觉模型（如 Gemini VLM）提取文字未给出的外形、孔位与比例特征后驱动建模；换图后几何结果随之改变。
- **独立几何与动静态干涉校验**：基于 `inspect_step_rbrepinspection` 与隔离硬超时子进程实测体积、包围盒、通孔/盲孔数量、销轴中心距、悬浮零件及动静态干涉。
- **实时机构运动仿真**：支持 `rigid_v3` 刚体关键帧、解析旋转与 `track` 闭环轨道插值（四连杆 360° 零穿模、自行车 90+ 节链条与齿轮同步传动）。

---

## 2. 总体架构与数据流

```text
用户自然语言 / 参考图 / 滑块改参 / 历史会话
  │
  ▼
需求澄清与物理冲突守卫（cadagent/orchestrator.py + prompts/clarify_v1.md）
  ├─ 提取结构、尺寸（统一为 mm）、位置与配合关系
  ├─ 检测到物理矛盾（如孔径 ≥ 板宽、内径 ≥ 外径、盲孔深 ≥ 板厚）或关键条件缺失 → 先追问
  └─ 纯数值改参且无结构修改意图 → 走确定性零 Token 重编译路径
  │
  ▼
OpenAI Agents SDK Harness（cadagent/agents_harness.py + harness.py + sca_docs.py）
  ├─ 按需路由 SimpleCADAPI 官方 Skill 与已验证 API 参考签名（+ 可选 Playbook）
  ├─ 工具调用：write_file / read_file / list_files / run_notebook / render_preview / read_doc / list_ops / submit_workspace
  ├─ 增量 GLB 实时部件预览 + 无锁中途反馈干预（Steering）
  └─ 守卫：阻断临时调试文件与 >50% 核心零件家族坍缩误提交
  │
  ▼
独立重建编译器与受限执行边界（cadagent/compiler.py + sandbox.py）
  ├─ 快照冻结工作区至 vN/workspace/，生成零 cadagent 依赖兜底的独立参数化 model.py
  ├─ AST 导入白名单校验 + 独立工作目录 + 单次执行超时 + 达到重试上限自动停止
  │
  ▼
四层独立校验（cadagent/validator.py + cadlib/ops.py）
  ├─ 进程层：退出码、非空 STEP/STL 生成
  ├─ 几何层：STEP 重开实体有效性、体积、包围盒
  ├─ 特征与需求层：关键尺寸容差、通孔/盲孔（brep_features）、销轴中心距、零件数
  └─ 装配层：悬浮零件检测 + 隔离硬超时子进程的静态/多姿态动态布尔干涉检测
  │
  ▼
桌面工作台与交付产物（cadagent/server.py + desktop.py + cadagent/static/）
  ├─ FastAPI + Three.js + pywebview（无命令行一键启动、4 套持久化主题、自适应地面网格）
  ├─ 部件树分组高亮、三向爆炸视图、实时剖切、两点测距引用、版本并排/叠影对比
  └─ 导出：STEP / STL / SCADPKG / 四视图 PNG / 参数化源码包 (parametric_source.zip)
```

---

## 3. 核心工具定义与提示词体系

### 3.1 Harness 工具列表（`cadagent/agents_harness.py` / `cadagent/harness.py`）

| 工具名 | 作用 | 关键约束 / 优化 |
|---|---|---|
| `write_file` | 创建/更新 Marimo 工作区 `.py` 模块 | 静态校验、仅允许工作区内路径 |
| `read_file` | 读取工作区现有模块源码 | 支持局部修改与保留既有特征 |
| `list_files` | 列出工作区文件与参数元信息 | 复用 `scan_workspace` / `describe_notebook` |
| `run_notebook` | 在隔离超时子进程运行指定 `.py` 入口 | 支持 cell 级缓存、实时部件 GLB 预览与静态/动态干涉检测 |
| `render_preview` | 渲染四视图 BREP 检查图并触发 VLM 视觉自检 | 自动发现悬浮、穿模与比例失真 |
| `read_doc` | 按需查阅 SimpleCADAPI 官方 Skill 与 API 文档 | 替代全量塞入提示词，显著降低 Token |
| `list_ops` | 按关键词检索 SimpleCADAPI 函数签名 | 防止大模型编造不存在的 API |
| `submit_workspace` | 校验并提交总装入口（如 `product.py`） | 拦截临时调试文件与严重零件删减 |

### 3.2 提示词与领域知识

- `cadagent/prompts/clarify_v1.md`：结构/尺寸/单位/位置关系抽取与冲突追问规则。
- `cadagent/prompts/sca_plan_v1.md` / `sca_repair_v1.md`：SimpleCADAPI 原生建模与报错修复规范。
- `cadagent/sca_docs.py`：从 `simplecadapi` 包直读官方 Skill 与 API 参考，支持 `CADAGENT_INFRA_MODE=baseline|optimized` 配对对照。
- `cadagent/design_playbooks.py`：针对自行车、四连杆、机械臂、手机支架、鼠标、齿轮传动的自动工程蓝图。

---

## 4. 三大核心自主研发与改进模块（对应评分标准「二.3 自主开发」）

| 维度 | 自主实现文件 | 解决的核心问题 |
|---|---|---|
| **工具封装** | `cadagent/cadlib/ops.py`、`cadagent/cadlib/sca_helpers.py`、`cadagent/sca_workspace.py` | 封装命名配色装配、安全倒圆/布尔、B-Rep 通孔/盲孔识别、隔离硬超时动静态干涉检查、增量 GLB 实时预览 |
| **流程控制** | `cadagent/orchestrator.py`、`cadagent/agents_harness.py`、`cadagent/design_playbooks.py`、`cadagent/motion.py` | 物理冲突守卫、Verify-First、Steering 中途干预、防坍缩守卫、零 Token 参数改写、自动领域蓝图、`rigid_v3` + `track` 运动烘焙 |
| **结果校验** | `cadagent/validator.py`、`cadagent/compiler.py`、`scripts/verify_deliverables.py` | 独立重开 STEP 复测（不信任自报数值）、通孔贯穿/盲孔留底核验、零 `cadagent` 依赖独立重建与跨电脑路径自动重定位 |

---

## 5. 状态机与执行限制

| 状态 | 触发条件 | 出口与失败处理 |
|---|---|---|
| `NEED_CLARIFICATION` | 关键条件缺失或检测到物理冲突 | 单轮最多追问 2 个问题，待用户确认后继续 |
| `PLAN / HARNESS` | 信息完备且无冲突 | 工具循环建模；支持中途 Steering 注入 |
| `COMPILE / EXECUTE` | 提交工作区或滑条改参 | AST 白名单校验、子进程硬超时（默认 60s） |
| `VALIDATE / REPAIR` | 执行结束 | 四层校验；失败自动带诊断修复，达上限 `max_repairs` 即停止并报告 `FAILED` |
| `MODEL_READY` | 全部校验通过 | 写入版本快照 `vN/`、更新精简 `chat.json` 并自动清理 `live/` 缓存 |

---

## 6. 团队分工与模块边界

| 成员角色 | 主责范围 |
|---|---|
| 后端 / Harness / 建模引擎 | `cadagent/orchestrator.py`、`agents_harness.py`、`sca_workspace.py`、`compiler.py`、`validator.py`、`motion.py`、`server.py`、`desktop.py` |
| 前端 UI / 交互 / 测试验收 | `cadagent/static/*`（四套主题、三维视口交互、部件/参数联动、导出与历史弹窗）、`docs/ui_handoff.md`、`cases/`、演示视频与报告 |

契约冻结文件：`cadagent/schemas.py`。评测与可核查报告见 [`docs/evaluation_report.md`](evaluation_report.md)。
