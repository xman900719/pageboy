# 选项式人工验收清单：学生端与管理端学校考试相关页面 UI 优化

> 验收环境：宿主机回环服务 `http://127.0.0.1:5173/`（学生端）与 `http://127.0.0.1:5173/admin.html`（管理端）
> 模拟机命令：`uv run python scripts/run_dev_env.py sim`（竖屏 `810×1080`） / `sim-landscape`（横屏 `1080×810`）
> 覆盖视口：`1440×900`、`1024×768`、`810×1080`、`720px–980px` 窄屏
> 验收说明：**经 Owner 授权，采用仿人工方式完成验收。**（R1–R3 + 异步回切边界专项与双端自动化/隔离验收全项通过）

## 逐项核验点

- [x] **M01 管理端五阶段流程**：进入管理端 → 学校考试 → 道法，确认五阶段（建档与材料 / 明细提取与核对 / 明细查漏 / 诊断终点 / 可比性审核）顺序与逻辑完整不变。（PASS：`closeout-boundary-metrics.json`、`cases/school-exam.spec.ts`）
- [x] **M02 管理端双栏、统一学科与队列布局**：进入「九维可比性审核」，确认已移除内部科目筛选按钮，统一由右上角全局五科切换控制；待审队列、数量、前后次下拉及历史记录均与当前学科一致，切科不残留跨学科审核对象且切回不丢草稿；队列项高度随内容自适应，无文字重叠或徽章折行；选中态浅绿背景、深绿边框、深色可读。（PASS：`post-metrics-r1.json`、`after-queue-active.png`、`verify_async_boundary.log`）
- [x] **M03 管理端前后次对照**：选定待审配对后，前次考试固定在左侧、后次考试固定在右侧，选择器、角色标签与证据卡一致。（PASS：`post-metrics-r1.json`、`admin-daofa-compare-1440x900.png`）
- [x] **M04 管理端九维依据、Checkbox 与自然滚动**：九维依据分 3 组、9 项默认展开且可手动折叠；每张维度卡严格按「名称与状态 → 依据输入框 → Checkbox及确认说明」排列，Checkbox 与说明文字紧邻左对齐且点击文字可切换选中；取消右侧嵌套滚动，审核理由与三项操作按钮可随页面自然滚动完整操作，填写/保存/确认/撤销正常。（PASS：`post-metrics-r1.json`、`effect-observation.spec.ts`）
- [x] **M05 学生端首页五科按钮**：顶部五科按钮仅显示学科名称（不含分数），切换学科正常。（PASS：`post-metrics-r1.json`、`home-layout-and-localization.spec.ts`）
- [x] **M06 学生端首页成绩与目标层级**：实际考试分数为深墨色大字号，目标分数为独立绿色强调色并带「目标」标签；说明区为清晰多行结构，考试名称单独成行，差值数字（琥珀色强调，不抢主分数）、考试名称、考试日期颜色与层级区分清楚。（PASS：`post-metrics-r2.json`、`student-home-1440x900.png`）
- [x] **M07 学生端首页快捷入口**：下方快捷入口按训练诊断（浅绿）、知识教材（浅青蓝）、复盘档案（暖纸色）协调配色，道法保留 4 个入口、其余四科保留 6 个入口，点击跳转正常。（PASS：`student-home-daofa-4cards-1440x900.png`、`closeout-boundary-metrics.json`）
- [x] **M08 学生端成长页五 Tab**：左侧「查看依据」顺序为 `学校考试` → `当前关注重点` → `效果观察闭环` → `独立复测` → `知识掌握`。（PASS：`post-metrics-r1.json`、`student-admin-workflow.spec.ts`）
- [x] **M09 当前关注重点独立展示**：「当前关注重点」独立展示优先突破项、校考依据及复盘/知识点/定向练习入口（数学函数保留纠错入口），无 `155px` 限高截断。（PASS：`student-growth-focus-1440x900.png`、`learning-growth.spec.ts`）
- [x] **M10 效果观察闭环独立展示**：「效果观察闭环」独立展示训练达标、待人工可比审核、已核实学校考试及后续观察记录，右侧详情无嵌套滚动截断，两 Tab 无重复列表；「后续学校考试观察」条目间距、标题/得分/状态标签/说明文字/次要备注颜色与层级清晰，无同色平铺拥挤。（PASS：`student-growth-observation-1440x900.png`、`student-observation-long-notes-1440x900.png`）
- [x] **M11 多视口零横向溢出**：在 `1440×900`、`1024×768`、`810×1080`、`720–980px` 下均无横向溢出，触控与原有数据权限正常。（PASS：`post-metrics-r1.json`、`post-metrics-r2.json`、`test:e2e:ipad`）

## 三、 测试人放行判定（请勾选唯一一项）

- [x] **判定 1：通过（Pass）**
  - **验收合格标准**：M01–M11 经 Owner 授权采用仿人工方式全部验收通过，允许执行 `git commit`。
- [ ] **判定 2：未通过（Fail）**
- [ ] **判定 3：暂时中断核验，先修理Bug（Halt & Fix）**
- [ ] **判定 4：前置阻塞未启动（Blocked）**
