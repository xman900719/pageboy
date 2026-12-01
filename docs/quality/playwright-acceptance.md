# Playwright 脚本辅助人工验收（候选）

定位：Owner 全程监督的脚本辅助人工验收。Playwright 按已确定的人工测试步骤模拟鼠标、键盘、触屏等操作并记录客观结果，使测试更高效、准确、可重复。Owner 仍是测试人，可随时中断、补测、检查视觉表现并逐项确认；脚本不代替测试人的判断、签字或放行，不改变现行 [人工验收指南](manual-acceptance.md)、模拟机要求、Git 提交或发布门禁。

**使用范围仅限开发环境**：当前实现专用于开发侧自管的隔离临时测试实例（`SHUTONG_ENV=test`，归属 development），不连接持久开发库或任何生产服务，不允许以生产环境、生产数据或真实凭据作为测试目标；真实设备检查仍按既有规范执行。本工具不是生产巡检工具。

复用既有 Apache-2.0 Playwright Test；不新增依赖、AI、报告引擎或业务页面。与常规 E2E 分开运行，不修改发布 CI。

## 未提交候选源码验收

普通模式仍要求干净 worktree，并拒绝 dotenv。人工验收先于 Git 提交时，可在独立候选 worktree 使用显式 `--candidate-snapshot` 模式（从 `apps/web` 运行），逐个以 `--include=仓库相对路径` 列出全部未跟踪的候选源文件。只复制 Git 跟踪源码及明确列出的非忽略新增文件；不复制 Git 元数据、忽略的 dotenv、私有资料或缓存。复制已由 `npm ci` 安装的依赖，不复制 Vite 缓存；不需要修改原工作区、提交或创建远程分支。源码路径不接受符号链接。当前候选模式不支持 UI 调试、负例探针或多用例共用一个数据库。

快照位于本次私有 `ACCEPTANCE_RUN_DIR/source`，`source-manifest.json` 记录基础提交、每个源码文件的 Git 模式和 SHA256；`source_snapshot_sha256` 同时进入 API 健康探针、JSON 报告和 Owner 清单。运行前后校验候选与快照，变动或证据不一致不得预设通过。SHA256 是候选源码标识而非 Git 提交或生产产物来源证明；之后修改候选源码须重新验收。继承既有临时 SQLite、回环、测试令牌、外部请求拦截与 Owner 确认门禁。仿人工通道显式禁止真实 K12100 本机直连。

A02（`cases/k12100-report.spec.ts`）通过实际隔离测试 API 与页面核验报告同步不可用、刷新、离线回退入口及 iPad 横屏布局。不访问真实机构，不使用业务 API mock，不代表生产执行器就绪或真实报告入档通过；后者由独立的生产发布后验收证明。每次仅选择一个用例（默认 A01），避免用例间数据库状态互相影响。

## 执行

使用干净的独立 Git worktree（不得含 Vite 开发 dotenv），安装锁定依赖 `npm ci`，准备已安装 API 测试依赖的 Python 绝对路径与 Chromium、WebKit、Poppler。以下从 apps/web 执行：

```bash
PY_CMD=/absolute/path/to/.venv/bin/python npm run test:acceptance
PY_CMD=/absolute/path/to/.venv/bin/python npm run test:acceptance -- --ipad --headed
PY_CMD=/absolute/path/to/.venv/bin/python npm run test:acceptance:ui -- --ipad
PY_CMD=/absolute/path/to/.venv/bin/python npm run test:acceptance -- cases/school-exam.spec.ts
npm run test:acceptance:report -- /tmp/pageboy-acceptance-XXXXXX/html
```

Owner 监督下的人工验收应使用 `--ipad --headed` 在规定的开发侧 iPad 仿真环境中观察脚本操作，必要时中断（终端 Ctrl+C）或补充人工操作；客观断言、截图及轨迹供逐项复核。UI 模式可用于逐步调试，不能单独作为最终放行证据。无界面运行仅用于技术回归或工具自检，不能冒充 Owner 全程监督的人工验收。宿主机工具自检可用 `ACCEPTANCE_HEADED=1 bash scripts/check_playwright_acceptance.sh` 观察浏览器；自检结果也不自动取得人工确认。端口 5173/18765/18766 必须空闲；占用即阻塞，不停止任何已有服务。每次启动新临时 SQLite、独立 Home/附件/课标目录、测试令牌与本地模拟 AI；不继承数据库、生产环境变量、外部密钥，不连接现有服务。测试前核验经 Vite 代理返回的环境与 Git SHA，并限制浏览器 HTTP 请求同源。不是 OS 级网络沙箱；仅运行可信仓库代码，不得添加外部网络、真实数据、业务 API mock 或直接业务写入。

## 用例与证据

- 用例位于 apps/web/acceptance/cases；从 support/test 导入 test/expect/evidence，使用 test.step 明确人工动作与断言。合成文件放 fixtures。可在隔离库中准备必要前置种子，但不得用 API/数据库写入替代被测操作。
- 首例 A01：真实 UI 登录、建档、上传合成 PDF、生成待核明细、核验未确认隔离。复用 J4/J4c 页面选择器；仅覆盖此范围，不宣称公式、插图、编辑持久化、真机或完整校考验收通过。
- 每次输出私有 `ACCEPTANCE_RUN_DIR`，含 run.json（Git SHA、设备、时间、模式）、exit.json、report.json、html、results（截图、trace、Chromium 失败录像）及临时测试数据。不要上传整目录或提交 Git；仅共享必要且已检查的合成证据。运行结束由 Playwright 停止本次服务；证据保留，确认无用后由操作者清理该次专属目录。
- 脚本 PASS 仅在正式运行退出 0、所需用例和断言全部执行且证据齐全时成立；人工验收通过仍须 Owner 监督并逐项明确确认；失败退出非零，启动/隔离失败为 BLOCKED，未执行/主观判断为待确认。不得以 skip、retry、反例预期失败替代正例通过。报告只代表源代码开发服务器，不是生产构建来源证明。
- 反例：`npm run test:acceptance -- --negative-probe` 应因 NEGATIVE_EXPECTATION_MISMATCH 断言退出非零并保留证据；启动失败不能算反例通过。故意设置错误预期，而不是修改业务实现。
- 宿主机完整运行器对照实验（候选 `7bf09ad`）：可见 WebKit 与录像同时启用时登录超时；仅关闭录像后全五步通过，且截图与 trace 齐全；仅关闭 trace 仍超时，无界面对照通过。iPad 验收通道固定关闭录像，保留可见窗口、步骤截图、失败截图、trace 与报告；Chromium 仍保留失败录像。此为已观察到的兼容性触发条件的规避措施，不声称已查明 WebKit 内部根因。诊断结果不作为正式验收，双通道正反例仍须实测。
- WebKit iPad 是设备描述符仿真，不是 Apple 真机。现有人工验收点须 Owner 独立确认；本工具不修改已归档人工确认或 Git 提交门禁。
- 正常非 UI 模式运行结束生成 `owner-checklist.md` 与 `owner-checklist.json`，根据登记的验收步骤、JSON 报告、截图、trace 及退出状态预设建议勾选。明确失败的步骤预设中断，后续未执行步骤预设阻塞，证据缺失或主观视觉点待人工确认。报告缺失、归属不符或执行状态不一致不得预设通过。Owner 可修改每项预设并逐项确认，最终判定默认全部未勾选；JSON 的 `owner_confirmed` 固定为 false，不自动签字。反例探针与 UI 调试不生成正式 Owner 清单。新增用例须同步登记 `acceptance/owner-checklist.mjs` 中的步骤、截图及主观核验点。

状态：候选代码，需宿主机 Chromium、WebKit、反例及安全预检实测后才能关闭。
