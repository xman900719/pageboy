"""独立练习抽题、作答提交、参考答案与自评 API 路由。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import models as m
from . import special_training as p2
from .auth import require_student
from .database import get_db
from .schemas import AttemptIn, SelfAssessmentIn, Subject

router = APIRouter()

@router.get("/api/practice/next")
def next_item(subject: Subject, purpose: str = Query(default="training", pattern="^(training|evaluation)$"), knowledge_id: str | None = None, student: str = Depends(require_student), db: Session = Depends(get_db)):
    """A returned question is immediately recorded as exposed. Evaluation requires unseen item."""

    if knowledge_id is not None:
        raise HTTPException(status_code=400, detail="KNOWLEDGE_FILTER_FORBIDDEN: 学生端接口禁止使用内部知识点参数筛选")
    owner = student

    latest = select(m.QuestionVersion.question_id, func.max(m.QuestionVersion.version).label("version")).where(m.QuestionVersion.status == "published").group_by(m.QuestionVersion.question_id).subquery()
    versions = db.execute(select(m.QuestionVersion).join(m.Question).join(latest, (m.QuestionVersion.question_id == latest.c.question_id) & (m.QuestionVersion.version == latest.c.version)).where(m.Question.subject == subject, m.QuestionVersion.status == "published").order_by(m.QuestionVersion.created_at, m.QuestionVersion.id)).scalars().all()
    excluded = set(db.scalars(p2.special_question_ids(db)))
    candidates = [v for v in versions if v.question_id not in excluded]


    counts = dict(db.execute(select(m.Exposure.question_id, func.count()).where(m.Exposure.learner_id == owner).group_by(m.Exposure.question_id)).all())
    if purpose == "training":

        ordered = sorted(candidates, key=lambda v: (counts.get(v.question_id, 0), v.created_at, v.id))
    else:

        ordered = [v for v in candidates if counts.get(v.question_id, 0) == 0]
    for v in ordered:
        seen = counts.get(v.question_id, 0) > 0
        exp = m.Exposure(learner_id=owner, question_id=v.question_id, question_version_id=v.id, purpose=purpose, is_unseen_at_exposure=not seen)
        db.add(exp)
        try:
            db.commit()
        except IntegrityError:


            db.rollback()
            if purpose == "evaluation":
                continue
            seen_now = db.execute(select(func.count()).select_from(m.Exposure).where(m.Exposure.learner_id == owner, m.Exposure.question_id == v.question_id)).scalar_one() > 0
            exp = m.Exposure(learner_id=owner, question_id=v.question_id, question_version_id=v.id, purpose=purpose, is_unseen_at_exposure=not seen_now)
            db.add(exp)
            db.commit()
        db.refresh(exp)
        return {"exposure_id": exp.id, "question_version_id": v.id, "purpose": purpose, "unseen_at_exposure": exp.is_unseen_at_exposure, "stem": v.stem, "kind": v.kind, "group_context": v.group_context, "media_attachment_id": v.media_attachment_id, "options": v.options, "max_points": v.max_points, "subject": subject}
    raise HTTPException(404, detail="NO_ELIGIBLE_QUESTION")

@router.post("/api/practice/attempts", status_code=201)
def submit_attempt(payload: AttemptIn, student: str = Depends(require_student), db: Session = Depends(get_db)):
    owner = student
    def resolve_existing(existing):

        if existing.exposure_id != payload.exposure_id or existing.answer != payload.answer or existing.hints_used != payload.hints_used:
            raise HTTPException(409, detail="IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_PAYLOAD")
        return {"id": existing.id, "status": "already_recorded", "earned_points": existing.earned_points, "max_points": existing.max_points, "scoring_origin": existing.scoring_origin}
    existing = db.execute(select(m.AnswerAttempt).where(m.AnswerAttempt.learner_id == owner, m.AnswerAttempt.client_attempt_id == payload.client_attempt_id)).scalar_one_or_none()
    if existing:
        return resolve_existing(existing)
    exp = db.get(m.Exposure, payload.exposure_id)
    if exp is None or exp.learner_id != owner:
        raise HTTPException(404, detail="exposure not found")
    v = db.get(m.QuestionVersion, exp.question_version_id)
    if p2.session_for_exposure(db, exp.id) is not None:
        raise HTTPException(403, detail='P2_USE_SAVED_DRAFT_AND_SEAL')

    if v.kind == "single_choice":
        earned = v.max_points if payload.answer.strip() == v.correct_answer.strip() else 0.0
        origin = "reviewed_answer_key"
    elif v.kind == "short_answer":
        normalize = lambda value: " ".join(value.split()).casefold()
        earned = v.max_points if normalize(payload.answer) == normalize(v.correct_answer) else 0.0
        origin = "reviewed_answer_key"
    else:
        earned = None
        origin = "ungraded_subjective"
    attempt = m.AnswerAttempt(learner_id=owner, client_attempt_id=payload.client_attempt_id, exposure_id=exp.id, question_version_id=v.id, answer=payload.answer, earned_points=earned, max_points=v.max_points, scoring_origin=origin, hints_used=payload.hints_used)
    db.add(attempt)
    try:
        db.commit()
    except IntegrityError:


        db.rollback()
        winner = db.execute(select(m.AnswerAttempt).where(m.AnswerAttempt.learner_id == owner, m.AnswerAttempt.client_attempt_id == payload.client_attempt_id)).scalar_one_or_none()
        if winner is not None:
            return resolve_existing(winner)
        clash = db.execute(select(m.AnswerAttempt.id).where(m.AnswerAttempt.exposure_id == exp.id).limit(1)).first()
        if clash is not None:
            raise HTTPException(409, detail="EXPOSURE_ALREADY_SUBMITTED")
        raise
    db.refresh(attempt)
    return {"id": attempt.id, "status": "recorded", "earned_points": earned, "max_points": v.max_points, "scoring_origin": origin, "evaluation_valid_unseen": exp.purpose == "evaluation" and exp.is_unseen_at_exposure and not payload.hints_used}

@router.get("/api/practice/attempts/{attempt_id}/reference")
def attempt_reference(attempt_id: str, student: str = Depends(require_student), db: Session = Depends(get_db)):
    """主观题参考答案：作答先行才可对答案（以 attempt 存在为门）；非主观不适用。"""
    owner = student
    attempt = db.get(m.AnswerAttempt, attempt_id)
    if attempt is None or attempt.learner_id != owner:
        raise HTTPException(404, detail="attempt not found")
    version = db.get(m.QuestionVersion, attempt.question_version_id)
    p2.require_answer_access(db, owner, version)
    if version.kind != "subjective":
        raise HTTPException(409, detail="REFERENCE_NOT_APPLICABLE")
    return {"reference_answer": version.correct_answer, "max_points": version.max_points}

@router.post("/api/practice/attempts/{attempt_id}/self-assessment", status_code=201)
def record_self_assessment(attempt_id: str, payload: SelfAssessmentIn, student: str = Depends(require_student), db: Session = Depends(get_db)):
    """主观自评为独立来源记录：不改写作答行，一次自评不可更新（INV-04），不进客观证据。"""
    owner = student
    attempt = db.get(m.AnswerAttempt, attempt_id)
    if attempt is None or attempt.learner_id != owner:
        raise HTTPException(404, detail="attempt not found")
    version = db.get(m.QuestionVersion, attempt.question_version_id)
    p2.require_answer_access(db, owner, version)
    if version.kind != "subjective":
        raise HTTPException(409, detail="SELF_ASSESSMENT_NOT_APPLICABLE")
    if p2.session_for_exposure(db, attempt.exposure_id) is not None:
        raise HTTPException(403, detail='P2_STEP_SELF_CHECK_REQUIRED')
    if payload.self_earned_points > attempt.max_points:
        raise HTTPException(422, detail="self_earned_points exceeds max_points")
    if db.scalar(select(m.SelfAssessment).where(m.SelfAssessment.attempt_id == attempt.id)) is not None:
        raise HTTPException(409, detail="SELF_ASSESSMENT_ALREADY_RECORDED")
    record = m.SelfAssessment(attempt_id=attempt.id, learner_id=owner, self_earned_points=payload.self_earned_points,
                              max_points=attempt.max_points, scoring_origin="self_assessment")
    db.add(record)
    try:
        db.commit()
    except IntegrityError:

        db.rollback()
        if db.scalar(select(m.SelfAssessment).where(m.SelfAssessment.attempt_id == attempt.id)) is not None:
            raise HTTPException(409, detail="SELF_ASSESSMENT_ALREADY_RECORDED")
        raise
    db.refresh(record)
    return {"id": record.id, "attempt_id": record.attempt_id, "self_earned_points": record.self_earned_points,
            "max_points": record.max_points, "scoring_origin": record.scoring_origin}

@router.get("/api/practice/attempts")
def list_attempts(subject: Subject, student: str = Depends(require_student), db: Session = Depends(get_db)):
    """评分来源溯源列表：作答行 origin 与自评记录并列可审计；自评不进 get_evidence/profile。"""
    owner = student
    rows = db.execute(select(m.AnswerAttempt, m.QuestionVersion, m.Exposure)
                      .join(m.QuestionVersion, m.QuestionVersion.id == m.AnswerAttempt.question_version_id)
                      .join(m.Question, m.Question.id == m.QuestionVersion.question_id)
                      .join(m.Exposure, m.Exposure.id == m.AnswerAttempt.exposure_id)
                      .where(m.AnswerAttempt.learner_id == owner, m.Question.subject == subject)
                      .order_by(m.AnswerAttempt.created_at.desc(), m.AnswerAttempt.id.desc())).all()
    assessments = {}
    if rows:
        records = db.scalars(select(m.SelfAssessment).where(m.SelfAssessment.attempt_id.in_([row[0].id for row in rows]))).all()
        assessments = {record.attempt_id: record for record in records}
    return [{"id": attempt.id, "question_version_id": attempt.question_version_id, "purpose": exposure.purpose,
             "kind": version.kind, "answer": attempt.answer, "earned_points": attempt.earned_points,
             "max_points": attempt.max_points, "scoring_origin": attempt.scoring_origin, "hints_used": attempt.hints_used,
             "self_assessment": ({"id": record.id, "self_earned_points": record.self_earned_points,
                                  "max_points": record.max_points, "scoring_origin": record.scoring_origin}
                                 if (record := assessments.get(attempt.id)) is not None else None),
             "created_at": attempt.created_at}
            for attempt, version, exposure in rows]
