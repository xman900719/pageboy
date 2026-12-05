# PLAN-P2 专项训练

状态：2026-12-04 Owner 授权启动本地实施，2026-12-05 已完成工程门禁、隔离 PostgreSQL 复验、Playwright 双引擎 E2E、冻结快照仿人工验收及 Owner 人工测试全项通过，进入 Git/PR 收口交付；不自动实施 P3 或部署生产。

## 范围与边界

在 P1 基础上增加数学函数综合题的纠错、同类变式、限时独立检验，以及道法九上开卷样板。复用现有 Goal、PracticeSession、PracticeSessionItem、Exposure、AnswerAttempt、SelfAssessment 和教材索引、个人标注；不新增 ScoreChallenge、独立服务或通用训练框架，不实施 P3。

数学限时检验按服务端累计有效时间计算，预算 1800 秒，显式暂停和最长 30 秒租约。计时截止或手动封卷冻结服务端已接收草稿；封卷前服务端隔离答案、Rubric 和答案辅导。逐点自检使用十进制分值加权，所得分乘 100 大于等于满分乘 85 才判为“训练达标，等待考试验证”。结果始终为训练自检，不写入真实校考成绩或客观知识掌握证据。

道法沿用 `ethics-pep-approved2024-g9-upper` 和既有章节索引，区分 PDF 物理页与印刷页，知识检索、匹配及理由、材料运用、规范答题四环节分别保存。版权页、ISBN/版次/印次和正式知识点映射的实际缺失状态保留；不使用数学 85% 标准判断道法能力。

## 本轮基线与证据

起点为 main `e31a3406a5af12a359f5606b5150ea601621b34f`，本轮只读核验本地、GitHub main 及成功 CI run `47246000940` 一致。独立分支 `feat/plan-p2-special-training`，过程目录 `pageboy-coding/p2-20261204/`，不改变其他 Worktree 或既有 8000/5173、18001/5181 服务。

修改前首轮后端测试为 501 passed、26 skipped、1 failed，失败来自独立工作区缺少既有被忽略的 DOC 转换缓存。逐文件哈希核验复制 16 个既有转换件后，后端 502 passed、26 skipped；随后因前端依赖未安装而中断。安装前端依赖后补跑 docs/OpenAPI 与严格文档构建通过。失败及补验日志全部保留，不把分段结果描述为一次完整 `make verify` 成功。26 项 PostgreSQL 专用跳过必须在本轮隔离真实 PostgreSQL 单独验证。

32 份清单原卷全部存在，实际为 22 份 DOCX 与 10 份 DOC；文件哈希不替代内容真实性。Owner 本轮确认按个人项目范围使用，并允许本会话 Coding Agent 进行独立推导及 AI 审核；AI 身份与人工审核分开保存，不能代写人工通过。九上教材原件哈希与指令一致，版权页缺失状态保留。

最终结果以本轮审核包的候选源码身份、原始日志和证据矩阵为准。任何未执行检查均保留未验证；人工确认与仿人工结果分别记录。

## 验收及交付门禁

- **工程与双引擎验收（2026-12-05，快照 `c6bbc38144d49f12a293b6033444abbb25008702800bb32bc8b6ae81fd640fba`）**：
  - `make verify`（`env -u SHUTONG_ENV`）：`523 passed, 31 skipped`（PostgreSQL 跳过项另行实测），Schema、93 篇文档、7 矢量图、环境隔离与 `check_openapi.py` 全部通过；`zensical build --strict` 通过。
  - 隔离真实 PostgreSQL 16：`0025 → 0024 → 0025` 迁移往返、`alembic check`、5 项 P2 并发与 26 项既有并发全部通过。
  - 前端：`npm run test:unit`（10 文件 83 passed）、`npm run build`、Chromium E2E（`42 passed, 5 skipped`）、WebKit iPad E2E（`45 passed, 2 skipped`）及冻结候选快照双引擎仿人工验收全部通过。
- **Owner 人工验收（2026-12-05）**：Owner 在隔离回环入口 `http://127.0.0.1:5182/`（含 16 道数学题与 3 道道法样板题）完成核验并确认“人工测试功能全部通过”。WebKit iPad 仿真不等同于原生 iPadOS 实测。
- **审核包**：`/media/xc/backup_ext4/code/pageboy-review/pageboy-P2-Audit-Package.zip` 已完成完整性与补丁复现校验，不含原教材、原卷、数据库、密钥或私人学生数据。
