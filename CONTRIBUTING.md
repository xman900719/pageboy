# 贡献约定

个人开发环境可直接使用 feature 分支。提交前运行 README 所列检查；PR 摘要包含修改理由、相关验收 ID、迁移与回滚说明。不要上传私有试卷或学生数据。产品事实只维护于 `docs/` 和 `contracts/`，历史 `reference/legacy/` 不作为当前实现要求。AI 代理还必须遵守 `AGENTS.md`。

## 文档与图表维护

项目采用 Docs-as-Code 静态矢量图预编译方案。**后续新增或修改 Mermaid 图表时，仅需在 `docs/assets/diagrams/*.mmd` 中调整源文件，执行 `make docs` 即可全自动同步重绘 SVG**。文档中统一采用 `![图表说明](../assets/diagrams/*.svg)` 直接引用生成的静态矢量图，并在可折叠块（`<details>`）中保留原始 Mermaid 源码。

## 文件与目录命名规范

新增或调整工程文件时，文件名应体现明确、稳定的业务职责或技术用途，遵循所属语言与工具惯例（Python 模块 `snake_case.py`、Python 测试 `test_<语义>.py`、Vue 组件 `PascalCase.vue`、TS 业务模块 `camelCase.ts`、E2E/验收 `kebab-case.spec.ts`、工程文档与新增 Shell 脚本 `kebab-case`、数据库迁移 `<序号>_<变更语义>.py`）。

禁止使用缺乏独立语义的临时阶段编号、任务编号或修订号（如 `p1_`、`p2_`、`ui01_`、`st019_`、`r2`）作为正式业务模块与测试文件命名依据。迁移序号、ADR 编号、真题年份、外部平台标识（如 `k12100`）、工具固定名称及已关闭任务的历史验收/审核归档不受此限。
