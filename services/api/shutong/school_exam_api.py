"""校考主档 CRUD、确认、试卷附件上传、详情与错误分析 API 路由。"""

from __future__ import annotations

from hashlib import sha256

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import delete, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from . import models as m
from . import private_files as files
from . import school_exam_pipeline as exam_pipeline
from . import school_report_pipeline as report_pipeline
from .auth import require_admin
from .database import get_db
from .guidance import analyze_school_exam_errors, compute_knowledge_mastery, question_label_sort_key
from .home import HomeIdentityError, build_school_exam_archive_dir_name
from .learning_api import _get_mapped_evidence, get_evidence
from .learning_growth import subject_score
from .school_exam_items_api import (
    _resolve_school_knowledge_meta,
    _serialize_school_exam_item,
    _serialize_school_exam_items_with_names,
)
from .schemas import (
    SchoolExamArchiveSubject,
    SchoolExamConfirmIn,
    SchoolExamErrorAnalysisOut,
    SchoolExamIn,
    SchoolExamSubject,
)

router = APIRouter()

@router.post("/api/school-exams", status_code=201)
def add_school_exam(payload: SchoolExamIn, owner: str = Depends(require_admin), db: Session = Depends(get_db)):
    record = m.SchoolExam(learner_id=owner, **payload.model_dump())
    db.add(record)
    db.flush()
    record.archive_dir = build_school_exam_archive_dir_name(record.exam_date, record.title, record.id)
    files.ensure_school_exam_archive_dirs(record.archive_dir)
    db.commit()
    db.refresh(record)
    return {
        "id": record.id,
        "subject": record.subject,
        "status": "user_confirmed" if record.confirmed_by_user else "unconfirmed",
        "knowledge_evidence_created": False,
    }

@router.get("/api/school-exams")
def get_school_exams(
    subject: SchoolExamArchiveSubject = "all",
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    stmt = select(m.SchoolExam).where(m.SchoolExam.learner_id == owner)
    if subject != "all":
        stmt = stmt.where(m.SchoolExam.subject.in_([subject, "all"]))
    exams = db.execute(stmt.order_by(m.SchoolExam.exam_date.desc())).scalars().all()
    return [
        {
            "id": e.id,
            "subject": e.subject,
            "title": e.title,
            "exam_date": str(e.exam_date),
            "earned_points": e.earned_points,
            "max_points": e.max_points,
            "confirmed_by_user": e.confirmed_by_user,
            "school_name": e.school_name,
            "grade": e.grade,
            "exam_type": e.exam_type,
            "exam_type_label": e.exam_type_label,
            "academic_year": e.academic_year,
            "term": e.term,
            "series_title": e.series_title,
            "external_exam_id": e.external_exam_id,
            "source_kind": e.source_kind,
        }
        for e in exams
    ]

@router.post("/api/school-exams/{exam_id}/confirm")
def confirm_school_exam(exam_id: str, payload: SchoolExamConfirmIn, owner: str = Depends(require_admin), db: Session = Depends(get_db)):
    """待核对校考总分的人工补充与确认；确认后不可变，且永不产生考点证据（INV-05）。"""
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    if payload.subject and exam.subject == "all":
        from sqlalchemy.orm.attributes import flag_modified

        reports = db.execute(
            select(m.SchoolExamReport).where(m.SchoolExamReport.learner_id == owner)
        ).scalars().all()
        target_report = None
        for rep in reports:
            if any(isinstance(lnk, dict) and lnk.get("exam_id") == exam.id for lnk in (rep.linked_exam_ids or [])):
                target_report = rep
                break
        if target_report is None:
            raise HTTPException(404, detail="linked report not found")
        updated_subjects = [dict(item) if isinstance(item, dict) else item for item in (target_report.subjects or [])]
        matched_entry = next(
            (item for item in updated_subjects if isinstance(item, dict) and item.get("subject") == payload.subject),
            None,
        )
        if matched_entry is None:
            raise HTTPException(404, detail="subject not found in linked report")
        if matched_entry.get("confirmed_by_user"):
            if payload.earned_points == matched_entry.get("score"):
                raise HTTPException(409, detail="SCHOOL_EXAM_ALREADY_CONFIRMED")
            raise HTTPException(409, detail="SCHOOL_EXAM_IMMUTABLE")
        subj_max = matched_entry.get("max_score")
        if subj_max is not None and payload.earned_points > float(subj_max):
            raise HTTPException(422, detail="earned_points exceeds max_points")
        matched_entry["score"] = payload.earned_points
        matched_entry["confirmed_by_user"] = True
        target_report.subjects = updated_subjects
        flag_modified(target_report, "subjects")
        all_confirmed = all(
            bool(item.get("confirmed_by_user"))
            for item in updated_subjects
            if isinstance(item, dict) and item.get("subject")
        )
        if all_confirmed and updated_subjects:
            exam.confirmed_by_user = True
            total_earned = sum(float(item.get("score") or 0) for item in updated_subjects if isinstance(item, dict))
            total_max = sum(float(item.get("max_score") or 0) for item in updated_subjects if isinstance(item, dict))
            if total_max > 0:
                exam.earned_points = round(total_earned, 2)
                exam.max_points = round(total_max, 2)
        db.commit()
        db.refresh(exam)
        return {
            "id": exam.id,
            "subject": payload.subject,
            "title": exam.title,
            "exam_date": str(exam.exam_date),
            "earned_points": payload.earned_points,
            "max_points": float(subj_max) if subj_max is not None else exam.max_points,
            "confirmed_by_user": True,
            "knowledge_evidence_created": False,
        }
    if exam.confirmed_by_user:
        if payload.earned_points == exam.earned_points:
            raise HTTPException(409, detail="SCHOOL_EXAM_ALREADY_CONFIRMED")
        raise HTTPException(409, detail="SCHOOL_EXAM_IMMUTABLE")
    if payload.earned_points > exam.max_points:
        raise HTTPException(422, detail="earned_points exceeds max_points")
    exam.earned_points = payload.earned_points
    exam.confirmed_by_user = True
    db.commit()
    db.refresh(exam)
    return {
        "id": exam.id,
        "subject": exam.subject,
        "title": exam.title,
        "exam_date": str(exam.exam_date),
        "earned_points": exam.earned_points,
        "max_points": exam.max_points,
        "confirmed_by_user": exam.confirmed_by_user,
        "knowledge_evidence_created": False,
    }

@router.delete("/api/school-exams/{exam_id}")
def delete_school_exam(
    exam_id: str,
    confirm: bool = Query(False),
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """删除单场校考及其逐题得分、原卷附件、排名快照；关联扫描试卷解除关联。"""

    exam = db.scalar(select(m.SchoolExam).where(
        m.SchoolExam.id == exam_id).with_for_update())
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    if not confirm:
        raise HTTPException(400, detail="SCHOOL_EXAM_DELETE_CONFIRMATION_REQUIRED")


    item_ids = db.scalars(select(m.SchoolExamItem.id).where(
        m.SchoolExamItem.school_exam_id == exam_id).with_for_update()).all()
    comparison = db.scalar(select(m.SchoolItemComparison.id).where(or_(
        m.SchoolItemComparison.previous_item_id.in_(item_ids),
        m.SchoolItemComparison.later_item_id.in_(item_ids),
    )).limit(1))
    if comparison is not None:
        raise HTTPException(409, detail="SCHOOL_EXAM_COMPARISON_HISTORY_EXISTS")

    attachments = db.execute(
        select(m.SchoolPaperAttachment).where(m.SchoolPaperAttachment.school_exam_id == exam_id)
    ).scalars().all()

    archive_dir = exam.archive_dir
    for attachment in attachments:
        try:
            files.unlink_attachment_blob(attachment)
        except OSError as exc:
            raise HTTPException(409, detail="SCHOOL_EXAM_ATTACHMENT_DELETE_FAILED") from exc

    items = db.execute(
        select(m.SchoolExamItem).where(m.SchoolExamItem.school_exam_id == exam_id)
    ).scalars().all()
    ranks = db.execute(
        select(m.SchoolExamRankSnapshot).where(m.SchoolExamRankSnapshot.school_exam_id == exam_id)
    ).scalars().all()
    papers = db.execute(
        select(m.SchoolExamPaper).where(m.SchoolExamPaper.school_exam_id == exam_id)
    ).scalars().all()
    if archive_dir:
        archive_papers = db.execute(
            select(m.SchoolExamPaper).where(
                m.SchoolExamPaper.learner_id == owner,
                or_(
                    m.SchoolExamPaper.source_ref.like(f"{archive_dir}/%"),
                    m.SchoolExamPaper.source_ref.like(f"%{archive_dir}/%"),
                    m.SchoolExamPaper.relative_path.like(f"{archive_dir}/%"),
                ),
            )
        ).scalars().all()
        seen_paper_ids = {p.id for p in papers}
        for ap in archive_papers:
            if ap.id not in seen_paper_ids:
                papers.append(ap)
                seen_paper_ids.add(ap.id)

    for paper in papers:
        in_archive = bool(archive_dir) and (
            f"{archive_dir}/" in str(paper.source_ref or "")
            or str(getattr(paper, "relative_path", "") or "").startswith(f"{archive_dir}/")
        )
        if in_archive:
            paper_key = paper.storage_key
            paper_rel = getattr(paper, "relative_path", None)
            db.delete(paper)
            db.flush()
            report_pipeline._safe_unlink_unused_blob(db, paper_key, paper_rel)
        else:
            paper.school_exam_id = None
            paper.status = "needs_review"
            paper.match_state = "NEEDS_REVIEW"
            paper.match_candidates = []
            paper.imported_at = None
            paper.error_code = None
            paper.updated_at = m.now()

    reports = db.execute(
        select(m.SchoolExamReport).where(m.SchoolExamReport.learner_id == owner)
    ).scalars().all()
    for rep in reports:
        links = list(rep.linked_exam_ids or [])
        filtered_links = [lk for lk in links if str(lk.get("exam_id") or "") != exam_id]
        if len(filtered_links) == len(links):
            continue
        if filtered_links:
            rep.linked_exam_ids = filtered_links
        else:
            rep_key = rep.storage_key
            rep_rel = getattr(rep, "relative_path", None)
            rep_cards = db.execute(
                select(m.SchoolExamReportAttachment).where(m.SchoolExamReportAttachment.report_id == rep.id)
            ).scalars().all()
            rep_card_refs = [(c.storage_key, getattr(c, "relative_path", None)) for c in rep_cards]
            for card in rep_cards:
                db.delete(card)
            db.delete(rep)
            db.flush()
            report_pipeline._safe_unlink_unused_blob(db, rep_key, rep_rel)
            for ck, cr in rep_card_refs:
                report_pipeline._safe_unlink_unused_blob(db, ck, cr)

    item_ids = [it.id for it in items]
    if item_ids:
        coach_sessions = db.execute(
            select(m.SchoolReflectionCoachSession).where(
                m.SchoolReflectionCoachSession.school_exam_item_id.in_(item_ids)
            )
        ).scalars().all()
        coach_session_ids = [cs.id for cs in coach_sessions]
        if coach_session_ids:
            db.execute(
                delete(m.SchoolReflectionCoachTurn).where(
                    m.SchoolReflectionCoachTurn.session_id.in_(coach_session_ids)
                )
            )
            db.execute(
                delete(m.SchoolReflectionCoachSession).where(
                    m.SchoolReflectionCoachSession.id.in_(coach_session_ids)
                )
            )
    for row in [*items, *attachments, *ranks]:
        db.delete(row)

    db.flush()
    db.delete(exam)
    db.flush()
    still_using_archive = (
        bool(archive_dir)
        and db.execute(
            select(m.SchoolExam.id).where(m.SchoolExam.archive_dir == archive_dir).limit(1)
        ).first()
        is not None
    )
    db.commit()
    if archive_dir and not still_using_archive:
        files.remove_school_exam_archive_dir(archive_dir)
    else:
        files.cleanup_empty_school_exam_archive_dir(archive_dir)
    return {
        "deleted": True,
        "id": exam_id,
        "items_deleted": len(items),
        "attachments_deleted": len(attachments),
        "rank_snapshots_deleted": len(ranks),
        "papers_unlinked": len(papers),
    }


def _infer_school_item_subject(question_label: str, knowledge_id: str | None) -> str | None:
    return exam_pipeline.infer_school_item_subject(question_label, knowledge_id)


@router.get("/api/school-exams/{exam_id}/error-analysis", response_model=SchoolExamErrorAnalysisOut)
def get_school_exam_error_analysis(
    exam_id: str,
    subject: SchoolExamSubject | None = Query(default=None),
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """获取单场校考的失分归因、与日常练习掌握度交叉诊断及同科历次顽固失分点对比。"""
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    analysis_subject = subject if (exam.subject == "all" and subject) else exam.subject
    same_subject_exams = db.execute(
        select(m.SchoolExam)
        .where(
            m.SchoolExam.learner_id == owner,
            or_(
                m.SchoolExam.subject == analysis_subject,
                m.SchoolExam.subject == exam.subject,
            ),
        )
        .order_by(m.SchoolExam.exam_date.desc(), m.SchoolExam.created_at.desc(), m.SchoolExam.id.desc())
    ).scalars().all()
    exam_ids = [e.id for e in same_subject_exams]
    all_items = (
        sorted(
            db.execute(
                select(m.SchoolExamItem)
                .where(m.SchoolExamItem.school_exam_id.in_(exam_ids))
            ).scalars().all(),
            key=lambda it: question_label_sort_key(it.question_label),
        )
        if exam_ids
        else []
    )
    if exam.subject == "all" and subject:
        all_items = [
            it
            for it in all_items
            if _infer_school_item_subject(it.question_label, it.knowledge_id) == subject
        ]
    all_kids = {it.knowledge_id for it in all_items}
    has_taxonomy, nodes, name_map, alias_map = _resolve_school_knowledge_meta(db, analysis_subject, all_kids)

    items_by_exam: dict[str, list[dict]] = {eid: [] for eid in exam_ids}
    for it in all_items:
        items_by_exam.setdefault(it.school_exam_id, []).append(
            _serialize_school_exam_item(it, knowledge_name=name_map.get(it.knowledge_id, it.knowledge_id))
        )

    history_payload = [
        {
            "exam_id": e.id,
            "title": e.title,
            "exam_date": str(e.exam_date),
            "earned_points": subject_score(db, e, analysis_subject)[0] if analysis_subject != "all" else e.earned_points,
            "max_points": subject_score(db, e, analysis_subject)[1] if analysis_subject != "all" else e.max_points,
            "confirmed_by_user": subject_score(db, e, analysis_subject)[2] if analysis_subject != "all" else e.confirmed_by_user,
            "items": items_by_exam.get(e.id, []),
        }
        for e in same_subject_exams
    ]

    if has_taxonomy and nodes:
        valid_codes = {n["code"] for n in nodes}
        raw_daily_evidence = get_evidence(db, owner, analysis_subject, include_school_items=False)
        daily_evidence = _get_mapped_evidence(
            db, owner, analysis_subject, valid_codes, include_school_items=False, raw_evidence=raw_daily_evidence
        )
        practice_mastery = compute_knowledge_mastery(nodes, daily_evidence)

        extra_kids = sorted({ev.knowledge_id for ev in raw_daily_evidence} - valid_codes)
        if extra_kids:
            practice_mastery.extend(
                compute_knowledge_mastery(
                    [{"code": k, "name": k, "is_elective": False} for k in extra_kids],
                    raw_daily_evidence,
                )
            )
    else:
        practice_mastery = []

    exam_earned, exam_max, exam_confirmed = (
        subject_score(db, exam, analysis_subject) if analysis_subject != "all"
        else (exam.earned_points, exam.max_points, exam.confirmed_by_user)
    )

    return analyze_school_exam_errors(
        exam_meta={
            "id": exam.id,
            "subject": analysis_subject,
            "title": exam.title,
            "exam_date": str(exam.exam_date),
            "earned_points": exam_earned,
            "max_points": exam_max,
            "confirmed_by_user": exam_confirmed,
        },
        exam_items=items_by_exam.get(exam.id, []),
        history_exams=history_payload,
        practice_mastery=practice_mastery,
        has_taxonomy=has_taxonomy,
        knowledge_alias_map=alias_map,
    )

@router.get("/api/school-exams/{exam_id}")
def get_school_exam_detail(exam_id: str, owner: str = Depends(require_admin), db: Session = Depends(get_db)):
    """考试详情 + 逐题得分（含确认状态与错因备注）+ 附件元数据；存储键绝不进响应（AC-SEC-01）。"""
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    items = sorted(
        db.execute(select(m.SchoolExamItem).where(m.SchoolExamItem.school_exam_id == exam.id)).scalars().all(),
        key=lambda it: question_label_sort_key(it.question_label),
    )
    attachments = db.execute(select(m.SchoolPaperAttachment).where(m.SchoolPaperAttachment.school_exam_id == exam.id, m.SchoolPaperAttachment.owner_id == owner).order_by(m.SchoolPaperAttachment.created_at, m.SchoolPaperAttachment.id)).scalars().all()
    return {"id": exam.id, "subject": exam.subject, "title": exam.title, "exam_date": str(exam.exam_date),
            "earned_points": exam.earned_points, "max_points": exam.max_points, "confirmed_by_user": exam.confirmed_by_user,
            "school_name": exam.school_name, "grade": exam.grade, "exam_type": exam.exam_type,
            "exam_type_label": exam.exam_type_label,
            "academic_year": exam.academic_year, "term": exam.term, "series_title": exam.series_title,
            "external_exam_id": exam.external_exam_id, "source_kind": exam.source_kind,
            "class_highest": exam.class_highest, "grade_highest": exam.grade_highest,
            "items": _serialize_school_exam_items_with_names(db, exam.subject, items),
            "attachments": [
                {
                    "id": a.id,
                    "filename": a.filename,
                    "media_type": a.media_type,
                    "sha256": a.sha256,
                    "byte_size": a.byte_size,
                    "category": getattr(a, "category", "exam_paper"),
                    "created_at": a.created_at,
                }
                for a in attachments
            ]}


def save_school_paper(
    db,
    exam_id,
    owner,
    filename,
    media_type,
    data,
    expected_sha256,
    *,
    category: str = "exam_paper",
    archive_dir_override: str | None = None,
):
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    files.validate_file(data, media_type)
    digest = sha256(data).hexdigest()
    if expected_sha256 is not None and expected_sha256 != digest:
        raise HTTPException(422, detail="UPLOAD_HASH_MISMATCH")
    archive_dir = (archive_dir_override or "").strip() or (exam.archive_dir or "").strip()
    if not archive_dir:
        archive_dir = build_school_exam_archive_dir_name(exam.exam_date, exam.title, exam.id)
        exam.archive_dir = archive_dir
    elif not exam.archive_dir:
        exam.archive_dir = archive_dir
    subdir = "answer-sheet" if category == "answer_sheet" else "exam-paper"
    key = None
    rel_path = None
    try:
        key, rel_path = files.write_school_exam_file(archive_dir, subdir, filename, data)
        attachment = m.SchoolPaperAttachment(
            school_exam_id=exam.id,
            owner_id=owner,
            filename=filename,
            media_type=media_type,
            sha256=digest,
            byte_size=len(data),
            storage_key=key,
            category=category,
            relative_path=rel_path,
        )
        db.add(attachment)
        db.commit()
    except (OSError, SQLAlchemyError, HomeIdentityError):
        db.rollback()
        if rel_path is not None:
            try:
                files.school_exam_file_path(rel_path).unlink(missing_ok=True)
            except Exception:
                pass
        raise HTTPException(503, detail="ATTACHMENT_STORAGE_UNAVAILABLE")
    db.refresh(attachment)
    return {"id": attachment.id, "filename": attachment.filename, "media_type": attachment.media_type,
            "sha256": attachment.sha256, "byte_size": attachment.byte_size, "created_at": attachment.created_at}

@router.post("/api/school-exams/{exam_id}/paper", status_code=201,
          openapi_extra={"requestBody": {"required": True, "content": {
              media: {"schema": {"type": "string", "format": "binary"}} for media in files.MEDIA_TYPES}}})
async def upload_school_paper(exam_id: str, request: Request,
                              filename: str = Query(min_length=1, max_length=255, pattern=r"^[^/\\\x00-\x1f\x7f]+$"),
                              expected_sha256: str | None = Query(default=None, pattern="^[0-9a-f]{64}$"),
                              owner: str = Depends(require_admin), db: Session = Depends(get_db)):
    """原始二进制请求体；上限 10 MiB，落私有目录；不存在任何读取附件字节的端点（AC-SEC-01）。"""
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type not in files.MEDIA_TYPES:
        raise HTTPException(415, detail="UNSUPPORTED_FILE_TYPE")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > files.MAX_BYTES:
            raise HTTPException(413, detail="INVALID_FILE_SIZE")
        data.extend(chunk)
    return await run_in_threadpool(save_school_paper, db, exam_id, owner, filename, media_type, bytes(data), expected_sha256)
