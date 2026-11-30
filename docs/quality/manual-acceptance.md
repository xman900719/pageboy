# 前端人工验收操作指南与常驻标准 (Manual Acceptance Guide)

开发侧可参考 [Playwright 脚本辅助人工验收（候选）](playwright-acceptance.md)：在 Owner 全程监督下按人工测试步骤模拟操作、执行断言并记录证据，Owner 可随时中断或补测并逐项确认。工具根据实际测试证据生成逐项预设勾选清单（建议通过、未通过、中断、阻塞或待人工确认），Owner 可修改并逐项复核，最终判定不得自动勾选。此方式仅简化重复操作，不替代测试人、不降低标准、不改变下列模拟机、Owner 确认、提交及发布门禁；仅限开发侧隔离测试环境，禁止用于生产。

> **工程红线准则**：
> 1. **执行拓扑分工**：所有前后端测试（单元测试、构建、自动化回归）在宿主机上完成；前端人工测试必须在**用于前端测试的模拟机（模拟 iPadOS 环境）**中运行与操作完成。
> 2. **网络服务就绪（严格回环监听）**：交付人工核验前，宿主机必须启动仅监听回环地址（`127.0.0.1`）的前后端测试服务并完成连通性探针检验，确保模拟机测试人能够即时打开测试界面。**根据 `AGENTS.md` 核心契约，严禁开发/测试服务监听 `0.0.0.0` 或局域网物理地址（真实 iPad 仅访问生产环境，防止内网非授权暴露）**。
> 3. **选项式门禁**：前端每一次功能新增、交互调整或缺陷修改实现后，必须向测试人提供自适应选项式人工测试报告，**在每个人工测试点未全部获得测试人确认通过前，绝对禁止执行 git 提交**。

---

## 一、 验收准备与测试拓扑规范

根据工程契约，人工测试遵循**“宿主机运行服务与自动化，用于前端测试的模拟机执行 iPadOS 人机交互核验”**的拓扑结构：

```mermaid
flowchart LR
    subgraph Host["宿主机 (Host: 127.0.0.1)"]
        direction TB
        Build["1. 自动化门禁<br/>(pytest / vitest / playwright)"]
        Backend["2. 开发后端 API<br/>(uvicorn :8000<br/>127.0.0.1 + 双凭据隔离)"]
        Frontend["3. 前端 Vite dev<br/>(Vite dev :5173<br/>127.0.0.1 + 同源代理)"]
        Build --> Backend
        Build --> Frontend
    end

    subgraph Sim["用于前端测试的模拟机 (模拟 iPadOS 环境)"]
        direction TB
        Browser["iPadOS WebKit/Safari 模拟环境<br/>(触控手势 / 810×1080 视口 / 虚拟键盘)"]
        Tester["测试人 (Owner)"]
        Tester -->|触控点击/滑动/作答| Browser
    end

    Browser -->|"http://127.0.0.1:5173"| Frontend
    Frontend -->|"反向代理 /api/*"| Backend
```

### 1. 宿主机一键启动开发服务（推荐）

开发环境统一使用 `scripts/run_dev_env.py`（`run_manual_test_env.py` 已删除）：

```bash
# 启动开发后端 8000 + Vite dev 5173；不自动灌入虚构测试数据
uv run python scripts/run_dev_env.py start

# 检查服务健康状态
uv run python scripts/run_dev_env.py status

# 测试完成后停止服务
uv run python scripts/run_dev_env.py stop

# 模拟机竖屏/横屏
uv run python scripts/run_dev_env.py sim
uv run python scripts/run_dev_env.py sim-landscape
```

> 开发库默认保留真实中考真题/真实学校试卷；如需注入**虚构测试题目、样卷或附件**，必须先获得 Owner 批准并设置 `PAGEBOY_OWNER_TEST_DATA_APPROVED=1` + `PAGEBOY_OWNER_APPROVAL_REF`。`run_dev_env.py start` 本身不灌入虚构数据。详见 [开发环境测试数据政策](test-data-policy.md)。

#### 手动分步启动备选方式
如需独立调试各服务：
- **终端 1（后端，双凭据隔离）**：`SHUTONG_STUDENT_TOKEN=test-student-secret SHUTONG_ADMIN_TOKEN=test-admin-secret uv run python -m uvicorn shutong.main:app --host 127.0.0.1 --port 8000`
- **终端 2（前端，Vite dev）**：`cd apps/web && npm run dev -- --host 127.0.0.1 --port 5173 --strictPort`
- **探针自检**：`curl -I http://127.0.0.1:5173/` 与 `curl -H "Authorization: Bearer test-student-secret" http://127.0.0.1:5173/api/student/verify`

### 2. iPadOS 模拟机具体使用与操作方式

由于 Linux 宿主机原生不具备 Apple macOS 专有 Xcode 闭源模拟器，书童工程体系提供了两种等价且高度保真的**用于前端测试的 iPadOS 模拟机使用方式**（均通过回环安全地址 `127.0.0.1` 访问）：

#### 方式 A：【一键调出】独立 iPadOS 模拟机图形窗口（最推荐）
无需任何复杂配置，在宿主机桌面终端直接运行：
```bash
# 1. 弹出 iPad (gen 7) 竖屏窗口 (810 × 1080)
uv run python scripts/run_dev_env.py sim

# 2. 弹出 iPad (gen 7) 横屏窗口 (1080 × 810)
uv run python scripts/run_dev_env.py sim-landscape
```
- **窗口特性**：
  - 分别对应 `iPad (gen 7)`（竖屏 `810×1080`）与 `iPad (gen 7) landscape`（横屏 `1080×810`）；
  - 鼠标光标自动转换为手指触摸圆点（Touch Simulation）；
  - 窗口内已自动加载 `http://127.0.0.1:5173` 并直连测试后端，测试人可直接在窗口中进行横竖屏布局对比与交互作答；
  - 测试完毕关闭窗口即可。

#### 方式 B：【浏览器仿真】在现有浏览器 DevTools 中一键翻转屏幕
测试人打开宿主机桌面浏览器（Chrome / Edge / Chromium）：
1. 访问测试入口：`http://127.0.0.1:5173`；
2. 按 `F12` 打开开发者工具，按快捷键 `Ctrl + Shift + M`（进入移动设备仿真工具栏）；
3. 在顶部设备下拉菜单中选择 **「iPad」**（或 **iPad Air / iPad Mini**）；
4. **一键横竖屏切换**：
   - 默认进入 **竖屏（810 × 1080）**：核验整页零横向溢出、卡片纵向自然堆叠；
   - 点击设备工具栏顶部右侧的 **「旋转屏幕 / 切换屏幕方向 (Rotate)」** 图标：
     页面立即翻转为 **横屏（1080 × 810）**，核验页面主体被 `.page` 的 `980px` 上限精确居中收束，两侧留白均匀。
5. 页面自动开启触摸手势支持，可在此模式下进行全项核验。

- **测试凭据**：
  - 学生端访问令牌：`test-student-secret`
  - 管理端访问令牌：`test-admin-secret`

---

## 二、 人工测试主题清单索引表 (分项文档结构)

为保证测试追溯性与纪律性，**每一个测试主题的详细核验清单已分别独立生成，保存在 `docs/quality/checklists/` 目录树中**：

| 主题编号 | 独立清单文档链接 | 核心核验内容 | 前置依赖条件 | 当前核验状态 (点选生效) |
| :---: | :--- | :--- | :--- | :--- |
| **主题 1** | [01-gate-and-auth.md](checklists/01-gate-and-auth.md) | 令牌门表单必填拦截、错误令牌提示、有效令牌登录、刷新免密进入、退出彻底销毁 | 无（全站首要门禁） | **[x] 已通过**（2026-11-02 测试人点选放行） |
| **主题 2** | [02-viewport-and-touch.md](checklists/02-viewport-and-touch.md) | iPad 竖屏零横向滚动、横屏 980px 居中收束留白、Tab 与学科触控切换流畅 | 依赖【主题 1 通过】 | **[x] 已通过**（2026-11-02 测试人点选放行） |
| **主题 3** | [03-practice-and-assessment.md](checklists/03-practice-and-assessment.md) | 练习题目轮换不重复、单选题作答与来源标明、主观题参考答案展示与自评锁定 | 依赖【主题 1、2 通过】 | **[x] 已通过**（2026-11-02 测试人点选放行） |
| **主题 4** | [04-diagnosis-and-resume.md](checklists/04-diagnosis-and-resume.md) | 未见题严肃纪律、**未答切后台/按 F5 刷新自动恢复未答题（ST-018，防空烧）** | 依赖【主题 1、2、3 通过】 | **[x] 已通过**（2026-11-02 测试人点选放行） |
| **主题 5** | [05-admin-and-formulas.md](checklists/05-admin-and-formulas.md) | 审核台 `v-model` 表单录入、**附件本地文件浏览与试卷规范指引**、**知识点配置化本地化**、KaTeX 复杂公式专业排版、非规范 `$` 纯文本安全回退 | 依赖【主题 1~4 通过】 | **[x] 已通过**（2026-11-02 测试人点选放行） |
| **主题 6** | [06-frontend-isolation.md](checklists/06-frontend-isolation.md) | 前端管理与使用功能物理强隔离、学生端纯净无审核与校考表单、管理端综合工作台、外网 Cloudflare 隧道 403 阻断 | 依赖【主题 1~5 通过】 | **[x] 已通过**（2026-11-06 测试人点选放行） |
| **主题 7** | [07-p01-isolation.md](checklists/07-p01-isolation.md) | P0-1 权限与知识展示隔离边界验收（双凭据互斥拦截、学生端纯自然语言建议、无内部编码泄露、管理端审核完备） | 依赖【主题 1~6 通过】 | **[x] 已通过**（2026-11-07 测试人点选放行） |
| **主题 8** | [08-k12100-report-sync.md](checklists/08-k12100-report-sync.md) | 全科校考同步第 3 步一键下载 k12100 总分报告并新建/更新/补全考试档案、答案草稿、答题卡及增量跳过 | 依赖【主题 5 通过】 | **[x] 已通过（2026-11-18）** |
| **主题 10** | [10-school-exam-pending-items-workbench.md](checklists/10-school-exam-pending-items-workbench.md) | 逐题明细核对台三栏纵向堆叠布局、题号自然排序、分数只读、满分隐藏错因与术语统一 | 依赖【主题 8 通过】 | **[x] 已通过（2026-11-18）** |
| **主题 11** | [11-school-exam-auto-knowledge-assoc.md](checklists/11-school-exam-auto-knowledge-assoc.md) | 逐题 Top-3 候选考点全覆盖、所属知识点三层自动关联与方式一微标签/芯片展示 | 依赖【主题 10 通过】 | **[x] 已通过（2026-11-18）** |
| **主题 12** | [12-student-wrong-reflection-anti-perfunctory.md](checklists/12-student-wrong-reflection-anti-perfunctory.md) | 学生端「校考错题复盘」台账目录钻取单场、防敷衍质检、管理端只读查看与退回重写 | 依赖【主题 11 通过】 | **[x] 已通过（2026-11-18）** |
| **主题 13** | [13-school-exam-stage1-stage2-reorg.md](checklists/13-school-exam-stage1-stage2-reorg.md) | 管理端校考第一、二阶段重组（方案一 · 上传原卷归入第一阶段、移除 Step 1 底部入口与报告中心冗余 DeepSeek 按钮） | 依赖【主题 12 通过】 | **[x] 已通过（2026-11-19）** |
| **主题 14** | [14-practice-scheme-a-and-wrong-diagnostics.md](checklists/14-practice-scheme-a-and-wrong-diagnostics.md) | 学生端练习页方案 A 双工作台、AI 引导对话持久化、管理端「错题诊断」AI 剖析三选一与学生端 Level 2 改进对策闭环 | 依赖【主题 1~7 通过】 | **[x] 已通过（2026-11-19）** |
| **主题 15** | [15-student-school-exam-reflection-guided.md](checklists/15-student-school-exam-reflection-guided.md) | 学生端「校考复盘」标题统一、复盘首页移除日常练习错题回顾、三步引导 + 句式支架与去惩罚化反馈（ST-021） | 依赖【主题 12 通过】 | **[x] 已通过（2026-11-19）** |
| **主题 16** | [16-school-exam-stem-extraction-and-admin-phase4.md](checklists/16-school-exam-stem-extraction-and-admin-phase4.md) | 校考失分题题干与作答 AI 抽取、逐题防重复解析、家长确认入库与管理端第四阶段集中复盘（ST-022） | 依赖【主题 15 通过】 | **[x] 已通过（2026-11-19）** |
| **主题 17** | [17-school-exam-reflection-coach.md](checklists/17-school-exam-reflection-coach.md) | 校考「书童陪你想」苏格拉底对话复盘、持久化恢复、整理草稿回填三步卡与管理端只读回溯（ST-023） | 依赖【主题 16 通过】 | **[x] 已通过（2026-11-19）** |
| **主题 18** | [18-knowledge-dual-games-and-admin-control.md](checklists/18-knowledge-dual-games-and-admin-control.md) | 知识点展示双游戏（知识合成工坊 & 迷雾科技树探险）大留白大字号布局与管理端基础管控联动 | 依赖【主题 7 通过】 | **[x] 已通过（2026-11-19）** |
| **主题 19** | [19-knowledge-graph-flow-ui.md](checklists/19-knowledge-graph-flow-ui.md) | 学生端知识点关系图谱重构（Vue Flow + Dagre 自上而下领域分组有向图、脉络聚焦、跨领域桥梁与 iPad 触控适配） | 依赖【主题 7、18 通过】 | **[x] 已通过（2026-11-19）** |
| **主题 20** | [20-school-exam-stage1-storage-reorg.md](checklists/20-school-exam-stage1-storage-reorg.md) | 管理端校考第一阶段三步重组（全科新建档、提交考试信息、上传原卷入 `exam-paper/`、全科同步答题卡入 `answer-sheet/`、取消总分概览与材料入口、分科 Tab 核对与诊断） | 依赖【主题 13 通过】 | **[x] 已通过核验** |
| **主题 21** | [21-school-exam-subject-sync-and-summary.md](checklists/21-school-exam-subject-sync-and-summary.md) | 学校考试第三/四阶段去掉详情页内科目 Tab 并响应右上角科目切换，同步中心与各科汇总数与所列项目数及单科总分一致 | 依赖【主题 20 通过】 | **[x] 已通过**（2026-11-27 Owner 点选确认，ST-024-A；提交已授权，远端 CI 待核验） |

---

## 三、 中断与先修Bug协议 (Halt & Fix Protocol)

为坚守「先验收，后实施」与工程红线，人工测试执行严格的**串行放行与阻断先修机制**：

![中断与先修Bug协议](../assets/diagrams/manual-acceptance-protocol.svg)

<details>
<summary>点击查看 Mermaid 协议流程源码</summary>

```mermaid
flowchart TD
    Start["测试人开始核验主题 N"] --> Check{"核验是否发现阻断性Bug?"}
    Check -- 发现阻断缺陷 --> Halt["测试人勾选: 【暂时中断核验，先修理Bug】"]
    Halt --> BlockAfter["后续主题 N+1 自动判定为【前置阻塞未启动】"]
    BlockAfter --> AgentFix["Agent 接管: 针对阻断现象精准修复 + 自动化复验"]
    AgentFix --> Resume["Agent 重新拉起测试环境并提示恢复核验"]
    Resume --> ReTest["测试人复验主题 N"]
    ReTest --> Pass{"复验是否通过?"}
    Pass -- 否 --> Halt
    Pass -- 是 --> MarkPass["勾选【通过】，放行进入主题 N+1"]
    Check -- 完全符合预期 --> MarkPass
```
</details>

### 1. 中断触发规则
- **单项阻断即全线暂停**：若某个测试点未修复通过，**禁止强行进行后续测试点**（例如令牌门未通则无法测试练习，未见题刷新丢失则破坏曝光账本）；
- **点选生效**：测试人只需在对应核验清单文档中勾选 `[x] 判定 3：暂时中断核验，先修理Bug`，并在下方记录缺陷现象；
- **后续自动阻塞**：所有依赖该主题的后续清单自动锁定为 `[x] 判定 4：前置阻塞未启动`。

### 2. Agent 响应与闭环流程
1. Agent 接收到测试人的中断指令与缺陷反馈后，立即停止核验推进；
2. 依据 `AGENTS.md` 契约执行精准手术式修复（Surgical Change），先补充复现单测/自动化断言，再修复源码；
3. 在宿主机上运行自动化门禁（Vitest + Playwright + 构建）；
4. 重新加载测试服务环境并更新清单状态，提示测试人解除阻塞、恢复现场核验。

---

## 四、 验收放行标准 (Go / No-Go 准则)

在完成上述全部 5 个场景的核验后，**当且仅当满足以下全部条件**，方可确认人工验收通过：

1. **选项式全绿**：上述判定表中的 5 项核心测试点，测试人全部选定为「通过」；
2. **零未捕获异常**：打开浏览器开发者工具 Console 面板，整个测试操作路径中无任何未捕获错误（Uncaught TypeError/ReferenceError）；
3. **状态响应一致**：表单输入流畅，Tab 与学科切换无残余状态干扰；
4. **视觉布局完整**：原生 CSS 规范与色彩对比度符合 WCAG AA 要求，在平板竖横屏下无布局撕裂；
5. **业务红线严格坚守**：
   - 缺证据显示「证据不足」，绝不虚构 0 分；
   - 学校考试总分明示「不产生考点证据」；
   - 绝不推算未经校准的中考成绩预测。

---

## 五、 验收通过后的 Git 提交命令

**在且仅在上述人工测试判定表全部获得测试人确认通过后**，才允许在项目根目录下执行提交：

```bash
# 1. 确认工作树状态
git status

# 2. 将修改与新增文件暂存
git add apps/web docs/ task.md

# 3. 提交至本地 Git 分支（符合 Conventional Commits 规范）
git commit -m "refactor(web): migrate frontend from React 19 to Vue 3.5

- Replace React 19 toolchain with Vue 3.5 + @vitejs/plugin-vue + vue-tsc
- Migrate all views and components with equivalent v-model and composition API
- Optimize bundle size by -26.9% (547kB -> 400kB, gzip 129kB)
- Retain full test coverage (Vitest 9/9, Playwright E2E 17/17 + WebKit 20/20)
- Add manual acceptance guide into project docs tree"
```
