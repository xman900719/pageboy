---
name: verify-and-ci
description: >-
  Use this skill when running backend/frontend tests, validating JSON Schema contracts,
  syncing OpenAPI snapshots, checking Docs-as-Code builds (Zensical), verifying Alembic
  migrations, or performing pre-delivery verification gates in the Pageboy repository.
---

# 书童 (Pageboy) 全栈验证与 CI 门禁标准作业程序

## 1. 核心验证顺序

先复用已有且身份一致的审核基线，不重复已完成的扫描或工具探针。代码修改后先执行定点正反例，再执行以下缺陷与普通注释门禁；仅记录实际退出码、通过数及跳过数。

### 1.0 锁定工具与统一 Lint 入口

```bash
python -m pip install -r requirements-lint.txt -r requirements-comments.txt
npm ci --prefix tools/lint --ignore-scripts --no-audit --no-fund
npm ci --prefix apps/web --ignore-scripts --no-audit --no-fund
python scripts/install_lint_tools.py
make lint-changed
make lint lint-test
```

二进制安装核对锁定发布归档 SHA256，支持 Linux x86_64；工具缺失或版本不符必须失败。Ruff E9/F、ESLint 缺陷检查／Vue essential、ShellCheck error/warning、actionlint、前端及测试工具 TypeScript 检查和普通注释检查共同阻断。ShellCheck info 必须报告，明确安全风险仍需处理。

`lint-changed` 默认使用与 `origin/main` 的 merge-base，可传 `BASE=<ref>`；检查已提交、暂存、未暂存和未跟踪任务源码，部分暂存检查两份内容。配置、依赖和检查范围变更触发全量。普通注释存量必须为零，无历史豁免；必要指令须有具体作用和最小范围，不得用 Docstring/JSDoc 包装普通说明。禁止简单正则批删注释及全仓格式化。第三方、生成物、历史档案、正式工程文档不属于源码清理范围。

`make verify` 首先执行 `lint` 和 `lint-test`，再执行下述既有检查。GitHub 独立 `lint` 作业使用相同入口；发布核验要求原有五项检查及 `lint` 全部成功，缺失、失败、跳过均拒绝。前端仿人工结果不能替代 Owner 全项人工确认，未确认不得提交。

按 `AGENTS.md` 第 5.1 节要求，始终遵循**「定点正反例测试 → 仓库 `make verify` 基线 → Docs 严格构建 → 环境隔离自检」**的递进验证顺序。

### 1.1 后端、契约、文档与 OpenAPI 一键门禁
在仓库根目录运行：
```bash
PATH="$PWD/.venv/bin:$PATH" make verify
.venv/bin/zensical build --strict
bash scripts/check_env_isolation.sh
```
- `make verify` 依次执行：
  1. `cd services/api && python -m pytest -q`（普通开发用户不在 `docker` 组，25 项 PostgreSQL 真实并发/容器迁移集成测试预期为 `skipped`，须如实记录，不得伪称全量运行）。
  2. `python scripts/validate_contracts.py`（JSON Schema 正反例校验）。
  3. `node scripts/render_diagrams.mjs` + `python scripts/check_docs.py` + `pytest scripts/test_docs_checker.py -q`（Mermaid 矢量图渲染与 Markdown 本地链接/图片存在性检查）。
  4. `python scripts/check_openapi.py`（实际 FastAPI 路由与 `contracts/openapi.yaml` 一致性比对）。

### 1.2 修改 API 路由或响应模型时的契约同步
任何 FastAPI 路由或 Pydantic Schema 变更后，必须先重新生成 OpenAPI 快照再校验：
```bash
PATH="$PWD/.venv/bin:$PATH" python scripts/generate_openapi.py
PATH="$PWD/.venv/bin:$PATH" python scripts/check_openapi.py
```

### 1.3 修改 `guidance.py` 时的纯度红线
`services/api/shutong/guidance.py` 必须保持纯业务计算（由 `test_guidance_purity` AST 白名单 + 符号扫描 + 子进程隔离锁定），严禁引入 FastAPI/HTTP、SQLAlchemy/DB、OCR 或外部模型 SDK。

### 1.4 数据库迁移（Alembic）验证红线
- 本地迁移冒烟**仅允许针对 `/tmp/` 下的隔离临时 SQLite 库**执行，严禁对未知 `DATABASE_URL` 直接执行升级或降级：
  ```bash
  cd services/api
  DATABASE_URL=sqlite+pysqlite:////tmp/shutong-smoke.sqlite3 ../../.venv/bin/python -m alembic upgrade head
  rm -f /tmp/shutong-smoke.sqlite3
  ```
- 真实 PostgreSQL 16 全新库往返（`0001 -> head -> downgrade 0004 -> head -> alembic check`）在本地无 `docker` 权限时由 GitHub Actions `pg-migration` 作业（`.github/workflows/verify.yml`）验证。

### 1.5 前端单元、构建与双引擎 E2E 门禁
```bash
cd apps/web && npm run test:unit && npm run build
cd apps/web && npm run test:e2e
cd apps/web && npm run test:e2e:ipad
```
- `npm run test:e2e`（Chromium）与 `npm run test:e2e:ipad`（WebKit / `iPad (gen 7)` 810×1080 视口）自管临时 SQLite 与双 webServer（`18765` / `5173`）；若宿主机 `5173` 已启动开发服务，运行 E2E 前可先检查 `uv run python scripts/run_dev_env.py status` 避免端口争用。
