"""P3 效果观察闭环纯函数状态机与时序计算（零 DB / HTTP / AI 依赖）。"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Literal
from zoneinfo import ZoneInfo

BEIJING_TZ = ZoneInfo("Asia/Shanghai")

TrainingStatus = Literal[
    "not_started",
    "in_progress",
    "self_check_pending",
    "needs_remediation",
    "passed",
    "completed",
    "assessment_unavailable",
    "data_integrity_issue",
    "not_applicable",
]

ComparisonStatus = Literal[
    "awaiting_comparison_review",
    "verified_comparable",
    "reviewed_incomparable",
    "source_unavailable",
]

TimingRelation = Literal[
    "in_window",
    "in_progress_during_window",
    "not_confirmed_in_window",
    "after_later_exam",
    "no_training",
]

TRAINING_STATUSES: tuple[TrainingStatus, ...] = (
    "not_started",
    "in_progress",
    "self_check_pending",
    "needs_remediation",
    "passed",
    "completed",
    "assessment_unavailable",
    "data_integrity_issue",
    "not_applicable",
)

COMPARISON_STATUSES: tuple[ComparisonStatus, ...] = (
    "awaiting_comparison_review",
    "verified_comparable",
    "reviewed_incomparable",
    "source_unavailable",
)

MODEL_VERSION = "p3-observation-v1.1"
OBSERVATION_DISCLAIMER = "仅呈现真实校考、独立复测与训练过程的客观记录；不构成因果归因，不预测后续考试分数。"
COMPARABLE_DISCLAIMER = "仅描述人工核实可比的两次真实校考得分变化，不代表训练直接导致分数变化。"


@dataclass(frozen=True)
class SelfCheckSummaryDTO:
    """P3 观察接口允许返回的自检白名单摘要（共 6 字段，不含 Rubric/缺失步骤原文）。"""

    scoring_origin: str
    complete: bool
    passed: bool | None
    earned: str | None
    max_points: str | None
    missing_step_count: int


@dataclass(frozen=True)
class TrainingSessionDTO:
    """API 层脱敏后的 P2 训练会话事实。"""

    session_id: str
    specialty: str
    stage: str
    status: str
    p2_predecessor_id: str | None
    source_item_id: str | None
    goal_id: str | None
    goal_valid_for_subject: bool
    created_at: datetime | None
    completed_at: datetime | None
    used_ms: int = 0
    assessment_integrity: Literal["ok", "unavailable"] | None = None
    self_check_summary: SelfCheckSummaryDTO | None = None
    self_check_completed_at: datetime | None = None
    ethics_four_steps_complete: bool = False
    textbook_locations: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class SchoolLostItemDTO:
    """已确认校考失分锚点（不含私人复盘备注与未确认题干）。"""

    item_id: str
    exam_id: str
    exam_title: str
    exam_date: date
    subject: str
    question_label: str
    knowledge_code: str
    knowledge_name: str
    earned_points: float
    max_points: float
    scoring_origin: str
    reflection_status: Literal["pending", "needs_revision", "completed"]


@dataclass(frozen=True)
class SchoolItemFactDTO:
    """已确认校考条目事实（用于配对后续校考）。"""

    item_id: str
    exam_id: str
    exam_title: str
    exam_date: date
    subject: str
    question_label: str
    knowledge_code: str
    knowledge_name: str
    earned_points: float
    max_points: float
    scoring_origin: str


@dataclass(frozen=True)
class ComparisonAuditDTO:
    """由 API 层经 _comparison_record 与 _facts(..., strict=False) 探测产出的审核事实。"""

    review_id: str
    previous_item_id: str
    later_item_id: str
    verdict: Literal["comparable", "cannot_compare", "evidence_insufficient"]
    reason: str
    reviewed_by: str
    reviewed_at: str
    source_valid: bool
    source_facts_available: bool
    verified_progress_valid: bool = False
    goal_id: str | None = None
    change: Literal["improved", "unchanged", "declined"] | None = None
    basis_summary: dict[str, dict[str, Any]] = field(default_factory=dict)


def to_beijing_date(dt: datetime | None) -> date | None:
    """将数据库 UTC 时间（含 SQLite naive datetime）统一转换为北京时间日期。"""
    if dt is None:
        return None
    aware = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return aware.astimezone(BEIJING_TZ).date()


def to_utc_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    aware = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return aware.isoformat()


def _linearize_math_chains(sessions: list[TrainingSessionDTO]) -> list[list[TrainingSessionDTO]]:
    """沿 p2_predecessor_id 将数学三阶段会话线性化为有向无环森林中的根到叶路径。"""
    if not sessions:
        return []
    by_id = {s.session_id: s for s in sessions}
    children: dict[str, list[TrainingSessionDTO]] = defaultdict(list)
    roots: list[TrainingSessionDTO] = []

    for s in sorted(sessions, key=lambda x: ((x.created_at or datetime.min.replace(tzinfo=timezone.utc)), x.session_id)):
        pred_id = s.p2_predecessor_id
        if pred_id and pred_id in by_id and pred_id != s.session_id:
            children[pred_id].append(s)
        else:
            roots.append(s)

    chains: list[list[TrainingSessionDTO]] = []
    visited_in_any_path: set[str] = set()

    def dfs(node: TrainingSessionDTO, path: list[TrainingSessionDTO], path_ids: set[str]) -> None:
        visited_in_any_path.add(node.session_id)
        next_nodes = [c for c in children.get(node.session_id, ()) if c.session_id not in path_ids]
        if not next_nodes:
            chains.append(path)
            return
        for nxt in next_nodes:
            dfs(nxt, [*path, nxt], path_ids | {nxt.session_id})

    for root in roots:
        dfs(root, [root], {root.session_id})

    # 若存在孤立环导致部分节点未被任何根触及，按独立单节点路径 fail-closed 兜底
    for s in sorted(sessions, key=lambda x: ((x.created_at or datetime.min.replace(tzinfo=timezone.utc)), x.session_id)):
        if s.session_id not in visited_in_any_path:
            chains.append([s])

    return chains


def _math_chain_status(leaf: TrainingSessionDTO) -> tuple[TrainingStatus, SelfCheckSummaryDTO | None]:
    if leaf.stage != "timed" or leaf.status != "sealed":
        return "in_progress", None
    if leaf.assessment_integrity != "ok" or leaf.self_check_summary is None:
        return "assessment_unavailable", None
    summary = leaf.self_check_summary
    if not summary.complete:
        return "self_check_pending", summary
    if summary.passed is True:
        return "passed", summary
    return "needs_remediation", summary


def _ethics_session_status(session: TrainingSessionDTO) -> TrainingStatus:
    if session.status != "sealed":
        return "in_progress"
    return "completed" if session.ethics_four_steps_complete else "data_integrity_issue"


def _build_chain_dict(
    chain_id: str,
    specialty: str,
    stages_dtos: list[TrainingSessionDTO],
    status: TrainingStatus,
    summary: SelfCheckSummaryDTO | None,
    sealed_completed: bool,
) -> dict[str, Any]:
    earliest = min(
        (s.created_at for s in stages_dtos if s.created_at is not None),
        default=None,
    )
    leaf = stages_dtos[-1]
    completed_at = leaf.completed_at if sealed_completed else None
    start_bj = to_beijing_date(earliest)
    end_bj = to_beijing_date(completed_at) if sealed_completed else None
    sc_completed_at = leaf.self_check_completed_at if (sealed_completed and summary and summary.complete) else None
    sc_bj = to_beijing_date(sc_completed_at) if sc_completed_at else None

    goal_id: str | None = None
    goal_valid = False
    for s in reversed(stages_dtos):
        if s.goal_id:
            goal_id = s.goal_id
            goal_valid = s.goal_valid_for_subject
            break

    stages_payload = [
        {
            "session_id": s.session_id,
            "stage": s.stage,
            "status": s.status,
            "used_ms": s.used_ms,
            "started_at": to_utc_iso(s.created_at),
            "completed_at": to_utc_iso(s.completed_at) if s.status == "sealed" else None,
            "textbook_locations": list(s.textbook_locations) if s.specialty == "ethics_open_book" else [],
        }
        for s in stages_dtos
    ]

    summary_payload = (
        {
            "scoring_origin": summary.scoring_origin,
            "complete": summary.complete,
            "passed": summary.passed,
            "earned": summary.earned,
            "max_points": summary.max_points,
            "missing_step_count": summary.missing_step_count,
        }
        if summary is not None
        else None
    )

    return {
        "chain_id": chain_id,
        "specialty": specialty,
        "training_status": status,
        "goal_id": goal_id,
        "goal_valid_for_subject": goal_valid,
        "sealed_completed": sealed_completed,
        "started_at": to_utc_iso(earliest),
        "completed_at": to_utc_iso(completed_at),
        "start_date_beijing": start_bj.isoformat() if start_bj else None,
        "end_date_beijing": end_bj.isoformat() if end_bj else None,
        "self_check_completed_at": to_utc_iso(sc_completed_at),
        "self_check_date_beijing": sc_bj.isoformat() if sc_bj else None,
        "stages": stages_payload,
        "self_check_summary": summary_payload,
    }


def build_training_chains(subject: str, sessions: list[TrainingSessionDTO]) -> list[dict[str, Any]]:
    """按学科规则构造锚点下的全部训练链。"""
    if subject == "math":
        math_sessions = [s for s in sessions if s.specialty == "math_function"]
        chains: list[dict[str, Any]] = []
        for path in _linearize_math_chains(math_sessions):
            leaf = path[-1]
            status, summary = _math_chain_status(leaf)
            sealed_completed = leaf.stage == "timed" and leaf.status == "sealed"
            chains.append(_build_chain_dict(leaf.session_id, "math_function", path, status, summary, sealed_completed))
        chains.sort(key=lambda c: (c["started_at"] or "", c["chain_id"]))
        return chains

    if subject == "ethics":
        ethics_sessions = [s for s in sessions if s.specialty == "ethics_open_book"]
        chains = []
        for s in sorted(ethics_sessions, key=lambda x: ((x.created_at or datetime.min.replace(tzinfo=timezone.utc)), x.session_id)):
            status = _ethics_session_status(s)
            sealed_completed = s.status == "sealed"
            chains.append(_build_chain_dict(s.session_id, "ethics_open_book", [s], status, None, sealed_completed))
        return chains

    return []


def compute_chain_timing(chain: dict[str, Any], prev_date: date, later_date: date) -> TimingRelation:
    """计算单条训练链相对于某次前后校考配对的北京时间时序关系。"""
    start_str = chain.get("start_date_beijing")
    end_str = chain.get("end_date_beijing")
    start_d = date.fromisoformat(start_str) if start_str else None
    end_d = date.fromisoformat(end_str) if end_str else None
    sealed_completed = bool(chain.get("sealed_completed"))

    if sealed_completed:
        if start_d is None or end_d is None or end_d < start_d:
            return "not_confirmed_in_window"
        effective_end_d = end_d
        summary = chain.get("self_check_summary")
        if chain.get("specialty") == "math_function" and isinstance(summary, dict) and summary.get("complete"):
            sc_str = chain.get("self_check_date_beijing")
            sc_d = date.fromisoformat(sc_str) if sc_str else None
            if sc_d is None or sc_d < start_d:
                return "not_confirmed_in_window"
            effective_end_d = max(end_d, sc_d)
        if prev_date < start_d and effective_end_d < later_date:
            return "in_window"
        if start_d > later_date:
            return "after_later_exam"
        return "not_confirmed_in_window"

    if start_d is None:
        return "not_confirmed_in_window"
    if start_d > later_date:
        return "after_later_exam"
    if prev_date < start_d < later_date:
        return "in_progress_during_window"
    return "not_confirmed_in_window"


def summarize_pair_timing(chain_relations: list[TimingRelation]) -> TimingRelation:
    """汇总多条训练链对同一校考配对的时序关系。"""
    if not chain_relations:
        return "no_training"
    if all(rel == "after_later_exam" for rel in chain_relations):
        return "after_later_exam"
    for priority in ("in_window", "in_progress_during_window", "not_confirmed_in_window"):
        if priority in chain_relations:
            return priority
    return "not_confirmed_in_window"


def derive_suggested_goal_id(chains: list[dict[str, Any]], chain_timings: list[dict[str, Any]]) -> str | None:
    """仅从判定为 in_window 的训练链收集有效非空 goal_id；去重后恰有 1 个才返回。"""
    in_window_ids = {ct["chain_id"] for ct in chain_timings if ct["timing_relation"] == "in_window"}
    goal_ids = {
        c["goal_id"]
        for c in chains
        if c["chain_id"] in in_window_ids and c.get("goal_id") and c.get("goal_valid_for_subject")
    }
    if len(goal_ids) == 1:
        return next(iter(goal_ids))
    return None


def evaluate_comparison_status(
    latest_audit: ComparisonAuditDTO | None,
) -> tuple[ComparisonStatus, str | None, str | None]:
    """计算维度 B 后续校考审核状态 -> (comparison_status, stale_review_id, queue_reason)。"""
    if latest_audit is None:
        return "awaiting_comparison_review", None, "new_pair"
    if not latest_audit.source_facts_available:
        return "source_unavailable", latest_audit.review_id, None
    if not latest_audit.source_valid or (latest_audit.verdict == "comparable" and not latest_audit.verified_progress_valid):
        return "awaiting_comparison_review", latest_audit.review_id, "stale_source_snapshot"
    if latest_audit.verdict == "comparable":
        return "verified_comparable", None, None
    return "reviewed_incomparable", None, None


def _is_auto_candidate_pair(prev_item: SchoolLostItemDTO, later_item: SchoolItemFactDTO) -> bool:
    return (
        later_item.exam_id != prev_item.exam_id
        and later_item.exam_date > prev_item.exam_date
        and later_item.subject == prev_item.subject
        and later_item.knowledge_code == prev_item.knowledge_code
        and prev_item.knowledge_code not in {"unmapped", "unknown", ""}
        and prev_item.max_points == later_item.max_points
    )


def _latest_training_status(subject: str, chains: list[dict[str, Any]]) -> TrainingStatus:
    if subject not in ("math", "ethics"):
        return "not_applicable"
    if not chains:
        return "not_started"
    return chains[-1]["training_status"]


def build_observation_threads(
    subject: str,
    lost_items: list[SchoolLostItemDTO],
    all_confirmed_items: list[SchoolItemFactDTO],
    bound_sessions_by_item: dict[str, list[TrainingSessionDTO]],
    latest_audits_by_pair: dict[tuple[str, str], ComparisonAuditDTO],
) -> tuple[list[dict[str, Any]], dict[TrainingStatus, int], dict[ComparisonStatus, int]]:
    """构造学生端观察线程列表及双维度计数。"""
    items_by_id = {it.item_id: it for it in all_confirmed_items}
    training_counts: dict[TrainingStatus, int] = {k: 0 for k in TRAINING_STATUSES}
    comparison_counts: dict[ComparisonStatus, int] = {k: 0 for k in COMPARISON_STATUSES}
    threads: list[dict[str, Any]] = []

    sorted_lost = sorted(lost_items, key=lambda x: (x.exam_date, x.exam_id, x.question_label, x.item_id))

    for anchor in sorted_lost:
        chains = build_training_chains(subject, bound_sessions_by_item.get(anchor.item_id, []))
        latest_t_status = _latest_training_status(subject, chains)
        training_counts[latest_t_status] += 1

        # 收集所有候选后续校考条目与已审核配对的后续条目
        candidate_later_ids: set[str] = set()
        for cand in all_confirmed_items:
            if _is_auto_candidate_pair(anchor, cand):
                candidate_later_ids.add(cand.item_id)
        for (prev_id, later_id) in latest_audits_by_pair:
            if prev_id == anchor.item_id:
                candidate_later_ids.add(later_id)

        later_comparisons: list[dict[str, Any]] = []
        for later_id in candidate_later_ids:
            later_fact = items_by_id.get(later_id)
            audit = latest_audits_by_pair.get((anchor.item_id, later_id))
            comp_status, stale_review_id, _queue_reason = evaluate_comparison_status(audit)
            comparison_counts[comp_status] += 1

            later_date = later_fact.exam_date if later_fact else None
            chain_timings: list[dict[str, Any]] = []
            if later_date is not None:
                for c in chains:
                    rel = compute_chain_timing(c, anchor.exam_date, later_date)
                    chain_timings.append(
                        {
                            "chain_id": c["chain_id"],
                            "timing_relation": rel,
                            "start_date_beijing": c["start_date_beijing"],
                            "end_date_beijing": c["end_date_beijing"],
                        }
                    )
            pair_timing: TimingRelation = (
                summarize_pair_timing([ct["timing_relation"] for ct in chain_timings])
                if later_date is not None
                else "no_training"
            )

            later_comparisons.append(
                {
                    "previous_item_id": anchor.item_id,
                    "later_item_id": later_id,
                    "later_exam_id": later_fact.exam_id if later_fact else None,
                    "later_exam_title": later_fact.exam_title if later_fact else None,
                    "later_exam_date": later_fact.exam_date.isoformat() if later_fact else None,
                    "later_question_label": later_fact.question_label if later_fact else None,
                    "later_earned_points": later_fact.earned_points if later_fact else None,
                    "later_max_points": later_fact.max_points if later_fact else None,
                    "comparison_status": comp_status,
                    "timing_relation": pair_timing,
                    "chain_timings": chain_timings,
                    "review_id": audit.review_id if audit else None,
                    "verdict": audit.verdict if audit else None,
                    "reason": audit.reason if audit else None,
                    "reviewed_at": audit.reviewed_at if audit else None,
                    "source_valid": audit.source_valid if audit else None,
                    "stale_review_id": stale_review_id,
                    "goal_id": audit.goal_id if audit else None,
                    "change": audit.change if comp_status == "verified_comparable" and audit else None,
                    "basis_summary": audit.basis_summary if comp_status == "verified_comparable" and audit else None,
                    "disclaimer": COMPARABLE_DISCLAIMER if comp_status == "verified_comparable" else None,
                }
            )

        later_comparisons.sort(
            key=lambda lc: (lc["later_exam_date"] or "", lc["later_question_label"] or "", lc["later_item_id"])
        )

        # 剥离内部 goal_valid_for_subject 辅助字段后再输出
        public_chains = [
            {k: v for k, v in c.items() if k not in {"goal_valid_for_subject", "sealed_completed"}}
            for c in chains
        ]

        threads.append(
            {
                "anchor": {
                    "item_id": anchor.item_id,
                    "exam_id": anchor.exam_id,
                    "exam_title": anchor.exam_title,
                    "exam_date": anchor.exam_date.isoformat(),
                    "subject": anchor.subject,
                    "question_label": anchor.question_label,
                    "knowledge_code": anchor.knowledge_code,
                    "knowledge_name": anchor.knowledge_name,
                    "earned_points": anchor.earned_points,
                    "max_points": anchor.max_points,
                    "scoring_origin": anchor.scoring_origin,
                    "reflection_status": anchor.reflection_status,
                },
                "latest_training_status": latest_t_status,
                "training_chains": public_chains,
                "later_comparisons": later_comparisons,
            }
        )

    return threads, training_counts, comparison_counts


def build_standalone_ethics_sessions(sessions: list[TrainingSessionDTO]) -> list[dict[str, Any]]:
    """构造无校考锚点（source_item_id is None）的道法独立开卷训练记录。"""
    result: list[dict[str, Any]] = []
    for s in sorted(sessions, key=lambda x: ((x.created_at or datetime.min.replace(tzinfo=timezone.utc)), x.session_id)):
        status = _ethics_session_status(s)
        sealed_completed = s.status == "sealed"
        start_bj = to_beijing_date(s.created_at)
        end_bj = to_beijing_date(s.completed_at) if sealed_completed else None
        result.append(
            {
                "session_id": s.session_id,
                "training_status": status,
                "status": s.status,
                "ethics_four_steps_complete": s.ethics_four_steps_complete,
                "goal_id": s.goal_id,
                "started_at": to_utc_iso(s.created_at),
                "completed_at": to_utc_iso(s.completed_at) if sealed_completed else None,
                "start_date_beijing": start_bj.isoformat() if start_bj else None,
                "end_date_beijing": end_bj.isoformat() if end_bj else None,
                "textbook_locations": list(s.textbook_locations),
            }
        )
    return result


def build_admin_pending_pairs(
    lost_items: list[SchoolLostItemDTO],
    all_confirmed_items: list[SchoolItemFactDTO],
    bound_sessions_by_item: dict[str, list[TrainingSessionDTO]],
    latest_audits_by_pair: dict[tuple[str, str], ComparisonAuditDTO],
) -> list[dict[str, Any]]:
    """构造管理端可操作待审核队列（new_pair 与 stale_source_snapshot；排除 source_unavailable）。"""
    lost_by_id = {it.item_id: it for it in lost_items}
    all_by_id = {it.item_id: it for it in all_confirmed_items}

    # 收集所有待评估配对：
    # 1) 满足新配对过滤条件且无历史审核的候选；
    # 2) 已有审核记录（不受新配对 max_points/同知识点条件限制）以便检测 stale_source_snapshot。
    candidate_pairs: set[tuple[str, str]] = set()
    for prev_item in lost_items:
        for later_item in all_confirmed_items:
            if _is_auto_candidate_pair(prev_item, later_item):
                candidate_pairs.add((prev_item.item_id, later_item.item_id))
    for pair in latest_audits_by_pair:
        candidate_pairs.add(pair)

    # 缓存各源题的训练链，避免重复线性化
    chains_cache: dict[str, list[dict[str, Any]]] = {}
    pending: list[dict[str, Any]] = []

    for prev_id, later_id in candidate_pairs:
        audit = latest_audits_by_pair.get((prev_id, later_id))
        comp_status, stale_review_id, queue_reason = evaluate_comparison_status(audit)
        if comp_status != "awaiting_comparison_review" or queue_reason is None:
            continue

        prev_fact = all_by_id.get(prev_id)
        later_fact = all_by_id.get(later_id)
        if prev_fact is None or later_fact is None:
            continue
        # 新配对必须源于确认失分题；已审核失效重审不受此限
        if queue_reason == "new_pair" and prev_id not in lost_by_id:
            continue

        subject = prev_fact.subject
        if prev_id not in chains_cache:
            chains_cache[prev_id] = build_training_chains(subject, bound_sessions_by_item.get(prev_id, []))
        chains = chains_cache[prev_id]
        latest_t_status = _latest_training_status(subject, chains)

        chain_timings = [
            {
                "chain_id": c["chain_id"],
                "timing_relation": compute_chain_timing(c, prev_fact.exam_date, later_fact.exam_date),
                "start_date_beijing": c["start_date_beijing"],
                "end_date_beijing": c["end_date_beijing"],
            }
            for c in chains
        ]
        pair_timing = summarize_pair_timing([ct["timing_relation"] for ct in chain_timings])
        suggested_goal_id = derive_suggested_goal_id(chains, chain_timings)

        pending.append(
            {
                "previous_item_id": prev_id,
                "later_item_id": later_id,
                "subject": subject,
                "knowledge_code": prev_fact.knowledge_code,
                "knowledge_name": prev_fact.knowledge_name,
                "previous_exam_title": prev_fact.exam_title,
                "previous_exam_date": prev_fact.exam_date.isoformat(),
                "previous_question_label": prev_fact.question_label,
                "previous_earned_points": prev_fact.earned_points,
                "previous_max_points": prev_fact.max_points,
                "later_exam_title": later_fact.exam_title,
                "later_exam_date": later_fact.exam_date.isoformat(),
                "later_question_label": later_fact.question_label,
                "later_earned_points": later_fact.earned_points,
                "later_max_points": later_fact.max_points,
                "queue_reason": queue_reason,
                "previous_review_id": stale_review_id,
                "latest_training_status": latest_t_status,
                "timing_relation": pair_timing,
                "chain_timings": chain_timings,
                "suggested_goal_id": suggested_goal_id,
            }
        )

    pending.sort(
        key=lambda p: (
            0 if p["queue_reason"] == "stale_source_snapshot" else 1,
            p["later_exam_date"],
            p["previous_exam_date"],
            p["previous_item_id"],
            p["later_item_id"],
        )
    )
    return pending
