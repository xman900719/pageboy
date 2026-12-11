"""题库来源、题目草稿、版本修订、人工审核与发布 API 路由。"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import models as m
from .auth import require_owner, require_student
from .content import create_question_draft
from .database import get_db
from .ingestion import require_import_integrity
from .research import official_reject_reason
from .schemas import QuestionIn, QuestionRevisionOut, SourceIn

router = APIRouter()

@router.post("/api/admin/sources", status_code=201)
def add_source(payload: SourceIn, owner: str = Depends(require_owner), db: Session = Depends(get_db)):
    if payload.source_class == "official_exam":
        reason = official_reject_reason(payload.title)
        if reason:
            raise HTTPException(422, detail=reason)

    if payload.sha256 is not None:
        raise HTTPException(422, detail="SOURCE_HASH_REQUIRES_ATTACHMENT_UPLOAD")
    src = m.SourceDocument(**payload.model_dump())
    db.add(src); db.commit(); db.refresh(src)
    return {"id": src.id, "status": "recorded"}

@router.post("/api/admin/questions", status_code=201)
def add_question(payload: QuestionIn, owner: str = Depends(require_owner), db: Session = Depends(get_db)):
    src = db.get(m.SourceDocument, payload.source_document_id)
    if src is None:
        raise HTTPException(404, detail="source not found")
    if payload.media_attachment_id is not None:
        attachment = db.get(m.SourceAttachment, payload.media_attachment_id)
        if attachment is None or attachment.source_document_id != payload.source_document_id or attachment.owner_id != owner:
            raise HTTPException(422, detail="MEDIA_ATTACHMENT_INVALID")
    v = create_question_draft(db, src, payload)
    db.commit(); db.refresh(v)
    return {"id": v.id, "question_id": v.question_id, "status": v.status}

@router.post("/api/admin/questions/{version_id}/revisions", status_code=201, response_model=QuestionRevisionOut,
          responses={401: {"description": "Owner authorization required"}, 404: {"description": "Version not found"},
                     409: {"description": "Unpublished version, changed source, or revision number conflict"}})
def revise_question(version_id: str, payload: QuestionIn, owner: str = Depends(require_owner), db: Session = Depends(get_db)):
    """已发布题的更正只创建草稿，不继承原版审核状态。"""
    original = db.get(m.QuestionVersion, version_id)
    if original is None:
        raise HTTPException(404, detail="version not found")
    if original.status != "published":
        raise HTTPException(409, detail="only published versions can be revised")
    question = db.get(m.Question, original.question_id)
    if payload.source_document_id != question.source_document_id:
        raise HTTPException(409, detail="revision cannot change source")
    if payload.media_attachment_id is not None:

        media = db.get(m.SourceAttachment, payload.media_attachment_id)
        if media is None or media.source_document_id != payload.source_document_id or media.owner_id != owner:
            raise HTTPException(422, detail="MEDIA_ATTACHMENT_INVALID")
    next_version = db.scalar(select(func.max(m.QuestionVersion.version)).where(m.QuestionVersion.question_id == question.id)) + 1
    revised = m.QuestionVersion(question_id=question.id, version=next_version, **payload.model_dump(exclude={"source_document_id"}))
    db.add(revised)
    try:
        db.flush()
        imported = db.get(m.ImportedQuestion, original.id)
        if imported is not None:
            db.add(m.ImportedQuestion(question_version_id=revised.id, attachment_id=imported.attachment_id))
        db.commit()
    except IntegrityError:

        db.rollback()
        raise HTTPException(409, detail="QUESTION_REVISION_CONFLICT")
    db.refresh(revised)
    return {"id": revised.id, "question_id": revised.question_id, "version": revised.version, "status": revised.status}

@router.post("/api/admin/questions/{version_id}/review")
def review_question(version_id: str, owner: str = Depends(require_owner), db: Session = Depends(get_db)):
    v = db.get(m.QuestionVersion, version_id)
    if v is None:
        raise HTTPException(404, detail="version not found")
    if v.p2_content is not None:
        raise HTTPException(409, detail='P2_USE_SPECIAL_REVIEW_AND_PUBLICATION')
    if v.status != "draft":
        raise HTTPException(409, detail="only draft versions can be reviewed")
    v.reviewed_by_human = True; v.status = "reviewed"
    db.commit()
    return {"id": v.id, "status": "reviewed"}

@router.post("/api/admin/questions/{version_id}/publish")
def publish_question(version_id: str, owner: str = Depends(require_owner), db: Session = Depends(get_db)):
    v = db.get(m.QuestionVersion, version_id)
    if v is None:
        raise HTTPException(404, detail="version not found")
    if v.p2_content is not None:
        raise HTTPException(409, detail='P2_USE_SPECIAL_REVIEW_AND_PUBLICATION')
    src = db.get(m.SourceDocument, db.get(m.Question, v.question_id).source_document_id)
    if v.status != "reviewed" or not v.reviewed_by_human or src is None or not src.verified or src.rights_status not in {"licensed", "personal_use_reviewed"}:
        raise HTTPException(409, detail="QUESTION_NOT_APPROVED_FOR_PRIVATE_PUBLICATION")
    require_import_integrity(db, v)
    v.status = "published"; v.published_at = datetime.now(timezone.utc)
    db.commit()
    return {"id": v.id, "status": "published"}

@router.get("/api/subjects")
def subjects(student: str = Depends(require_student)):
    return ["math", "chinese", "english", "physics"]
