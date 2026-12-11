"""错题 AI 苏格拉底引导会话与采纳方案 API 路由。"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import ai_tutor
from . import models as m
from . import special_training as p2
from .auth import require_student
from .database import get_db
from .learning_evidence import _load_effective_knowledge_nodes, _resolve_question_knowledge
from .schemas import (
    AdoptedSolutionOut,
    TutorMessageIn,
    TutorSessionOut,
    TutorTurnOut,
)

router = APIRouter(tags=["learning"])

def _decode_turn_model(model_used: str | None) -> tuple[str | None, bool]:
    if not model_used:
        return None, False
    if model_used.endswith("[guarded]"):
        raw = model_used[: -len("[guarded]")].strip()
        return (raw or None), True
    return model_used, False


def _extract_adopted_solution(diag: m.AiErrorDiagnosis) -> AdoptedSolutionOut | None:
    if not diag.selected_option_id:
        return None
    for item in list(diag.solutions or []):
        if isinstance(item, dict) and item.get("option_id") == diag.selected_option_id:
            return AdoptedSolutionOut(
                option_id=str(item["option_id"]),
                title=str(item.get("title") or ""),
                approach_focus=str(item.get("approach_focus") or ""),
                action_steps=[str(s) for s in (item.get("action_steps") or []) if str(s).strip()],
                admin_note=diag.admin_note,
                selected_at=diag.selected_at,
            )
    return None


def _load_adopted_solutions_by_attempt(
    db: Session, attempt_ids: list[str]
) -> dict[str, AdoptedSolutionOut]:
    if not attempt_ids:
        return {}
    diags = db.execute(
        select(m.AiErrorDiagnosis).where(
            m.AiErrorDiagnosis.attempt_id.in_(attempt_ids),
            m.AiErrorDiagnosis.selected_option_id.is_not(None),
        )
    ).scalars().all()
    result: dict[str, AdoptedSolutionOut] = {}
    for diag in diags:
        adopted = _extract_adopted_solution(diag)
        if adopted is not None:
            result[diag.attempt_id] = adopted
    return result


def _serialize_tutor_turns(db: Session, tutor_session_id: str) -> tuple[list[TutorTurnOut], str | None]:
    turns = db.execute(
        select(m.AiTutorTurn)
        .where(m.AiTutorTurn.tutor_session_id == tutor_session_id)
        .order_by(m.AiTutorTurn.turn_index.asc())
    ).scalars().all()
    latest_model: str | None = None
    out_turns: list[TutorTurnOut] = []
    for t in turns:
        clean_model, legacy_guarded = _decode_turn_model(t.model_used)
        if clean_model:
            latest_model = clean_model
        out_turns.append(
            TutorTurnOut(
                id=t.id,
                turn_index=t.turn_index,
                role=t.role,
                content=t.content,
                sanitized_guard_triggered=bool(t.sanitized_guard_triggered) or legacy_guarded,
                created_at=t.created_at,
            )
        )
    return out_turns, latest_model


def _serialize_tutor_session(
    db: Session,
    session_obj: m.AiTutorSession,
    stem: str,
    student_answer: str,
    knowledge_titles: list[str],
) -> TutorSessionOut:
    """序列化 AI 错题引导会话与完整对话轮次。"""
    out_turns, latest_model = _serialize_tutor_turns(db, session_obj.id)
    return TutorSessionOut(
        started=True,
        id=session_obj.id,
        attempt_id=session_obj.attempt_id,
        status=session_obj.status,
        model_name=latest_model,
        stem=stem,
        student_answer=student_answer,
        knowledge_titles=knowledge_titles,
        turns=out_turns,
    )


def _load_attempt_context(
    db: Session, student: str, attempt_id: str
) -> tuple[m.AnswerAttempt, m.QuestionVersion, m.Question, list[str]]:
    """校验作答归属并加载题目上下文与学生可读知识点名称。"""
    att = db.get(m.AnswerAttempt, attempt_id)
    if att is None or att.learner_id != student:
        raise HTTPException(status_code=404, detail="attempt not found")
    v = db.get(m.QuestionVersion, att.question_version_id)
    q = db.get(m.Question, v.question_id) if v is not None else None
    if v is None or q is None:
        raise HTTPException(status_code=404, detail="question version not found")
    p2.require_answer_access(db, student, v)
    nodes, _ = _load_effective_knowledge_nodes(db, q.subject)
    name_map = {n["code"]: n["name"] for n in nodes}
    _codes, titles = _resolve_question_knowledge(q.subject, v.knowledge_ids, name_map)
    return att, v, q, titles


@router.get("/api/tutor/attempts/{attempt_id}", response_model=TutorSessionOut)
def get_tutor_for_attempt(
    attempt_id: str,
    student: str = Depends(require_student),
    db: Session = Depends(get_db),
):
    """读取指定作答记录关联的 AI 错题引导对话（尚未发起时返回 started=false）。"""
    att, v, _q, titles = _load_attempt_context(db, student, attempt_id)
    existing = db.execute(
        select(m.AiTutorSession).where(
            m.AiTutorSession.attempt_id == att.id,
            m.AiTutorSession.learner_id == student,
        )
    ).scalar_one_or_none()
    if existing is None:
        return TutorSessionOut(
            started=False,
            attempt_id=att.id,
            stem=v.stem,
            student_answer=att.answer,
            knowledge_titles=titles,
            turns=[],
        )
    return _serialize_tutor_session(db, existing, v.stem, att.answer, titles)


@router.post("/api/tutor/attempts/{attempt_id}/start", status_code=201, response_model=TutorSessionOut)
def start_tutor_for_attempt(
    attempt_id: str,
    student: str = Depends(require_student),
    db: Session = Depends(get_db),
):
    """启动 AI 苏格拉底式错题引导（幂等：已启动直接返回历史对话，绝不直接泄露答案）。"""
    att, v, q, titles = _load_attempt_context(db, student, attempt_id)
    existing = db.execute(
        select(m.AiTutorSession).where(
            m.AiTutorSession.attempt_id == att.id,
            m.AiTutorSession.learner_id == student,
        )
    ).scalar_one_or_none()
    if existing is not None:
        return _serialize_tutor_session(db, existing, v.stem, att.answer, titles)

    system_prompt = ai_tutor.build_socratic_system_prompt(
        subject=q.subject,
        stem=v.stem,
        choices=list(v.options or []),
        student_answer=att.answer,
        correct_answer=v.correct_answer,
        knowledge_titles=titles,
    )
    try:
        reply, sanitized, model_name = ai_tutor.request_socratic_reply(
            system_prompt=system_prompt,
            history_turns=[
                {
                    "role": "user",
                    "content": "我做错了这道题，请先肯定我可能的思考切入点，再提出1个简短的引导性问题帮我自主找出错因。注意绝对不要直接告诉我答案。",
                }
            ],
            correct_answer=v.correct_answer,
            student_answer=att.answer,
            choices=list(v.options or []),
            knowledge_titles=titles,
            hint_level=1,
        )
    except (ai_tutor.AiTutorConfigError, ai_tutor.AiTutorUnavailableError) as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    tutor_session = m.AiTutorSession(
        learner_id=student,
        attempt_id=att.id,
        question_version_id=v.id,
        status="active",
    )
    db.add(tutor_session)
    db.flush()
    db.add(
        m.AiTutorTurn(
            tutor_session_id=tutor_session.id,
            turn_index=1,
            role="assistant",
            content=reply,
            model_used=model_name,
            sanitized_guard_triggered=sanitized,
        )
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        winner = db.execute(
            select(m.AiTutorSession).where(
                m.AiTutorSession.attempt_id == att.id,
                m.AiTutorSession.learner_id == student,
            )
        ).scalar_one_or_none()
        if winner is not None:
            return _serialize_tutor_session(db, winner, v.stem, att.answer, titles)
        raise
    db.refresh(tutor_session)
    return _serialize_tutor_session(db, tutor_session, v.stem, att.answer, titles)


@router.post("/api/tutor/sessions/{tutor_session_id}/message", response_model=TutorSessionOut)
def send_tutor_message(
    tutor_session_id: str,
    payload: TutorMessageIn,
    student: str = Depends(require_student),
    db: Session = Depends(get_db),
):
    """发送学生思考回复并获取 AI 下一轮苏格拉底引导提示。"""
    tutor_session = db.get(m.AiTutorSession, tutor_session_id)
    if tutor_session is None or tutor_session.learner_id != student:
        raise HTTPException(status_code=404, detail="tutor session not found")

    att, v, q, titles = _load_attempt_context(db, student, tutor_session.attempt_id)
    existing_turns = db.execute(
        select(m.AiTutorTurn)
        .where(m.AiTutorTurn.tutor_session_id == tutor_session.id)
        .order_by(m.AiTutorTurn.turn_index.asc())
    ).scalars().all()

    history_turns = [{"role": t.role, "content": t.content} for t in existing_turns]
    user_text = payload.content.strip()
    history_turns.append({"role": "user", "content": user_text})
    assistant_count = sum(1 for t in existing_turns if t.role == "assistant")

    system_prompt = ai_tutor.build_socratic_system_prompt(
        subject=q.subject,
        stem=v.stem,
        choices=list(v.options or []),
        student_answer=att.answer,
        correct_answer=v.correct_answer,
        knowledge_titles=titles,
    )
    try:
        reply, sanitized, model_name = ai_tutor.request_socratic_reply(
            system_prompt=system_prompt,
            history_turns=history_turns,
            correct_answer=v.correct_answer,
            student_answer=att.answer,
            choices=list(v.options or []),
            knowledge_titles=titles,
            hint_level=assistant_count + 1,
        )
    except (ai_tutor.AiTutorConfigError, ai_tutor.AiTutorUnavailableError) as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    next_idx = (existing_turns[-1].turn_index if existing_turns else 0) + 1
    db.add(
        m.AiTutorTurn(
            tutor_session_id=tutor_session.id,
            turn_index=next_idx,
            role="user",
            content=user_text,
            model_used=None,
            sanitized_guard_triggered=False,
        )
    )
    db.add(
        m.AiTutorTurn(
            tutor_session_id=tutor_session.id,
            turn_index=next_idx + 1,
            role="assistant",
            content=reply,
            model_used=model_name,
            sanitized_guard_triggered=sanitized,
        )
    )
    tutor_session.updated_at = datetime.now(timezone.utc)
    db.commit()
    return _serialize_tutor_session(db, tutor_session, v.stem, att.answer, titles)
