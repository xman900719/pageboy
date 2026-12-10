"""P3 效果观察闭环 API 编排层：负责数据库读取、既有函数复用与 DTO 脱敏装配。"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m
from . import special_training as p2
from . import effect_observation as obs
from .auth import require_student
from .database import get_db
from .learning_api import build_student_validation
from .learning_growth import item_matches_subject, valid_score
from .growth_index_api import BASIS_KEYS, _all_entries, _comparison_record, _facts, list_verified_progress
from .school_exam_pipeline import infer_school_item_subject
from .school_paper_parser import parse_structured_reflection_note
from .schemas import P3ObservationOut
from .topic_labels import get_topic_label

router = APIRouter(tags=["p3-observation"])

SubjectParam = Literal["math", "chinese", "english", "physics", "ethics"]
INVALID_KNOWLEDGE_CODES = frozenset({"unmapped", "unknown", ""})


def resolve_item_subject(exam: m.SchoolExam, item: m.SchoolExamItem) -> str | None:
    """解析单条校考题目的实际归属学科（含全科卷逐题推断）。"""
    if exam.subject in ("math", "chinese", "english", "physics", "ethics"):
        return exam.subject if item_matches_subject(exam, item, exam.subject) else None
    if exam.subject == "all":
        inferred = infer_school_item_subject(item.question_label, item.knowledge_id)
        code_subject = infer_school_item_subject("", item.knowledge_id)
        if inferred and (code_subject is None or code_subject == inferred):
            return inferred
    return None


def _is_valid_ethics_source(db: Session, learner_id: str, source_item_id: str) -> bool:
    """对道法非空 source_item_id 执行 5 项关联校验（不强制 stem_state）。"""
    item = db.get(m.SchoolExamItem, source_item_id)
    exam = db.get(m.SchoolExam, item.school_exam_id) if item else None
    if not exam or exam.learner_id != learner_id:
        return False
    if not exam.confirmed_by_user or not item.confirmed_by_user or item.scope_excluded:
        return False
    if not item_matches_subject(exam, item, "ethics"):
        return False
    if not valid_score(item.earned_points, item.max_points) or item.earned_points >= item.max_points:
        return False
    return True


def _extract_textbook_locations(
    db: Session,
    items: list[m.PracticeSessionItem],
    all_entries: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], ...]:
    locations: list[dict[str, Any]] = []
    for item in items:
        version = db.get(m.QuestionVersion, item.question_version_id)
        p2c = (version.p2_content or {}) if version else {}
        entry_id = p2c.get("index_entry_id")
        locator = p2c.get("source_locator") or {}
        entry = all_entries.get(entry_id, {}) if entry_id else {}
        if entry_id or locator or entry:
            locations.append(
                {
                    "index_entry_id": entry_id,
                    "chapter": entry.get("chapter") or locator.get("chapter"),
                    "printed_page": entry.get("page") or locator.get("printed_page"),
                    "pdf_page": entry.get("pdf_page") or locator.get("pdf_page"),
                }
            )
    return tuple(locations)


def _build_math_assessment_summary(
    db: Session,
    session: m.PracticeSession,
) -> tuple[Literal["ok", "unavailable"] | None, obs.SelfCheckSummaryDTO | None, datetime | None]:
    if session.p2_stage != "timed" or session.status != "sealed":
        return None, None, None
    items = p2.items_for(db, session)
    if not items:
        return "unavailable", None, None
    res = p2.result_for(db, session, items)
    if res.get("earned") is None:
        return "unavailable", None, None

    assessment_times: list[datetime] = []
    for item in items:
        attempt = db.scalar(select(m.AnswerAttempt).where(m.AnswerAttempt.exposure_id == item.exposure_id))
        if attempt is None:
            return "unavailable", None, None
        assessment = db.scalar(select(m.SelfAssessment).where(m.SelfAssessment.attempt_id == attempt.id))
        version = db.get(m.QuestionVersion, item.question_version_id)
        if assessment is not None:
            if version is None or assessment.p2_rubric_hash != p2.content_hash(version):
                return "unavailable", None, None
            if assessment.created_at is not None:
                assessment_times.append(assessment.created_at)

    summary = obs.SelfCheckSummaryDTO(
        scoring_origin="训练自检",
        complete=bool(res["complete"]),
        passed=res["passed"],
        earned=res["earned"],
        max_points=res["max_points"],
        missing_step_count=len(res.get("missing_steps") or []),
    )
    sc_completed_at = max(assessment_times) if (summary.complete and len(assessment_times) == len(items)) else None
    return "ok", summary, sc_completed_at


def _build_ethics_completeness(db: Session, session: m.PracticeSession) -> tuple[bool, list[m.PracticeSessionItem]]:
    items = p2.items_for(db, session)
    if session.status != "sealed":
        return False, items
    if not items:
        return False, items
    complete = all(
        isinstance((it.p2_draft or {}).get("ethics_steps"), dict)
        and all(bool(str((it.p2_draft or {})["ethics_steps"].get(k) or "").strip()) for k in p2.ETHICS_KEYS)
        for it in items
    )
    return complete, items


def _collect_school_items(
    db: Session,
    learner_id: str,
    subject_filter: str | None = None,
) -> tuple[list[obs.SchoolLostItemDTO], list[obs.SchoolItemFactDTO]]:
    exams = db.scalars(
        select(m.SchoolExam).where(
            m.SchoolExam.learner_id == learner_id,
            m.SchoolExam.confirmed_by_user.is_(True),
        )
    ).all()
    lost_items: list[obs.SchoolLostItemDTO] = []
    all_items: list[obs.SchoolItemFactDTO] = []

    for exam in exams:
        exam_items = db.scalars(
            select(m.SchoolExamItem).where(
                m.SchoolExamItem.school_exam_id == exam.id,
                m.SchoolExamItem.confirmed_by_user.is_(True),
                m.SchoolExamItem.scope_excluded.is_(False),
            )
        ).all()
        for item in exam_items:
            resolved_subj = resolve_item_subject(exam, item)
            if resolved_subj is None:
                continue
            if subject_filter is not None and resolved_subj != subject_filter:
                continue
            if not valid_score(item.earned_points, item.max_points):
                continue

            knowledge_name = get_topic_label(item.knowledge_id)
            exam_d = exam.exam_date if isinstance(exam.exam_date, date) else date.fromisoformat(str(exam.exam_date))
            all_items.append(
                obs.SchoolItemFactDTO(
                    item_id=item.id,
                    exam_id=exam.id,
                    exam_title=exam.title,
                    exam_date=exam_d,
                    subject=resolved_subj,
                    question_label=item.question_label,
                    knowledge_code=item.knowledge_id,
                    knowledge_name=knowledge_name,
                    earned_points=float(item.earned_points),
                    max_points=float(item.max_points),
                    scoring_origin=item.scoring_origin,
                )
            )
            if item.earned_points < item.max_points and item.knowledge_id not in INVALID_KNOWLEDGE_CODES:
                parsed_reflection = parse_structured_reflection_note(
                    item.error_note,
                    item.error_category,
                    is_lost=True,
                )
                reflection_status = parsed_reflection.get("reflection_status", "pending")
                if reflection_status not in ("pending", "needs_revision", "completed"):
                    reflection_status = "pending"
                lost_items.append(
                    obs.SchoolLostItemDTO(
                        item_id=item.id,
                        exam_id=exam.id,
                        exam_title=exam.title,
                        exam_date=exam_d,
                        subject=resolved_subj,
                        question_label=item.question_label,
                        knowledge_code=item.knowledge_id,
                        knowledge_name=knowledge_name,
                        earned_points=float(item.earned_points),
                        max_points=float(item.max_points),
                        scoring_origin=item.scoring_origin,
                        reflection_status=reflection_status,
                    )
                )

    return lost_items, all_items


def _collect_p2_sessions(
    db: Session,
    learner_id: str,
    lost_item_subjects: dict[str, str],
    subject_filter: str | None = None,
) -> tuple[dict[str, list[obs.TrainingSessionDTO]], list[obs.TrainingSessionDTO]]:
    specialties: tuple[str, ...]
    if subject_filter == "math":
        specialties = ("math_function",)
    elif subject_filter == "ethics":
        specialties = ("ethics_open_book",)
    elif subject_filter is None:
        specialties = ("math_function", "ethics_open_book")
    else:
        return {}, []

    rows = db.scalars(
        select(m.PracticeSession).where(
            m.PracticeSession.learner_id == learner_id,
            m.PracticeSession.p2_specialty.in_(specialties),
        )
    ).all()

    goal_cache: dict[str, m.Goal | None] = {}
    all_entries = _all_entries() if "ethics_open_book" in specialties else {}
    bound_by_item: dict[str, list[obs.TrainingSessionDTO]] = {}
    standalone_ethics: list[obs.TrainingSessionDTO] = []

    for s in rows:
        state = s.p2_state or {}
        source_item_id = state.get("source_item_id")
        goal_id = state.get("goal_id")
        session_subj = "math" if s.p2_specialty == "math_function" else "ethics"

        goal_valid = False
        if goal_id:
            if goal_id not in goal_cache:
                goal_cache[goal_id] = db.get(m.Goal, goal_id)
            goal = goal_cache[goal_id]
            goal_valid = bool(goal and goal.learner_id == learner_id and goal.subject == session_subj)

        if s.p2_specialty == "ethics_open_book":
            if source_item_id is not None:
                # 历史脏关联在读取侧静默排除，既不入锚点也不降级进独立会话
                if not _is_valid_ethics_source(db, learner_id, source_item_id) or source_item_id not in lost_item_subjects:
                    continue
            four_complete, items = _build_ethics_completeness(db, s)
            locations = _extract_textbook_locations(db, items, all_entries)
            dto = obs.TrainingSessionDTO(
                session_id=s.id,
                specialty="ethics_open_book",
                stage=s.p2_stage or "open_book",
                status=s.status,
                p2_predecessor_id=s.p2_predecessor_id,
                source_item_id=source_item_id,
                goal_id=goal_id,
                goal_valid_for_subject=goal_valid,
                created_at=s.created_at,
                completed_at=s.completed_at,
                used_ms=int(state.get("used_ms") or 0),
                ethics_four_steps_complete=four_complete,
                textbook_locations=locations,
            )
            if source_item_id is None:
                standalone_ethics.append(dto)
            else:
                bound_by_item.setdefault(source_item_id, []).append(dto)
        else:
            if not source_item_id or source_item_id not in lost_item_subjects:
                continue
            integrity, summary, sc_completed_at = _build_math_assessment_summary(db, s)
            dto = obs.TrainingSessionDTO(
                session_id=s.id,
                specialty="math_function",
                stage=s.p2_stage or "",
                status=s.status,
                p2_predecessor_id=s.p2_predecessor_id,
                source_item_id=source_item_id,
                goal_id=goal_id,
                goal_valid_for_subject=goal_valid,
                created_at=s.created_at,
                completed_at=s.completed_at,
                used_ms=int(state.get("used_ms") or 0),
                assessment_integrity=integrity,
                self_check_summary=summary,
                self_check_completed_at=sc_completed_at,
            )
            bound_by_item.setdefault(source_item_id, []).append(dto)

    return bound_by_item, standalone_ethics


def _collect_latest_audits(
    db: Session,
    learner_id: str,
    confirmed_item_ids: set[str],
    subject_filter: str | None = None,
) -> dict[tuple[str, str], obs.ComparisonAuditDTO]:
    subjects = (subject_filter,) if subject_filter else ("math", "chinese", "english", "physics", "ethics")
    verified_by_pair: dict[tuple[str, str], dict[str, Any]] = {}
    for subj in subjects:
        for rec_vp in list_verified_progress(db, learner_id, subj):
            verified_by_pair[(rec_vp["previous"]["item_id"], rec_vp["later"]["item_id"])] = rec_vp

    rows = db.scalars(
        select(m.SchoolItemComparison)
        .where(m.SchoolItemComparison.learner_id == learner_id)
        .order_by(m.SchoolItemComparison.reviewed_at.desc(), m.SchoolItemComparison.id.desc())
    ).all()

    latest_by_pair: dict[tuple[str, str], obs.ComparisonAuditDTO] = {}
    for row in rows:
        pair = (row.previous_item_id, row.later_item_id)
        if pair in latest_by_pair:
            continue
        rec = _comparison_record(db, row)
        source_facts_available = row.previous_item_id in confirmed_item_ids and row.later_item_id in confirmed_item_ids
        if source_facts_available:
            try:
                _facts(db, learner_id, row.previous_item_id, row.later_item_id, strict=False)
            except HTTPException:
                source_facts_available = False

        verified_row = verified_by_pair.get(pair)
        verified_progress_valid = verified_row is not None
        change: Literal["improved", "unchanged", "declined"] | None = None
        basis_summary: dict[str, dict[str, Any]] = {}
        if verified_row is not None and rec["source_valid"] and row.verdict == "comparable":
            change = verified_row["change"]
            basis_summary = {
                k: {
                    "evidence": str(verified_row["basis"][k]["evidence"]),
                    "confirmed": True,
                }
                for k in BASIS_KEYS
            }

        latest_by_pair[pair] = obs.ComparisonAuditDTO(
            review_id=row.id,
            previous_item_id=row.previous_item_id,
            later_item_id=row.later_item_id,
            verdict=row.verdict,
            reason=rec["reason"],
            reviewed_by=row.reviewed_by,
            reviewed_at=rec["reviewed_at"],
            source_valid=bool(rec["source_valid"]),
            source_facts_available=source_facts_available,
            verified_progress_valid=verified_progress_valid,
            goal_id=verified_row["goal_id"] if verified_row is not None else row.goal_id,
            change=change,
            basis_summary=basis_summary,
        )
    return latest_by_pair


def build_admin_pending_observations(db: Session, learner_id: str) -> list[dict[str, Any]]:
    """供管理端 GET /api/admin/growth/comparisons 生成可操作待审核队列。"""
    lost_items, all_items = _collect_school_items(db, learner_id, subject_filter=None)
    lost_subjects = {it.item_id: it.subject for it in lost_items}
    confirmed_ids = {it.item_id for it in all_items}
    bound_by_item, _ = _collect_p2_sessions(db, learner_id, lost_subjects, subject_filter=None)
    latest_audits = _collect_latest_audits(db, learner_id, confirmed_ids, subject_filter=None)
    return obs.build_admin_pending_pairs(lost_items, all_items, bound_by_item, latest_audits)


@router.get("/api/student/growth/observations", response_model=P3ObservationOut)
def student_growth_observations(
    subject: SubjectParam,
    student: str = Depends(require_student),
    db: Session = Depends(get_db),
):
    """学生端五科效果观察闭环视图（严格隔离三类证据与答案保护）。"""
    lost_items, all_items = _collect_school_items(db, student, subject_filter=subject)
    lost_subjects = {it.item_id: it.subject for it in lost_items}
    confirmed_ids = {it.item_id for it in all_items}
    bound_by_item, standalone_ethics = _collect_p2_sessions(db, student, lost_subjects, subject_filter=subject)
    latest_audits = _collect_latest_audits(db, student, confirmed_ids, subject_filter=subject)

    threads, training_counts, comparison_counts = obs.build_observation_threads(
        subject=subject,
        lost_items=lost_items,
        all_confirmed_items=all_items,
        bound_sessions_by_item=bound_by_item,
        latest_audits_by_pair=latest_audits,
    )

    standalone_payload = obs.build_standalone_ethics_sessions(standalone_ethics) if subject == "ethics" else []
    objective_validation = build_student_validation(db, student, subject) if subject != "ethics" else None
    knowledge_mapping_status = "mapping_pending" if subject == "ethics" else "available"

    return {
        "subject": subject,
        "model_version": obs.MODEL_VERSION,
        "knowledge_mapping_status": knowledge_mapping_status,
        "disclaimer": obs.OBSERVATION_DISCLAIMER,
        "training_status_counts": training_counts,
        "comparison_status_counts": comparison_counts,
        "threads": threads,
        "standalone_ethics_sessions": standalone_payload,
        "objective_validation": objective_validation,
    }
