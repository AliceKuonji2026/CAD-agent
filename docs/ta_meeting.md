# 助教会 2 分钟汇报稿

## 口头汇报

> 老师/助教好，我们组 project3 目前完成了前期调研和一个可运行的最小闭环。
>
> 1. 环境：Python 3.12 + simplecadapi 2.3.0.post1 已跑通，能导出 STEP 并在 SCA 编辑器查看。
> 2. 技术路线：自研轻量状态机 + SCA 工具封装 + 三层校验；LLM 负责澄清/规划/修复，不直接用现成 CAD agent。
> 3. 目前 demo：从“做个小支架”开始追问设备尺寸和放置方式，生成参数化手机支架，导出 STEP；再说“角度改成 70 度”会保留其他参数并重建。
> 4. 分工：我负责核心闭环；组员负责澄清 prompt、测试用例、展示层和文档。
> 5. 本周目标：接真实 LLM，补第二个零件和 3 组 case；下周做多轮修改和报告草稿。

## 30 秒演示

```bash
cd ~/Desktop/Lab/L01/projects/project3/cad-agent
# 已激活 Windows .venv 或 WSL cadagent 环境后：
python -m cadagent.cli demo
```

展示 `runs/<session>/v1/viewport.png` 和 `v2/viewport.png` 的前后对比，以及 `model.step`。

## 想确认的问题（按优先级）

1. 我们用 SCA 自带 editor 作查看器、参考其 Agent Skill，但工具封装/流程/校验自研，是否符合“自主实现”要求？
2. “受限执行”最低标准：subprocess + timeout + AST 允许列表够不够？是否必须容器/断网？
3. 3 组测试是否必须全部成功？失败案例如何计分？模型复杂度怎么评？
4. 提交截止、打包格式、报告模板、视频时长；个人贡献如何体现？

## 不要做

- 不要声称模型已生成但实际没有；现场跑 demo。
- 不要承诺图像输入/装配；基础任务先保稳。
- 不要问“我们该怎么做”；带着方案去确认边界。
