# 开发环境汇总与指南 (Development Environment Guide)

> 本文档为「书童 (Pageboy)」项目的本地开发权威指引。规范了技术栈依赖、`uv` 工具链使用准则、前端 Vue 3 MPA 双入口架构、自动化测试矩阵、iPadOS 模拟机人工验收硬门禁以及开发/生产环境强隔离规则。

---

## 1. 架构定位与开发哲学

书童采用**模块化单体（Modular Monolith）**架构，所有业务领域（题源台账与审核、练习轮换与作答、数学纵向闭环与启发式指导、学校试卷与附件隔离）均运行在单一 FastAPI 进程中。

![开发与测试环境拓扑](../assets/diagrams/development-topology.svg)

<details>
<summary>点击查看 Mermaid 开发拓扑源码</summary>

```mermaid
flowchart TB
    subgraph 开发者宿主机 ["Linux 宿主机 · 仅监听 127.0.0.1 回环"]
        subgraph 后端服务 ["services/api"]
            FASTAPI["FastAPI 进程 (端口 8000 或 8000)"]
            SQLITE[("本地 SQLite 开发库 (零配置)")]:::db
            DOCKER_PG[("Docker 隔离 PG 16 (迁移/并发回归)")]:::db
            FASTAPI --> SQLITE
            FASTAPI -.-> DOCKER_PG
        end

        subgraph 前端应用 ["apps/web (Vue 3 MPA)"]
            STUDENT["学生端: index.html (端口 5173)"]
            ADMIN["管理端: admin.html (审核台/体检)"]
        end

        subgraph 验证与门禁
            VERIFY["自动化门禁 (make verify)"]
            PLAYWRIGHT["Playwright (Chromium J1-J9 + WebKit iPad)"]
            SIMULATOR["iPadOS 触控模拟机 (run_dev_env.py)"]
            CHECKLIST["人工核验清单 (checklists/01~06)"]
        end
    end

    STUDENT -.->|HTTP /api| FASTAPI
    ADMIN -.->|HTTP /api| FASTAPI
    VERIFY --> FASTAPI
    PLAYWRIGHT --> STUDENT & ADMIN
    SIMULATOR --> STUDENT & ADMIN
    SIMULATOR --> CHECKLIST

    classDef db fill:#f9f,stroke:#333,stroke-width:2px;
```

</details>

### 开发核心红线

1. **全链路回环绑定**：本地开发与测试服务（8000、8000、5173）**必须且只能监听回环地址 `127.0.0.1`**，严禁绑定 `0.0.0.0` 或局域网物理 IP。真实 iPad 仅被允许通过安全隧道访问生产环境，严禁直连开发测试端口。
2. **纯粹业务计算隔离**：`services/api/shutong/learning/guidance.py` 必须保持纯函数计算，严禁依赖 HTTP、数据库 ORM、OCR 或外部模型 SDK。
3. **真实数据禁入**：开发树（包括 `private-data/`）仅允许使用程序生成的**虚构测试数据**，绝对禁止检入真实北京中考真题原卷、真实学生试卷扫描件、学生个人信息或任何真实生产机密。

---

## 2. 系统底层依赖清单

本地开发要求 64 位 Linux 操作系统（推荐 Ubuntu 22.04+ 或 Debian 12+）。

| 组件                   | 版本要求            | 用途说明                       | 安装 / 检查方式                                                                    |
| -------------------- | --------------- | -------------------------- | ---------------------------------------------------------------------------- |
| **Linux OS**         | Linux 6.x+      | 宿主机操作系统                    | `uname -srm`                                                                 |
| **Python**           | 3.11+ (推荐 3.14) | 后端运行时                      | `python3 --version`                                                          |
| **uv**               | 0.13.0+         | Python 依赖管理与脚本执行规范         | `uv --version` 或 `curl -LsSf https://astral.sh/uv/install.sh \| sh`          |
| **Node.js**          | 20.x+ LTS       | 前端构建与运行环境                  | `node -v`                                                                    |
| **npm**              | 10.x+           | 前端包管理器                     | `npm -v`                                                                     |
| **Poppler**          | 最新              | PDF 转换为高清晰度图片 (`pdftoppm`) | `sudo apt-get install poppler-utils`                                         |
| **Tesseract OCR**    | 5.x+            | 扫描件试卷自动文本识别引擎              | `sudo apt-get install tesseract-ocr tesseract-ocr-chi-sim tesseract-ocr-eng` |
| **Docker & Compose** | 24.x+           | 运行临时隔离 PostgreSQL 验证迁移与并发  | `docker compose version` (开发用户为 rootless 或非系统 docker 组)                      |
| **Playwright 浏览器**   | 1.64+           | 自动化 E2E 与 iPadOS WebKit 仿真 | `npx playwright install chromium webkit && sudo npx playwright install-deps` |

---

## 3. 工作区目录与职责全景

```
pageboy/
├── apps/
│   └── web/                     # 前端工程 (Vue 3 + Vite MPA 多入口架构)
│       ├── index.html           # 学生端单页入口 (首页/练习/阶段诊断)
│       ├── admin.html           # 审核台多页入口 (题源登记/附件解析/逐题确认/体检)
│       ├── src/                 # 核心视图、组件、工具与中文知识点配置
│       └── tests/               # Playwright E2E 与 WebKit iPad 仿真用例
├── services/
│   └── api/                     # 后端工程 (FastAPI + SQLAlchemy 2.0 + Alembic)
│       ├── shutong/             # 核心逻辑 (auth, ingestion, practice, guidance, school)
│       ├── tests/               # 单元测试与端点测试 (162 项正反例)
│       └── alembic/             # 数据库结构迁移定义脚本
├── contracts/                   # 契约与规范权威快照
│   ├── openapi.yaml             # FastAPI 路由生成的不可篡改 OpenAPI 契约快照
│   └── schemas/                 # JSON Schema (Draft 2020-12) 校验模式与正反例
├── docs/                        # Docs as Code 权威技术与运维文档集
│   ├── engineering/             # 工程与开发规范 (接口契约、开发环境说明)
│   ├── operations/              # 运维与生产规范 (生产环境说明、备份策略、回滚手册)
│   ├── design/                  # 架构设计、数据模型与业务领域权威事实
│   └── quality/                 # 验收索引与阶段质量/演练证据记录
├── scripts/                     # 验证门禁与开发运维工具集
│   ├── check_env_isolation.sh   # 开发与生产环境隔离规则自动自检脚本
│   ├── check_docs.py            # 文档 Markdown 本地链接与资源解析器
│   ├── check_openapi.py         # 真实 API 与已提交 OpenAPI 快照一致性校验器
│   └── validate_contracts.py    # JSON Schema 正反例全面断言器
├── infra/                       # 生产基础设施、配置模板、部署与备份脚本
├── Makefile                     # 本地快速门禁快捷指令
└── AGENTS.md                    # 项目工程执行契约与红线
```

---

## 4. Python 后端开发规范 (uv 规范)

根据全局工程规范，Python 项目必须统一使用 `uv` 进行依赖管理与脚本执行，避免裸用 `pip`。

### 4.1 虚拟环境初始化

在仓库根目录下创建并激活专有虚拟环境：

```bash
# 创建虚拟环境
uv venv .venv

# 激活虚拟环境
source .venv/bin/activate

# 以可编辑模式安装 API 及测试依赖
uv pip install -e "services/api[test]"
```

### 4.2 依赖安装与执行命令

- **新增第三方库**：
  
  ```bash
  uv add <package_name>
  # 若无法直接通过 uv add 添加，则使用：
  uv pip install <package_name>
  ```
- **运行 Python 脚本**：
  
  ```bash
  uv run python <script_name>
  ```

### 4.3 数据库管理与迁移

本地开发默认使用 SQLite 数据库（固定为 `/media/xc/backup_ext4/pageboy-home/development/data/shutong-dev.sqlite3`，通过 `PAGEBOY_HOME` 统一解析，与启动目录无关，零源码树污染）：

```bash
# 执行数据库迁移到最新版 (Head)
uv run alembic -c services/api/alembic.ini upgrade head

# 检查当前迁移状态
uv run alembic -c services/api/alembic.ini current
```

### 4.4 配置开发令牌与一键启动本地开发环境

开发凭据统一存放在宿主机隔离目录 `/media/xc/backup_ext4/pageboy-home/development/env/dev.env`（`0600` 权限，不进入 Git），前端仅在 `vite dev` 开发模式从已忽略的 `apps/web/.env.development.local` 自动读取并免手动登录（`npm run build` 生产产物绝对不包含任何开发凭据）：

```bash
# 1. 初始化或同步开发双端令牌（dev.env + apps/web/.env.development.local）
uv run python scripts/run_dev_env.py init-env

# 2. 一键启动日常开发环境（自动升级开发库 + 后端 127.0.0.1:8000 + Vite dev 127.0.0.1:5173）
uv run python scripts/run_dev_env.py start

# 3. 查看状态 / 拉起 iPad 模拟机 / 停止服务
uv run python scripts/run_dev_env.py status
uv run python scripts/run_dev_env.py sim
uv run python scripts/run_dev_env.py stop
```

如需手动单起后端，可加载隔离配置后启动 FastAPI（严格锁定 `127.0.0.1` 回环地址）：

```bash
set -a && source /media/xc/backup_ext4/pageboy-home/development/env/dev.env && set +a
uv --directory services/api run uvicorn shutong.main:app --host 127.0.0.1 --port 8000 --reload
```

---

## 5. 前端开发环境与双入口架构 (Vue 3 + Vite MPA)

前端采用 **Vite 多页面架构 (Multi-Page Application, MPA)**，物理隔离学生日常端与后台审核端。

### 5.1 依赖安装与构建

```bash
cd apps/web

# 安装依赖
npm install

# 纯函数单元测试 (针对 KaTeX 公式解析、纯文本转义及知识点中文映射)
npm run test:unit

# 严格类型检查与物理产物构建 (编译产物进行 index/admin 双入口隔离审计)
npm run build
```

### 5.2 前端启动模式

- **开发模式（热重载，监听 127.0.0.1:5173；自动读取 `VITE_DEV_*` 免手动输令牌，点「退出」可复测令牌门）**：
  
  ```bash
  cd apps/web
  npm run dev -- --host 127.0.0.1 --port 5173
  ```
  - 学生端界面：`http://127.0.0.1:5173/`
  - 审核管理端：`http://127.0.0.1:5173/admin.html`
- **统一入口**：开发、Playwright 与人工测试都使用 `127.0.0.1:5173`；不再提供 Vite Preview 入口。同一时间只能有一个 5173 服务：启动人工测试环境前先停止日常 dev。

---

## 6. 自动化测试与质量门禁矩阵

提交代码或合并改动前，必须依次通过项目定义的三层自动化门禁：

![三层质量门禁矩阵](../assets/diagrams/development-pipeline.svg)

<details>
<summary>点击查看 Mermaid 门禁矩阵源码</summary>

```mermaid
flowchart LR
    A["make verify (后端/契约/文档)"] --> B["npm run test:unit (前端单测)"]
    B --> C["npm run build (构建与产物隔离)"]
    C --> D["npm run test:e2e (Playwright J1-J9)"]
    D --> E["npm run test:e2e:ipad (WebKit iPad 仿真)"]
    E --> F["bash scripts/check_env_isolation.sh"]
```

</details>

| 门禁指令                                      | 执行目录       | 验证范围与核心断言                                                                                                                                                                             |
| ----------------------------------------- | ---------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `PATH="$PWD/.venv/bin:$PATH" make verify` | 根目录        | 聚合门禁：<br>1. `api-test`：162 项后端业务单测全绿<br>2. `contracts`：JSON Schema 正反例校验<br>3. `docs`：自动重绘 Mermaid 静态矢量图、Markdown 全量解析与相对链接检查<br>4. `openapi`：真实 API 路由与 committed openapi.yaml 快照强一致 |
| `npm run test:unit`                       | `apps/web` | Vitest 驱动，测试 KaTeX 富文本拆分与中文本地化映射                                                                                                                                                      |
| `npm run build`                           | `apps/web` | `vue-tsc -b` 零类型报错，Vite 编译产物确保 `dist/index.html` 零 Admin 逻辑与表单泄露                                                                                                                      |
| `npm run test:e2e`                        | `apps/web` | Playwright Chromium 引擎，全自动化执行 J1~J9 完整用户旅程（含题库体检、会话恢复、附件导入与 WCAG A/AA 可访问性零违规）                                                                                                        |
| `npm run test:e2e:ipad`                   | `apps/web` | Playwright WebKit 引擎，iPad 视口仿真（720~980px 响应式断言、触控仿真）                                                                                                                                  |
| `bash scripts/check_env_isolation.sh`     | 根目录        | 环境安全自检：无生产机密泄露、无外部非回环监听、无遗留真实附件                                                                                                                                                       |

### 文档图表自动化维护规范

项目采用 Docs-as-Code 静态矢量图预编译方案。**后续新增或修改 Mermaid 图表时，仅需在 `docs/assets/diagrams/*.mmd` 中调整源文件，执行 `make docs` 即可全自动同步重绘 SVG**。文档中统一采用 `![图表说明](../assets/diagrams/*.svg)` 直接引用生成的静态矢量图，并在可折叠块（`<details>`）中保留原始 Mermaid 源码，确保在全平台（无网络/无 JS 插件环境、GitHub、VS Code 预览）均能秒级稳定直出。

---

## 7. 开发/生产强隔离自检规则

运行环境自检脚本是防止开发环境意外破坏生产环境的关键防线：

```bash
bash scripts/check_env_isolation.sh
```

脚本将强制校验以下安全不变量：

1. **双环境 Home 目录强隔离**：`/media/xc/backup_ext4/pageboy-home/development` 权限 `0700` 且归属开发用户 `xc`（含 `home.json` 身份声明）；`/media/xc/backup_ext4/pageboy-home/production` 权限 `0710` 且归属 `shutong-prod:shutong-deploy`。
2. **生产机密与数据不可读**：开发用户 `xc` 绝对不可读 `production/env/prod.env`（`0600`）、`production/env/restic-password`、`production/data` 与 `production/repo`。
3. **Docker 权限隔离**：开发用户 `xc` 绝不在系统 `docker` 组中（避免借助宿主 docker daemon 越权访问生产持久卷）。
4. **代码仓库零运行时残留**：源码树 `/media/xc/backup_ext4/code/pageboy` 内严禁残留 `*.sqlite3`、`private-data/`、`services/api/private-data/`、`infra/.env` 或 `infra/.local/`。
5. **服务端口锁定回环**：端口 `8000`、`5173`、`8000` 只能在 `127.0.0.1` 监听；`:8180` 不得由开发用户进程占用。

---

## 8. iPadOS 模拟机人工测试与放行门禁 (硬门禁)

> [!CAUTION]
> **前端修改强制人工测试与选项确认门禁**：
> 前端每次功能修改或新增实现，除自动化测试通过外，**必须启动宿主机回环测试服务，向测试人提供模拟机（模拟 iPadOS 环境）操作入口与核验清单。在各项判定全部获得测试人选项式确认通过前，绝对禁止执行 Git 提交！**

### 8.1 开发环境管理脚本用法 (`scripts/run_dev_env.py`)

开发环境唯一入口是 `scripts/run_dev_env.py`；旧的 `scripts/run_manual_test_env.py` 已删除。开发库可以是空库或既有真实库，脚本**不会自动灌入虚构题目/样卷/附件**。

```bash
# 启动开发后端 8000 + Vite dev 5173（不灌入虚构数据）
uv run python scripts/run_dev_env.py start

# 状态/停止
uv run python scripts/run_dev_env.py status
uv run python scripts/run_dev_env.py stop

# 模拟机
uv run python scripts/run_dev_env.py sim
uv run python scripts/run_dev_env.py sim-landscape
```

> 如确需在开发环境使用虚构测试数据/档案，必须先获得 Owner 批准并设置 `PAGEBOY_OWNER_TEST_DATA_APPROVED=1` + `PAGEBOY_OWNER_APPROVAL_REF`；`scripts/seed_demo.py` 未批准时 fail-closed。政策见 [开发环境测试数据政策](../quality/test-data-policy.md)。

### 8.2 选项式核验清单矩阵 (`docs/quality/checklists/`)

测试人需在模拟机中完成对应主题的核验点选：

- `01-gate-and-auth.md`：令牌门进入、页面无痕与记住令牌测试。
- `02-viewport-and-touch.md`：iPadOS 横竖屏触控、按钮点击与滚动流畅度。
- `03-practice-and-assessment.md`：单选、短答、主观题自评链终态。
- `04-diagnosis-and-resume.md`：阶段诊断、未见题切后台会话恢复。
- `05-admin-and-formulas.md`：审核台、附件上传规范指引、中文标签与 KaTeX 公式渲染。
- `06-frontend-isolation.md`：学生端与审核端 MPA 物理隔离及网络反代阻断核验。

---

## 9. 日常开发操作速查 (Cheat Sheet)

```bash
# 1. 同步最新代码并激活虚拟环境
git pull
source .venv/bin/activate

# 2. 本地开发快速验证
make verify                           # 快速跑后端测试 + OpenAPI 校验 + 文档链接
cd apps/web && npm run test:unit      # 跑前端纯函数测试
npm run build                         # 验证前端构建与类型安全

# 3. 运行前端端到端旅程
npm run test:e2e                      # Chromium 完整用户旅程
npm run test:e2e:ipad                 # WebKit iPad 响应式仿真测试

# 4. 涉及前端变更时启动模拟机人工测试
uv run python scripts/run_dev_env.py start
uv run python scripts/run_dev_env.py sim
# 测试人在模拟机中对照 docs/quality/checklists/*.md 逐项核验并签署结果
uv run python scripts/run_dev_env.py stop

# 5. 提交前终验
bash scripts/check_env_isolation.sh   # 检查环境强隔离
git status                            # 确认无机密与无临时文件残留
```

## 源码说明迁移后的工程约束

普通源码说明集中维护于权威文档；源码中的字符串、运行时 Docstring、有效 JSDoc 和必要编译指令继续承担原有作用。清理普通注释不构成修改业务约束、部署权限或数据使用权限的授权。

- 开发自动进入逻辑同时受 `import.meta.env.DEV` 和调用侧开发模式分支约束；生产构建不加载开发凭据配置，清理说明文字不能移除这些可执行保护。主动退出和令牌失效须清除会话痕迹；存储受限时的降级不能把凭据写入其他持久位置。来源：`apps/web/src/devAuth.ts`、`apps/web/src/App.vue`。
- 浏览器抓取只用于已有账号的家长本机核对，保留可见浏览器、本地会话和低频串行操作。遇到 401/403/429、验证码、扫码或异常校验立即交还人工，不绕过、不并发重试；姓名、考号、凭据和原始学生标识不得进入日志。平台未给出的考试日期不得用抓取当天补造。排名只接受本人科目单值，冲突值丢弃，不从其他学生数组推算。来源：`scripts/k12100_browser.mjs`、`scripts/k12100_rank_fields.mjs`。
- 前端测试中的合成题与附件只属于隔离临时测试库，不能作为真实内容发布依据。E2E 双引擎各自重建临时库；顺序执行保证全新数据库断言。无障碍测量等待入场动画结束；critical/serious 违规阻断，其余结果如实报告，自动工具不能判定的条目留待人工核验。来源：`apps/web/playwright.config.ts`、`apps/web/e2e/a11y.spec.ts`。
- `infra/.env.example` 中的凭据值仅是替换占位符，管理端和学生端令牌必须不同。备份提供方、密码文件和成功心跳属于私有运维配置，配置及授权边界以[备份策略](../operations/backup-policy.md)为准。真实 `.env` 不入 Git，脚本不打印其内容。
- 部署和回滚仅替换获准的 API 构建；数据库卷、附件和结构降级不随镜像替换而被删除或回退。镜像标签、健康检查报告及非 root 迁移可见性必须指向同一提交，验证镜像迁移图不应接触生产数据库。备份、部署和回滚共享互斥保护；不得依据端口或进程名停止未知服务。具体操作仍受[部署手册](../operations/deployment.md)及[备份策略](../operations/backup-policy.md)约束。来源：`infra/deploy.sh`、`infra/rollback.sh`、`scripts/check_api_image_migrations.py`。
- Alembic 的模型导入承担表注册副作用；不能因未直接引用而移除。已应用迁移的执行代码、修订关系和元数据保持原义。源码副本若能访问原始 DOC 目录，完整性校验也必须获得与原件对应的真实转换 DOCX 缓存；不能通过隐藏原件、伪造缓存或弱化断言取得通过。来源：`services/api/alembic/env.py`、相关迁移及 `scripts/validate_corpus_integrity.py`。

- 校考复盘增量补料必须同时匹配唯一结构化考试及独立识别的唯一页面卡片，不能由请求值补造来源日期或标识。原卷仅依据已确认试卷身份及哈希关联，不能依赖文件名；报告页与学科须唯一并匹配已核验台账哈希。英语听说范围排除独立于外部材料包处理。来源：`scripts/k12100_reflection_target.mjs`、`scripts/k12100_incremental_backfill.py`、`scripts/k12100_reflection_materials.py`。
- 复盘材料抽取拒绝不明确裁切比例及不完整的多页响应；持久化前重新检查记录并原子提交，不能覆盖期间的 Owner 修改。失败清理只删除本次新建且尚无已提交记录引用的对象；已有题干或抽取草稿保留待审核，不重复抽取。来源：`scripts/k12100_reflection_materials.py`。

其他局部步骤编号、测试步骤说明、界面分区标题、重复变量释义和已失效的未启用规则抑制已清理；对应可执行逻辑、测试断言和正式文档仍是事实依据。移除的全部说明和清理前源码仅保留在本次审核证据中，不作为后续普通注释的历史豁免。

## Linter 基线与日常维护经验

- 基线先固定源码身份、工具版本、扫描范围和原始诊断，再将缺陷修复与普通注释清理分开记录。已有通过结果可在逐文件哈希一致时复用；Git HEAD 不能代表未提交候选，应同时记录候选 tree、完整补丁与文件清单。
- 日常使用 `make lint-changed`，提交前使用 `make lint lint-test`；`make verify` 和 GitHub `lint` 使用同一规则。规则、工具依赖、TypeScript 或 actionlint 配置变化须触发全量，未知类型和工具缺失应明确阻断。
- 多语言注释清理依靠语言解析器及嵌入代码解析，先盘点、分类，再验证普通注释为零。保留程序字符串、运行时 Docstring、解释器和编码声明、真实 JSDoc、精确 Vite 类型引用；必要内容须核对路径、位置、完整文本及语义，不能靠整目录豁免。Alembic 注册导入和既有迁移执行结构不得随清理改变。
- 增量门禁同时检查工作树与暂存索引，索引使用自身配置和解析器；精确文件排除不能扩为同名前缀。ShellCheck 环境参数不得降低严重级别，隐式 actionlint 配置也须进入检查。已提交、暂存、未暂存、未跟踪和部分暂存的反例应核查具体诊断，不能仅以任意非零退出证明拦截正确。
- 自动修复只接受可逐项核对且不改变业务断言的修改。不要批量删除有副作用的导入、吞掉异常语义、弱化测试期望或把运行时字符串当注释。保持现有命令体系；有上下文依赖的诊断逐项最小修复，不额外提供 `make lint-fix`。
- 并行开发先核对远端 main 和实际差异，不能用旧工作树覆盖新主干。采用独立回环端口、独立 Home 与临时空库，保护在用服务；仿人工证据写明组件适配器、合成数据和 WebKit 仿真的边界，由 Owner 确认验收。工作树清理前同时检查普通、未跟踪和忽略文件，保全未合并补丁及私有缓存，禁止强删未知修改。
- 远端交付分别证明六项 CI 对应实际 PR 候选成功、main ruleset 追加 `lint`、main 有效规则生效；保留原有保护。合并后仅快进同步，并核对本地 HEAD、origin/main 与远端 main；本地通过、配置文件和历史 CI 都不能代替这些实际证据。
