# Playwright 脚本化仿人工验收（候选）

定位：复用既有 Apache-2.0 Playwright Test；不新增依赖、AI、报告引擎或业务页面。与常规 E2E 分开运行，不修改发布 CI。该工具只能提供自动化验收证据，不代替现行 [人工验收指南](manual-acceptance.md) 的 Owner 确认、真实设备检查或正式发布授权。

## 执行

使用干净的独立 Git worktree（不得含 Vite 开发 dotenv），安装锁定依赖 `npm ci`，准备已安装 API 测试依赖的 Python 绝对路径与 Chromium、WebKit、Poppler。以下从 apps/web 执行：

```bash
PY_CMD=/absolute/path/to/.venv/bin/python npm run test:acceptance
PY_CMD=/absolute/path/to/.venv/bin/python npm run test:acceptance -- --ipad
PY_CMD=/absolute/path/to/.venv/bin/python npm run test:acceptance:ui -- --ipad
PY_CMD=/absolute/path/to/.venv/bin/python npm run test:acceptance -- cases/school-exam.spec.ts
npm run test:acceptance:report -- /tmp/pageboy-acceptance-XXXXXX/html
```

可加 `--headed` 观察实际浏览器；UI 模式是调试而非最终放行证据，正式验收重新运行非 UI 模式。端口 5173/18765/18766 必须空闲；占用即阻塞，不停止任何已有服务。每次启动新临时 SQLite、独立 Home/附件/课标目录、测试令牌与本地模拟 AI；不继承数据库、生产环境变量、外部密钥，不连接现有服务。测试前核验经 Vite 代理返回的环境与 Git SHA，并限制浏览器 HTTP 请求同源。不是 OS 级网络沙箱；仅运行可信仓库代码，不得添加外部网络、真实数据、业务 API mock 或直接业务写入。

## 用例与证据

- 用例位于 apps/web/acceptance/cases；从 support/test 导入 test/expect/evidence，使用 test.step 明确人工动作与断言。合成文件放 fixtures。可在隔离库中准备必要前置种子，但不得用 API/数据库写入替代被测操作。
- 首例 A01：真实 UI 登录、建档、上传合成 PDF、生成待核明细、核验未确认隔离。复用 J4/J4c 页面选择器；仅覆盖此范围，不宣称公式、插图、编辑持久化、真机或完整校考验收通过。
- 每次输出私有 `ACCEPTANCE_RUN_DIR`，含 run.json（Git SHA、设备、时间、模式）、exit.json、report.json、html、results（截图、trace、失败录像）及临时测试数据。不要上传整目录或提交 Git；仅共享必要且已检查的合成证据。运行结束由 Playwright 停止本次服务；证据保留，确认无用后由操作者清理该次专属目录。
- PASS 仅在正式运行退出 0、所需用例和断言全部执行且证据齐全时成立；失败退出非零，启动/隔离失败为 BLOCKED，未执行/主观判断为待确认。不得以 skip、retry、反例预期失败替代正例通过。报告只代表源代码开发服务器，不是生产构建来源证明。
- 反例：`npm run test:acceptance -- --negative-probe` 应因 NEGATIVE_EXPECTATION_MISMATCH 断言退出非零并保留证据；启动失败不能算反例通过。故意设置错误预期，而不是修改业务实现。
- WebKit iPad 是设备描述符仿真，不是 Apple 真机。现有人工验收点须 Owner 独立确认；本工具不写验收勾选项。

状态：候选代码，需宿主机 Chromium、WebKit、反例及安全预检实测后才能关闭。
