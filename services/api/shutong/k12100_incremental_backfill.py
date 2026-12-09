"""K12100 非破坏性增量补全与重复/冲突草稿安全治理服务。

原则：
1. 不重复下载已有报告，不调用覆写或删建全量流程；
2. 严禁覆写已确认得分、已有有效作答/答案或复盘对话，冲突保留原值并写入 backfill_conflicts；
3. 重复运行保证 100% 幂等（filled=0, conflicts_added=0）；
4. 清理确认无效重复草稿前必须先生成审计快照并校验无独有有效业务信息。
"""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import models as m
from . import school_paper_parser as paper_parser

_LISTENING_SPEAKING_PATTERNS = ("听说", "听口", "口语", "listening_speaking")


def is_scope_excluded_label(subject: str | None, question_label: str | None) -> bool:
    """判断是否为英语听口等非书童复盘/训练范围的题目（保留原始成绩但全链路排除）。"""
    subj = str(subject or "").lower()
    lbl = str(question_label or "").lower()
    return any(tok in subj or tok in lbl for tok in _LISTENING_SPEAKING_PATTERNS)


def infer_question_kind(raw_type: Any, max_points: float | None = None) -> str:
    """根据 K12100 titleType / questionTypeName 归一化 objective / subjective / unknown。"""
    text = str(raw_type or "").strip().lower()
    if any(k in text for k in ("选择", "单选", "多选", "判断", "客观", "objective", "choice")):
        return "objective"
    if any(k in text for k in ("填空", "解答", "简答", "作文", "实验", "计算", "阅读", "主观", "subjective", "essay")):
        return "subjective"
    if max_points is not None and max_points >= 4.0:
        return "subjective"
    return "unknown"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _append_conflict(item: m.SchoolExamItem, field: str, existing_val: Any, incoming_val: Any, source: str) -> bool:
    """若该冲突尚未记录，则追加到 backfill_conflicts 并返回 True（保证幂等）。"""
    conflicts = list(item.backfill_conflicts or [])
    for c in conflicts:
        if (
            c.get("field") == field
            and str(c.get("incoming_value")) == str(incoming_val)
            and not c.get("resolved")
        ):
            return False
    conflicts.append(
        {
            "field": field,
            "existing_value": existing_val,
            "incoming_value": incoming_val,
            "source": source,
            "detected_at": _now_iso(),
            "resolved": False,
        }
    )
    item.backfill_conflicts = conflicts
    return True


def _extract_bundle_records(bundle: dict[str, Any]) -> list[dict[str, Any]]:
    """从 K12100 采集包中提取标准化的逐题补全记录（支持单科或 subjects[] 列表）。"""
    subjects_raw: list[dict[str, Any]] = []
    if isinstance(bundle.get("subjects"), list):
        subjects_raw.extend(s for s in bundle["subjects"] if isinstance(s, dict))
    elif isinstance(bundle.get("small_questions"), list) or isinstance(bundle.get("smallQuestions"), list):
        subjects_raw.append(bundle)

    records: list[dict[str, Any]] = []
    for subj_obj in subjects_raw:
        subj_cn = str(subj_obj.get("subject_cn") or subj_obj.get("subjectName") or subj_obj.get("subject") or "").strip()
        qvo_map: dict[str, dict[str, Any]] = {}
        for page in subj_obj.get("card_pages") or subj_obj.get("cardPages") or []:
            if not isinstance(page, dict):
                continue
            for qvo in page.get("questionVOS") or []:
                if not isinstance(qvo, dict):
                    continue
                qname = str(qvo.get("questionName") or "").strip()
                canon = paper_parser.canonicalize_question_label(
                    f"{subj_cn}·{qname}" if subj_cn and "·" not in qname else qname
                )
                qvo_map[canon] = qvo
        for sq in subj_obj.get("small_questions") or subj_obj.get("smallQuestions") or []:
            if not isinstance(sq, dict):
                continue
            qname = str(sq.get("questionName") or sq.get("question_label") or "").strip()
            if not qname:
                continue
            raw_full_lbl = f"{subj_cn}·{qname}" if subj_cn and "·" not in qname else qname
            canon_lbl = paper_parser.canonicalize_question_label(raw_full_lbl)
            qvo = qvo_map.get(canon_lbl, {})
            ext_qid = str(sq.get("questionId") or qvo.get("questionId") or "").strip() or None
            q_kind = infer_question_kind(
                sq.get("titleType") or sq.get("questionTypeName") or sq.get("question_type"),
                sq.get("fullScore") or sq.get("max_points"),
            )
            stu_ans = str(sq.get("answer") or qvo.get("answer") or sq.get("student_answer_text") or "").strip() or None
            cor_ans = str(sq.get("questionAnswer") or qvo.get("questionAnswer") or sq.get("correct_answer_text") or "").strip() or None
            earned = sq.get("score") if sq.get("score") is not None else sq.get("earned_points")
            max_pts = sq.get("fullScore") if sq.get("fullScore") is not None else sq.get("max_points")
            records.append(
                {
                    "canonical_label": canon_lbl,
                    "subject_cn": subj_cn,
                    "external_question_id": ext_qid,
                    "question_kind": q_kind,
                    "scope_excluded": is_scope_excluded_label(subj_cn, canon_lbl),
                    "student_answer_text": stu_ans,
                    "correct_answer_text": cor_ans,
                    "earned_points": float(earned) if earned is not None else None,
                    "max_points": float(max_pts) if max_pts is not None else None,
                }
            )
    return records


def run_incremental_backfill(
    db: Session,
    exam: m.SchoolExam,
    bundle: dict[str, Any],
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """执行 K12100 非破坏性增量补全，严格幂等且保留冲突原值。"""
    items = list(
        db.execute(
            select(m.SchoolExamItem).where(m.SchoolExamItem.school_exam_id == exam.id)
        ).scalars().all()
    )
    by_ext_qid = {it.external_question_id: it for it in items if it.external_question_id}
    by_canon: dict[str, m.SchoolExamItem] = {}
    for it in sorted(items, key=lambda x: (0 if x.confirmed_by_user else 1, x.question_label)):
        canon = paper_parser.canonicalize_question_label(it.question_label)
        by_canon.setdefault(canon, it)

    records = _extract_bundle_records(bundle)
    filled = 0
    conflicts_added = 0
    skipped_unchanged = 0
    scope_excluded_marked = 0

    for rec in records:
        target = None
        if rec["external_question_id"] and rec["external_question_id"] in by_ext_qid:
            target = by_ext_qid[rec["external_question_id"]]
        elif rec["canonical_label"] in by_canon:
            target = by_canon[rec["canonical_label"]]
        if target is None:
            continue

        item_changed = False
        if rec["external_question_id"] and not target.external_question_id:
            if not dry_run:
                target.external_question_id = rec["external_question_id"]
            item_changed = True

        if rec["question_kind"] != "unknown" and not target.question_kind:
            if not dry_run:
                target.question_kind = rec["question_kind"]
            item_changed = True

        if rec["scope_excluded"] and not target.scope_excluded:
            if not dry_run:
                target.scope_excluded = True
            scope_excluded_marked += 1
            item_changed = True

        states = dict(target.answer_states or {})
        if rec["student_answer_text"]:
            if not target.student_answer_text:
                if not dry_run:
                    target.student_answer_text = rec["student_answer_text"]
                    states["student_answer_state"] = "answered"
                    states["student_answer_source"] = "k12100"
                    target.answer_states = states
                item_changed = True
            elif target.student_answer_text.strip() != rec["student_answer_text"]:
                if not dry_run:
                    if _append_conflict(
                        target,
                        "student_answer_text",
                        target.student_answer_text,
                        rec["student_answer_text"],
                        "k12100",
                    ):
                        conflicts_added += 1
                else:
                    conflicts_added += 1

        if rec["correct_answer_text"]:
            if not target.correct_answer_text:
                if not dry_run:
                    target.correct_answer_text = rec["correct_answer_text"]
                    states["correct_answer_state"] = "verified_official"
                    states["correct_answer_source"] = "k12100"
                    target.answer_states = states
                item_changed = True
            elif target.correct_answer_text.strip() != rec["correct_answer_text"]:
                if not dry_run:
                    if _append_conflict(
                        target,
                        "correct_answer_text",
                        target.correct_answer_text,
                        rec["correct_answer_text"],
                        "k12100",
                    ):
                        conflicts_added += 1
                else:
                    conflicts_added += 1

        if rec["earned_points"] is not None and abs(float(target.earned_points) - rec["earned_points"]) > 1e-4:
            if not dry_run:
                if _append_conflict(
                    target,
                    "earned_points",
                    target.earned_points,
                    rec["earned_points"],
                    "k12100",
                ):
                    conflicts_added += 1
            else:
                conflicts_added += 1

        if item_changed:
            filled += 1
        else:
            skipped_unchanged += 1

    # 同时对已有条目标记英语听口 scope_excluded（不依赖外部采集包）
    for it in items:
        if is_scope_excluded_label(exam.subject, it.question_label) and not it.scope_excluded:
            if not dry_run:
                it.scope_excluded = True
            scope_excluded_marked += 1

    if not dry_run:
        db.commit()

    return {
        "dry_run": dry_run,
        "exam_id": exam.id,
        "matched_records": len(records),
        "filled": filled,
        "conflicts_added": conflicts_added,
        "skipped_unchanged": skipped_unchanged,
        "scope_excluded_marked": scope_excluded_marked,
    }


def audit_and_clean_duplicate_drafts(
    db: Session,
    exam: m.SchoolExam,
    *,
    dry_run: bool = True,
) -> dict[str, Any]:
    """审计并安全清理确认无效的重复草稿；父子题冲突或独立未确认小题绝不擅自删除，交由待核实队列。"""
    items = list(
        db.execute(
            select(m.SchoolExamItem).where(m.SchoolExamItem.school_exam_id == exam.id)
        ).scalars().all()
    )
    confirmed_by_canon: dict[str, m.SchoolExamItem] = {}
    for it in items:
        if it.confirmed_by_user:
            confirmed_by_canon[paper_parser.canonicalize_question_label(it.question_label)] = it

    coach_item_ids = set(
        db.execute(
            select(m.SchoolReflectionCoachSession.school_exam_item_id).where(
                m.SchoolReflectionCoachSession.school_exam_item_id.in_([it.id for it in items])
            )
        ).scalars().all()
    ) if items else set()

    duplicate_ids: list[str] = []
    protected_ids: list[str] = []
    parent_child_conflict_ids: list[str] = []
    standalone_unconfirmed_ids: list[str] = []
    snapshot_rows: list[dict[str, Any]] = []

    for it in items:
        if it.confirmed_by_user:
            continue
        canon = paper_parser.canonicalize_question_label(it.question_label)
        parent = paper_parser.parent_question_label(canon)
        has_coach = it.id in coach_item_ids
        has_student_note = bool(it.error_note and "structured_reflection" in str(it.error_note))

        if canon in confirmed_by_canon:
            conf_item = confirmed_by_canon[canon]
            conf_is_unmapped = not conf_item.knowledge_id or conf_item.knowledge_id == "unmapped"
            has_unique_kp = bool(it.knowledge_id and it.knowledge_id != "unmapped" and conf_is_unmapped)
            if has_coach or has_student_note or has_unique_kp:
                protected_ids.append(it.id)
            else:
                duplicate_ids.append(it.id)
                snapshot_rows.append(
                    {
                        "id": it.id,
                        "question_label": it.question_label,
                        "canonical_label": canon,
                        "earned_points": it.earned_points,
                        "max_points": it.max_points,
                        "confirmed_counterpart_id": conf_item.id,
                        "confirmed_counterpart_label": conf_item.question_label,
                    }
                )
        elif (parent and parent in confirmed_by_canon) or any(
            paper_parser.parent_question_label(c) == canon for c in confirmed_by_canon
        ):
            parent_child_conflict_ids.append(it.id)
        else:
            standalone_unconfirmed_ids.append(it.id)

    deleted_count = 0
    if not dry_run and duplicate_ids:
        db.execute(delete(m.SchoolExamItem).where(m.SchoolExamItem.id.in_(duplicate_ids)))
        db.commit()
        deleted_count = len(duplicate_ids)

    return {
        "dry_run": dry_run,
        "exam_id": exam.id,
        "duplicate_candidates": len(duplicate_ids),
        "deleted_duplicates": deleted_count,
        "protected_with_valid_info": len(protected_ids),
        "parent_child_conflict_count": len(parent_child_conflict_ids),
        "standalone_unconfirmed_count": len(standalone_unconfirmed_ids),
        "snapshot": snapshot_rows,
    }
