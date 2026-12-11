"""学习目标、能力画像、练习计划、断点续答、题库体检与验证 API 路由。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import models as m
from .auth import require_admin, require_student
from .database import get_db
from .guidance import MODEL_VERSION, make_plan, pool_health, summarize
from .learning_api import (
    build_student_validation,
    get_evidence,
)
from .schemas import GoalIn, Subject
from .topic_labels import get_topic_label, get_student_advice

router = APIRouter()

@router.post("/api/goals", status_code=201)
def set_goal(payload: GoalIn, student: str = Depends(require_student), db: Session = Depends(get_db)):
    owner = student
    next_version = (db.scalar(select(func.max(m.Goal.version)).where(m.Goal.learner_id == owner, m.Goal.subject == payload.subject)) or 0) + 1
    g = m.Goal(learner_id=owner, version=next_version, **payload.model_dump())
    db.add(g); db.commit(); db.refresh(g)
    return {"id": g.id, "version": g.version, "status": "recorded"}

@router.get("/api/guidance/profile")
def profile(subject: Subject, student: str = Depends(require_student), db: Session = Depends(get_db)):
    raw_knowledge = summarize(get_evidence(db, student, subject))
    student_knowledge = [
        {
            "topic": get_topic_label(item["knowledge_id"]),
            "sample_size": item["sample_size"],
            "observed_rate": item["observed_rate"],
            "evidence_status": item["evidence_status"],
        }
        for item in raw_knowledge
    ]
    return {"subject": subject, "model_version": MODEL_VERSION, "knowledge": student_knowledge, "score_prediction": None, "school_exam_scores_are_not_equated": True}

@router.get("/api/guidance/plan")
def plan(subject: Subject, student: str = Depends(require_student), db: Session = Depends(get_db)):
    goal = db.execute(select(m.Goal).where(m.Goal.learner_id == student, m.Goal.subject == subject).order_by(m.Goal.version.desc())).scalars().first()
    if goal is None:
        raise HTTPException(409, detail="GOAL_REQUIRED")
    knowledge = [x[0] for x in db.execute(select(m.QuestionVersion.knowledge_ids).join(m.Question).where(m.Question.subject == subject, m.QuestionVersion.status == "published")).all()]

    known_ids = sorted({kid for item in knowledge for kid in item})
    raw_evidence = summarize(get_evidence(db, student, subject))
    evidence_map = {item["knowledge_id"]: item for item in raw_evidence}
    result = make_plan(raw_evidence, goal.target_points, goal.max_points, goal.minutes_per_day, known_ids)

    student_steps = []
    for s in result["steps"]:
        kid = s["knowledge_id"]
        topic = get_topic_label(kid)
        sample_size = evidence_map.get(kid, {}).get("sample_size", 0)
        observed = s.get("observed_rate")
        advice = get_student_advice(s["gap_type"], topic, observed, result["planning_threshold"])
        step_dict = {
            "topic": topic,
            "gap_type": s["gap_type"],
            "action": s["action"],
            "reason": s["reason"],
            "advice": advice,
            "priority": s["priority"],
            "sample_size": sample_size,
        }
        if observed is not None:
            step_dict["observed_rate"] = observed
        student_steps.append(step_dict)

    return {
        "subject": subject,
        "goal_version": goal.version,
        "model_version": result["model_version"],
        "target_mapping_status": result["target_mapping_status"],
        "planning_threshold": result["planning_threshold"],
        "minutes_per_day": result["minutes_per_day"],
        "steps": student_steps,
        "disclaimer": result["disclaimer"],
    }

@router.get("/api/practice/resume")
def resume_item(subject: Subject, student: str = Depends(require_student), db: Session = Depends(get_db)):
    """恢复本科目最近一个未作答的**诊断**曝光（iPad 刷新/重开/切后台后会话可续，未见题不空烧）。
    只读：不新建曝光、不改写历史；该曝光若已作答（或不存在）即返回 item=null。
    仅限 purpose=evaluation：训练取题无状态成本（轮换本身合规），诊断未见题才是稀缺资源。"""
    owner = student
    exp = db.execute(select(m.Exposure)
                     .join(m.QuestionVersion, m.QuestionVersion.id == m.Exposure.question_version_id)
                     .join(m.Question, m.Question.id == m.QuestionVersion.question_id)
                     .where(m.Exposure.learner_id == owner, m.Exposure.purpose == "evaluation", m.Question.subject == subject)
                     .order_by(m.Exposure.shown_at.desc(), m.Exposure.id.desc())).scalars().first()
    if exp is None:
        return {"item": None}
    answered = db.scalar(select(m.AnswerAttempt.id).where(m.AnswerAttempt.exposure_id == exp.id).limit(1)) is not None
    if answered:
        return {"item": None}
    v = db.get(m.QuestionVersion, exp.question_version_id)
    return {"item": {"exposure_id": exp.id, "question_version_id": v.id, "purpose": exp.purpose,
                     "unseen_at_exposure": exp.is_unseen_at_exposure, "stem": v.stem, "kind": v.kind,
                     "group_context": v.group_context, "media_attachment_id": v.media_attachment_id,
                     "options": v.options, "max_points": v.max_points, "subject": subject}}

@router.get("/api/guidance/pool-health")
def pool_health_endpoint(subject: Subject, owner: str = Depends(require_admin), db: Session = Depends(get_db)):
    """题池体检（管理员专属）：按逻辑题的最新已发布版与 owner 曝光记录如实计数（训练轮换与诊断余量）。
    查询形状刻意与 next_item 一致（最新发布版子查询），不引入第二套选题口径。"""
    latest = select(m.QuestionVersion.question_id, func.max(m.QuestionVersion.version).label("version")).where(m.QuestionVersion.status == "published").group_by(m.QuestionVersion.question_id).subquery()
    versions = db.execute(select(m.QuestionVersion).join(m.Question).join(latest, (m.QuestionVersion.question_id == latest.c.question_id) & (m.QuestionVersion.version == latest.c.version)).where(m.Question.subject == subject, m.QuestionVersion.status == "published")).scalars().all()
    counts = dict(db.execute(select(m.Exposure.question_id, func.count()).where(m.Exposure.learner_id == owner).group_by(m.Exposure.question_id)).all())
    entries = [{"question_id": v.question_id, "knowledge_id": kid, "seen": counts.get(v.question_id, 0) > 0}
               for v in versions for kid in (v.knowledge_ids or [])]
    return {"subject": subject, **pool_health(entries)}

@router.get("/api/guidance/validation")
def validation(subject: Subject, student: str = Depends(require_student), db: Session = Depends(get_db)):
    """独立未见题复测的可观察对比；不可比或证据不足绝不宣称涨分。学生端响应移除内部知识点编号。"""
    return build_student_validation(db, student, subject)
