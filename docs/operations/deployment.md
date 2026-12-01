# 运行环境与部署

## 开发

根目录 README 提供 SQLite 和本地启动步骤。

## 私有云/本地常驻服务器（部署模板，未现场验证）

建议个人私有 Ubuntu LTS 主机或云主机，2 vCPU / 4 GB RAM / 80GB SSD 为**初步估算非实测容量**。Docker Compose 管理 FastAPI + PostgreSQL；前端构建后托管于同主机内网反向代理（部署代理/证书尚需 Codex/运维补充）。只经 Tailscale/VPN 加 HTTPS 访问，别把演示用 token 验证直接发布公网。

```bash
cp infra/.env.example infra/.env
# 必须替换随机强密码与私有令牌，并检查文件权限
chmod 600 infra/.env
cd infra
# 首次必须先初始化数据库，再启动 API
# docker compose --env-file .env -f compose.yaml up -d db
# docker compose --env-file .env -f compose.yaml run --rm api alembic upgrade head
# docker compose --env-file .env -f compose.yaml up -d api
```

当前 Compose 已将 ST-003 私有原件挂载到 `/var/lib/shutong/attachments` 的 `private_files` 卷，但不包含生产前端反向代理或证书管理；**禁止将它描述为完整生产就绪部署**。上线前仍须验证健康检查、固定镜像版本及配置告警，并通过恢复门禁。

恢复目标与备份保留策略只在 [backup-policy.md](backup-policy.md) 定义；操作命令在 [recovery-runbook.md](recovery-runbook.md)。

## 本机生产栈更新与回滚（ST-017）

本机模式栈（`compose.yaml` + `compose.local.yaml`）的 API 更新/回滚已脚本化，替代手工 `up -d --build`：

```bash
infra/deploy.sh                 # 构建 shutong-api:api-<git短SHA> → 迁移 head → 替换 api → 冒烟
infra/deploy.sh --web           # 同前，并先重建 apps/web/dist（宿主 caddy 伺服该目录）
infra/rollback.sh               # 回滚到上一个已部署标签（infra/.local/previous-tag）
infra/rollback.sh api-1a2b3c4   # 显式回滚到指定本地镜像标签
```

事实与边界（实现时如实记录）：

- 镜像按 git 短 SHA 打标签；`SHUTONG_APP_REVISION` 透传进容器，`/health/live` 返回 `app_revision`；C5 另核验 OCI 完整 revision 和实际镜像 ID，不能仅凭应用自报版本证明来源。
- 部署流程：构建 → 同镜像一次性容器 `alembic upgrade head`（幂等，head 已达成时为无操作）→ 仅替换 api 服务（db 卷与附件 bind mount 不触碰）→ 就绪等待 + 冒烟（live/ready/subjects/web 四项）。
- **回滚只切镜像，不降级 schema**：结构回滚属数据决策，须人工判断 + 独立备份确认，流程见 [recovery-runbook.md](recovery-runbook.md)。
- 回滚目标镜像必须仍在本地：`deploy.sh` 不清理旧镜像，但也**没有镜像保留策略**（未演练磁盘压力），使用方不得自行 `docker image prune`。
- `--web` 会执行 `npm ci && npm run build`；未传该标志时 dist 不更新（Web 为静态产物，宿主 caddy 直接伺服 `apps/web/dist`）。
- 演练与实测证据见 [ST-017 记录](../quality/st-017-deploy-rollback-drill.md)。

## 环境隔离（开发 / 测试 / 生产）

- 运行环境由 `SHUTONG_ENV`（`dev`/`test`/`prod`，缺省 `dev`）标识并经 `/health/live` 的 `env` 字段自报；生产 compose 固定为 `prod`，手工测试环境为 `test`。
- `scripts/seed_demo.py` 探测到目标 `env=prod` 即拒绝写入虚构演示数据。
- `infra/deploy.sh` 在工作区有未提交改动时拒绝部署（退出码 3），C5 禁止 `--allow-dirty`；冒烟另校验 `env=prod`。
- 真实 iPad 只访问生产（Cloudflare 隧道入口）；`scripts/run_dev_env.py` 的开发服务仅监听 `127.0.0.1`，由宿主机桌面模拟机访问。
- 沿用现有密钥，暂不轮换；项目暂不对外发布。
- 同机分离的目录/用户/Docker/发布流程与切换命令见 [prod-separation-runbook.md](prod-separation-runbook.md)（**脚本与手册已就绪，切换需 owner 以 sudo 执行，未执行前现网仍是旧布局**）；云迁移准备见 [cloud-migration.md](cloud-migration.md)；自检脚本 `scripts/check_env_isolation.sh`。


## ST-024-B 候选发布门禁（未执行生产发布）

推荐入口 `scripts/release_prod.sh --dry-run`；必须在干净 main 上，实时比对 origin/main，使用已认证的 GitHub CLI（`gh`）核验该 SHA 最新 push workflow 的五个作业。正式发布须另获 Owner 授权并传 `--approve-sha=<完整SHA>`，不允许非 main。生产工作树先校验并快进到指定提交（不启动服务），再用新备份脚本确认异地快照，随后才允许构建/迁移/切换。构建与迁移显式继承同一镜像标签。禁止以本地演练快照替代发布备份；直接调用底层部署/回滚脚本只限授权的独立运维操作，不代表通过一键发布门禁。实际恢复与版本兼容性仍需 ST-024-C，生产发布需 ST-024-D 单独授权。


## ST-024-C5 候选来源证明

`deploy.sh` 的 API 构建从干净 Git 提交导出构建上下文，镜像记录完整 OCI revision；启动后核验运行镜像 ID。`--allow-dirty` 不再允许，`--no-build` 仅接受与当前干净 HEAD 相符的镜像；历史版本另走授权回滚。`--web` 从同一干净提交的独立导出树运行 `npm ci`、`npm run build`，再更新 dist 和本地 `.local/web-provenance.json`；失败不写入虚假的成功记录。构建需要 Python 3.11+（tarfile data filter）、flock、Git、Node/npm、Docker，首次构建使用独立 npm 缓存，网络受限时会失败停止。

旧 Web 没有来源记录时，先备份原始可用产物并标为 UNVERIFIED，不回填。`rollback.sh` 仍为 API-only，C5 不提供生产原子 API/Web 切换或自动 DB 降级；需按恢复手册确认配对与兼容性。Web 目录更新与 API 切换不是跨服务原子事务。正式生产发布另行授权，C5 不执行。

## ST-024-D4 本机校考存储（候选）

本机 Compose 将 `SHUTONG_SCHOOL_EXAMS_DIR` 显式设为附件持久化挂载内部的 `school-exams/`。宿主物理位置为 `${SHUTONG_ATTACHMENTS_DIR}/school-exams`（默认 `production/data/attachments/school-exams`），开发环境默认目录不变；界面逻辑目录描述不代表宿主实际挂载路径。发布前确认旧外部目录没有待迁移文件，并验证运行容器实际根、容器替换和归档恢复。详见 [备份策略](backup-policy.md)。

## K12100 宿主机报告采集（候选）

本机生产 API 继续禁止浏览器直连及机构凭据挂载。仅挂载生产 Home 下独立的 `k12100-report-exchange`（0700），由 `deploy.sh` 创建并核验 UID；交换文件为短期任务、PDF 和清单，不是档案或备份数据。入档仍由容器既有报告管线负责。未配置或心跳过期时网页按钮禁用，原离线导入保留。

宿主机由 `shutong-prod` 使用已验证的独立 `production/bin/k12100-venv` 及生产账号 Playwright Chromium 缓存运行 `infra/shutong-k12100-report-runner.service`。单实例、无网络监听、固定无头模式，遇登录失效或验证码/频控停止，不自动重试真实采集。不得同时手工运行其他使用相同浏览器 Profile 的采集。服务安装与启动需独立运维授权；发布前若服务已存在，先停执行器并确认没有在途任务，发布成功后以生产检出中的服务文件更新并启动。回滚先停止执行器，原隔离导入功能可继续使用。禁止将机构凭据、Profile 或整个生产 Home 挂载到 API。详见 [核验清单](../quality/checklists/k12100-prod-report-sync.md)。

## ST-024-D4 迁移镜像权限门禁

私有构建目录保持 0700；安全解包后仅将内部 Git 源码目录设为 0755、普通文件按 Git 可执行位设为 0644/0755。Dockerfile 独立规范镜像内源码读/遍历权限，不开放组或其他用户写权限。构建默认非 root 用户须可解析迁移链；正式部署在 Web 切换与数据库迁移之前，使用不可变镜像 ID 和实际 Compose 非 root UID/GID，在无网络、只读、无生产挂载的容器内对照 Git 迁移文件 SHA256、完整单 head 图及 UID/GID。CI 在私有 umask 下导出并故意构造 0700 版本目录，验证双重防线，并使用 CI 专属 PostgreSQL 库执行非 root TCP 0022→0023 迁移及 head 幂等检查。不得以 root 隔离迁移代替生产等价非 root TCP 隔离迁移。


## ST-024-D5 知识体系发布状态门禁（候选）

正式发布入口与既有审核 CLI 共用官方原件 SHA256、候选契约及审核记录门禁；新正式快照持久化 `published`，已有 `draft` / `archived` 不得由 CLI 自动提升或强制刷新。学生端只选择 `published` 快照，无正式快照时保留既有未版本化回退（不宣称正式发布）。现网四科历史状态纠正需独立 Owner 授权、原审核/发布证据、官方原件核验及协调备份，只允许状态字段变化，不重跑审核 CLI、不刷新快照；本代码变更不自动改写历史记录。
