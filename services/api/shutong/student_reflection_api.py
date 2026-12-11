"""学生端校考失分复盘、评分标准诊断与「书童陪你想」教练 API 路由。"""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import ai_tutor
from . import models as m
from . import private_files as files
from .auth import require_student
from .database import get_db
from .guidance import question_label_sort_key
from .learning_evidence import _load_effective_knowledge_nodes
from .school_paper_parser import (
    audit_reflection_with_deepseek,
    format_structured_reflection_note,
    parse_structured_reflection_note,
    validate_reflection_not_perfunctory,
)
from .schemas import (
    SchoolCoachDraftOut,
    SchoolCoachMessageIn,
    SchoolCoachSessionOut,
    SchoolCoachStartIn,
    SchoolCoachTurnOut,
    SchoolExamSubject,
    StudentAnswerDraftIn,
    StudentRubricDiagnoseIn,
    StudentRubricDraftIn,
    StudentSchoolReflectionItemOut,
    StudentSchoolReflectionsResponseOut,
    StudentSchoolReflectionSubmitIn,
)
from .taxonomy_bridge import resolve_question_to_candidate_codes
from .topic_labels import get_topic_label

router = APIRouter(tags=["learning"])

_ETHICS_STUDENT_TOPICS = {
    "ethics.general": "道法综合主题",
    "ethics.law_citizenship": "法治与公民权利义务",
    "ethics.national_values": "家国情怀与核心价值观",
}
_SCHOOL_SUBJECTS_ORDER = ("math", "chinese", "english", "physics", "ethics")

def _resolve_reflection_subject(exam_subject: str, knowledge_id: str) -> str:
    """若场次为全科档案（all），根据知识点前缀推断单科学科。"""
    if exam_subject != "all":
        return exam_subject
    kid = str(knowledge_id or "").strip().lower()
    for prefix, subj in (
        ("math", "math"),
        ("chinese", "chinese"),
        ("english", "english"),
        ("physics", "physics"),
        ("ethics", "ethics"),
    ):
        if kid.startswith(f"{prefix}.") or kid.startswith(f"{prefix}_"):
            return subj
    return "all"


def _resolve_student_school_topic(subject: str, knowledge_id: str, name_map: dict[str, str]) -> str:
    """将校考内部知识点编码安全映射为面向学生的自然语言考点名称，绝不泄露内部编码。"""
    kid = str(knowledge_id or "").strip()
    if kid in _ETHICS_STUDENT_TOPICS:
        return _ETHICS_STUDENT_TOPICS[kid]
    if not kid or kid == "unmapped":
        return "校考待分类考点"
    if kid in name_map:
        return name_map[kid]
    mapped_codes = resolve_question_to_candidate_codes(subject, [kid])
    for code in mapped_codes:
        if code in name_map:
            return name_map[code]
    return get_topic_label(kid)


@router.get("/api/student/school-exam-reflections", response_model=StudentSchoolReflectionsResponseOut)
def list_student_school_exam_reflections(
    subject: SchoolExamSubject | None = None,
    student: str = Depends(require_student),
    db: Session = Depends(get_db),
):
    """列出学生本人已确认校考失分小题及复盘状态（严格隔离内部 knowledge_id）。"""
    rows = db.execute(
        select(m.SchoolExamItem, m.SchoolExam)
        .join(m.SchoolExam, m.SchoolExam.id == m.SchoolExamItem.school_exam_id)
        .where(
            m.SchoolExam.learner_id == student,
            m.SchoolExamItem.confirmed_by_user.is_(True),
            m.SchoolExamItem.scope_excluded.is_(False),
            m.SchoolExamItem.max_points > 0,
            m.SchoolExamItem.earned_points < m.SchoolExamItem.max_points,
        )
    ).all()

    pending_counts: dict[str, int] = {sub: 0 for sub in _SCHOOL_SUBJECTS_ORDER}
    filtered_rows: list[tuple[m.SchoolExamItem, m.SchoolExam, dict]] = []

    for item, exam in rows:
        parsed = parse_structured_reflection_note(item.error_note, item.error_category, is_lost=True)
        effective_subject = _resolve_reflection_subject(exam.subject, item.knowledge_id)
        if parsed["reflection_status"] in {"pending", "needs_revision"}:
            pending_counts[effective_subject] = pending_counts.get(effective_subject, 0) + 1
        if subject is None or exam.subject == subject or effective_subject == subject or exam.subject == "all":
            filtered_rows.append((item, exam, parsed))

    nodes_cache: dict[str, tuple[list[dict], dict[str, str]]] = {}
    out_items: list[StudentSchoolReflectionItemOut] = []

    item_ids = [pair[0].id for pair in filtered_rows]
    exam_ids = list({pair[1].id for pair in filtered_rows})
    assets_by_item: dict[str, list[dict[str, Any]]] = {}
    shared_assets_by_exam_group: dict[tuple[str, str], dict[str, Any]] = {}
    if exam_ids:
        asset_rows = db.execute(
            select(m.SchoolExamItemAsset).where(m.SchoolExamItemAsset.school_exam_id.in_(exam_ids))
        ).scalars().all()
        for ar in asset_rows:
            safe_meta = {
                "id": ar.id,
                "asset_kind": ar.asset_kind,
                "material_group_key": ar.material_group_key,
                "material_text": ar.material_text,
                "bbox_json": ar.bbox_json,
                "batch_id": ar.batch_id,
            }
            if ar.school_exam_item_id:
                assets_by_item.setdefault(ar.school_exam_item_id, []).append(safe_meta)
            elif ar.material_group_key:
                shared_assets_by_exam_group[(ar.school_exam_id, ar.material_group_key)] = safe_meta

    coach_turn_counts: dict[str, int] = {}
    if item_ids:
        cnt_rows = db.execute(
            select(
                m.SchoolReflectionCoachSession.school_exam_item_id,
                func.count(m.SchoolReflectionCoachTurn.id),
            )
            .join(
                m.SchoolReflectionCoachTurn,
                m.SchoolReflectionCoachTurn.session_id == m.SchoolReflectionCoachSession.id,
            )
            .where(m.SchoolReflectionCoachSession.school_exam_item_id.in_(item_ids))
            .group_by(m.SchoolReflectionCoachSession.school_exam_item_id)
        ).all()
        coach_turn_counts = {str(r[0]): int(r[1]) for r in cnt_rows}

    filtered_rows.sort(
        key=lambda pair: (
            -(pair[1].exam_date.toordinal() if pair[1].exam_date else 0),
            pair[1].id,
            question_label_sort_key(pair[0].question_label),
        )
    )

    for item, exam, parsed in filtered_rows:
        effective_subject = _resolve_reflection_subject(exam.subject, item.knowledge_id)
        if effective_subject not in nodes_cache:
            nodes, _ = _load_effective_knowledge_nodes(db, effective_subject)
            nodes_cache[effective_subject] = (nodes, {n["code"]: n["name"] for n in nodes})
        _nodes, name_map = nodes_cache[effective_subject]
        is_stem_confirmed = item.stem_state == "confirmed" and bool(item.stem_text)
        stem_excerpt = item.stem_text if is_stem_confirmed else None
        student_answer_excerpt = (
            item.student_answer_text if is_stem_confirmed and item.student_answer_text else None
        )
        correct_answer_excerpt = (
            item.correct_answer_text if is_stem_confirmed and item.correct_answer_text else None
        )

        item_assets = list(assets_by_item.get(item.id, []))
        sm_grp = (item.structured_content or {}).get("shared_material_group")
        if sm_grp and (exam.id, sm_grp) in shared_assets_by_exam_group:
            item_assets.append(shared_assets_by_exam_group[(exam.id, sm_grp)])

        is_math_func = effective_subject == "math" and "func" in str(item.knowledge_id or "").lower()
        if is_math_func:
            training_entry_mode = "math_function"
            boundary_label = "支持数学函数专项（含限时独立未见题 85% Step Rubric 检验，需保留题池发布）"
        elif effective_subject == "ethics":
            training_entry_mode = "ethics_open_book"
            boundary_label = "支持道法开卷四步训练与教材索引自检（暂无限时独立达标检验）"
        else:
            training_entry_mode = "practice_view_only"
            boundary_label = "支持知识点定向练习与自评（暂无独立检验题池，不将普通练习认定为能力达标）"

        rubric_obj = item.reflection_rubric or {}
        capability_boundary = {
            "reflection_completed": parsed["reflection_status"] == "completed",
            "targeted_correction_completed": bool(rubric_obj.get("correction_completed_at")),
            "targeted_practice_completed": False,
            "independent_verification_passed": None,
            "independent_verification_supported": is_math_func,
            "training_entry_mode": training_entry_mode,
            "boundary_label": boundary_label,
        }

        out_items.append(
            StudentSchoolReflectionItemOut(
                item_id=item.id,
                exam_id=exam.id,
                subject=effective_subject,
                exam_title=exam.title,
                exam_date=str(exam.exam_date),
                question_label=item.question_label,
                topic=_resolve_student_school_topic(effective_subject, item.knowledge_id, name_map),
                earned_points=item.earned_points,
                max_points=item.max_points,
                lost_points=round(max(0.0, item.max_points - item.earned_points), 2),
                stem_excerpt=stem_excerpt,
                student_answer_excerpt=student_answer_excerpt,
                correct_answer_excerpt=correct_answer_excerpt,
                reflection_status=parsed["reflection_status"],
                error_category=item.error_category,
                stuck_point=parsed["stuck_point"],
                fix_strategy=parsed["fix_strategy"],
                return_reason=parsed["return_reason"],
                coach_turn_count=coach_turn_counts.get(item.id, 0),
                question_kind=item.question_kind,
                structured_content=item.structured_content,
                answer_states=item.answer_states,
                reflection_rubric=item.reflection_rubric,
                assets=item_assets,
                capability_boundary=capability_boundary,
            )
        )

    return StudentSchoolReflectionsResponseOut(
        items=out_items,
        pending_counts_by_subject=pending_counts,
        total_pending=sum(pending_counts.values()),
    )


@router.get("/api/student/school-exam-reflections/{item_id}/assets/{asset_id}")
def get_student_school_exam_item_asset(
    item_id: str,
    asset_id: str,
    student: str = Depends(require_student),
    db: Session = Depends(get_db),
):
    """学生端安全读取单题派生图片（本人+非听口鉴权；原题图表须过 stem_state 确认门禁，绝不暴露原卷或 storage_key）。"""
    item = db.get(m.SchoolExamItem, item_id)
    if item is None or item.scope_excluded or not item.confirmed_by_user:
        raise HTTPException(status_code=404, detail="item not found")
    exam = db.get(m.SchoolExam, item.school_exam_id)
    if exam is None or exam.learner_id != student:
        raise HTTPException(status_code=404, detail="item not found")

    asset = db.get(m.SchoolExamItemAsset, asset_id)
    if asset is None or asset.school_exam_id != exam.id:
        raise HTTPException(status_code=404, detail="asset not found")
    if asset.school_exam_item_id not in (None, item.id) or not asset.storage_key:
        raise HTTPException(status_code=404, detail="asset not found")

    if asset.asset_kind in ("stem_figure", "stem_fallback_crop", "shared_material"):
        if item.stem_state != "confirmed":
            raise HTTPException(status_code=403, detail="STEM_NOT_CONFIRMED")

    path = files.blob_path(asset.storage_key)
    if not path.exists():
        raise HTTPException(status_code=404, detail="asset file missing")
    return Response(content=path.read_bytes(), media_type="image/png")


@router.put("/api/student/school-exam-reflections/{item_id}/answer-draft")
def update_student_school_exam_answer_draft(
    item_id: str,
    payload: StudentAnswerDraftIn,
    student: str = Depends(require_student),
    db: Session = Depends(get_db),
):
    """学生端填写/暂存/双层核验或申请人工确认主观题正确答案（绝不覆盖官方答案）。"""
    item, exam, topic = _load_owned_lost_school_item(db, item_id, student)
    states = dict(item.answer_states or {})
    if states.get("correct_answer_source") == "k12100" and states.get("correct_answer_state") == "verified_official":
        raise HTTPException(status_code=409, detail="OFFICIAL_ANSWER_ALREADY_VERIFIED")

    candidate = (payload.correct_answer_text or "").strip() or None
    if payload.action == "save_draft":
        if candidate is not None:
            item.correct_answer_text = candidate
        states["correct_answer_state"] = "draft" if candidate else "missing"
        states["correct_answer_source"] = "student_draft"
    elif payload.action == "request_manual_confirm":
        if candidate is not None:
            item.correct_answer_text = candidate
        states["correct_answer_state"] = "pending_manual_confirm"
        states["correct_answer_source"] = "student_draft"
    elif payload.action == "verify":
        if not candidate:
            raise HTTPException(status_code=422, detail="CORRECT_ANSWER_REQUIRED")
        item.correct_answer_text = candidate
        effective_subject = _resolve_reflection_subject(exam.subject, item.knowledge_id)
        verify_res = ai_tutor.verify_student_correct_answer_draft(
            subject=effective_subject,
            stem_text=item.stem_text,
            candidate_answer=candidate,
            topic=topic,
        )
        states["correct_answer_source"] = "student_draft"
        states["correct_answer_verify"] = verify_res
        if verify_res["status"] == "passed":
            states["correct_answer_state"] = "verified_ai"
        elif verify_res["status"] == "rejected":
            states["correct_answer_state"] = "rejected"
        else:
            states["correct_answer_state"] = "pending_manual_confirm"

    item.answer_states = states
    db.commit()
    db.refresh(item)
    return {
        "item_id": item.id,
        "correct_answer_text": item.correct_answer_text,
        "answer_states": item.answer_states,
    }


_VERIFIED_ANSWER_STATES = {"verified_official", "verified_ai", "verified_manual"}


def _has_verified_correct_answer(item: m.SchoolExamItem) -> bool:
    ans_state = (item.answer_states or {}).get("correct_answer_state")
    return bool(item.correct_answer_text and item.correct_answer_text.strip() and ans_state in _VERIFIED_ANSWER_STATES)


@router.post("/api/student/school-exam-reflections/{item_id}/rubric-diagnose")
def diagnose_student_school_exam_rubric(
    item_id: str,
    payload: StudentRubricDiagnoseIn | None = None,
    student: str = Depends(require_student),
    db: Session = Depends(get_db),
):
    """生成兼容 P2 validate_rubric 契约的单题采分点对照诊断与针对性薄弱点纠错任务。"""
    item, exam, _topic = _load_owned_lost_school_item(db, item_id, student)
    if item.question_kind == "subjective" and not _has_verified_correct_answer(item):
        raise HTTPException(status_code=409, detail="ANSWER_VERIFICATION_REQUIRED")
    opts = payload or StudentRubricDiagnoseIn()
    effective_subject = _resolve_reflection_subject(exam.subject, item.knowledge_id)
    rubric_payload = ai_tutor.build_p2_compatible_reflection_rubric(
        subject=effective_subject,
        stem_text=item.stem_text,
        student_answer=item.student_answer_text,
        correct_answer=item.correct_answer_text,
        max_points=item.max_points,
        earned_points=item.earned_points,
        rubric_source=opts.rubric_source,
        official_rubric=opts.official_rubric,
    )
    item.reflection_rubric = rubric_payload
    db.commit()
    db.refresh(item)
    return {"item_id": item.id, "reflection_rubric": item.reflection_rubric}


@router.put("/api/student/school-exam-reflections/{item_id}/rubric-draft")
def update_student_school_exam_rubric_draft(
    item_id: str,
    payload: StudentRubricDraftIn,
    student: str = Depends(require_student),
    db: Session = Depends(get_db),
):
    """暂存或完成采分点自检与针对性薄弱点纠错任务。"""
    item, _exam, _topic = _load_owned_lost_school_item(db, item_id, student)
    rubric_obj = dict(item.reflection_rubric or {})
    if not rubric_obj:
        raise HTTPException(status_code=409, detail="RUBRIC_DIAGNOSIS_REQUIRED")
    if payload.step_evaluations:
        rubric_obj["step_evaluations"] = payload.step_evaluations
    if payload.targeted_tasks:
        rubric_obj["targeted_tasks"] = payload.targeted_tasks
    if payload.mark_correction_completed:
        rubric_obj["correction_completed_at"] = datetime.now(timezone.utc).isoformat()
    item.reflection_rubric = rubric_obj
    db.commit()
    db.refresh(item)
    return {"item_id": item.id, "reflection_rubric": item.reflection_rubric}


@router.post("/api/student/school-exam-reflections/{item_id}", response_model=StudentSchoolReflectionItemOut)
def submit_student_school_exam_reflection(
    item_id: str,
    payload: StudentSchoolReflectionSubmitIn,
    student: str = Depends(require_student),
    db: Session = Depends(get_db),
):
    """学生端提交校考失分题错因分类与双栏防敷衍复盘（本地硬规则 + DeepSeek 语义把关）。"""
    item = db.get(m.SchoolExamItem, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="item not found")
    exam = db.get(m.SchoolExam, item.school_exam_id)
    if exam is None or exam.learner_id != student or item.scope_excluded:
        raise HTTPException(status_code=404, detail="item not found")
    if not item.confirmed_by_user:
        raise HTTPException(status_code=409, detail="SCHOOL_ITEM_NOT_CONFIRMED")
    if item.earned_points >= item.max_points:
        raise HTTPException(status_code=422, detail="FULL_SCORE_ITEM_HAS_NO_ERROR_CATEGORY")


    if item.question_kind == "subjective":
        if not _has_verified_correct_answer(item):
            raise HTTPException(status_code=409, detail="ANSWER_VERIFICATION_REQUIRED")
        rubric_obj = item.reflection_rubric or {}
        if not rubric_obj.get("correction_completed_at"):
            raise HTTPException(status_code=409, detail="TARGETED_CORRECTION_REQUIRED")


    local_err = validate_reflection_not_perfunctory(payload.stuck_point, payload.fix_strategy)
    if local_err is not None:
        raise HTTPException(status_code=422, detail=f"REFLECTION_TOO_PERFUNCTORY: {local_err}")

    effective_subject = _resolve_reflection_subject(exam.subject, item.knowledge_id)
    nodes, _ = _load_effective_knowledge_nodes(db, effective_subject)
    name_map = {n["code"]: n["name"] for n in nodes}
    topic = _resolve_student_school_topic(effective_subject, item.knowledge_id, name_map)
    is_stem_confirmed = item.stem_state == "confirmed" and bool(item.stem_text)
    stem_excerpt = item.stem_text if is_stem_confirmed else None
    student_answer_excerpt = (
        item.student_answer_text if is_stem_confirmed and item.student_answer_text else None
    )
    correct_answer_excerpt = (
        item.correct_answer_text if is_stem_confirmed and item.correct_answer_text else None
    )


    passed, coach_feedback, audit_mode = audit_reflection_with_deepseek(
        subject=effective_subject,
        topic=topic,
        question_label=item.question_label,
        stem_excerpt=stem_excerpt,
        error_category=payload.error_category,
        stuck_point=payload.stuck_point,
        fix_strategy=payload.fix_strategy,
    )
    if not passed:
        raise HTTPException(
            status_code=422,
            detail=f"REFLECTION_AI_COACH_REJECTED: {coach_feedback or '请进一步补充具体出错步骤与改进对策。'}",
        )

    item.error_category = payload.error_category
    item.error_note = format_structured_reflection_note(payload.stuck_point, payload.fix_strategy)
    db.commit()
    db.refresh(item)

    parsed = parse_structured_reflection_note(item.error_note, item.error_category, is_lost=True)
    return StudentSchoolReflectionItemOut(
        item_id=item.id,
        exam_id=exam.id,
        subject=effective_subject,
        exam_title=exam.title,
        exam_date=str(exam.exam_date),
        question_label=item.question_label,
        topic=topic,
        earned_points=item.earned_points,
        max_points=item.max_points,
        lost_points=round(max(0.0, item.max_points - item.earned_points), 2),
        stem_excerpt=stem_excerpt,
        student_answer_excerpt=student_answer_excerpt,
        correct_answer_excerpt=correct_answer_excerpt,
        reflection_status=parsed["reflection_status"],
        error_category=item.error_category,
        stuck_point=parsed["stuck_point"],
        fix_strategy=parsed["fix_strategy"],
        return_reason=parsed["return_reason"],
        ai_audit_mode=audit_mode,
    )


_SCHOOL_COACH_MAX_USER_TURNS = 12


def _load_owned_lost_school_item(
    db: Session, item_id: str, learner_id: str
) -> tuple[m.SchoolExamItem, m.SchoolExam, str]:
    """校验归属且必须为已确认失分小题，同时安全映射自然语言考点（绝不泄露内部编码）。"""
    item = db.get(m.SchoolExamItem, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="item not found")
    exam = db.get(m.SchoolExam, item.school_exam_id)
    if exam is None or exam.learner_id != learner_id or item.scope_excluded:
        raise HTTPException(status_code=404, detail="item not found")
    if not item.confirmed_by_user:
        raise HTTPException(status_code=409, detail="SCHOOL_ITEM_NOT_CONFIRMED")
    if item.earned_points >= item.max_points:
        raise HTTPException(status_code=422, detail="FULL_SCORE_ITEM_HAS_NO_ERROR_CATEGORY")
    effective_subject = _resolve_reflection_subject(exam.subject, item.knowledge_id)
    nodes, _ = _load_effective_knowledge_nodes(db, effective_subject)
    name_map = {n["code"]: n["name"] for n in nodes}
    topic = _resolve_student_school_topic(effective_subject, item.knowledge_id, name_map)
    return item, exam, topic


def serialize_school_coach_session(
    db: Session,
    item_id: str,
    session_obj: m.SchoolReflectionCoachSession | None,
) -> SchoolCoachSessionOut:
    """序列化校考「书童陪你想」会话状态与历史轮次。"""
    if session_obj is None:
        return SchoolCoachSessionOut(
            id=None,
            item_id=item_id,
            started=False,
            status="inactive",
            user_turn_count=0,
            max_user_turns=_SCHOOL_COACH_MAX_USER_TURNS,
            can_summarize=False,
            draft_summary=None,
            turns=[],
        )
    turns = db.execute(
        select(m.SchoolReflectionCoachTurn)
        .where(m.SchoolReflectionCoachTurn.session_id == session_obj.id)
        .order_by(m.SchoolReflectionCoachTurn.turn_index.asc())
    ).scalars().all()
    user_turns = [t for t in turns if t.role == "user"]
    effective_user_chars = sum(len(re.findall(r"[\u4e00-\u9fffA-Za-z]", t.content or "")) for t in user_turns)
    draft_obj: SchoolCoachDraftOut | None = None
    if isinstance(session_obj.draft_summary, dict):
        raw_cat = session_obj.draft_summary.get("error_category")
        draft_obj = SchoolCoachDraftOut(
            error_category=raw_cat if raw_cat in {"concept", "calculation", "reading", "method", "norm", "other"} else None,
            stuck_point=str(session_obj.draft_summary.get("stuck_point") or ""),
            fix_strategy=str(session_obj.draft_summary.get("fix_strategy") or ""),
            ready=bool(session_obj.draft_summary.get("ready")),
        )
    return SchoolCoachSessionOut(
        id=session_obj.id,
        item_id=item_id,
        started=len(turns) > 0,
        status=session_obj.status,
        user_turn_count=len(user_turns),
        max_user_turns=_SCHOOL_COACH_MAX_USER_TURNS,
        can_summarize=len(user_turns) >= 2 and effective_user_chars >= 10,
        draft_summary=draft_obj,
        turns=[
            SchoolCoachTurnOut(
                id=t.id,
                turn_index=t.turn_index,
                role="assistant" if t.role == "assistant" else "user",
                content=t.content,
                model_used=t.model_used,
                sanitized_guard_triggered=bool(t.sanitized_guard_triggered),
                created_at=t.created_at.isoformat() if t.created_at else "",
            )
            for t in turns
        ],
    )


@router.get("/api/student/school-exam-reflections/{item_id}/coach", response_model=SchoolCoachSessionOut)
def get_student_school_reflection_coach(
    item_id: str,
    student: str = Depends(require_student),
    db: Session = Depends(get_db),
):
    """只读读取校考失分题的「书童陪你想」历史对话（零 AI 调用）。"""
    _load_owned_lost_school_item(db, item_id, student)
    session_obj = db.execute(
        select(m.SchoolReflectionCoachSession).where(
            m.SchoolReflectionCoachSession.school_exam_item_id == item_id,
            m.SchoolReflectionCoachSession.learner_id == student,
        )
    ).scalar_one_or_none()
    return serialize_school_coach_session(db, item_id, session_obj)


@router.post("/api/student/school-exam-reflections/{item_id}/coach/start", response_model=SchoolCoachSessionOut)
def start_student_school_reflection_coach(
    item_id: str,
    payload: SchoolCoachStartIn | None = None,
    student: str = Depends(require_student),
    db: Session = Depends(get_db),
):
    """幂等开启「书童陪你想」对话；若已有轮次则直接恢复，绝不重复调用 AI。"""
    item, exam, topic = _load_owned_lost_school_item(db, item_id, student)
    session_obj = db.execute(
        select(m.SchoolReflectionCoachSession).where(
            m.SchoolReflectionCoachSession.school_exam_item_id == item_id,
            m.SchoolReflectionCoachSession.learner_id == student,
        )
    ).scalar_one_or_none()

    if session_obj is not None:
        existing_out = serialize_school_coach_session(db, item_id, session_obj)
        if existing_out.started:
            return existing_out

    is_stem_confirmed = item.stem_state == "confirmed" and bool(item.stem_text)
    confirmed_stem = item.stem_text if is_stem_confirmed else None
    confirmed_ans = item.student_answer_text if (is_stem_confirmed and item.student_answer_text) else None
    scene_hint = payload.scene_hint if payload else None

    system_prompt = ai_tutor.build_school_reflection_coach_prompt(
        subject=exam.subject,
        topic=topic,
        question_label=item.question_label,
        earned_points=item.earned_points,
        max_points=item.max_points,
        stem_text=confirmed_stem,
        student_answer_text=confirmed_ans,
        scene_hint=scene_hint,
    )
    opener_trigger = (
        "请用温和自然的口吻向学生打个招呼，结合题目与考点提出第 1 个容易回答的小问题，陪他开始复盘这道题。"
        if confirmed_stem
        else "当前系统尚未录入原卷题干，请温和向学生打招呼并说明你暂时看不到原题，请他先用一句话说说这题考什么、当时第一步是怎么想的。"
    )
    try:
        reply_text, guard_triggered, model_used = ai_tutor.request_school_reflection_coach_reply(
            system_prompt=system_prompt,
            history_turns=[{"role": "user", "content": opener_trigger}],
            topic=topic,
            has_stem=bool(confirmed_stem),
        )
    except ai_tutor.AiTutorConfigError as exc:
        raise HTTPException(status_code=503, detail="COACH_NOT_CONFIGURED") from exc
    except ai_tutor.AiTutorUnavailableError as exc:
        raise HTTPException(status_code=503, detail=f"COACH_UNAVAILABLE: {exc}") from exc

    if session_obj is None:
        session_obj = m.SchoolReflectionCoachSession(
            learner_id=student,
            school_exam_item_id=item_id,
            status="active",
        )
        db.add(session_obj)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            existing = db.execute(
                select(m.SchoolReflectionCoachSession).where(
                    m.SchoolReflectionCoachSession.school_exam_item_id == item_id,
                    m.SchoolReflectionCoachSession.learner_id == student,
                )
            ).scalar_one_or_none()
            return serialize_school_coach_session(db, item_id, existing)

    db.add(
        m.SchoolReflectionCoachTurn(
            session_id=session_obj.id,
            turn_index=0,
            role="assistant",
            content=reply_text,
            model_used=model_used,
            sanitized_guard_triggered=guard_triggered,
        )
    )
    session_obj.updated_at = m.now()
    db.commit()
    return serialize_school_coach_session(db, item_id, session_obj)


@router.post("/api/student/school-exam-reflections/{item_id}/coach/message", response_model=SchoolCoachSessionOut)
def send_student_school_reflection_coach_message(
    item_id: str,
    payload: SchoolCoachMessageIn,
    student: str = Depends(require_student),
    db: Session = Depends(get_db),
):
    """学生在「书童陪你想」中追加一条发言，返回书童最新引导追问（单题上限 12 轮用户发言）。"""
    item, exam, topic = _load_owned_lost_school_item(db, item_id, student)
    session_obj = db.execute(
        select(m.SchoolReflectionCoachSession).where(
            m.SchoolReflectionCoachSession.school_exam_item_id == item_id,
            m.SchoolReflectionCoachSession.learner_id == student,
        )
    ).scalar_one_or_none()
    if session_obj is None:
        session_obj = m.SchoolReflectionCoachSession(
            learner_id=student,
            school_exam_item_id=item_id,
            status="active",
        )
        db.add(session_obj)
        db.flush()

    existing_turns = db.execute(
        select(m.SchoolReflectionCoachTurn)
        .where(m.SchoolReflectionCoachTurn.session_id == session_obj.id)
        .order_by(m.SchoolReflectionCoachTurn.turn_index.asc())
    ).scalars().all()
    user_turn_count = sum(1 for t in existing_turns if t.role == "user")
    if user_turn_count >= _SCHOOL_COACH_MAX_USER_TURNS:
        raise HTTPException(status_code=409, detail="COACH_TURN_LIMIT_REACHED")

    is_stem_confirmed = item.stem_state == "confirmed" and bool(item.stem_text)
    confirmed_stem = item.stem_text if is_stem_confirmed else None
    confirmed_ans = item.student_answer_text if (is_stem_confirmed and item.student_answer_text) else None

    system_prompt = ai_tutor.build_school_reflection_coach_prompt(
        subject=exam.subject,
        topic=topic,
        question_label=item.question_label,
        earned_points=item.earned_points,
        max_points=item.max_points,
        stem_text=confirmed_stem,
        student_answer_text=confirmed_ans,
    )
    history = [{"role": t.role, "content": t.content} for t in existing_turns]
    history.append({"role": "user", "content": payload.content})

    try:
        reply_text, guard_triggered, model_used = ai_tutor.request_school_reflection_coach_reply(
            system_prompt=system_prompt,
            history_turns=history,
            topic=topic,
            has_stem=bool(confirmed_stem),
        )
    except ai_tutor.AiTutorConfigError as exc:
        raise HTTPException(status_code=503, detail="COACH_NOT_CONFIGURED") from exc
    except ai_tutor.AiTutorUnavailableError as exc:
        raise HTTPException(status_code=503, detail=f"COACH_UNAVAILABLE: {exc}") from exc

    next_index = (existing_turns[-1].turn_index + 1) if existing_turns else 0
    db.add(
        m.SchoolReflectionCoachTurn(
            session_id=session_obj.id,
            turn_index=next_index,
            role="user",
            content=payload.content,
        )
    )
    db.add(
        m.SchoolReflectionCoachTurn(
            session_id=session_obj.id,
            turn_index=next_index + 1,
            role="assistant",
            content=reply_text,
            model_used=model_used,
            sanitized_guard_triggered=guard_triggered,
        )
    )
    session_obj.updated_at = m.now()
    db.commit()
    return serialize_school_coach_session(db, item_id, session_obj)


@router.post("/api/student/school-exam-reflections/{item_id}/coach/summarize", response_model=SchoolCoachSessionOut)
def summarize_student_school_reflection_coach(
    item_id: str,
    student: str = Depends(require_student),
    db: Session = Depends(get_db),
):
    """基于学生真实对话忠实整理提醒卡草稿（至少 2 轮学生发言，绝不自动提交复盘）。"""
    item, exam, topic = _load_owned_lost_school_item(db, item_id, student)
    session_obj = db.execute(
        select(m.SchoolReflectionCoachSession).where(
            m.SchoolReflectionCoachSession.school_exam_item_id == item_id,
            m.SchoolReflectionCoachSession.learner_id == student,
        )
    ).scalar_one_or_none()
    if session_obj is None:
        raise HTTPException(status_code=422, detail="COACH_DIALOGUE_TOO_SHORT")

    turns = db.execute(
        select(m.SchoolReflectionCoachTurn)
        .where(m.SchoolReflectionCoachTurn.session_id == session_obj.id)
        .order_by(m.SchoolReflectionCoachTurn.turn_index.asc())
    ).scalars().all()
    user_turns = [t for t in turns if t.role == "user"]
    effective_user_chars = sum(len(re.findall(r"[\u4e00-\u9fffA-Za-z]", t.content or "")) for t in user_turns)
    if len(user_turns) < 2 or effective_user_chars < 10:
        raise HTTPException(status_code=422, detail="COACH_DIALOGUE_TOO_SHORT")

    try:
        summary, _model_used = ai_tutor.request_school_reflection_summary(
            subject=exam.subject,
            topic=topic,
            question_label=item.question_label,
            dialogue_turns=[{"role": t.role, "content": t.content} for t in turns],
        )
    except ai_tutor.AiTutorConfigError as exc:
        raise HTTPException(status_code=503, detail="COACH_NOT_CONFIGURED") from exc
    except ai_tutor.AiTutorUnavailableError as exc:
        raise HTTPException(status_code=503, detail=f"COACH_UNAVAILABLE: {exc}") from exc

    session_obj.draft_summary = summary
    session_obj.status = "summarized"
    session_obj.updated_at = m.now()
    db.commit()
    return serialize_school_coach_session(db, item_id, session_obj)
