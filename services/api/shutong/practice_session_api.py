"""学生端智能综合练习会话、断点推进与历史错题查询 API 路由。"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import models as m
from . import special_training as p2
from .auth import require_student
from .database import get_db
from .guidance import (
    compose_practice_plan,
    compute_knowledge_mastery,
)
from .learning_evidence import (
    _get_mapped_evidence,
    _load_effective_knowledge_nodes,
    _resolve_question_knowledge,
    _serialize_question_payload,
)
from .learning_growth import item_matches_subject
from .schemas import (
    HistoricalWrongQuestionSummaryOut,
    PracticeQuestionPayloadOut,
    PracticeSessionCompleteOut,
    PracticeSessionCreateIn,
    PracticeSessionItemPlanOut,
    PracticeSessionOut,
    Subject,
    WrongQuestionSummaryOut,
)
from .taxonomy_bridge import get_prerequisite_edges, resolve_question_to_candidate_codes
from .tutor_api import _load_adopted_solutions_by_attempt

router = APIRouter(tags=["learning"])

def _create_exposure_for_item(
    db: Session,
    owner: str,
    purpose: str,
    item: m.PracticeSessionItem,
    version: m.QuestionVersion,
) -> m.Exposure | None:
    """为练习槽位落库曝光记录，严格遵循首次未见与并发部分唯一约束。"""
    seen_now = (
        db.scalar(
            select(func.count())
            .select_from(m.Exposure)
            .where(m.Exposure.learner_id == owner, m.Exposure.question_id == version.question_id)
        )
        > 0
    )
    if purpose == "evaluation" and seen_now:
        return None
    exp = m.Exposure(
        learner_id=owner,
        question_id=version.question_id,
        question_version_id=version.id,
        purpose=purpose,
        is_unseen_at_exposure=not seen_now,
    )
    db.add(exp)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        if purpose == "evaluation":
            return None
        recheck_seen = (
            db.scalar(
                select(func.count())
                .select_from(m.Exposure)
                .where(m.Exposure.learner_id == owner, m.Exposure.question_id == version.question_id)
            )
            > 0
        )
        exp = m.Exposure(
            learner_id=owner,
            question_id=version.question_id,
            question_version_id=version.id,
            purpose=purpose,
            is_unseen_at_exposure=not recheck_seen,
        )
        db.add(exp)
        db.flush()

    item.exposure_id = exp.id
    db.commit()
    db.refresh(exp)
    return exp


def _build_session_state(
    db: Session,
    owner: str,
    session_obj: m.PracticeSession,
    name_map: dict[str, str],
) -> PracticeSessionOut:
    """读取练习会话的实时槽位进度与当前待作答题目（刷新不重复消耗曝光）。"""
    items = db.execute(
        select(m.PracticeSessionItem)
        .where(m.PracticeSessionItem.session_id == session_obj.id)
        .order_by(m.PracticeSessionItem.seq.asc())
    ).scalars().all()

    exposure_ids = [it.exposure_id for it in items if it.exposure_id]
    attempts_by_exp: dict[str, m.AnswerAttempt] = {}
    exposures_by_id: dict[str, m.Exposure] = {}
    if exposure_ids:
        for att in db.execute(
            select(m.AnswerAttempt).where(m.AnswerAttempt.exposure_id.in_(exposure_ids))
        ).scalars().all():
            attempts_by_exp[att.exposure_id] = att
        for exp in db.execute(
            select(m.Exposure).where(m.Exposure.id.in_(exposure_ids))
        ).scalars().all():
            exposures_by_id[exp.id] = exp

    version_ids = [it.question_version_id for it in items]
    versions_by_id: dict[str, m.QuestionVersion] = {}
    if version_ids:
        for v in db.execute(
            select(m.QuestionVersion).where(m.QuestionVersion.id.in_(version_ids))
        ).scalars().all():
            versions_by_id[v.id] = v

    plan_items: list[PracticeSessionItemPlanOut] = []
    completed_count = 0
    current_item_payload: PracticeQuestionPayloadOut | None = None

    for it in items:
        att = attempts_by_exp.get(it.exposure_id) if it.exposure_id else None
        v = versions_by_id.get(it.question_version_id)
        answered = att is not None
        if answered:
            completed_count += 1
        elif it.exposure_id and current_item_payload is None and v is not None:
            exp = exposures_by_id.get(it.exposure_id)
            if exp is not None:
                current_item_payload = _serialize_question_payload(
                    exp, v, session_obj.subject, it.selection_reason, name_map
                )
        plan_items.append(
            PracticeSessionItemPlanOut(
                seq=it.seq,
                question_version_id=it.question_version_id,
                selection_reason=it.selection_reason,
                focus_knowledge_codes=list(it.target_knowledge_codes or []),
                answered=answered,
                attempt_id=att.id if att is not None else None,
                earned_points=att.earned_points if att is not None else None,
                max_points=v.max_points if v is not None else 0.0,
            )
        )

    raw_summary = dict(session_obj.composition_summary or {})
    focus_code = raw_summary.get("focus_knowledge_code")
    clean_summary = {k: int(val) for k, val in raw_summary.items() if isinstance(val, (int, float))}

    return PracticeSessionOut(
        id=session_obj.id,
        subject=session_obj.subject,
        purpose=session_obj.purpose,
        status=session_obj.status,
        target_count=session_obj.target_count,
        total_items=len(items),
        completed_count=completed_count,
        focus_knowledge_code=focus_code if isinstance(focus_code, str) else None,
        composition_summary=clean_summary,
        goal_id=raw_summary.get("goal_id"),
        source_item_ids=raw_summary.get("source_item_ids", []),
        items=plan_items,
        current_item=current_item_payload,
    )


def _advance_session_to_next(
    db: Session,
    owner: str,
    session_obj: m.PracticeSession,
    name_map: dict[str, str],
) -> PracticeSessionOut:
    """推进会话到下一道未作答槽位；若当前已有未作答曝光则直接恢复，避免空烧未见题。"""
    state = _build_session_state(db, owner, session_obj, name_map)
    if state.current_item is not None or session_obj.status == "completed":
        return state

    items = db.execute(
        select(m.PracticeSessionItem)
        .where(
            m.PracticeSessionItem.session_id == session_obj.id,
            m.PracticeSessionItem.exposure_id.is_(None),
        )
        .order_by(m.PracticeSessionItem.seq.asc())
    ).scalars().all()

    for it in items:
        v = db.get(m.QuestionVersion, it.question_version_id)
        if v is None or v.status != "published":
            continue
        exp = _create_exposure_for_item(db, owner, session_obj.purpose, it, v)
        if exp is not None:
            break

    return _build_session_state(db, owner, session_obj, name_map)


@router.post("/api/practice/sessions", status_code=201, response_model=PracticeSessionOut)
def create_practice_session(
    payload: PracticeSessionCreateIn,
    student: str = Depends(require_student),
    db: Session = Depends(get_db),
):
    """结合知识点体系、题库曝光历史与学生能力缺失综合编制一轮智能练习，并露出第 1 题。"""
    owner = student
    if payload.goal_id:
        goal = db.get(m.Goal, payload.goal_id)
        if goal is None or goal.learner_id != owner or goal.subject != payload.subject:
            raise HTTPException(404, detail="GOAL_NOT_FOUND")
    for item_id in payload.source_item_ids:
        source = db.get(m.SchoolExamItem, item_id)
        exam = db.get(m.SchoolExam, source.school_exam_id) if source else None
        if (exam is None or exam.learner_id != owner or not source.confirmed_by_user
                or source.scope_excluded
                or not item_matches_subject(exam, source, payload.subject)):
            raise HTTPException(404, detail="SCHOOL_ITEM_NOT_FOUND")
        if not payload.focus_knowledge_code:
            raise HTTPException(422, detail="SOURCE_ITEM_REQUIRES_FOCUS")
        codes = resolve_question_to_candidate_codes(payload.subject, [source.knowledge_id]) or [source.knowledge_id]
        if payload.focus_knowledge_code not in codes:
            raise HTTPException(422, detail="SOURCE_ITEM_FOCUS_MISMATCH")
    nodes, _release_ver = _load_effective_knowledge_nodes(db, payload.subject)
    valid_codes = {n["code"] for n in nodes}
    name_map = {n["code"]: n["name"] for n in nodes}

    if payload.focus_knowledge_code and payload.focus_knowledge_code not in valid_codes:
        raise HTTPException(status_code=404, detail="KNOWLEDGE_NODE_NOT_FOUND")

    evidence = _get_mapped_evidence(db, owner, payload.subject, valid_codes)
    mastery_items = compute_knowledge_mastery(nodes, evidence)
    edges = get_prerequisite_edges(payload.subject, valid_codes=valid_codes)

    latest = (
        select(
            m.QuestionVersion.question_id,
            func.max(m.QuestionVersion.version).label("version"),
        )
        .where(m.QuestionVersion.status == "published")
        .group_by(m.QuestionVersion.question_id)
        .subquery()
    )
    versions = db.execute(
        select(m.QuestionVersion)
        .join(m.Question)
        .join(
            latest,
            (m.QuestionVersion.question_id == latest.c.question_id)
            & (m.QuestionVersion.version == latest.c.version),
        )
        .where(m.Question.subject == payload.subject, m.QuestionVersion.status == "published")
        .order_by(m.QuestionVersion.created_at, m.QuestionVersion.id)
    ).scalars().all()

    exposure_counts = dict(
        db.execute(
            select(m.Exposure.question_id, func.count())
            .where(m.Exposure.learner_id == owner)
            .group_by(m.Exposure.question_id)
        ).all()
    )

    candidates = []
    p2_excluded = set(db.scalars(p2.special_question_ids(db)))
    for v in versions:
        if v.question_id in p2_excluded:
            continue
        cand_codes, _ = _resolve_question_knowledge(payload.subject, v.knowledge_ids, name_map)
        candidates.append(
            {
                "question_id": v.question_id,
                "question_version_id": v.id,
                "knowledge_codes": cand_codes,
                "seen_count": exposure_counts.get(v.question_id, 0),
                "created_sort_key": v.created_at.isoformat() if v.created_at else "",
            }
        )

    plan = compose_practice_plan(
        candidates=candidates,
        mastery_items=mastery_items,
        prerequisite_edges=edges,
        target_count=payload.target_count,
        purpose=payload.purpose,
        focus_knowledge_code=payload.focus_knowledge_code,
    )
    if not plan["items"]:
        raise HTTPException(status_code=404, detail="NO_ELIGIBLE_QUESTION")

    comp_payload = dict(plan["composition_summary"])
    comp_payload["goal_id"] = payload.goal_id
    comp_payload["source_item_ids"] = list(dict.fromkeys(payload.source_item_ids))
    if payload.focus_knowledge_code:
        comp_payload["focus_knowledge_code"] = payload.focus_knowledge_code

    session_obj = m.PracticeSession(
        learner_id=owner,
        subject=payload.subject,
        purpose=payload.purpose,
        target_count=payload.target_count,
        status="active",
        composition_summary=comp_payload,
    )
    db.add(session_obj)
    db.flush()

    for planned in plan["items"]:
        db.add(
            m.PracticeSessionItem(
                session_id=session_obj.id,
                seq=planned["seq"],
                question_id=planned["question_id"],
                question_version_id=planned["question_version_id"],
                selection_reason=planned["selection_reason"],
                target_knowledge_codes=planned["target_knowledge_codes"],
            )
        )
    db.commit()
    db.refresh(session_obj)
    return _advance_session_to_next(db, owner, session_obj, name_map)


@router.get("/api/practice/sessions/{session_id}", response_model=PracticeSessionOut)
def get_practice_session(
    session_id: str,
    student: str = Depends(require_student),
    db: Session = Depends(get_db),
):
    """查询练习会话当前进度与待作答题面（只读，不新增曝光）。"""
    session_obj = db.get(m.PracticeSession, session_id)
    if session_obj is None or session_obj.learner_id != student:
        raise HTTPException(status_code=404, detail="practice session not found")
    if session_obj.p2_specialty is not None:
        raise HTTPException(409, detail='P2_USE_SPECIAL_SESSION_ENDPOINT')

    nodes, _ = _load_effective_knowledge_nodes(db, session_obj.subject)
    name_map = {n["code"]: n["name"] for n in nodes}
    return _build_session_state(db, student, session_obj, name_map)


@router.post("/api/practice/sessions/{session_id}/next", response_model=PracticeSessionOut)
def next_session_item(
    session_id: str,
    student: str = Depends(require_student),
    db: Session = Depends(get_db),
):
    """获取当前练习会话的下一道待作答题目（已有未作答曝光时直接续答）。"""
    session_obj = db.get(m.PracticeSession, session_id)
    if session_obj is None or session_obj.learner_id != student:
        raise HTTPException(status_code=404, detail="practice session not found")
    if session_obj.p2_specialty is not None:
        raise HTTPException(409, detail='P2_USE_SPECIAL_SESSION_ENDPOINT')

    nodes, _ = _load_effective_knowledge_nodes(db, session_obj.subject)
    name_map = {n["code"]: n["name"] for n in nodes}
    return _advance_session_to_next(db, student, session_obj, name_map)


@router.post("/api/practice/sessions/{session_id}/complete", response_model=PracticeSessionCompleteOut)
def complete_practice_session(
    session_id: str,
    student: str = Depends(require_student),
    db: Session = Depends(get_db),
):
    """结束本轮练习并结算错题清单（不直接返回正确答案，由 AI 引导讲评）。"""
    session_obj = db.get(m.PracticeSession, session_id)
    if session_obj is None or session_obj.learner_id != student:
        raise HTTPException(status_code=404, detail="practice session not found")

    if session_obj.p2_specialty is not None:
        raise HTTPException(409, detail='P2_USE_SPECIAL_SESSION_ENDPOINT')

    if session_obj.status != "completed":
        session_obj.status = "completed"
        session_obj.completed_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(session_obj)

    nodes, _ = _load_effective_knowledge_nodes(db, session_obj.subject)
    name_map = {n["code"]: n["name"] for n in nodes}

    items = db.execute(
        select(m.PracticeSessionItem)
        .where(m.PracticeSessionItem.session_id == session_obj.id)
        .order_by(m.PracticeSessionItem.seq.asc())
    ).scalars().all()

    exposure_ids = [it.exposure_id for it in items if it.exposure_id]
    attempts_by_exp: dict[str, m.AnswerAttempt] = {}
    if exposure_ids:
        for att in db.execute(
            select(m.AnswerAttempt).where(m.AnswerAttempt.exposure_id.in_(exposure_ids))
        ).scalars().all():
            attempts_by_exp[att.exposure_id] = att

    attempt_ids = [att.id for att in attempts_by_exp.values()]
    tutor_by_attempt: dict[str, str] = {}
    if attempt_ids:
        for ts in db.execute(
            select(m.AiTutorSession).where(m.AiTutorSession.attempt_id.in_(attempt_ids))
        ).scalars().all():
            tutor_by_attempt[ts.attempt_id] = ts.id
    adopted_by_attempt = _load_adopted_solutions_by_attempt(db, attempt_ids)

    answered_count = 0
    correct_count = 0
    wrong_count = 0
    subjective_count = 0
    wrong_items: list[WrongQuestionSummaryOut] = []

    for it in items:
        if not it.exposure_id:
            continue
        att = attempts_by_exp.get(it.exposure_id)
        if att is None:
            continue
        answered_count += 1
        v = db.get(m.QuestionVersion, att.question_version_id)
        if v is None:
            continue
        if att.earned_points is None:
            subjective_count += 1
            continue
        if att.earned_points >= att.max_points:
            correct_count += 1
            continue

        wrong_count += 1
        codes, titles = _resolve_question_knowledge(session_obj.subject, v.knowledge_ids, name_map)
        wrong_items.append(
            WrongQuestionSummaryOut(
                attempt_id=att.id,
                question_version_id=v.id,
                subject=session_obj.subject,
                stem=v.stem,
                kind=v.kind,
                options=list(v.options or []),
                student_answer=att.answer,
                earned_points=att.earned_points,
                max_points=att.max_points,
                selection_reason=it.selection_reason,
                knowledge_codes=codes,
                knowledge_titles=titles,
                tutor_session_id=tutor_by_attempt.get(att.id),
                adopted_solution=adopted_by_attempt.get(att.id),
                created_at=att.created_at,
            )
        )

    return PracticeSessionCompleteOut(
        session_id=session_obj.id,
        status="completed",
        answered_count=answered_count,
        correct_count=correct_count,
        wrong_count=wrong_count,
        subjective_count=subjective_count,
        wrong_items=wrong_items,
    )


@router.get("/api/practice/wrong-attempts", response_model=list[HistoricalWrongQuestionSummaryOut])
def list_wrong_attempts(
    subject: Subject,
    limit: int = Query(default=20, ge=1, le=50),
    student: str = Depends(require_student),
    db: Session = Depends(get_db),
):
    """列出学生指定学科近期错题记录（含错答与正确答案对照），支持随时与「我的书童」对话复习。"""
    nodes, _ = _load_effective_knowledge_nodes(db, subject)
    name_map = {n["code"]: n["name"] for n in nodes}

    rows = db.execute(
        select(m.AnswerAttempt, m.QuestionVersion)
        .join(m.QuestionVersion, m.QuestionVersion.id == m.AnswerAttempt.question_version_id)
        .join(m.Question, m.Question.id == m.QuestionVersion.question_id)
        .where(
            m.AnswerAttempt.learner_id == student,
            m.Question.subject == subject,
            m.AnswerAttempt.earned_points.is_not(None),
            m.AnswerAttempt.earned_points < m.AnswerAttempt.max_points,
        )
        .order_by(m.AnswerAttempt.created_at.desc(), m.AnswerAttempt.id.desc())
        .limit(limit)
    ).all()

    attempt_ids = [a.id for a, _ in rows]
    tutor_by_attempt: dict[str, str] = {}
    if attempt_ids:
        for ts in db.execute(
            select(m.AiTutorSession).where(m.AiTutorSession.attempt_id.in_(attempt_ids))
        ).scalars().all():
            tutor_by_attempt[ts.attempt_id] = ts.id
    adopted_by_attempt = _load_adopted_solutions_by_attempt(db, attempt_ids)

    out: list[HistoricalWrongQuestionSummaryOut] = []
    for att, v in rows:
        if p2.answer_blocked(db, student, v.question_id):
            continue
        codes, titles = _resolve_question_knowledge(subject, v.knowledge_ids, name_map)
        out.append(
            HistoricalWrongQuestionSummaryOut(
                attempt_id=att.id,
                question_version_id=v.id,
                subject=subject,
                stem=v.stem,
                kind=v.kind,
                options=list(v.options or []),
                student_answer=att.answer,
                correct_answer=v.correct_answer,
                earned_points=att.earned_points,
                max_points=att.max_points,
                selection_reason=None,
                knowledge_codes=codes,
                knowledge_titles=titles,
                tutor_session_id=tutor_by_attempt.get(att.id),
                adopted_solution=adopted_by_attempt.get(att.id),
                created_at=att.created_at,
            )
        )
    return out
