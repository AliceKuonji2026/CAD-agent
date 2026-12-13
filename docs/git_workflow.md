# Git 协作指南（两人组）

## 1. 基本结论

组员**不能直接 push `main`**。标准流程是：

```text
新建分支 → 提交 → push 分支 → 开 PR → 组长 review → Merge 到 main
```

组长检查 PR 并点 Merge 就可以；组员不需要、也不应该直接 push `main`。

## 2. 组员第一次使用

1. 接受 GitHub collaborator 邀请（邮件或 GitHub 通知）。
2. clone 仓库：

```bash
git clone https://github.com/AliceKuonji2026/CAD-agent.git
cd CAD-agent
```

3. 配置身份（用绑定 GitHub 的邮箱，避免 unattributed）：

```bash
git config user.name "组员名字"
git config user.email "组员的GitHub邮箱"
```

4. 建环境：

```bash
py -3.12 -m venv .venv
source .venv/Scripts/activate
python -m pip install -e ".[dev]"
python -m cadagent.cli check-llm
python -m cadagent.cli demo
```

## 3. 每次任务的 Git 流程

```bash
# 1. 回到最新 main
git checkout main
git pull origin main

# 2. 新建任务分支（名字用 a/任务名）
git checkout -b a/cases

# 3. 只改自己负责的文件
#    ...

# 4. 查看改了哪些
git status
git diff

# 5. 提交并推送分支
git add cases/ docs/
git commit -m "test: add case02 and case03 specs"
git push -u origin a/cases
```

push 后 GitHub 会提示 **Compare & pull request**，点它：

- base 分支：`main`
- compare 分支：`a/cases`
- 写清楚这次改了什么
- 创建 PR

## 4. 组长 review 和合并

1. 打开 PR → **Files changed**，检查：
   - 只改了约定范围内的文件；
   - 没有 `.env`、`.venv/`、`runs/`；
   - 没有把 API key 写进代码。
2. 必要时本地拉分支跑：

```bash
git fetch origin
git checkout origin/a/cases
python -m pytest -q
python -m cadagent.cli case cases/case02_xxx
```

3. PR 页面：
   - **Review changes → Approve**（如果规则要求 1 个批准）；
   - **Merge pull request → Confirm merge**。
4. 合并后删除远程分支（GitHub 上点 **Delete branch**）。

## 5. 组员负责的文件

| 目录/文件 | 负责人 | 说明 |
|---|---|---|
| `cadagent/prompts/` | 组员 | 澄清/规划/修复提示词；改前先和组长说版本 |
| `cases/case02_*`、`case03_*`、`case04_*` | 组员 | 测试输入、验收条件、失败分析 |
| `cases/case05_mouse` | 组长 | 鼠标默认尺寸与滚轮槽验收 |
| `docs/test_report.md` | 组员 | 测试数据、偏差、耗时、失败分类 |
| `docs/demo_script.md` | 组员 | 演示视频脚本 |
| `docs/ta_meeting.md` | 组员/组长 | 助教会汇报稿 |
| `docs/contrib.md` | 两人 | 每周各写一行 |
| `app.py`、`cadagent/web.py` | 组员 | Gradio 展示层；只调用 `AgentSession.handle()` / `apply_params()` |
| `cadagent/schemas.py`、`orchestrator.py`、`compiler.py`、`sandbox.py`、`validator.py`、`cadlib/`、`llm.py`、`cli.py` | 组长 | 核心代码，组员不改 |
| `README.md`、`pyproject.toml`、`requirements.txt` | 组长 | 环境和运行说明 |
| `runs/`、`.venv/`、`.env` | 不提交 | 已加 `.gitignore` |

组员如果想改核心文件，先在 PR/群里说，不要直接改。

## 6. 规则

- 不直接 push `main`，只 push 自己的分支。
- 每次开分支前先 `git pull origin main`。
- 一个任务一个分支，合并后删掉，不要复用旧分支。
- 不提交 `.env`、`.venv/`、`runs/`。
- 不对 `main` 或共享分支 `git push --force`。
- 提交信息写清楚，例如：
  - `test: add case02 flange acceptance`
  - `docs: update demo script`
  - `feat: add pattern_holes op`（核心代码由组长做）

## 7. 冲突怎么办

如果 push 时提示落后：

```bash
git pull --rebase origin main
# 解决冲突文件里的 <<<<<<< 标记
git add <冲突文件>
git rebase --continue
git push
```

只在**自己的分支**上这样操作；不要对 `main` rebase。

## 8. Ruleset 建议

- Target：只包含 `main`（不要 `*`，否则自己的分支也会被保护）。
- 勾选 Require a pull request before merging。
- Required approvals：**0 或 1**。
  - 设 1：组员的 PR 由组长批；组长的 PR 由组员批。
  - 设 0：仍然必须走 PR，但作者可以自己 Merge。
- 如果设 0 还提示要审核，关掉：
  - Require approval of the most recent reviewable push
  - Require extra approval for unattributed changes
- 勾选 Block force pushes / Restrict deletions。

## 9. 合并后同步

组员：

```bash
git checkout main
git pull origin main
git branch -d a/cases
```

组长：

```bash
git checkout main
git pull origin main
```

## 10. 常见报错

| 报错 | 原因 | 解决 |
|---|---|---|
| `Permission denied` / 403 | 没接受 collaborator 邀请 | 接受邀请 |
| `protected branch hook declined` | 在 push `main` | push 自己的分支，开 PR |
| `At least 1 approving review is required` | ruleset 要求批准 | 让对方 Approve，或把 approvals 设 0 |
| 仍要求审核但 approvals 已是 0 | last push / unattributed 规则 | 关掉这两个选项 |
| `No module named 'simplecadapi'` | 没激活 venv | `source .venv/Scripts/activate` |
| `No module named 'cadagent'` | 不在项目根目录 | `cd` 到仓库根目录 |
