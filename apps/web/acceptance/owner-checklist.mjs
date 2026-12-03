// Convert the built-in JSON report into a proposal, never an Owner sign-off.
import fs from 'node:fs'
import path from 'node:path'
import { stripVTControlCharacters } from 'node:util'

export const plans = [{
  file: 'cases/school-exam.spec.ts',
  title: 'A01 校考：建档、上传、生成待核明细及未确认隔离',
  steps: [
    ['01 管理员登录并进入学校考试', '01-admin'],
    ['02 空档案不得跳过建档；录入虚构校考', '02-created'],
    ['03 上传合成 PDF 并推进至明细阶段', '03-uploaded'],
    ['04 生成待核明细并核对两道题', '04-pending'],
    ['05 未确认明细不得进入正式错误分析', '05-unconfirmed'],
  ],
  manual: ['页面布局、文字可读性及其他主观视觉表现（仅限本次操作范围）'],
}, {
  file: 'cases/k12100-report.spec.ts',
  title: 'A02 K12100：隔离状态、离线回退及 iPad 布局',
  steps: [
    ['01 管理员登录并创建隔离测试档案', '01-created'],
    ['02 进入报告同步并核验不可用门禁', '02-blocked'],
    ['03 刷新状态并检查离线回退入口', '03-offline'],
    ['04 横屏检查报告同步操作区', '04-landscape'],
  ],
  manual: ['竖横屏视觉及触控可用性（Owner 现场确认）'],
}, {
  file: 'cases/p1-growth.spec.ts',
  title: 'P1 五科目标保存与已核实教材标注（虚构测试标注，真实 API 隔离临时库）',
  steps: [
    ['01 登录并进入成长状态', 'p1-growth-open'],
    ['02 保存五科学习目标并核验 API', 'p1-goals-saved'],
    ['03 获取正式教材索引并打开已核实条目', 'p1-textbook-index-open'],
    ['04 保存道法个人标注', 'p1-annotation-saved'],
    ['05 核对九下尚未出版及更新入口禁用', 'p1-nine-lower-not-published'],
    ['06 切换科目后恢复个人标注并核对索引未被修改', 'p1-personal-annotation-restored'],
  ],
  manual: [
    '页面布局、文字可读性及触控可用性（Owner 现场确认；iPad 模拟不等于真实 iPad 硬件验收）',
  ],
}]

const options = {
  pass: '建议通过',
  fail: '未通过',
  halt: '中断核验，先修复',
  blocked: '前置阻塞未启动',
  review: '待人工确认',
}

function flatten(suites = []) {
  return suites.flatMap(s => [...(s.specs ?? []), ...flatten(s.suites)])
}

function artifact(root, result, name) {
  const matches = (result.attachments ?? []).filter(a => a.name === name)
  if (matches.length !== 1 || typeof matches[0].path !== 'string') return null
  try {
    const file = fs.realpathSync(path.resolve(root, matches[0].path))
    const rel = path.relative(root, file)
    if (!rel || rel.startsWith('..') || path.isAbsolute(rel) ||
        !fs.statSync(file).isFile() || fs.statSync(file).size === 0) return null
    return rel
  } catch { return null }
}

export function buildChecklist(root, meta, exit, report) {
  const selected = meta.args.filter(a => a.startsWith('cases/'))
  const expected = plans.filter(p => selected.length ? selected.includes(p.file) : p.file === 'cases/school-exam.spec.ts')
  const specs = flatten(report?.suites)
  const unknown = selected.some(file => !plans.some(p => p.file === file)) ||
    specs.some(s => !expected.some(p => p.title === s.title))
  // Playwright 1.64 dispatcher reports the maxFailures stop as an onError notification.
  // Only allow this exact notification for a failed run; other global errors still block.
  const errors = report?.errors ?? []
  const globalErrorsOK = errors.length === 0 || (
    exit.exit_code !== 0 && errors.length === 1 &&
    stripVTControlCharacters(errors[0].message ?? '') ===
      'Testing stopped early after 1 maximum allowed failures.' &&
    specs.some(s => s.tests?.some(t => t.results?.some(r => ['failed', 'timedOut'].includes(r.status))))
  )
  const valid = !unknown && expected.length > 0 && report &&
    report.config?.metadata?.source_git_sha === meta.source_git_sha &&
    !meta.snapshot_invalid &&
    report.config?.metadata?.source_snapshot_sha256 === meta.source_snapshot_sha256 &&
    (meta.mode !== 'candidate-snapshot' || /^[a-f0-9]{64}$/.test(meta.source_snapshot_sha256 ?? '')) &&
    report.config?.metadata?.environment === 'test' &&
    report.config?.metadata?.device === meta.device &&
    meta.environment === 'test' && globalErrorsOK &&
    !meta.negative_probe && !meta.args.includes('--ui') && !exit.signal
  const items = []
  for (const plan of expected) {
    const found = specs.filter(s => s.title === plan.title)
    const tests = found.length === 1 ? found[0].tests : []
    const results = tests?.length === 1 ? tests[0].results : []
    const result = results?.length === 1 ? results[0] : null
    const steps = result?.steps ?? []
    const trace = result && artifact(root, result, 'trace')
    const failed = steps.findIndex(s => s.error)
    const orderOK = steps.length <= plan.steps.length &&
      steps.every((s, i) => s.title === plan.steps[i][0])
    const coherent = result && (
      (result.status === 'passed' && exit.exit_code === 0 &&
        failed === -1 && steps.length === plan.steps.length) ||
      (['failed', 'timedOut'].includes(result.status) && exit.exit_code !== 0 &&
        failed >= 0 && failed === steps.length - 1)
    )
    let stopped = false
    for (const [i, [title, screenshot]] of plan.steps.entries()) {
      const image = result && (artifact(root, result, screenshot) ||
        (i === failed ? artifact(root, result, 'screenshot') : null))
      let suggested = 'blocked'
      let reason = '未取得可归属的执行证据或前置条件未通过'
      if (valid && trace && orderOK && coherent && !stopped) {
        if (i === failed) {
          suggested = 'halt'
          reason = result.status === 'timedOut'
            ? '此步骤已启动但超时；查看失败截图与轨迹，后续步骤阻塞'
            : '此步骤执行失败（可能是脚本、环境或业务问题）；查看报告与轨迹，后续步骤阻塞'
          stopped = true
        } else if (i < steps.length && !steps[i].error) {
          suggested = image ? 'pass' : 'review'
          reason = image ? '步骤成功、截图和轨迹齐全' : '步骤完成但截图缺失或无效'
        }
      }
      items.push({ case: plan.title, title, suggested, reason, screenshot: image || null, trace: trace || null })
    }
    for (const title of plan.manual) items.push({
      case: plan.title, title, suggested: 'review', reason: '需 Owner 结合现场观察判断',
      screenshot: null, trace: trace || null,
    })
  }
  if (!expected.length || unknown) items.push({
    case: '未登记用例', title: '验收清单覆盖不完整', suggested: 'blocked',
    reason: '须登记验收步骤及取证映射', screenshot: null, trace: null,
  })
  return {
    source_git_sha: meta.source_git_sha, ...(meta.source_snapshot_sha256 ? { source_snapshot_sha256: meta.source_snapshot_sha256 } : {}),
    device: meta.device, environment: meta.environment,
    mode: meta.args.includes('--headed') ? 'visible' : 'headless',
    owner_confirmed: false, items,
  }
}

function link(file, label) {
  return file ? '[' + label + '](' + file.split(path.sep).map(encodeURIComponent).join('/') + ')' : '无'
}

export function writeChecklist(root, meta, exit) {
  let report
  try { report = JSON.parse(fs.readFileSync(path.join(root, 'report.json'), 'utf8')) } catch {}
  const checklist = buildChecklist(root, meta, exit, report)
  const lines = [
    '# Owner 人工验收清单（脚本预设，尚未确认）', '',
    '版本：' + checklist.source_git_sha + '；设备：' + checklist.device +
      '；环境：' + checklist.environment + '；执行模式：' + checklist.mode, '',
    ...(checklist.source_snapshot_sha256 ? ['候选源码快照 SHA256：' + checklist.source_snapshot_sha256, ''] : []),
    '请结合现场监督及取证逐项复核，可修改预设选项（每项仅保留一个）。预设不构成人工签字。',
    '无界面运行仅供自检，不得作为 Owner 全程监督证明。',
    '脚本退出码：' + exit.exit_code + '；[完整 Playwright 报告](html/index.html)', '',
  ]
  for (const item of checklist.items) {
    lines.push('## ' + item.title, '', item.reason,
      '截图：' + link(item.screenshot, '查看截图') + '；轨迹：' + link(item.trace, '下载轨迹'), '')
    for (const [key, label] of Object.entries(options)) {
      lines.push('- [' + (item.suggested === key ? 'x' : ' ') + '] ' + label)
    }
    lines.push('- [ ] Owner 已复核本项', '')
  }
  lines.push('## Owner 最终判定（仅由 Owner 填写）', '',
    '- [ ] 通过', '- [ ] 未通过', '- [ ] 暂时中断核验，先修复 Bug', '- [ ] 前置阻塞未启动', '',
    'Owner 确认及日期：', '', '备注：', '')
  fs.writeFileSync(path.join(root, 'owner-checklist.json'), JSON.stringify(checklist, null, 2) + '\n')
  fs.writeFileSync(path.join(root, 'owner-checklist.md'), lines.join('\n'))
  return checklist
}
