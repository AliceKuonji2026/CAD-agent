# 两人组任务分工

## 角色

| 人 | 角色 | 主责 | 不碰 |
|---|---|---|---|
| 你 | 组长 / 核心 | 状态机、工具封装、编译、沙箱、校验、集成、答辩 | — |
| A（信管大一） | 交互 / 测试 / 交付 | 澄清与规划 prompt、CLI/Streamlit 展示、case 输入与验收、文档、演示视频 | SCA 内核、沙箱、校验器实现 |

## A 的第一周任务（不需要写核心代码）

1. **读接口**：`docs/interface_v0.md` 的 `AgentResponse` 和 `case.json`。
2. **跑通 demo**：按 `README.md` 运行 `demo`，记录输出和产物路径。
3. **写 3 组澄清对话脚本**：正常需求、模糊需求、冲突需求。每组 2–4 轮。
4. **写 case02 / case03 的 `case.json` 初稿**：
   - case02：带孔阵列的法兰/安装板（pattern + boolean）
   - case03：带凸台/筋的支架（boss + boolean；是否加圆角看 SCA 支持）
   先只写 `turns`、`required_slots`、`acceptance` 草案；数值容差和 leader 一起定。
5. **做一版 Streamlit 骨架**：先用固定 `AgentResponse` 假数据，不做真实后端。
6. **写演示脚本**：5 分钟，覆盖澄清、建模、失败修复、多轮修改、前后对比。

## 你的第一周任务（核心）

1. 把 `cadagent` 骨架跑通（已完成 demo/case01）。
2. 增加第二个 op（`pattern_holes` 或 `boss`），为 case02/case03 做准备。
3. 用真实 LLM 跑一次 `clarify → plan`，把 prompt 调到能稳定输出 JSON。
4. 接 Streamlit：只调用 `AgentSession.handle()`，不 import `cadlib`。
5. 每周维护 `docs/contrib.md`，并把版本记录进 `meta.json`。

## 协作规则

- 每天群里 3 行：昨天做了什么 / 今天做什么 / 卡在哪。
- 每周一次 30 分钟 sync，演示可运行产物，不讲空计划。
- 契约改动必须先在群里说，并 bump `SCHEMA_VERSION`。
- `runs/` 不进 git；最终把 3 组成功 + 1 组失败复制到 `deliverables/`。
- A 的 prompt 改动只动 `cadagent/prompts/`；case 改动只动 `cases/`；避免冲突。

## 下一次检查点

- 时间：T+3 天
- 出口：
  - A：`case02/case03` 的 `case.json` 初稿 + 3 组对话脚本
  - 你：真实 LLM 单轮跑通 + Streamlit 最小页面
  - 共同：确定 3 组最终测试零件与验收标准
