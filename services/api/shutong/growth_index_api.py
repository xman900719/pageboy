"""P1 用途限定存储接口：人工比较审核、正式索引只读、本人标注。"""
from __future__ import annotations

import json
import hashlib
import math
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from datetime import datetime

from . import models as m
from .auth import require_admin, require_student
from .database import get_db
from .home import resolve_repo_path
from .school_exam_pipeline import infer_school_item_subject

router = APIRouter(tags=["growth-index"])
BASIS_KEYS = frozenset({"subject", "knowledge", "question_type", "subquestion_and_skill", "scoring_rule", "max_points", "difficulty", "exam_conditions", "paper_source"})


def load_textbook_index() -> dict:
    return json.loads(resolve_repo_path("contracts/ethics_textbook_index.json", anchor=__file__).read_text(encoding="utf-8"))


class ComparisonIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    previous_item_id: str
    later_item_id: str
    goal_id: str | None = None
    basis: dict[str, str]
    confirmed_dimensions: dict[str, StrictBool]
    verdict: Literal["comparable", "cannot_compare", "evidence_insufficient"]
    reason: str = Field(min_length=1, max_length=2000)
    previous_review_id: str | None = None

    @field_validator("basis")
    @classmethod
    def validate_basis(cls, value):
        if set(value) != BASIS_KEYS or any(not v.strip() or len(v) > 1000 for v in value.values()):
            raise ValueError("九项可比性依据必须逐项填写，未知项应明确说明并选择不可比")
        return {k: v.strip() for k, v in value.items()}


class AnnotationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_updated_at: datetime | None = None
    search_terms: list[str] = Field(default_factory=list, max_length=30)
    confusion: str = Field(default="", max_length=2000)
    reminder: str = Field(default="", max_length=2000)

    @field_validator("search_terms")
    @classmethod
    def validate_terms(cls, values):
        if any(not v.strip() or len(v) > 100 for v in values):
            raise ValueError("检索词必须为1至100字")
        return list(dict.fromkeys(v.strip() for v in values))


def _item_fact(db: Session, item_id: str, learner: str, strict: bool = True) -> dict:
    item = db.get(m.SchoolExamItem, item_id)
    exam = db.get(m.SchoolExam, item.school_exam_id) if item else None
    if not exam or exam.learner_id != learner:
        raise HTTPException(404, "SCHOOL_ITEM_NOT_FOUND")
    subject = exam.subject
    inferred = infer_school_item_subject(item.question_label, item.knowledge_id)
    code_subject = infer_school_item_subject("", item.knowledge_id)
    if subject == "all":
        subject = inferred
        if code_subject is not None and code_subject != subject:
            subject = None
    elif code_subject is not None and code_subject != subject:
        subject = None
    if strict and (not subject or not item.confirmed_by_user or not exam.confirmed_by_user):
        raise HTTPException(409, "CONFIRMED_SUBJECT_EVIDENCE_REQUIRED")
    if strict and (not all(math.isfinite(v) for v in [item.earned_points, item.max_points]) or not 0 <= item.earned_points <= item.max_points or item.max_points <= 0):
        raise HTTPException(409, "INVALID_ITEM_POINTS")
    fingerprint = hashlib.sha256(json.dumps({
        "stem": item.stem_text, "scoring_origin": item.scoring_origin,
        "grade": exam.grade, "exam_type": exam.exam_type, "academic_year": exam.academic_year,
        "papers": sorted(db.scalars(select(m.SchoolPaperAttachment.sha256).where(
            m.SchoolPaperAttachment.school_exam_id == exam.id)).all()),
    }, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return dict(fingerprint=fingerprint, item_id=item.id, exam_id=exam.id, exam_date=exam.exam_date.isoformat(), subject=subject,
                knowledge_code=item.knowledge_id, question_label=item.question_label,
                earned_points=item.earned_points, max_points=item.max_points,
                source_kind=exam.source_kind)


def _facts(db, learner, previous_id, later_id, strict=True):
    previous = _item_fact(db, previous_id, learner, strict)
    later = _item_fact(db, later_id, learner, strict)
    if previous_id == later_id or previous["exam_id"] == later["exam_id"] or previous["exam_date"] >= later["exam_date"]:
        raise HTTPException(409, "LATER_DISTINCT_EXAM_REQUIRED")
    if strict and (previous["subject"] != later["subject"] or previous["knowledge_code"] != later["knowledge_code"]):
        raise HTTPException(409, "SAME_SUBJECT_KNOWLEDGE_REQUIRED")
    return dict(previous=previous, later=later)


def _comparison_record(db, row):
    try:
        valid = _facts(db, row.learner_id, row.previous_item_id, row.later_item_id, row.verdict == "comparable") == row.source_snapshot
    except HTTPException:
        valid = False
    return {"id": row.id, "previous_item_id": row.previous_item_id, "later_item_id": row.later_item_id,
            "basis": {k: row.basis.get(k) for k in BASIS_KEYS}, "reason": row.basis.get("_review", {}).get("reason", "历史记录未填写理由"),
            "verdict": row.verdict, "reviewed_by": row.reviewed_by, "reviewed_at": row.reviewed_at.isoformat(),
            "source_snapshot": row.source_snapshot, "source_valid": valid}


@router.get("/api/admin/growth/comparisons")
def admin_comparisons(admin: str = Depends(require_admin), db: Session = Depends(get_db)):
    from .effect_observation_api import build_admin_pending_observations, resolve_item_subject

    rows = db.scalars(select(m.SchoolItemComparison).where(m.SchoolItemComparison.learner_id == admin)
        .order_by(m.SchoolItemComparison.reviewed_at.desc(), m.SchoolItemComparison.id.desc())).all()
    items = []
    exams = db.scalars(select(m.SchoolExam).where(m.SchoolExam.learner_id == admin, m.SchoolExam.confirmed_by_user.is_(True))).all()
    for exam in exams:
        for item in db.scalars(select(m.SchoolExamItem).where(m.SchoolExamItem.school_exam_id == exam.id, m.SchoolExamItem.confirmed_by_user.is_(True))):
            items.append({"item_id": item.id, "exam_id": exam.id, "exam_title": exam.title, "exam_date": str(exam.exam_date),
                          "subject": exam.subject, "resolved_subject": resolve_item_subject(exam, item),
                          "question_label": item.question_label, "knowledge_code": item.knowledge_id,
                          "earned_points": item.earned_points, "max_points": item.max_points, "stem": item.stem_text,
                          "scoring_origin": item.scoring_origin})
    return {
        "records": [_comparison_record(db, r) for r in rows],
        "items": items,
        "pending_observations": build_admin_pending_observations(db, admin),
    }


@router.get("/api/admin/growth/comparisons/{comparison_id}")
def admin_comparison(comparison_id: str, admin: str = Depends(require_admin), db: Session = Depends(get_db)):
    row = db.get(m.SchoolItemComparison, comparison_id)
    if row is None or row.learner_id != admin:
        raise HTTPException(404, "COMPARISON_NOT_FOUND")
    return _comparison_record(db, row)


@router.post("/api/admin/growth/comparisons")
def review_comparison(payload: ComparisonIn, admin: str = Depends(require_admin), db: Session = Depends(get_db)):
    if payload.verdict == "comparable" and (set(payload.confirmed_dimensions) != BASIS_KEYS or not all(v is True for v in payload.confirmed_dimensions.values())):
        raise HTTPException(409, "CONFIRMED_COMPARISON_DIMENSIONS_REQUIRED")
    prior = db.get(m.SchoolItemComparison, payload.previous_review_id) if payload.previous_review_id else None
    if payload.previous_review_id and (prior is None or prior.learner_id != admin or
            (prior.previous_item_id, prior.later_item_id) != (payload.previous_item_id, payload.later_item_id)):
        raise HTTPException(404, "COMPARISON_NOT_FOUND")
    if not payload.reason.strip():
        raise HTTPException(422, "REVIEW_REASON_REQUIRED")
    if prior is not None and payload.verdict != "comparable":
        try:
            facts = _facts(db, admin, payload.previous_item_id, payload.later_item_id, False)
        except HTTPException:
            facts = prior.source_snapshot
    else:
        facts = _facts(db, admin, payload.previous_item_id, payload.later_item_id, payload.verdict == "comparable")
    if payload.verdict == "comparable" and any(any(word in v.casefold() for word in {"unknown", "未核实", "未知", "不足以判断", "不详", "待确认"}) for v in payload.basis.values()):
        raise HTTPException(409, "COMPLETE_COMPARISON_BASIS_REQUIRED")
    if payload.verdict == "comparable" and facts["previous"]["knowledge_code"] in {"unmapped", "", "unknown"}:
        raise HTTPException(409, "CONFIRMED_KNOWLEDGE_REQUIRED")
    if payload.verdict == "comparable" and facts["previous"]["max_points"] != facts["later"]["max_points"]:
        raise HTTPException(409, "SAME_MAX_POINTS_REQUIRED")
    if payload.goal_id:
        goal = db.get(m.Goal, payload.goal_id)
        if not goal or goal.learner_id != admin or goal.subject != facts["previous"]["subject"]:
            raise HTTPException(404, "GOAL_NOT_FOUND")
    row = m.SchoolItemComparison(learner_id=admin, goal_id=payload.goal_id,
        previous_item_id=payload.previous_item_id, later_item_id=payload.later_item_id,
        basis={**{k: {"evidence": v, "confirmed": payload.confirmed_dimensions.get(k, False)} for k, v in payload.basis.items()}, "_review": {"reason": payload.reason.strip(), "previous_review_id": payload.previous_review_id}}, verdict=payload.verdict, source_snapshot=facts, reviewed_by=admin)
    db.add(row)
    db.commit()
    return {"id": row.id, "verdict": row.verdict, "reviewed_at": row.reviewed_at.isoformat()}


def list_verified_progress(db: Session, learner_id: str, subject: str) -> list[dict]:
    """只返回最新人工审核仍匹配源数据的可比事实；不归因于训练。"""
    rows = db.scalars(select(m.SchoolItemComparison).where(m.SchoolItemComparison.learner_id == learner_id)
                      .order_by(m.SchoolItemComparison.reviewed_at.desc(), m.SchoolItemComparison.id.desc())).all()
    result, seen = [], set()
    for row in rows:
        pair = (row.previous_item_id, row.later_item_id)
        if pair in seen:
            continue
        seen.add(pair)
        if row.verdict != "comparable" or not BASIS_KEYS.issubset(row.basis):
            continue
        if any(not isinstance(v, dict) or v.get("confirmed") is not True or not v.get("evidence", "").strip() for v in (row.basis[k] for k in BASIS_KEYS)):
            continue
        try:
            facts = _facts(db, learner_id, *pair)
        except HTTPException:
            continue
        if facts != row.source_snapshot or facts["previous"]["subject"] != subject:
            continue
        if facts["previous"]["max_points"] != facts["later"]["max_points"]:
            continue
        if row.goal_id:
            goal = db.get(m.Goal, row.goal_id)
            if not goal or goal.learner_id != learner_id or goal.subject != subject:
                continue
        for fact in facts.values():
            fact.pop("fingerprint", None)
        delta = facts["later"]["earned_points"] - facts["previous"]["earned_points"]
        result.append({"id": row.id, "goal_id": row.goal_id, **facts, "basis": row.basis,
            "reviewed_at": row.reviewed_at.isoformat(), "change": "improved" if delta > 0 else "declined" if delta < 0 else "unchanged",
            "disclaimer": "仅描述已确认可比校考的表现变化，不代表训练导致变化。"})
    return result


@router.get("/api/student/growth/comparisons")
def student_comparisons(subject: Literal["math", "chinese", "english", "physics", "ethics"],
                        student: str = Depends(require_student), db: Session = Depends(get_db)):
    return {"records": list_verified_progress(db, student, subject)}


@router.get("/api/student/textbook-index")
def textbook_index(_student: str = Depends(require_student)):
    return load_textbook_index()


@router.get("/api/admin/textbook-index")
def admin_textbook_index(_admin: str = Depends(require_admin)):
    """管理端只读查看道法教材出版、索引及正式映射待审状态（不提供映射写接口）。"""
    return load_textbook_index()


def _reviewed_entries() -> dict:
    index = load_textbook_index()
    books = {b["id"] for b in index["books"]}
    return {e["id"]: e for e in index["entries"] if e.get("review_status") == "approved"
            and e.get("book_id") in books and isinstance(e.get("page"), int) and e["page"] > 0
            and e.get("chapter") and e.get("source")}


def _annotation(row, entry):
    return {"index_entry_id": row.index_entry_id, "book_id": entry.get("book_id"), "page": entry.get("page"),
            "chapter": entry.get("chapter", row.index_entry_id), "association_status": "verified" if entry.get("review_status") == "approved" else "pending_review",
            "knowledge_codes": entry.get("knowledge_codes", []), "search_terms": row.search_terms,
            "confusion": row.confusion, "reminder": row.reminder, "updated_at": row.updated_at.isoformat()}


def _all_entries():
    index = load_textbook_index()
    return {**{e["id"]: {**e, "review_status": "pending_review"} for e in index.get("legacy_entries", [])},
            **{e["id"]: e for e in index["entries"]}}


@router.get("/api/student/textbook-annotations")
def annotations(book_id: str | None = None, page: int | None = None, knowledge_code: str | None = None,
                student: str = Depends(require_student), db: Session = Depends(get_db)):
    entries = _all_entries()
    rows = db.scalars(select(m.TextbookAnnotation).where(m.TextbookAnnotation.learner_id == student)).all()
    result = [_annotation(row, entries.get(row.index_entry_id, {})) for row in rows]
    return {"annotations": [r for r in result if (book_id is None or r["book_id"] == book_id)
        and (page is None or r["page"] == page) and (knowledge_code is None or knowledge_code in r["knowledge_codes"])]}


@router.put("/api/student/textbook-annotations/{index_entry_id}")
def save_annotation(index_entry_id: str, payload: AnnotationIn, student: str = Depends(require_student), db: Session = Depends(get_db)):
    row = db.scalar(select(m.TextbookAnnotation).where(m.TextbookAnnotation.learner_id == student,
                                                     m.TextbookAnnotation.index_entry_id == index_entry_id))
    entry = _reviewed_entries().get(index_entry_id)
    if entry is None and row is None:
        raise HTTPException(404, "REVIEWED_TEXTBOOK_ENTRY_REQUIRED")
    entry = entry or _all_entries().get(index_entry_id, {})
    values = dict(search_terms=payload.search_terms, confusion=payload.confusion, reminder=payload.reminder, updated_at=m.now())
    if row is None:
        if payload.expected_updated_at is not None:
            raise HTTPException(409, "ANNOTATION_VERSION_CONFLICT")
        row = m.TextbookAnnotation(learner_id=student, index_entry_id=index_entry_id, **values)
        db.add(row)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, "ANNOTATION_VERSION_CONFLICT") from None
    else:
        if payload.expected_updated_at is None:
            raise HTTPException(409, "ANNOTATION_VERSION_CONFLICT")
        changed = db.execute(update(m.TextbookAnnotation).where(m.TextbookAnnotation.id == row.id,
            m.TextbookAnnotation.updated_at == payload.expected_updated_at).values(**values))
        if changed.rowcount != 1:
            db.rollback()
            raise HTTPException(409, "ANNOTATION_VERSION_CONFLICT")
        db.commit()
        db.refresh(row)
    return _annotation(row, entry)
