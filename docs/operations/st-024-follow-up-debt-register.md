# ST-024 后续技术债务登记表

**状态：** ST-024 交付范围已关闭；以下事项转入独立 GitHub Issues，不阻断其他功能开发。  
**更新日期：** 2026-12-03（保留 2026-11-30 原验收证据）

| 优先级 | 独立任务 | 当前证据边界 | Issue |
|---|---|---|---|
| P1 | 发布/备份执行器非交互运行、锁竞争和断点恢复加固 | D5d 曾出现暂停进程持锁；具体停止信号未确认 | [#43](https://github.com/xman900719/pageboy/issues/43) |
| P1 | release.git 最小权限 ACL/属主模型规范化 | 已做定向 ACL 修复；长期可重复配置仍待建设 | [#44](https://github.com/xman900719/pageboy/issues/44) |
| P1 | 跨主机恢复及完整 RPO/RTO 实测 | D6 是同机隔离恢复；`full_rto_verified=false` | [#45](https://github.com/xman900719/pageboy/issues/45) |
| P1 | API/Web 成对发布与回滚 | 当前发布通过；跨服务切换仍非原子 | [#49](https://github.com/xman900719/pageboy/issues/49) |
| P2 | 备份保留期维护与失败/超时告警投递 | Cron 成功备份通过；本阶段未执行 forget/prune，也未实测失败告警送达 | [#46](https://github.com/xman900719/pageboy/issues/46) |
| P2 | PostgreSQL Compose 卷项目名警告治理 | 部署日志提示既有 `infra_pgdata` 卷项目名不一致；本次未重建卷 | [#47](https://github.com/xman900719/pageboy/issues/47) |
| P2 | 历史工件来源及公开 Git 历史安全/版权审查 | 历史旧 API/完整 Web 来源仍有 UNVERIFIED；此前仅做有限检查 | [#48](https://github.com/xman900719/pageboy/issues/48) |

## 开发阻断范围

以下七项仍开放，原 P1/P2 不变。优先级与当前开发阻断是两个独立判断。

| Issue | 仅在相关变更或验收时处理 |
|---|---|
| #43 | 修改发布/备份执行器、锁或中断恢复；现场异常阻断本次发布，不阻断无关功能开发 |
| #44 | 修改 release.git 权限模型或实际发布身份访问失败 |
| #45 | 跨故障域恢复验收、完整 RPO/RTO 或 Gate D 达标声明 |
| #46 | 保留期维护、删除快照、失败/超时告警验收 |
| #47 | 修改 Compose 卷声明或 PostgreSQL 存储布局；身份不一致时停止相关生产操作 |
| #48 | 历史公开范围扩大、历史工件可信性或完整安全/版权审计；发现真实泄露须立即另行处置 |
| #49 | API/Web 联合切换与配对回滚改造或原子切换达标声明 |

## 执行边界

- 新功能开发可以继续；所有改动仍须经过受保护分支 PR、CI 和正常发布门禁。
- P1/P2 是建议优先级，不代表当前已发生生产故障。
- 每个 Issue 单独明确目标、验收标准和授权边界；不得把后续任务重新并入已关闭 ST-024。
- 未获明确授权前，不修改生产配置、生产 ACL、生产数据卷，不执行 R2 `forget/prune`，不做跨主机真实恢复，不重写公开 Git 历史。
- 完整 RPO/RTO、失败告警送达、历史来源/版权和 API/Web 原子切换均保持“待验证”，不得以本次 ST-024 PASS 推定完成。

## 关联文档

- [ST-024 最终验收报告](../quality/st-024-final-acceptance-2026-11-30.md)
- [ST-024 实施经验与教训](../quality/st-024-lessons-learned-2026-11-30.md)
- [备份策略](backup-policy.md)
- [隔离恢复操作手册](recovery-runbook.md)
