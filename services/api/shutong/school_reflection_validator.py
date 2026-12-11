"""学生校考失分复盘笔记结构化解析、防敷衍校验与 AI 审核。"""

from __future__ import annotations

import logging
import re
from typing import Any

from .school_paper_knowledge import _SUBJECT_CN
from . import school_paper_llm as llm
from .school_paper_llm import VisionParserUnavailableError, load_vision_config

logger = logging.getLogger(__name__)

_PERFUNCTORY_CLICHES: tuple[str, ...] = (
    "下次一定注意",
    "下次注意",
    "下次认真",
    "下次小心",
    "认真审题",
    "仔细审题",
    "多做练习",
    "多刷题",
    "多做题",
    "好好复习",
    "加强练习",
    "粗心大意",
    "太粗心",
    "粗心了",
    "粗心",
    "马虎大意",
    "马虎了",
    "马虎",
    "大意了",
    "大意",
    "不知道",
    "不会做",
    "不会",
    "不懂",
    "忘了",
    "忘记了",
    "没看清",
    "没看懂",
    "看错了",
    "算错了",
    "写错了",
    "做错了",
    "蒙错了",
    "乱写的",
    "随便",
    "哈哈",
    "呵呵",
    "测试",
    "略",
)


def format_structured_reflection_note(stuck_point: str, fix_strategy: str) -> str:
    """将双栏复盘编码为结构化文本存储于 SchoolExamItem.error_note。"""
    return f"【失分卡点】{stuck_point.strip()}\n【改进对策】{fix_strategy.strip()}"


def format_returned_reflection_note(reason: str, previous_note: str | None) -> str:
    """为退回重写的复盘添加退回标记，同时保留学生原有文本便于修改深化。"""
    cleaned_prev = re.sub(r"^【退回重写：[^\n】]*】\s*", "", str(previous_note or "").strip())
    header = f"【退回重写：{reason.strip()}】"
    return f"{header}\n{cleaned_prev}" if cleaned_prev else header


def parse_structured_reflection_note(
    error_note: str | None,
    error_category: str | None,
    *,
    is_lost: bool,
) -> dict[str, Any]:
    """无损解析结构化复盘备注与退回状态，兼容历史纯文本备注。"""
    if not is_lost:
        return {
            "reflection_status": "not_required",
            "stuck_point": "",
            "fix_strategy": "",
            "return_reason": None,
        }

    raw = str(error_note or "").strip()
    return_reason: str | None = None
    m_ret = re.match(r"^【退回重写：([^\n】]+)】\s*(.*)$", raw, flags=re.DOTALL)
    body = raw
    if m_ret:
        return_reason = m_ret.group(1).strip() or "请进一步完善复盘"
        body = m_ret.group(2).strip()

    stuck_point = ""
    fix_strategy = ""
    m_struct = re.search(r"【失分卡点】\s*(.*?)\s*【改进对策】\s*(.*)$", body, flags=re.DOTALL)
    if m_struct:
        stuck_point = m_struct.group(1).strip()
        fix_strategy = m_struct.group(2).strip()
    elif body:
        stuck_point = body

    if return_reason is not None:
        status = "needs_revision"
    elif error_category and (stuck_point or fix_strategy):
        status = "completed"
    else:
        status = "pending"

    return {
        "reflection_status": status,
        "stuck_point": stuck_point,
        "fix_strategy": fix_strategy,
        "return_reason": return_reason,
    }


_REFLECTION_STARTER_FRAGMENTS: tuple[str, ...] = (
    "条件我没用上，当时以为",
    "辅助线/解题切入点选错了，应该从",
    "圈出来，确认满足条件再往下算",
    "说明/单位/验根，导致扣分",
    "这一步卡住了，没想到要先",
    "当时心态有点急，跳过",
    "公式时忘记了前提条件",
    "做到这题时时间只剩",
    "答题格式不完整，少了",
    "移项/去括号时",
    "写完这一步后，我用",
    "混了，其实应该是",
    "条件我没用上",
    "的方法检查一遍",
    "这一步，我把",
    "的符号写反了",
    "这一步推导",
    "如果再看到",
    "来不及检查",
    "题目里的",
    "我就先",
    "直接写了",
    "这步漏写了",
    "看成了",
    "概念和",
    "算成了",
    "做到",
    "入手",
    "先把",
)


def _strip_starter_fragments(text: str) -> str:
    """剔除学生端句式起头固定模板外壳，确保仅点击起头不补全时无法过线。"""
    cleaned = text or ""
    for frag in sorted(_REFLECTION_STARTER_FRAGMENTS, key=len, reverse=True):
        cleaned = cleaned.replace(frag, "")
    return cleaned


def _extract_effective_chars(text: str) -> str:
    """仅保留中文字符与英文字母（剥离空白、标点、纯数字），用于真实语义长度统计。"""
    return "".join(re.findall(r"[\u4e00-\u9fffA-Za-z]", text or ""))


def _strip_perfunctory_cliches(text: str) -> str:
    """剔除句式起头外壳与敷衍套话词库，检验剩余实质内容长度。"""
    cleaned = _strip_starter_fragments(text)
    for phrase in sorted(_PERFUNCTORY_CLICHES, key=len, reverse=True):
        cleaned = cleaned.replace(phrase, "")
    return _extract_effective_chars(cleaned)


def validate_reflection_not_perfunctory(
    stuck_point: str,
    fix_strategy: str,
) -> str | None:
    """第二层本地反敷衍硬规则校验；不通过时返回书童追问口吻提示，通过返回 None。"""
    stuck = (stuck_point or "").strip()
    fix = (fix_strategy or "").strip()

    stuck_eff = _extract_effective_chars(_strip_starter_fragments(stuck))
    fix_eff = _extract_effective_chars(_strip_starter_fragments(fix))

    if len(stuck_eff) < 8:
        return "能再具体说说当时卡在哪一步、或者漏掉了哪个条件吗？（还需再补充几句具体细节）"
    if len(fix_eff) < 8:
        return "给下次的自己留一句具体的提醒吧：遇到这类题先做什么、或者用什么方法检查？"
    if len(stuck_eff) + len(fix_eff) < 20:
        return "还差一点点细节，再多写几句关键条件或检查动作，下次遇到就能稳稳拿分啦。"

    if stuck_eff.lower() == fix_eff.lower():
        return "“当时卡在哪”和“下次怎么提醒自己”别写一模一样的哦，分开说说原因和办法。"

    for label, raw, eff in (("这一步卡点", stuck, stuck_eff), ("给下次的提醒", fix, fix_eff)):
        if re.search(r"(.)\1{3,}", re.sub(r"\s+", "", raw)):
            return f"「{label}」好像出现了连续重复的字符，用自己的话再写清楚一点吧。"
        unique_chars = set(eff.lower())
        if len(unique_chars) < 5:
            return f"「{label}」用字太重复啦，试着写一句完整的话说明白。"
        max_freq = max(eff.lower().count(ch) for ch in unique_chars)
        if max_freq / len(eff) > 0.45:
            return f"「{label}」有不少重复字符，再补充一点真实的思考过程吧。"


    meaningful_stuck = _strip_perfunctory_cliches(stuck)
    meaningful_fix = _strip_perfunctory_cliches(fix)
    if len(meaningful_stuck) < 5:
        return "先别只怪“粗心/没看清”，试着写明是哪一个条件、符号或步骤出了偏差？"
    if len(meaningful_fix) < 5:
        return "“下次注意”容易忘，换成“如果看到…我就先…”的具体动作会更管用哦。"
    return None


def audit_reflection_with_deepseek(
    *,
    subject: str,
    topic: str,
    question_label: str,
    stem_excerpt: str | None,
    error_category: str,
    stuck_point: str,
    fix_strategy: str,
) -> tuple[bool, str | None, str]:
    """第三层 AI 语义把关：审阅学生复盘是否具体、有针对性；未配置或超时时优雅回退本地严规。"""
    cfg = load_vision_config(require_key=False)
    if cfg is None:
        return True, None, "local_rules"

    subject_cn = _SUBJECT_CN.get(subject, subject)
    stem_info = f"\n题目摘要：{stem_excerpt[:240]}" if stem_excerpt else ""
    prompt = (
        f"你是一位严格但友善的初中【{subject_cn}】老师，正在把关学生提交的校考错题复盘，防止敷衍了事。\n"
        f"题号：{question_label}｜考点：{topic}｜学生所选错因：{error_category}{stem_info}\n"
        f"学生填写的【失分卡点】：{stuck_point}\n"
        f"学生填写的【改进对策】：{fix_strategy}\n\n"
        "判断标准：只要学生具体提到了本题的某个条件、概念、步骤、公式、语法点、文本细节或可执行的检验动作，即可判为通过（passed=true）；"
        "只有当内容明显空洞敷衍（例如只堆砌套话、胡言乱语、与学科/做题完全无关、或完全没有可执行的改进方法）时，才判为不通过（passed=false）。\n"
        "只输出严格 JSON 对象：{\"passed\": true/false, \"coach_feedback\": \"若不通过，用35字以内温和追问1个具体问题引导补充；若通过留空字符串\"}。"
    )
    try:
        data = llm._post_deepseek_json(
            cfg,
            model=cfg.text_model,
            messages=[
                {"role": "system", "content": "你是初中学习复盘质检老师，只输出严格 JSON 对象。"},
                {"role": "user", "content": prompt},
            ],
            max_tokens=300,
        )
        passed = bool(data.get("passed", True))
        feedback = str(data.get("coach_feedback") or "").strip()[:180] or None
        if not passed and not feedback:
            feedback = "请再补充一句：本题具体卡在哪一个条件或步骤，下次用什么办法检查避免？"
        return passed, feedback, cfg.text_model
    except VisionParserUnavailableError:
        return True, None, "local_rules_fallback"
