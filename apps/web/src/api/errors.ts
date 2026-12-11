export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string) {
    super(code)
  }
}

const API_CODE_TEXT: Record<string, string> = {
  P2_STALE_REVISION: '会话已被另一页面更新，请重新读取进度。',
  P2_CONCURRENT_WRITE: '另一页面正在保存同一会话，请重新读取进度后继续。',
  P2_EXPLICIT_RESUME_REQUIRED: '本轮已暂停，请主动继续作答后再保存。',
  P2_SESSION_SEALED: '本轮已经封卷，不能修改冻结作答。',
  P2_CONFIRMED_LOST_SCHOOL_ITEM_REQUIRED: '请先选择已确认的数学原校考失分问题。',
  P2_CONFIRMED_SOURCE_STEM_REQUIRED: '请先在校考管理中确认原题题干，再开始纠错。',
  P2_PREDECESSOR_REQUIRED: '请先完成并封卷前一阶段训练。',
  P2_QUESTIONS_REQUIRED: '请选择本阶段题目。',
  P2_QUESTION_NOT_ELIGIBLE: '所选题目当前不可用于本阶段，请刷新题池。',
  P2_RESERVED_QUESTION_ALREADY_EXPOSED: '检验保留题已曝光，不能作为未见题使用。',
  P2_EXPOSURE_CONFLICT: '所选检验题正在被另一会话使用，请重新选择未曝光题。',
  P2_BUDGET_MUST_TOTAL_1800_SECONDS: '限时检验题目预算必须合计1800秒。',
  P2_ANSWER_REQUIRED: '请先完成作答并保存。',
  P2_SOURCE_CORRECTION_REQUIRED: '请填写原校考题修正作答、错误原因及修正说明。',
  P2_ERROR_REASON_REQUIRED: '请填写错误原因及修正说明。',
  P2_FOUR_STEPS_REQUIRED: '请完成知识检索、匹配及理由、材料运用、规范答题四个环节。',
  P2_ANSWERS_LOCKED_UNTIL_SEALED: '本轮尚未封卷，暂不开放参考答案、采分要求和辅导。',
  P2_ALL_VALID_STEPS_REQUIRED: '请对全部采分点逐项填写自检分数。',
  P2_STEP_SCORE_OUT_OF_RANGE: '自检分数超出采分点允许范围。',
  P2_UNANSWERED_MUST_SCORE_ZERO: '未保存有效作答的题目必须记零分。',
  P2_RUBRIC_VERSION_MISMATCH: '评分依据版本不一致，请重新读取已冻结的会话。',
  P2_VALID_RUBRIC_REQUIRED: '缺少有效采分依据，暂不能完成自检。',

  GOAL_REQUIRED: '需要先设定目标，才能生成学习计划。',
  NO_ELIGIBLE_QUESTION: '暂无可取的题目。',
  SELF_ASSESSMENT_ALREADY_RECORDED: '自评已记录过，不能重复提交。',
  EXPOSURE_ALREADY_SUBMITTED: '这道题已经提交过作答。',
  IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_PAYLOAD: '提交冲突，请重试。',
  REFERENCE_NOT_APPLICABLE: '该题型没有参考答案。',

  UPLOAD_HASH_MISMATCH: '附件校验失败：上传内容的哈希与预期不一致，请重新上传。',
  UNSUPPORTED_FILE_TYPE: '不支持的附件类型：仅接受 PDF / DOCX / PNG / JPG / MP3 / M4A。',
  INVALID_DOCX: 'Word 文档（.docx）损坏或缺少有效正文结构，请检查文件后重新上传。',
  INVALID_FILE_SIZE: '附件大小不符合要求（上限 25 MiB）。',
  ATTACHMENT_STORAGE_UNAVAILABLE: '附件存储暂不可用，请稍后重试。',
  IMPORT_ALREADY_CONFIRMED: '该附件已确认导入过，不能再次解析或导入。',
  IMPORT_SOURCE_MISMATCH: '附件与题目来源不匹配，请检查录入内容。',
  IMPORT_NOT_READY_OR_ALREADY_CONFIRMED: '该附件尚未解析（或已确认导入），不能确认导入。',
  MEDIA_ATTACHMENT_INVALID: '媒体附件无效：须与题目同属一个来源且已上传。',
  IMPORT_TRANSACTION_FAILED: '导入保存失败，请重试。',
  IMPORTED_QUESTION_CONFIRMATION_REQUIRED: '导入的题目缺少确认记录，请先在附件区完成逐题确认导入。',
  QUESTION_NOT_APPROVED_FOR_PRIVATE_PUBLICATION: '来源尚未通过人工审核（或版权状态未核实）：请先完成来源人工审核，再发布题目。',
  KNOWLEDGE_NODE_NOT_FOUND: '未找到对应的已发布知识点节点。',
  FULL_SCORE_ITEM_HAS_NO_ERROR_CATEGORY: '满分小题无需标注错因分类。',
  SCHOOL_ITEM_LABEL_CONFLICT: '该场考试已存在相同题号，请勿重复录入。',
  SCHOOL_EXAM_ALREADY_CONFIRMED: '该场校考总分已完成人工核对，不能重复确认。',
  SCHOOL_EXAM_IMMUTABLE: '该场校考总分已核对锁定，不可直接修改原总分。',
  ATTEMPT_NOT_WRONG: '该条作答未失分，无需进入错因诊断。',
  DIAGNOSIS_NOT_FOUND: '尚未生成 AI 错因分析，请先点击分析按钮。',
  INVALID_SOLUTION_OPTION: '选定的解决方案编号不在本次诊断方案内。',
  SCHOOL_ITEM_ALREADY_CONFIRMED: '该小题已完成人工确认，不可重复确认。',
  SCHOOL_ITEM_IMMUTABLE: '该小题已人工确认并锁定，不可丢弃或修改已锁得分。',
  SCHOOL_ITEM_DUPLICATE_CONFIRM: '批量确认中包含重复小题编号，请刷新后重试。',
  VISION_PARSER_NOT_CONFIGURED: '服务端未配置智能识图服务密钥，请检查环境配置后重试。',
  VISION_PARSER_TIMEOUT: '智能多模态解析超时（已识别部分已保存，可再次点击继续识别剩余题目）。',
  VISION_PARSER_UNAVAILABLE: '暂时无法连接智能多模态服务（网络中断或服务不可达），请稍后重试。',
  VISION_PARSER_TRUNCATED: 'AI 模型思考/输出长度达到上限被提前截断，未能返回完整 JSON（已自动保留已完成题目，可再次点击继续）。',
  VISION_PARSER_INVALID_JSON: 'AI 模型返回的内容不是有效 JSON 结构（可能返回了纯文本说明或格式异常），无法自动转入草稿。',
  COACH_NOT_CONFIGURED: '我的书童暂时休息中（未配置 AI 密钥），可以直接切回三步卡片完成复盘。',
  COACH_TURN_LIMIT_REACHED: '这道题已经聊得很充分啦，点下方按钮把刚才的想法整理成提醒卡吧。',
  COACH_DIALOGUE_TOO_SHORT: '先和书童多聊一两句，说出自己的真实思路后再整理提醒卡哦。',
  NO_EMBEDDED_TEXT_FOR_SKELETON: '所选附件不含可机读文字层（属纯扫描件），无法本地提取骨架；请改用智能多模态模式。',
  UNSUPPORTED_ATTACHMENT_FOR_PARSING: '所选附件格式不支持自动提取（支持文档或图片格式）。',
  ATTACHMENT_NOT_FOUND: '未找到选中的附件，请刷新列表后重试。',
  K12100_REFLECTION_IDENTITY_REQUIRED: '请先核对考试档案及平台考试身份。',
  K12100_REFLECTION_NO_VERIFIED_MATCH: '没有身份及得分均一致的题目，请核对来源。',
  K12100_REFLECTION_SYNC_FAILED: '复盘同步未完成，请检查同步状态。',
  K12100_LOCAL_RUNNER_UNAVAILABLE: '当前后端处于容器隔离或未部署宿主机浏览器，请上传宿主机导出的脱敏采集数据包，或在宿主机终端直连补全。',
  K12100_CREDENTIALS_NOT_CONFIGURED: '宿主机尚未配置校考平台账号与私密目录权限，请先在宿主机完成凭据初始化，或直接导入脱敏采集包。',
  K12100_SYNC_ALREADY_RUNNING: '已有全科校考同步任务正在运行中，请等待当前任务完成，避免触发平台限流。',
  K12100_SYNC_JOB_NOT_FOUND: '未找到对应的同步任务记录（服务可能已重启），请重新查看状态或再次启动。',
  K12100_BUNDLE_TOO_LARGE: '上传的采集包体积超过 15 兆字节上限，请减少单次采集场次或剔除大图后重试。',
  K12100_NO_EXAMS: '平台未列出可采集考试，可能关键词不匹配、页面无考试或账号无可见成绩；未写入任何数据。',
  K12100_NO_SUBJECTS: '已找到考试但没有取得任何科目数据；未写入任何数据，请检查平台页面或改用手动采集包。',
  K12100_INVALID_BUNDLE: '采集数据包结构无效，请使用本地命令行采集脚本生成的最新脱敏文件。',
  K12100_UNSAFE_CARD_URL: '检测到不安全的答题卡图片链接（仅允许官方安全加密域名且拒绝内网地址），已安全拦截。',
  K12100_CARD_DOWNLOAD_FAILED: '答题卡图片下载失败（签名链接可能已过期），请重新采集含内嵌图片的数据包后导入。',
  K12100_REPORT_NOT_PDF: '从 k12100 下载的报告文件不是合法 PDF 或超出大小限制。',
  K12100_LOGIN_REQUIRED: 'k12100 会话已失效，请勾选可见浏览器窗口重新登录后再试。',
  K12100_CIRCUIT_BREAKER: '检测到验证码或频控响应，已立即熔断止损。',
  K12100_BROWSER_FAILED: '浏览器未能完成报告下载，请检查网络或改用本地报告导入。',
  SOURCE_NOT_CONFIGURED: '未配置真实授权学校试卷来源；本地扫描仍可用，系统不会伪造远程下载。',
  INBOX_PERMISSIONS_TOO_WIDE: '私有收件箱权限过宽，必须收紧为 0700 后才可扫描。',
  INBOX_SYMLINK_REJECTED: '私有收件箱本身是符号链接，已拒绝读取。',
  SOURCE_SYMLINK_REJECTED: '来源目录是符号链接，已拒绝读取。',
  SCHOOL_EXAM_MATCH_REQUIRED: '该试卷尚未完成唯一匹配或人工确认，不能导入考试档案。',
  SCHOOL_EXAM_SUBJECT_MISMATCH: '候选考试的学科与卷头不一致，不能人工绑定。',
  HUMAN_CONFIRMATION_REQUIRED: '该操作必须由人工显式确认。',
  PAPER_ALREADY_IMPORTED: '该试卷已入档，不能重新匹配或忽略。',
  PAPER_FILE_MISSING: '私有原件不存在，请重新扫描原文件。',
  PAPER_HASH_MISMATCH: '私有原件哈希与登记不一致，已拒绝继续处理。',
  RANK_OWNERSHIP_UNVERIFIED: '该排名未通过本人归属校验，不能确认或入档。',
  AWAITING_EXAM_DATE: '平台未提供可验证考试日期，已停止自动建档，不能用当前日期替代。',
}

export interface ErrorDisplay {
  message: string
  diagnostic: string | null
}


export function describeErrorDetail(error: unknown): ErrorDisplay {
  if (error instanceof ApiError) {
    if (error.status === 401) {
      return { message: '访问令牌无效或已过期，请重新输入。', diagnostic: `HTTP ${error.status} · ${error.code}` }
    }
    if (error.status === 403) {
      return { message: '凭据权限不足或使用了错误的角色凭据（如学生凭据访问管理端）。', diagnostic: `HTTP ${error.status} · ${error.code}` }
    }
    const httpMatch = /^VISION_PARSER_HTTP_(\d+)$/.exec(error.code)
    if (httpMatch) {
      return {
        message: `上游 AI 视觉接口返回异常（状态码 ${httpMatch[1]}），请检查模型配置或稍后重试。`,
        diagnostic: `HTTP ${error.status} · ${error.code}`,
      }
    }
    if (error.code.startsWith('COACH_UNAVAILABLE:')) {
      const detail = error.code.replace(/^COACH_UNAVAILABLE:\s*/i, '').trim()
      const hasChinese = /[\u4e00-\u9fa5]/.test(detail)
      return {
        message: hasChinese ? detail : '我的书童暂时连不上，可以先切回三步卡片完成复盘。',
        diagnostic: `HTTP ${error.status} · ${error.code}`,
      }
    }
    const mapped = API_CODE_TEXT[error.code]
    if (mapped) {
      return { message: mapped, diagnostic: `HTTP ${error.status} · ${error.code}` }
    }

    if (/[\u4e00-\u9fa5]/.test(error.code) && !/^[A-Z0-9_]+$/.test(error.code)) {
      return { message: error.code, diagnostic: `HTTP ${error.status}` }
    }
    const fallback = error.status >= 500
      ? '服务暂时不可用，请稍后重试。'
      : '当前操作未能完成，请核对信息或稍后重试。'
    return { message: fallback, diagnostic: `HTTP ${error.status} · ${error.code}` }
  }
  if (error instanceof TypeError) {
    return { message: '无法连接服务器，请检查网络连接后重试。', diagnostic: error.message || 'TypeError' }
  }
  return { message: '操作未能完成，请稍后重试。', diagnostic: String(error) }
}

export function describeError(error: unknown, options?: { includeDiagnostic?: boolean }): string {
  const { message, diagnostic } = describeErrorDetail(error)
  if (options?.includeDiagnostic && diagnostic) {
    return `${message}（诊断：${diagnostic}）`
  }
  return message
}
