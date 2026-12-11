"""校考 k12100 同步、分析报告流水线、收件箱试卷流水线与排名确认 API 路由。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from . import k12100_backfill, k12100_report_sync
from . import models as m
from . import private_files as files
from . import school_exam_pipeline as exam_pipeline
from . import school_report_pipeline as report_pipeline
from .auth import require_admin
from .database import get_db
from .home import HomeIdentityError
from .school_exam_api import save_school_paper
from .school_exam_items_api import (
    _auto_associate_exam_items,
    _persist_draft_items,
    _resolve_school_knowledge_meta,
)
from .schemas import (
    K12100ImportBundleIn,
    K12100ReportJobStartIn,
    K12100SyncJobStartIn,
    SchoolExamRankConfirmIn,
    SchoolExamReportConfirmIn,
    SchoolExamReportPatchIn,
    SchoolExamReportSubjectIn,
    SchoolPaperCollectIn,
    SchoolPaperMatchIn,
    SchoolPaperScanIn,
)

router = APIRouter()

@router.get("/api/school-exams/k12100-sync/status")
def get_k12100_sync_status(owner: str = Depends(require_admin)):
    """查询当前运行环境的 k12100 直连采集能力、脱敏凭据状态与最近任务快照。"""
    _ = owner
    return k12100_backfill.get_k12100_runtime_status()


@router.post("/api/school-exams/k12100-sync/jobs", status_code=202)
def start_k12100_sync_job_endpoint(
    payload: K12100SyncJobStartIn,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """手动触发宿主机持久化浏览器单次采集与全科补全任务（容器隔离或并发时返回 409）。"""
    return k12100_backfill.start_k12100_sync_job(
        db,
        owner=owner,
        resolve_knowledge_fn=_resolve_school_knowledge_meta,
        persist_drafts_fn=_persist_draft_items,
        save_paper_fn=save_school_paper,
        exam_keyword=payload.exam_keyword,
        target_exam_date=payload.target_exam_date,
        series_title_prefix=payload.series_title_prefix,
        max_exams=payload.max_exams,
        confirm_total_scores=payload.confirm_total_scores,
        extract_existing_pdfs=payload.extract_existing_pdfs,
        upload_missing_cards=payload.upload_missing_cards,
        replace_unconfirmed_drafts=payload.replace_unconfirmed_drafts,
        use_ai=payload.use_ai,
        headless=payload.headless,
        archive_exam_id=payload.archive_exam_id,
    )


@router.post("/api/school-exams/k12100-sync/report-jobs", status_code=202)
def start_k12100_report_sync_job_endpoint(
    payload: K12100ReportJobStartIn | None = None,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """从 k12100 首页读取场次日期并下载未同步场次的「总分」分析报告，新建/更新/补全考试档案与草稿。"""
    opts = payload or K12100ReportJobStartIn()
    return k12100_report_sync.start_k12100_report_job(
        db,
        owner=owner,
        auto_map_fn=_auto_map_report_items,
        max_exams=opts.max_exams,
        headless=opts.headless,
        archive_exam_id=opts.archive_exam_id,
    )


@router.post("/api/school-exams/k12100-sync/hydrate-local")
def hydrate_k12100_local_reports_endpoint(
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """不联网 k12100：无损合并历史重复报告并从本地已存 PDF 补全排名、班级/年级最高分及缺失答题卡。"""
    summary = report_pipeline.hydrate_incomplete_local_reports(
        db,
        owner=owner,
        auto_map_fn=_auto_map_report_items,
    )
    center = exam_pipeline.get_sync_center(db, owner=owner)
    return {**summary, "synced_reports": center["synced_reports"], "sync_readiness": center["sync_readiness"]}


@router.get("/api/school-exams/k12100-sync/jobs/{job_id}")
def get_k12100_sync_job_endpoint(job_id: str, owner: str = Depends(require_admin)):
    """轮询单个手动同步任务的进度与逐科结果摘要。"""
    _ = owner
    job = k12100_backfill.get_k12100_sync_job(job_id)
    if job is None:
        raise HTTPException(404, detail="K12100_SYNC_JOB_NOT_FOUND")
    return job


def _get_owned_paper(db: Session, paper_id: str, owner: str) -> m.SchoolExamPaper:
    paper = db.get(m.SchoolExamPaper, paper_id)
    if paper is None or paper.learner_id != owner:
        raise HTTPException(404, detail="SCHOOL_EXAM_PAPER_NOT_FOUND")
    return paper


def _raise_pipeline_error(exc: exam_pipeline.PaperPipelineError):
    status_code = 409 if exc.code in {
        exam_pipeline.SOURCE_NOT_CONFIGURED,
        "INBOX_PERMISSIONS_TOO_WIDE",
        "SOURCE_SYMLINK_REJECTED",
        "INBOX_SYMLINK_REJECTED",
    } else 422
    raise HTTPException(status_code=status_code, detail=exc.code)


@router.get("/api/school-exams/sync-center")
def get_school_exam_sync_center(
    exam_id: str | None = Query(default=None, max_length=64),
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """返回四步同步中心的真实后端状态：卷源、扫描、试卷与严格匹配候选。"""
    try:
        return exam_pipeline.get_sync_center(db, owner=owner, exam_id=exam_id)
    except exam_pipeline.PaperPipelineError as exc:
        _raise_pipeline_error(exc)
    except HomeIdentityError as exc:
        raise HTTPException(409, detail="ENVIRONMENT_IDENTITY_INVALID") from exc


@router.post("/api/school-exams/reports/scan")
def scan_school_exam_reports(
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """扫描当前环境 inbox 中的分析报告册；报告不会当作单科试卷导入。"""
    return report_pipeline.scan_reports(db, owner=owner)


@router.post("/api/school-exams/reports/{report_id}/match")
def match_school_exam_report(report_id: str, owner: str = Depends(require_admin), db: Session = Depends(get_db)):
    report = db.get(m.SchoolExamReport, report_id)
    if report is None or report.learner_id != owner:
        raise HTTPException(404, detail="report not found")
    result = report_pipeline.match_report(db, report=report)
    db.commit()
    db.refresh(report)
    return {"report": report_pipeline.serialize_report(report), "match": result}


@router.get("/api/school-exams/reports")
def list_school_exam_reports(owner: str = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.execute(
        select(m.SchoolExamReport).where(m.SchoolExamReport.learner_id == owner).order_by(m.SchoolExamReport.created_at.desc())
    ).scalars().all()
    return [report_pipeline.serialize_report(item) for item in exam_pipeline.select_canonical_reports(rows)]

def _auto_map_report_items(db: Session, report: m.SchoolExamReport) -> int:
    """用已归档原卷文字层及考纲先验自动关联报告草稿知识点与 Top-3 候选，只填候选，不确认。"""
    links = {str(link.get("subject")): str(link.get("exam_id")) for link in (report.linked_exam_ids or [])}
    applied = 0
    for exam_id in links.values():
        exam = db.get(m.SchoolExam, exam_id)
        if exam is None or exam.learner_id != report.learner_id:
            continue
        summary = _auto_associate_exam_items(db, exam, use_ai=False, overwrite_existing=False)
        applied += summary["updated"]
    return applied


@router.post("/api/school-exams/reports/{report_id}/items/drafts")
def generate_school_exam_report_item_drafts(
    report_id: str,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """把报告逐题表生成为台账 ocr_draft；知识点待人工映射，不自动确认。"""
    report = db.get(m.SchoolExamReport, report_id)
    if report is None or report.learner_id != owner:
        raise HTTPException(404, detail="report not found")
    result = report_pipeline.generate_item_drafts(db, report=report)
    result["auto_mapped"] = _auto_map_report_items(db, report)
    db.commit()
    return result


@router.post("/api/school-exams/reports/{report_id}/items/ai-map")
def ai_map_school_exam_report_items(
    report_id: str,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """DeepSeek 文本知识点匹配；只传题干和编码清单，只写未确认候选。"""
    report = db.get(m.SchoolExamReport, report_id)
    if report is None or report.learner_id != owner:
        raise HTTPException(404, detail="report not found")
    return report_pipeline.ai_map_report_items(db, report=report)


@router.post("/api/school-exams/reports/{report_id}/subjects")
def supplement_school_exam_report_subject(
    report_id: str,
    payload: SchoolExamReportSubjectIn,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """为报告补录缺失学科统计；只改报告草稿，不创建原卷/不写能力画像。"""
    report = db.get(m.SchoolExamReport, report_id)
    if report is None or report.learner_id != owner:
        raise HTTPException(404, detail="report not found")
    subjects = [dict(item) for item in (report.subjects or [])]
    if any(str(item.get("subject")) == payload.subject for item in subjects):
        raise HTTPException(409, detail="REPORT_SUBJECT_ALREADY_PRESENT")
    subjects.append(
        {
            "subject": payload.subject,
            "name": {"chinese": "语文", "math": "数学", "english": "英语", "physics": "物理", "ethics": "道德与法治"}.get(payload.subject, payload.subject),
            "score": payload.score,
            "max_score": payload.max_score,
            "class_rank": payload.class_rank,
            "grade_rank": payload.grade_rank,
            "participants": payload.participants,
            "class_highest": payload.class_highest,
            "grade_highest": payload.grade_highest,
            "page": None,
            "source": "manual_supplement",
        }
    )
    report.subjects = subjects
    report.listed_subject_score = round(sum(float(item.get("score") or 0) for item in subjects), 2)
    report.listed_subject_max = round(sum(float(item.get("max_score") or 0) for item in subjects), 2)
    if report.report_total_score is None or report.report_total_max is None:
        report.scope_status = "NEEDS_REVIEW"
    elif abs(report.report_total_score - report.listed_subject_score) < 0.01 and abs(report.report_total_max - report.listed_subject_max) < 0.01:
        report.scope_status = "CONSISTENT"
    elif abs(report.report_total_score - report.listed_subject_score) < 0.01:
        report.scope_status = "DIFFERENT_SCOPE_POSSIBLE"
    else:
        report.scope_status = "UNEXPLAINED"
    report.status = "needs_review"
    report.match_state = "NEEDS_REVIEW"
    report.updated_at = m.now()
    db.commit()
    db.refresh(report)
    return report_pipeline.serialize_report(report)


@router.post("/api/school-exams/reports/{report_id}/confirm")
def confirm_school_exam_report(
    report_id: str,
    payload: SchoolExamReportConfirmIn,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """人工确认报告；必须先完成唯一关联，只改变报告状态，不改写成绩或画像。"""
    report = db.get(m.SchoolExamReport, report_id)
    if report is None or report.learner_id != owner:
        raise HTTPException(404, detail="report not found")
    if not payload.confirmed:
        raise HTTPException(422, detail="REPORT_CONFIRMATION_REQUIRED")
    if report.match_state not in {"EXACT_MATCH", "PARTIAL_MATCH"}:
        raise HTTPException(409, detail="REPORT_MATCH_REQUIRED")
    ledger = report_pipeline.apply_report_to_ledger(db, report=report)
    ledger["answer_cards_synced"] = report_pipeline.sync_answer_cards_to_ledger(db, report=report)
    report.status = "confirmed"
    report.updated_at = m.now()
    db.commit()
    db.refresh(report)
    return {**report_pipeline.serialize_report(report), "ledger": ledger}


@router.patch("/api/school-exams/reports/{report_id}")
def patch_school_exam_report(
    report_id: str,
    payload: SchoolExamReportPatchIn,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """人工补录报告身份字段（如 OCR 缺失的年级）；不写关联考试、成绩或画像。"""
    report = db.get(m.SchoolExamReport, report_id)
    if report is None or report.learner_id != owner:
        raise HTTPException(404, detail="report not found")
    updates = payload.model_dump(exclude_unset=True)
    for name, value in updates.items():
        setattr(report, name, value)
    report.status = "needs_review" if report.status == "confirmed" else report.status
    report.updated_at = m.now()
    db.commit()
    db.refresh(report)
    return report_pipeline.serialize_report(report)


@router.post("/api/school-exams/reports/{report_id}/answer-cards")
def build_report_answer_cards(
    report_id: str,
    rotation: int = Query(0),
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    report = db.get(m.SchoolExamReport, report_id)
    if report is None or report.learner_id != owner:
        raise HTTPException(404, detail="report not found")
    return report_pipeline.build_answer_card_attachments(db, report=report, rotation=rotation)


@router.get("/api/school-exams/reports/{report_id}/answer-cards")
def list_report_answer_cards(report_id: str, owner: str = Depends(require_admin), db: Session = Depends(get_db)):
    report = db.get(m.SchoolExamReport, report_id)
    if report is None or report.learner_id != owner:
        raise HTTPException(404, detail="report not found")
    return report_pipeline.list_answer_card_attachments(db, report=report)


@router.get("/api/school-exams/reports/{report_id}/answer-cards/{attachment_id}/image")
def get_report_answer_card_image(
    report_id: str,
    attachment_id: str,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    report = db.get(m.SchoolExamReport, report_id)
    if report is None or report.learner_id != owner:
        raise HTTPException(404, detail="report not found")
    attachment = db.get(m.SchoolExamReportAttachment, attachment_id)
    if attachment is None or attachment.report_id != report_id or attachment.learner_id != owner:
        raise HTTPException(404, detail="attachment not found")
    try:
        data = files.attachment_file_path(attachment).read_bytes()
    except FileNotFoundError as exc:
        raise HTTPException(409, detail="ATTACHMENT_FILE_MISSING") from exc
    if attachment.rotation:
        from io import BytesIO
        from PIL import Image

        try:
            with Image.open(BytesIO(data)) as image:
                rotated = image.convert("RGB").rotate(-int(attachment.rotation), expand=True)
                output = BytesIO()
                rotated.save(output, format="PNG")
                data = output.getvalue()
        except Exception as exc:
            raise HTTPException(409, detail="ANSWER_CARD_ROTATION_FAILED") from exc
    return Response(content=data, media_type=attachment.media_type)


@router.get("/api/school-exams/reports/{report_id}")
def get_school_exam_report(report_id: str, owner: str = Depends(require_admin), db: Session = Depends(get_db)):
    report = db.get(m.SchoolExamReport, report_id)
    if report is None or report.learner_id != owner:
        raise HTTPException(404, detail="report not found")
    return report_pipeline.serialize_report(report)


@router.post("/api/school-exams/pipeline/scan")
def scan_school_exam_papers(
    payload: SchoolPaperScanIn | None = None,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """扫描当前环境 0700 校考目录（优先选中档案 exam-paper/，否则 inbox/）；所有原卷先待核对，逐题仍走既有 ocr_draft 门禁。"""
    try:
        return exam_pipeline.scan_local_papers(
            db,
            owner=owner,
            apply_imports=bool(payload and payload.apply_imports),
            exam_id=payload.exam_id if payload else None,
        )
    except exam_pipeline.PaperPipelineError as exc:
        _raise_pipeline_error(exc)
    except HomeIdentityError as exc:
        raise HTTPException(409, detail="ENVIRONMENT_IDENTITY_INVALID") from exc


@router.post("/api/school-exams/pipeline/acquire")
def acquire_school_exam_papers(owner: str = Depends(require_admin), db: Session = Depends(get_db)):
    """通过已登记授权适配器获取并扫描试卷；未配置真实来源时明确返回 SOURCE_NOT_CONFIGURED。"""
    try:
        acquired = exam_pipeline.acquire_from_configured_source()
        scanned = exam_pipeline.scan_local_papers(db, owner=owner, apply_imports=False, source_kind="acquired")
        return {**acquired, "scan": scanned["run"], "papers": scanned["papers"]}
    except exam_pipeline.PaperPipelineError as exc:
        _raise_pipeline_error(exc)


@router.post("/api/school-exams/pipeline/papers/{paper_id}/match")
def match_school_exam_paper(
    paper_id: str,
    payload: SchoolPaperMatchIn,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """重跑严格匹配，或由管理员显式选择候选考试并确认。"""
    paper = _get_owned_paper(db, paper_id, owner)
    try:
        if payload.exam_id:
            return exam_pipeline.manual_match_paper(
                db,
                paper=paper,
                owner=owner,
                exam_id=payload.exam_id,
                confirmed_by_human=payload.confirmed_by_human,
            )
        return exam_pipeline.rematch_paper(db, paper=paper)
    except exam_pipeline.PaperPipelineError as exc:
        _raise_pipeline_error(exc)


@router.post("/api/school-exams/pipeline/papers/{paper_id}/import")
def import_school_exam_paper(
    paper_id: str,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """把唯一精确匹配/人工确认的试卷复制为私有校卷附件；不修改总分或已确认历史。"""
    paper = _get_owned_paper(db, paper_id, owner)
    try:
        return exam_pipeline.import_matched_paper(db, paper=paper, owner=owner)
    except exam_pipeline.PaperPipelineError as exc:
        _raise_pipeline_error(exc)


@router.post("/api/school-exams/pipeline/papers/{paper_id}/collect", status_code=202)
def collect_school_exam_paper(
    paper_id: str,
    payload: SchoolPaperCollectIn | None = None,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """从唯一匹配/人工确认的试卷启动单场 k12100 采集，闭合本地匹配到待核对入库的流程。"""
    paper = _get_owned_paper(db, paper_id, owner)
    if paper.status not in {"matched", "imported"} or not paper.school_exam_id:
        raise HTTPException(409, detail="SCHOOL_EXAM_MATCH_REQUIRED")
    exam = db.get(m.SchoolExam, paper.school_exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")


    options = payload or SchoolPaperCollectIn()
    return k12100_backfill.start_k12100_sync_job(
        db,
        owner=owner,
        resolve_knowledge_fn=_resolve_school_knowledge_meta,
        persist_drafts_fn=_persist_draft_items,
        save_paper_fn=save_school_paper,
        exam_keyword=None,
        target_exam_date=None,
        series_title_prefix=None,
        max_exams=1,
        confirm_total_scores=False,
        extract_existing_pdfs=options.extract_existing_pdfs,
        upload_missing_cards=options.upload_missing_cards,
        replace_unconfirmed_drafts=options.replace_unconfirmed_drafts,
        use_ai=options.use_ai,
        headless=options.headless,
    )


@router.post("/api/school-exams/pipeline/papers/{paper_id}/reject")
def reject_school_exam_paper(
    paper_id: str,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """人工忽略无法确认身份的试卷；只改本索引状态，绝不删除原始文件。"""
    paper = _get_owned_paper(db, paper_id, owner)
    if paper.status == "imported":
        raise HTTPException(409, detail="PAPER_ALREADY_IMPORTED")
    paper.status = "rejected"
    paper.match_state = "REJECTED"
    paper.updated_at = m.now()
    db.commit()
    db.refresh(paper)
    return {"paper": exam_pipeline.serialize_paper(paper)}


@router.get("/api/school-exams/{exam_id}/ranks")
def get_school_exam_ranks(exam_id: str, owner: str = Depends(require_admin), db: Session = Depends(get_db)):
    """本人排名独立查询（仅管理端）；不进入学生端响应或能力画像。"""
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    return exam_pipeline.rank_payload(db, exam=exam, owner=owner)


@router.post("/api/school-exams/{exam_id}/ranks/{rank_id}/confirm")
def confirm_school_exam_rank(
    exam_id: str,
    rank_id: str,
    payload: SchoolExamRankConfirmIn,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """人工确认平台本人排名事实；只更新核对状态，不修改排名值或能力证据。"""
    _ = payload
    return exam_pipeline.confirm_rank(db, rank_id=rank_id, owner=owner, exam_id=exam_id)


@router.post(
    "/api/school-exams/k12100-sync/import-bundle",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": K12100ImportBundleIn.model_json_schema(),
                }
            },
        }
    },
)
async def import_k12100_bundle_endpoint(
    request: Request,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """导入宿主机导出的脱敏 k12100 采集包（≤ 15 MiB），跨环境统一执行全科建档/提干与草稿入库。"""
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > k12100_backfill.MAX_BUNDLE_BODY_BYTES:
            raise HTTPException(413, detail="K12100_BUNDLE_TOO_LARGE")
        raw.extend(chunk)
    try:
        payload = K12100ImportBundleIn.model_validate_json(bytes(raw))
    except Exception as exc:
        raise HTTPException(422, detail="K12100_INVALID_BUNDLE") from exc

    return await run_in_threadpool(
        k12100_backfill.apply_k12100_bundle,
        db,
        owner=owner,
        raw_bundle=payload.bundle,
        resolve_knowledge_fn=_resolve_school_knowledge_meta,
        persist_drafts_fn=_persist_draft_items,
        save_paper_fn=save_school_paper,
        exam_keyword=payload.exam_keyword,
        target_exam_date=payload.target_exam_date,
        series_title_prefix=payload.series_title_prefix,
        max_exams=payload.max_exams,
        confirm_total_scores=payload.confirm_total_scores,
        extract_existing_pdfs=payload.extract_existing_pdfs,
        upload_missing_cards=payload.upload_missing_cards,
        replace_unconfirmed_drafts=payload.replace_unconfirmed_drafts,
        use_ai=payload.use_ai,
        archive_exam_id=payload.archive_exam_id,
    )
