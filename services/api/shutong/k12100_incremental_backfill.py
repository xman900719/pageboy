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
from .k12100_report_exchange import reflection_source_id

_LISTENING_SPEAKING_PATTERNS = ("听力", "听说", "听口", "口语", "listening_speaking", "listening", "speaking")


def is_scope_excluded_label(subject: str | None, question_label: str | None) -> bool:
    """判断是否为英语听口等非书童复盘/训练范围的题目（保留原始成绩但全链路排除）。"""
    subj = str(subject or "").lower()
    lbl = str(question_label or "").lower()
    return any(tok in subj or tok in lbl for tok in _LISTENING_SPEAKING_PATTERNS)


def infer_question_kind(raw_type: Any, max_points: float | None = None) -> str:
    """根据 K12100 titleType（1=客观, 2=主观）或 questionTypeName 归一化 objective / subjective / unknown。"""
    if isinstance(raw_type, int) and not isinstance(raw_type, bool):
        if raw_type == 1:
            return "objective"
        if raw_type == 2:
            return "subjective"
    text = str(raw_type or "").strip().lower()
    if text in {"1", "obj", "objective"}:
        return "objective"
    if text in {"2", "sub", "subjective"}:
        return "subjective"
    if any(k in text for k in ("选择", "单选", "多选", "判断", "客观", "objective", "choice")):
        return "objective"
    if any(k in text for k in ("填空", "解答", "简答", "作文", "写作", "实验", "计算", "阅读", "默写", "主观", "subjective", "essay")):
        return "subjective"
    if max_points is not None:
        try:
            if float(max_points) >= 4.0:
                return "subjective"
        except (TypeError, ValueError):
            pass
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


def _identity_text(value):
    import unicodedata

    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(value or ""))).casefold()


def _packet_matches_exam(packet, exam):
    if exam is None:
        return False
    try:
        source_id = reflection_source_id(packet)
    except ValueError:
        return False
    local_id = str(getattr(exam, "external_exam_id", "") or "").strip()
    if local_id and source_id and source_id != local_id:
        return False
    source_dates = {str(packet[k]).strip().replace("/", "-").replace(".", "-") for k in ("examDate", "exam_date") if packet.get(k)}
    local_date = str(getattr(exam, "exam_date", "") or "")
    if len(source_dates) > 1 or (source_dates and local_date not in source_dates):
        return False
    if local_id and source_id == local_id:
        return bool(local_date and source_dates == {local_date})
    names = {_identity_text(packet.get(k)) for k in ("examName", "exam_name", "title") if packet.get(k)}
    local_names = {_identity_text(getattr(exam, k, None)) for k in ("title", "series_title")} - {""}
    return bool(local_date and source_dates == {local_date} and len(names) == 1 and names <= local_names)


def _select_exam_subjects(bundle: dict[str, Any], exam: m.SchoolExam | None = None) -> list[dict[str, Any]]:
    if isinstance(bundle.get("exams"), list):
        candidates = [e for e in bundle["exams"] if isinstance(e, dict) and _packet_matches_exam(e, exam)]
        if len(candidates) != 1:
            return []
        chosen = candidates[0]
    else:
        chosen = bundle
        if not _packet_matches_exam(chosen, exam):
            return []
    if isinstance(chosen.get("subjects"), list):
        return [s for s in chosen["subjects"] if isinstance(s, dict)]
    if isinstance(chosen.get("small_questions"), list) or isinstance(chosen.get("smallQuestions"), list):
        return [chosen]
    return []


def _unique_question_target(rec, by_ext_qid, by_canon):
    ext_id = rec["external_question_id"]
    label_matches = by_canon.get(rec["canonical_label"], [])
    id_matches = by_ext_qid.get(ext_id, []) if ext_id else []
    if len(label_matches) != 1 or len(id_matches) > 1:
        return None
    target = label_matches[0]
    if id_matches and id_matches[0] is not target:
        return None
    old_id = str(target.external_question_id or "")
    if old_id and not old_id.startswith("K12-") and ext_id != old_id:
        return None
    return target



def _extract_bundle_records(bundle: dict[str, Any], exam: m.SchoolExam | None = None) -> list[dict[str, Any]]:
    """从 K12100 采集包中提取标准化的逐题补全记录（支持 exams[]/subjects[]/单科）。"""
    subjects_raw = _select_exam_subjects(bundle, exam=exam)
    records: list[dict[str, Any]] = []
    for subj_obj in subjects_raw:
        subj_cn = str(subj_obj.get("subject_cn") or subj_obj.get("subjectName") or subj_obj.get("subject") or "").strip()
        qvo_by_id: dict[str, list[dict[str, Any]]] = {}
        qvo_by_canon: dict[str, list[dict[str, Any]]] = {}
        for page in subj_obj.get("card_pages") or subj_obj.get("cardPages") or []:
            if not isinstance(page, dict):
                continue
            for qvo in page.get("questionVOS") or []:
                if not isinstance(qvo, dict):
                    continue
                qid = str(qvo.get("questionId") or "").strip()
                if qid:
                    qvo_by_id.setdefault(qid, []).append(qvo)
                qname = str(qvo.get("questionName") or "").strip()
                if qname:
                    canon = paper_parser.canonicalize_question_label(
                        f"{subj_cn}·{qname}" if subj_cn and "·" not in qname else qname
                    )
                    qvo_by_canon.setdefault(canon, []).append(qvo)
        for sq in subj_obj.get("small_questions") or subj_obj.get("smallQuestions") or []:
            if not isinstance(sq, dict):
                continue
            qname = str(sq.get("questionName") or sq.get("question_label") or "").strip()
            if not qname:
                continue
            raw_full_lbl = f"{subj_cn}·{qname}" if subj_cn and "·" not in qname else qname
            canon_lbl = paper_parser.canonicalize_question_label(raw_full_lbl)
            sq_ids = {str(sq[k]).strip() for k in ("id", "questionId") if sq.get(k)}
            if len(sq_ids) > 1:
                continue
            sq_id = next(iter(sq_ids), "")
            id_matches = qvo_by_id.get(sq_id, []) if sq_id else []
            label_matches = qvo_by_canon.get(canon_lbl, [])
            if len(id_matches) > 1 or len(label_matches) > 1:
                continue
            if id_matches and (not label_matches or id_matches[0] is not label_matches[0]):
                continue
            qvo = (id_matches or label_matches or [{}])[0]
            if sq_id and qvo and str(qvo.get("questionId") or "").strip() != sq_id:
                continue
            ext_qid = sq_id or str(qvo.get("questionId") or "").strip() or None
            raw_type = qvo.get("titleType") if qvo.get("titleType") is not None else (
                sq.get("titleType") if sq.get("titleType") is not None else (sq.get("questionTypeName") or sq.get("question_type"))
            )
            q_kind = infer_question_kind(raw_type, sq.get("fullScore") or sq.get("max_points"))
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
                    "has_authoritative_kind": qvo.get("titleType") is not None or bool(sq.get("titleType")),
                    "scope_excluded": is_scope_excluded_label(subj_cn, canon_lbl) or (
                        subj_cn.lower() in {"英语", "english"}
                        and any(is_scope_excluded_label(None, str(value or "")) for value in (
                            sq.get("questionTypeName"), sq.get("question_type"), qvo.get("questionTypeName"),
                        ))
                    ),
                    "student_answer_text": stu_ans,
                    "correct_answer_text": cor_ans,
                    "earned_points": float(earned) if earned is not None else None,
                    "max_points": float(max_pts) if max_pts is not None else None,
                    "page_painting_vos": list(qvo.get("pagePaintingVOS") or []),
                }
            )
    return records


def run_incremental_backfill(
    db: Session,
    exam: m.SchoolExam,
    bundle: dict[str, Any],
    *,
    dry_run: bool = False,
    require_verified_scores: bool = False,
) -> dict[str, Any]:
    """执行 K12100 非破坏性增量补全，严格幂等且保留冲突原值。"""
    items = list(
        db.execute(
            select(m.SchoolExamItem).where(m.SchoolExamItem.school_exam_id == exam.id)
        ).scalars().all()
    )
    by_ext_qid: dict[str, list[m.SchoolExamItem]] = {}
    by_canon: dict[str, list[m.SchoolExamItem]] = {}
    for it in items:
        if it.external_question_id:
            by_ext_qid.setdefault(it.external_question_id, []).append(it)
    for it in sorted(items, key=lambda x: (0 if x.confirmed_by_user else 1, x.question_label)):
        canon = paper_parser.canonicalize_question_label(it.question_label)
        by_canon.setdefault(canon, []).append(it)

    records = _extract_bundle_records(bundle, exam=exam)
    if bundle and not records:
        return {"dry_run": dry_run, "exam_id": exam.id, "matched_records": 0,
                "filled": 0, "metadata_updated_count": 0, "student_answer_filled": 0,
                "correct_answer_filled": 0, "conflicts_added": 0, "skipped_unchanged": 0,
                "scope_excluded_marked": 0, "identity_blocked": True}
    from collections import Counter
    label_counts = Counter(r["canonical_label"] for r in records)
    id_counts = Counter(r["external_question_id"] for r in records if r["external_question_id"])
    blocked_matches = 0
    filled = 0
    metadata_updated_count = 0
    student_answer_filled = 0
    correct_answer_filled = 0
    conflicts_added = 0
    skipped_unchanged = 0
    scope_excluded_marked = 0

    for rec in records:
        if label_counts[rec["canonical_label"]] != 1 or (rec["external_question_id"] and id_counts[rec["external_question_id"]] != 1):
            blocked_matches += 1
            continue
        subject_aliases = {"语文": "chinese", "数学": "math", "英语": "english", "物理": "physics",
                           "道德与法治": "ethics", "道法": "ethics"}
        source_subject = subject_aliases.get(rec["subject_cn"], rec["subject_cn"].lower())
        label_prefix = rec["canonical_label"].split("·", 1)[0]
        label_subject = subject_aliases.get(label_prefix, label_prefix.lower())
        if label_subject != source_subject or (exam.subject != "all" and source_subject != exam.subject):
            blocked_matches += 1
            continue
        target = _unique_question_target(rec, by_ext_qid, by_canon)
        if target is None:
            blocked_matches += 1
            continue

        if require_verified_scores:
            import math
            score = rec["earned_points"]
            maximum = rec["max_points"]
            if (not target.confirmed_by_user or not rec["external_question_id"]
                    or score is None or maximum is None
                    or not math.isfinite(score) or not math.isfinite(maximum)
                    or abs(float(target.earned_points) - score) > 1e-4
                    or abs(float(target.max_points) - maximum) > 1e-4):
                blocked_matches += 1
                continue

        item_changed = False
        ext_qid = rec["external_question_id"]
        is_synthetic_ext_id = bool(target.external_question_id and str(target.external_question_id).startswith("K12-"))
        if ext_qid and (not target.external_question_id or (is_synthetic_ext_id and not ext_qid.startswith("K12-"))):
            if not dry_run:
                target.external_question_id = ext_qid
            metadata_updated_count += 1
            item_changed = True

        if rec["question_kind"] != "unknown" and (
            not target.question_kind
            or (rec.get("has_authoritative_kind") and target.question_kind != rec["question_kind"])
        ):
            if not dry_run:
                target.question_kind = rec["question_kind"]
            metadata_updated_count += 1
            item_changed = True

        if rec["scope_excluded"] and not target.scope_excluded:
            if not dry_run:
                target.scope_excluded = True
            scope_excluded_marked += 1
            item_changed = True

        states = dict(target.answer_states or {})
        effective_kind = rec["question_kind"] if (rec.get("has_authoritative_kind") and rec["question_kind"] != "unknown") else target.question_kind
        if effective_kind == "subjective" and not target.correct_answer_text and not states.get("correct_answer_state"):
            if not dry_run:
                states["correct_answer_state"] = "missing"
                target.answer_states = states
            item_changed = True

        if rec["student_answer_text"]:
            if not target.student_answer_text:
                if not dry_run:
                    target.student_answer_text = rec["student_answer_text"]
                    states["student_answer_state"] = "answered"
                    states["student_answer_source"] = "k12100"
                    target.answer_states = states
                student_answer_filled += 1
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
                correct_answer_filled += 1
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
        "blocked_matches": blocked_matches,
        "filled": filled,
        "metadata_updated_count": metadata_updated_count,
        "student_answer_filled": student_answer_filled,
        "correct_answer_filled": correct_answer_filled,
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
