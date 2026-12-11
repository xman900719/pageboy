"""校考分析报告答题卡生成、台账建档同步、重复合并与本地水合。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m
from . import private_files as files
from . import school_exam_pipeline as papers
from .home import build_school_exam_archive_dir_name
from .school_exam_matcher import (
    canonical_report_type_and_seq,
    normalize_academic_year,
    normalize_grade,
    reports_represent_same_exam,
)
from .school_report_items import generate_item_drafts
from . import school_report_parser as report_parser
from .school_report_registry import (
    SUBJECT_CN,
    VALID_SCHOOL_SUBJECTS,
    _apply_doc_fields_to_report,
    _clean_report_series_title,
    _exam_matches_subject,
    _merge_report_subjects,
    _parse_k12100_exam_date,
    _refresh_canonical_exam_key,
    _safe_unlink_unused_blob,
    _write_report_scoped_blob,
    match_report,
    normalize_report_exam_type,
    register_report_bytes,
    serialize_report,
)

def scan_reports(db: Session, *, owner: str, environment: str | None = None) -> dict[str, Any]:
    inbox = papers.ensure_inbox(environment)
    found, _path_errors = papers.iter_source_files(inbox)
    reports: list[m.SchoolExamReport] = []
    skipped = 0
    for path in found:
        if path.suffix.lower() != ".pdf":
            continue
        try:
            data, media_type = papers._read_validated_file(path)
        except Exception:
            skipped += 1
            continue
        try:
            report, _created = register_report_bytes(
                db,
                owner=owner,
                data=data,
                filename=path.name,
                media_type=media_type,
                source_ref=f"inbox/{path.relative_to(inbox).as_posix()}",
            )
        except Exception:
            skipped += 1
            continue
        reports.append(report)
    db.commit()
    consolidate_duplicate_reports(db, owner=owner)
    canonical_reports: list[m.SchoolExamReport] = []
    seen_ids: set[str] = set()
    for item in papers.select_canonical_reports(reports):
        refreshed = db.get(m.SchoolExamReport, item.id)
        if refreshed is not None and refreshed.id not in seen_ids:
            seen_ids.add(refreshed.id)
            canonical_reports.append(refreshed)
    return {"discovered": len(canonical_reports), "skipped": skipped, "reports": [serialize_report(item) for item in canonical_reports]}

def build_answer_card_attachments(
    db: Session,
    *,
    report: m.SchoolExamReport,
    rotation: int = 0,
    archive_dir: str | None = None,
) -> dict[str, Any]:
    """把报告册中的答题卡页渲染为私有 PNG；按 (报告, 学科, 页码) 幂等。"""
    pages = report.answer_card_pages or {}
    if not pages:
        raise HTTPException(409, detail="REPORT_ANSWER_CARD_PAGES_MISSING")
    if rotation not in {0, 90, 180, 270}:
        raise HTTPException(422, detail="INVALID_ANSWER_CARD_ROTATION")
    try:
        source = files.attachment_file_path(report).read_bytes()
    except FileNotFoundError as exc:
        raise HTTPException(409, detail="REPORT_FILE_MISSING") from exc
    import subprocess
    from hashlib import sha256
    from tempfile import TemporaryDirectory

    active_pairs = {
        (str(subject), int(page_number))
        for subject, page_numbers in pages.items()
        for page_number in (page_numbers or [])
    }
    stale_cards = [
        att
        for att in db.execute(
            select(m.SchoolExamReportAttachment).where(m.SchoolExamReportAttachment.report_id == report.id)
        ).scalars().all()
        if (att.subject, att.page_number) not in active_pairs
    ]
    stale_refs = [(att.storage_key, att.relative_path) for att in stale_cards]
    for att in stale_cards:
        db.delete(att)
    if stale_cards:
        db.flush()
        for key, rel in stale_refs:
            _safe_unlink_unused_blob(db, key, rel)

    with TemporaryDirectory(prefix="pageboy-card-") as directory:
        root = Path(directory)
        pdf = root / "report.pdf"
        pdf.write_bytes(source)
        created: list[m.SchoolExamReportAttachment] = []
        for subject, page_numbers in pages.items():
            for page_number in page_numbers:
                existing = db.execute(
                    select(m.SchoolExamReportAttachment).where(
                        m.SchoolExamReportAttachment.report_id == report.id,
                        m.SchoolExamReportAttachment.subject == subject,
                        m.SchoolExamReportAttachment.page_number == page_number,
                    )
                ).scalars().first()
                if existing is not None:
                    if existing.rotation != rotation:
                        existing.rotation = rotation
                    created.append(existing)
                    continue
                prefix = root / f"page-{subject}-{page_number}"
                result = subprocess.run(
                    ["pdftoppm", "-f", str(page_number), "-l", str(page_number), "-r", "120", "-png", str(pdf), str(prefix)],
                    capture_output=True,
                    timeout=60,
                    check=False,
                )
                images = sorted(root.glob(f"{prefix.name}-*.png"))
                if result.returncode != 0 or not images:
                    continue
                data = images[0].read_bytes()
                card_filename = f"答题卡-{subject}-{page_number}.png"
                card_key, card_rel = _write_report_scoped_blob(card_filename, data)
                attachment = m.SchoolExamReportAttachment(
                    report_id=report.id,
                    learner_id=report.learner_id,
                    subject=subject,
                    page_number=page_number,
                    filename=card_filename,
                    media_type="image/png",
                    byte_size=len(data),
                    storage_key=card_key,
                    relative_path=card_rel,
                    sha256=sha256(data).hexdigest(),
                    rotation=rotation,
                )
                db.add(attachment)
                db.flush()
                created.append(attachment)
        db.commit()
        for attachment in created:
            db.refresh(attachment)
        synced = sync_answer_cards_to_ledger(db, report=report, archive_dir=archive_dir)
        db.commit()
        return {"created": len(created), "attachments": [_serialize_card(attachment) for attachment in created], "ledger_synced": synced}


def _serialize_card(attachment: m.SchoolExamReportAttachment) -> dict[str, Any]:
    return {
        "id": attachment.id,
        "subject": attachment.subject,
        "page_number": attachment.page_number,
        "filename": attachment.filename,
        "media_type": attachment.media_type,
        "byte_size": attachment.byte_size,
        "rotation": attachment.rotation,
        "created_at": attachment.created_at.isoformat() if attachment.created_at else None,
    }


def list_answer_card_attachments(db: Session, *, report: m.SchoolExamReport) -> list[dict[str, Any]]:
    rows = db.execute(
        select(m.SchoolExamReportAttachment)
        .where(m.SchoolExamReportAttachment.report_id == report.id)
        .order_by(m.SchoolExamReportAttachment.subject, m.SchoolExamReportAttachment.page_number)
    ).scalars().all()
    return [_serialize_card(item) for item in rows]


def sync_report_ranks_and_benchmarks(
    db: Session,
    *,
    report: m.SchoolExamReport,
    ownership_basis: str = "k12100_total_report_pdf",
) -> int:
    """将报告中的学科级与全科总分排名及班级/年级最高分幂等写入台账与排名快照。"""
    links = [link for link in (report.linked_exam_ids or []) if isinstance(link, dict) and link.get("exam_id")]
    if not links:
        return 0
    subject_map = {
        str(item.get("subject")): item
        for item in (report.subjects or [])
        if isinstance(item, dict) and item.get("subject")
    }

    total_entries: list[dict[str, Any]] = []
    if report.total_class_rank is not None and int(report.total_class_rank) > 0:
        total_entries.append(
            {
                "scope": "class",
                "rank_value": int(report.total_class_rank),
                "participant_count": None,
                "percentile": None,
                "highest_score": report.total_class_highest,
                "source_field": "report.total.class_rank",
            }
        )
    if report.total_grade_rank is not None and int(report.total_grade_rank) > 0:
        total_entries.append(
            {
                "scope": "grade",
                "rank_value": int(report.total_grade_rank),
                "participant_count": int(report.total_participants) if report.total_participants else None,
                "percentile": None,
                "highest_score": report.total_grade_highest,
                "source_field": "report.total.grade_rank",
            }
        )

    created_total = 0
    seen_total_exam_ids: set[str] = set()
    for link in links:
        subject = str(link.get("subject") or "")
        exam = db.get(m.SchoolExam, str(link.get("exam_id") or ""))
        if exam is None or exam.learner_id != report.learner_id:
            continue
        item = subject_map.get(subject)
        subj_entries: list[dict[str, Any]] = []
        if item is not None:
            cls_hi = item.get("class_highest")
            grd_hi = item.get("grade_highest")
            if exam.subject != "all":
                if cls_hi is not None and (exam.class_highest is None or not exam.confirmed_by_user):
                    exam.class_highest = round(float(cls_hi), 2)
                if grd_hi is not None and (exam.grade_highest is None or not exam.confirmed_by_user):
                    exam.grade_highest = round(float(grd_hi), 2)
            else:
                if report.total_class_highest is not None and (exam.class_highest is None or not exam.confirmed_by_user):
                    exam.class_highest = round(float(report.total_class_highest), 2)
                if report.total_grade_highest is not None and (exam.grade_highest is None or not exam.confirmed_by_user):
                    exam.grade_highest = round(float(report.total_grade_highest), 2)
            if item.get("class_rank") is not None and int(item["class_rank"]) > 0:
                subj_entries.append(
                    {
                        "scope": "class",
                        "rank_value": int(item["class_rank"]),
                        "participant_count": None,
                        "percentile": None,
                        "highest_score": cls_hi,
                        "source_field": f"report.{subject}.class_rank",
                    }
                )
            if item.get("grade_rank") is not None and int(item["grade_rank"]) > 0:
                participants = int(item["participants"]) if item.get("participants") else None
                subj_entries.append(
                    {
                        "scope": "grade",
                        "rank_value": int(item["grade_rank"]),
                        "participant_count": participants,
                        "percentile": None,
                        "highest_score": grd_hi,
                        "source_field": f"report.{subject}.grade_rank",
                    }
                )
        if subj_entries:
            created_total += len(
                papers.persist_rank_entries(
                    db,
                    exam=exam,
                    owner=report.learner_id,
                    subject_scope=subject,
                    entries=subj_entries,
                    source_name="k12100",
                    ownership_status="verified",
                    ownership_basis=ownership_basis,
                )
            )
        if total_entries and exam.id not in seen_total_exam_ids:
            seen_total_exam_ids.add(exam.id)
            created_total += len(
                papers.persist_rank_entries(
                    db,
                    exam=exam,
                    owner=report.learner_id,
                    subject_scope="total",
                    entries=total_entries,
                    source_name="k12100",
                    ownership_status="verified",
                    ownership_basis=ownership_basis,
                )
            )
    return created_total


def apply_report_to_ledger(
    db: Session,
    *,
    report: m.SchoolExamReport,
    confirm_subjects: set[str] | None = None,
) -> dict[str, Any]:
    """把已人工确认报告中的待核对分值与排名基准回写台账；绝不连带自动锁定未逐科核对的总分。"""
    subject_map = {str(item.get("subject")): item for item in (report.subjects or [])}
    applied: list[str] = []
    conflicts: list[str] = []
    skipped: list[str] = []
    for link in report.linked_exam_ids or []:
        subject = str(link.get("subject") or "")
        values = subject_map.get(subject)
        if values is None:
            skipped.append(subject)
            continue
        exam = db.get(m.SchoolExam, link.get("exam_id"))
        if exam is None or exam.learner_id != report.learner_id:
            continue
        score = values.get("score")
        max_score = values.get("max_score")
        if score is None or max_score is None:
            skipped.append(subject)
            continue
        if exam.confirmed_by_user:
            if abs(float(exam.earned_points) - float(score)) > 0.01 or abs(float(exam.max_points) - float(max_score)) > 0.01:
                conflicts.append(subject)
            continue
        exam.earned_points = float(score)
        exam.max_points = float(max_score)
        if confirm_subjects is not None and subject in confirm_subjects:
            exam.confirmed_by_user = True
        if not exam.grade and report.grade:
            exam.grade = report.grade
        if not exam.exam_type and report.exam_type:
            canonical_type, canonical_label, _ = normalize_report_exam_type(report.exam_type, fallback_title=report.title)
            if canonical_type:
                exam.exam_type = canonical_type
                if not exam.exam_type_label and canonical_label:
                    exam.exam_type_label = canonical_label
        if not exam.academic_year and report.academic_year:
            exam.academic_year = report.academic_year
        if not exam.external_exam_id and report.external_exam_id:
            exam.external_exam_id = report.external_exam_id
        applied.append(subject)
    ranks_synced = sync_report_ranks_and_benchmarks(db, report=report, ownership_basis="matched_report_pdf")
    return {"applied_subjects": applied, "conflict_subjects": conflicts, "skipped_subjects": skipped, "ranks_synced": ranks_synced}


def upsert_exams_from_report(
    db: Session,
    *,
    report: m.SchoolExamReport,
    platform_meta: dict[str, Any] | None = None,
    archive_dir: str | None = None,
    allow_create: bool = True,
    archive_exam_id: str | None = None,
) -> dict[str, Any]:
    """按下载报告与平台元数据新建、更新未锁分或补全空身份字段；绝不静默覆盖锁分或身份冲突。"""
    meta = platform_meta or {}
    target_archive_exam: m.SchoolExam | None = None
    if archive_exam_id:
        candidate_archive = db.get(m.SchoolExam, archive_exam_id)
        if candidate_archive is not None and candidate_archive.learner_id == report.learner_id:
            target_archive_exam = candidate_archive
    norm_date_str, canonical_date = _parse_k12100_exam_date(report.exam_date or meta.get("exam_date"))
    norm_year = normalize_academic_year(report.academic_year or meta.get("academic_year"))
    norm_grade = normalize_grade(report.grade) or normalize_grade(meta.get("grade"))
    canonical_type, canonical_type_label, raw_type_display = normalize_report_exam_type(
        report.exam_type,
        fallback_title=report.title or meta.get("exam_name"),
        platform_type_name=meta.get("exam_type"),
    )
    series_title = _clean_report_series_title(report.title or meta.get("exam_name"), fallback_label=raw_type_display)
    ext_id = report.external_exam_id or (str(meta.get("external_exam_id") or "").strip()[:80] or None)
    shared_archive_dir = (archive_dir or "").strip() or None
    if not shared_archive_dir:
        all_subject_exams = db.execute(
            select(m.SchoolExam)
            .where(m.SchoolExam.learner_id == report.learner_id, m.SchoolExam.subject == "all")
            .order_by(m.SchoolExam.created_at.desc())
        ).scalars().all()
        for item in all_subject_exams:
            if norm_date_str and str(item.exam_date)[:7] != norm_date_str[:7]:
                continue
            if series_title and series_title not in item.title and item.title not in series_title:
                continue
            if item.archive_dir:
                shared_archive_dir = item.archive_dir
                break

    actions: list[dict[str, Any]] = []
    counts = {
        "created": 0,
        "updated": 0,
        "filled": 0,
        "unchanged": 0,
        "locked_conflict": 0,
        "identity_conflict": 0,
        "awaiting_exam_date": 0,
        "ambiguous": 0,
        "skipped": 0,
    }

    archive_links: list[dict[str, Any]] = []
    archive_meta_synced = False
    for item in report.subjects or []:
        subject = str(item.get("subject") or "").strip()
        if subject not in VALID_SCHOOL_SUBJECTS:
            continue
        subject_cn = SUBJECT_CN[subject]
        score = item.get("score")
        max_score = item.get("max_score")
        candidates = db.execute(
            select(m.SchoolExam).where(m.SchoolExam.learner_id == report.learner_id, m.SchoolExam.subject == subject)
        ).scalars().all()
        if ext_id:
            ext_matches = [exam for exam in candidates if exam.external_exam_id == ext_id]
            matches = ext_matches if ext_matches else [exam for exam in candidates if _exam_matches_subject(report, exam, subject)]
        else:
            matches = [exam for exam in candidates if _exam_matches_subject(report, exam, subject)]

        if not matches and canonical_date is not None and norm_date_str is not None:

            near_conflicts = [
                exam
                for exam in candidates
                if (not exam.external_exam_id or not ext_id or exam.external_exam_id == ext_id)
                and (not norm_year or not exam.academic_year or exam.academic_year == norm_year)
                and (not canonical_type or not exam.exam_type or exam.exam_type == canonical_type)
                and exam.exam_date is not None
                and (
                    (len(norm_date_str) == 10 and exam.exam_date == canonical_date)
                    or (exam.source_kind == "manual" and exam.exam_date.day == 1 and str(exam.exam_date)[:7] == norm_date_str[:7])
                )
            ]
            if near_conflicts:
                matches = near_conflicts

        if len(matches) > 1:
            counts["ambiguous"] += 1
            actions.append(
                {
                    "subject": subject,
                    "subject_label": subject_cn,
                    "action": "ambiguous",
                    "exam_id": "",
                    "exam_title": "",
                    "exam_date": norm_date_str or "",
                    "earned_points": score,
                    "max_points": max_score,
                    "confirmed_by_user": False,
                    "filled_fields": [],
                    "conflict_fields": [],
                    "message": f"库中存在 {len(matches)} 个同科候选档案，已跳过自动写入。",
                }
            )
            continue

        if len(matches) == 0:
            if not allow_create:
                if target_archive_exam is not None:
                    filled_fields: list[str] = []
                    if not archive_meta_synced:
                        if not target_archive_exam.grade and norm_grade:
                            target_archive_exam.grade = norm_grade[:20]
                            filled_fields.append("grade")
                        if not target_archive_exam.exam_type and canonical_type:
                            target_archive_exam.exam_type = canonical_type
                            filled_fields.append("exam_type")
                        if not target_archive_exam.exam_type_label and canonical_type_label:
                            target_archive_exam.exam_type_label = canonical_type_label[:40]
                            filled_fields.append("exam_type_label")
                        if not target_archive_exam.academic_year and norm_year:
                            target_archive_exam.academic_year = norm_year
                            filled_fields.append("academic_year")
                        if not target_archive_exam.series_title and series_title:
                            target_archive_exam.series_title = series_title[:160]
                            filled_fields.append("series_title")
                        if not target_archive_exam.external_exam_id and ext_id:
                            target_archive_exam.external_exam_id = ext_id
                            filled_fields.append("external_exam_id")
                        if (
                            canonical_date is not None
                            and norm_date_str is not None
                            and len(norm_date_str) == 10
                            and target_archive_exam.source_kind == "manual"
                            and target_archive_exam.exam_date is not None
                            and target_archive_exam.exam_date.day == 1
                            and target_archive_exam.exam_date.year == canonical_date.year
                            and target_archive_exam.exam_date.month == canonical_date.month
                            and target_archive_exam.exam_date != canonical_date
                        ):
                            target_archive_exam.exam_date = canonical_date
                            filled_fields.append("exam_date")
                        if shared_archive_dir and not target_archive_exam.archive_dir:
                            target_archive_exam.archive_dir = shared_archive_dir
                        if (
                            target_archive_exam.subject == "all"
                            and not target_archive_exam.confirmed_by_user
                            and report.report_total_score is not None
                            and report.report_total_max is not None
                            and float(report.report_total_max) > 0
                        ):
                            target_archive_exam.earned_points = round(float(report.report_total_score), 2)
                            target_archive_exam.max_points = round(float(report.report_total_max), 2)
                        archive_meta_synced = True
                    archive_links.append(
                        {
                            "subject": subject,
                            "exam_id": target_archive_exam.id,
                            "title": target_archive_exam.title,
                            "exam_date": str(target_archive_exam.exam_date),
                            "match": "EXACT_MATCH",
                        }
                    )
                    act_name = "filled" if filled_fields else "updated"
                    counts[act_name] += 1
                    actions.append(
                        {
                            "subject": subject,
                            "subject_label": subject_cn,
                            "action": act_name,
                            "exam_id": target_archive_exam.id,
                            "exam_title": target_archive_exam.title,
                            "exam_date": str(target_archive_exam.exam_date),
                            "earned_points": score,
                            "max_points": max_score,
                            "confirmed_by_user": bool(item.get("confirmed_by_user")),
                            "filled_fields": filled_fields,
                            "conflict_fields": [],
                            "message": "已同步至当前全科校考档案（未自动新建台账）。",
                        }
                    )
                else:
                    counts["skipped"] += 1
                    actions.append(
                        {
                            "subject": subject,
                            "subject_label": subject_cn,
                            "action": "skipped",
                            "exam_id": "",
                            "exam_title": "",
                            "exam_date": norm_date_str or "",
                            "earned_points": score,
                            "max_points": max_score,
                            "confirmed_by_user": False,
                            "filled_fields": [],
                            "conflict_fields": [],
                            "message": "未匹配到既有校考档案，已按规则跳过自动建档。",
                        }
                    )
                continue
            if canonical_date is None or norm_date_str is None:
                counts["awaiting_exam_date"] += 1
                actions.append(
                    {
                        "subject": subject,
                        "subject_label": subject_cn,
                        "action": "awaiting_exam_date",
                        "exam_id": "",
                        "exam_title": "",
                        "exam_date": "",
                        "earned_points": score,
                        "max_points": max_score,
                        "confirmed_by_user": False,
                        "filled_fields": [],
                        "conflict_fields": [],
                        "message": "k12100 未提供可验证考试日期，未自动建档；可手工建档后重试。",
                    }
                )
                continue
            if score is None or max_score is None or float(max_score) <= 0:
                counts["skipped"] += 1
                actions.append(
                    {
                        "subject": subject,
                        "subject_label": subject_cn,
                        "action": "skipped",
                        "exam_id": "",
                        "exam_title": "",
                        "exam_date": norm_date_str,
                        "earned_points": score,
                        "max_points": max_score,
                        "confirmed_by_user": False,
                        "filled_fields": [],
                        "conflict_fields": [],
                        "message": "报告缺少该科总分或满分，跳过新建。",
                    }
                )
                continue
            new_score = round(float(score), 2)
            new_max = round(float(max_score), 2)
            if new_score > new_max:
                counts["skipped"] += 1
                actions.append(
                    {
                        "subject": subject,
                        "subject_label": subject_cn,
                        "action": "skipped",
                        "exam_id": "",
                        "exam_title": "",
                        "exam_date": norm_date_str,
                        "earned_points": score,
                        "max_points": max_score,
                        "confirmed_by_user": False,
                        "filled_fields": [],
                        "conflict_fields": [],
                        "message": "报告得分高于满分，已拦截建档，请核对报告解析。",
                    }
                )
                continue
            desired_title = f"{series_title} · {subject_cn}"[:160]
            exam = m.SchoolExam(
                learner_id=report.learner_id,
                subject=subject,
                exam_date=canonical_date,
                title=desired_title,
                earned_points=new_score,
                max_points=new_max,
                confirmed_by_user=False,
                grade=norm_grade,
                exam_type=canonical_type,
                exam_type_label=canonical_type_label,
                academic_year=norm_year,
                series_title=series_title[:160],
                external_exam_id=ext_id,
                source_kind="k12100",
                archive_dir=shared_archive_dir,
            )
            db.add(exam)
            db.flush()
            if not shared_archive_dir:
                shared_archive_dir = build_school_exam_archive_dir_name(
                    exam.exam_date, series_title or exam.title, exam.id
                )
                exam.archive_dir = shared_archive_dir
            files.ensure_school_exam_archive_dirs(shared_archive_dir)
            counts["created"] += 1
            actions.append(
                {
                    "subject": subject,
                    "subject_label": subject_cn,
                    "action": "created",
                    "exam_id": exam.id,
                    "exam_title": exam.title,
                    "exam_date": str(exam.exam_date),
                    "earned_points": exam.earned_points,
                    "max_points": exam.max_points,
                    "confirmed_by_user": False,
                    "filled_fields": [
                        field
                        for field, val in (
                            ("exam_date", norm_date_str),
                            ("academic_year", norm_year),
                            ("grade", norm_grade),
                            ("exam_type", canonical_type),
                            ("external_exam_id", ext_id),
                        )
                        if val
                    ],
                    "conflict_fields": [],
                    "message": "已按 k12100 首页日期与报告身份新建待核对档案。",
                }
            )
            continue

        exam = matches[0]
        conflicts: list[str] = []
        if exam.academic_year and norm_year and exam.academic_year != norm_year:
            conflicts.append("academic_year")
        if exam.grade and norm_grade and normalize_grade(exam.grade) != norm_grade:
            conflicts.append("grade")
        if exam.exam_type and canonical_type:
            if exam.exam_type != canonical_type:
                conflicts.append("exam_type")
            elif exam.exam_type == "other" and exam.exam_type_label and canonical_type_label and exam.exam_type_label != canonical_type_label:
                conflicts.append("exam_type")
        if canonical_date is not None and norm_date_str is not None and exam.exam_date is not None:
            exam_date_str = str(exam.exam_date)
            if exam_date_str[:7] != norm_date_str[:7]:
                conflicts.append("exam_date")
            elif len(norm_date_str) == 10 and exam.exam_date.day != 1 and exam.exam_date != canonical_date:
                conflicts.append("exam_date")
        if exam.external_exam_id and ext_id and exam.external_exam_id != ext_id:
            conflicts.append("external_exam_id")

        if conflicts:
            counts["identity_conflict"] += 1
            actions.append(
                {
                    "subject": subject,
                    "subject_label": subject_cn,
                    "action": "identity_conflict",
                    "exam_id": exam.id,
                    "exam_title": exam.title,
                    "exam_date": str(exam.exam_date),
                    "earned_points": exam.earned_points,
                    "max_points": exam.max_points,
                    "confirmed_by_user": bool(exam.confirmed_by_user),
                    "filled_fields": [],
                    "conflict_fields": conflicts,
                    "message": f"与库中非空身份字段冲突（{'、'.join(conflicts)}），未覆盖原档案。",
                }
            )
            continue

        filled_fields: list[str] = []
        if not exam.grade and norm_grade:
            exam.grade = norm_grade[:20]
            filled_fields.append("grade")
        elif exam.grade and norm_grade and normalize_grade(exam.grade) == norm_grade and exam.grade != norm_grade:
            exam.grade = norm_grade[:20]
        if not exam.exam_type and canonical_type:
            exam.exam_type = canonical_type
            filled_fields.append("exam_type")
        if not exam.exam_type_label and canonical_type_label:
            exam.exam_type_label = canonical_type_label[:40]
            filled_fields.append("exam_type_label")
        if not exam.academic_year and norm_year:
            exam.academic_year = norm_year
            filled_fields.append("academic_year")
        if not exam.series_title and series_title:
            exam.series_title = series_title[:160]
            filled_fields.append("series_title")
        if not exam.external_exam_id and ext_id:
            exam.external_exam_id = ext_id
            filled_fields.append("external_exam_id")
        if (
            canonical_date is not None
            and norm_date_str is not None
            and len(norm_date_str) == 10
            and exam.source_kind == "manual"
            and exam.exam_date is not None
            and exam.exam_date.day == 1
            and exam.exam_date.year == canonical_date.year
            and exam.exam_date.month == canonical_date.month
            and exam.exam_date != canonical_date
        ):
            exam.exam_date = canonical_date
            filled_fields.append("exam_date")

        score_changed = False
        locked_conflict = False
        if score is not None and max_score is not None and float(max_score) > 0:
            new_score = round(float(score), 2)
            new_max = round(float(max_score), 2)
            if exam.confirmed_by_user:
                if abs(float(exam.earned_points) - new_score) > 0.01 or abs(float(exam.max_points) - new_max) > 0.01:
                    locked_conflict = True
            elif new_score <= new_max and (
                abs(float(exam.earned_points) - new_score) > 0.01 or abs(float(exam.max_points) - new_max) > 0.01
            ):
                exam.max_points = new_max
                exam.earned_points = new_score
                score_changed = True

        if locked_conflict:
            action = "locked_conflict"
            msg = (
                f"已人工锁定总分 {exam.earned_points:g}/{exam.max_points:g}，与报告 {float(score):g}/{float(max_score):g} 不同；"
                "按锁分红线保留原值。"
            )
        elif score_changed:
            action = "updated"
            msg = "已更新待核对总分" + (f"并补全 {'、'.join(filled_fields)}" if filled_fields else "") + "。"
        elif filled_fields:
            action = "filled"
            msg = f"已补全缺失字段（{'、'.join(filled_fields)}）。"
        else:
            action = "unchanged"
            msg = "档案已完整，无需改动。"

        counts[action] += 1
        actions.append(
            {
                "subject": subject,
                "subject_label": subject_cn,
                "action": action,
                "exam_id": exam.id,
                "exam_title": exam.title,
                "exam_date": str(exam.exam_date),
                "earned_points": exam.earned_points,
                "max_points": exam.max_points,
                "confirmed_by_user": bool(exam.confirmed_by_user),
                "filled_fields": filled_fields,
                "conflict_fields": [],
                "message": msg,
            }
        )

    db.flush()
    match_report(db, report=report)
    if archive_links:
        existing_links = [
            lnk for lnk in (report.linked_exam_ids or [])
            if isinstance(lnk, dict) and lnk.get("subject") not in {a["subject"] for a in archive_links}
        ]
        report.linked_exam_ids = [*existing_links, *archive_links]
        report.match_state = "EXACT_MATCH"
        db.flush()
    ranks_synced = sync_report_ranks_and_benchmarks(
        db,
        report=report,
        ownership_basis="k12100_total_report_pdf" if (ext_id or report.external_exam_id) else "matched_report_pdf",
    )
    return {"counts": counts, "actions": actions, "ranks_synced": ranks_synced}


def sync_answer_cards_to_ledger(
    db: Session,
    *,
    report: m.SchoolExamReport,
    archive_dir: str | None = None,
) -> int:
    """把报告答题卡页同步为已关联校考的私有附件；按 SHA-256 与规范页码集合去重，避免重复写入。"""
    links = {str(link.get("subject")): str(link.get("exam_id")) for link in (report.linked_exam_ids or [])}
    if not links:
        return 0
    from hashlib import sha256
    from io import BytesIO
    from PIL import Image

    synced = 0
    active_pages = {
        (str(subj), int(p))
        for subj, plist in (report.answer_card_pages or {}).items()
        for p in (plist or [])
    }
    attachments = [
        card
        for card in db.execute(
            select(m.SchoolExamReportAttachment)
            .where(m.SchoolExamReportAttachment.report_id == report.id)
            .order_by(m.SchoolExamReportAttachment.subject, m.SchoolExamReportAttachment.page_number)
        ).scalars().all()
        if not active_pages or (card.subject, card.page_number) in active_pages
    ]
    by_subj_cards: dict[str, list[m.SchoolExamReportAttachment]] = {}
    for card in attachments:
        by_subj_cards.setdefault(card.subject, []).append(card)

    for subject, cards in by_subj_cards.items():
        exam_id = links.get(subject)
        if not exam_id:
            continue
        target_exam = db.get(m.SchoolExam, exam_id)
        target_archive_dir = (
            (archive_dir or "").strip()
            or (target_exam.archive_dir if target_exam and target_exam.archive_dir else "")
            or build_school_exam_archive_dir_name(
                report.exam_date or (target_exam.exam_date if target_exam else "unknown"),
                report.title or (target_exam.title if target_exam else "school-exam"),
                exam_id,
            )
        )
        if target_exam is not None and not target_exam.archive_dir:
            target_exam.archive_dir = target_archive_dir
        expected_names = {f"报告答题卡-{c.subject}-第{c.page_number}页.png" for c in cards}
        existing_rows = db.execute(
            select(m.SchoolPaperAttachment)
            .where(m.SchoolPaperAttachment.school_exam_id == exam_id)
            .order_by(m.SchoolPaperAttachment.created_at.asc(), m.SchoolPaperAttachment.id.asc())
        ).scalars().all()

        kept_hashes: set[str] = set()
        for att in list(existing_rows):
            is_auto = att.filename.startswith(f"报告答题卡-{subject}-第")
            is_stale = is_auto and att.filename not in expected_names
            is_dup_auto = is_auto and att.sha256 in kept_hashes
            if is_stale or is_dup_auto:
                old_key = att.storage_key
                old_rel = getattr(att, "relative_path", None)
                db.delete(att)
                db.flush()
                _safe_unlink_unused_blob(db, old_key, old_rel)
                existing_rows.remove(att)
            else:
                kept_hashes.add(att.sha256)

        by_name = {att.filename: att for att in existing_rows}
        known_hashes = {att.sha256 for att in existing_rows}

        for card in cards:
            filename = f"报告答题卡-{card.subject}-第{card.page_number}页.png"
            try:
                data = files.attachment_file_path(card).read_bytes()
            except FileNotFoundError:
                continue
            if card.rotation:
                try:
                    with Image.open(BytesIO(data)) as image:
                        output = BytesIO()
                        image.convert("RGB").rotate(-int(card.rotation), expand=True).save(output, format="PNG")
                        data = output.getvalue()
                except Exception:
                    continue
            digest = sha256(data).hexdigest()
            exists = by_name.get(filename)
            if exists is not None:
                if exists.sha256 != digest:
                    old_key = exists.storage_key
                    old_rel = getattr(exists, "relative_path", None)
                    new_key, new_rel = files.write_school_exam_file(
                        target_archive_dir, "answer-sheet", filename, data
                    )
                    exists.storage_key = new_key
                    exists.relative_path = new_rel
                    exists.category = "answer_sheet"
                    exists.sha256 = digest
                    exists.byte_size = len(data)
                    known_hashes.add(digest)
                    db.flush()
                    _safe_unlink_unused_blob(db, old_key, old_rel)
                continue
            if digest in known_hashes:
                continue
            new_key, new_rel = files.write_school_exam_file(
                target_archive_dir, "answer-sheet", filename, data
            )
            new_att = m.SchoolPaperAttachment(
                school_exam_id=exam_id,
                owner_id=report.learner_id,
                filename=filename,
                media_type="image/png",
                sha256=digest,
                byte_size=len(data),
                storage_key=new_key,
                category="answer_sheet",
                relative_path=new_rel,
            )
            db.add(new_att)
            known_hashes.add(digest)
            by_name[filename] = new_att
            synced += 1
    return synced


def consolidate_duplicate_reports(db: Session, *, owner: str) -> int:
    """无损合并历史重复写入的同场报告（如收件箱 21 页版与 k12100 25 页版），并清理重复附件。"""
    reports = db.execute(
        select(m.SchoolExamReport)
        .where(m.SchoolExamReport.learner_id == owner)
        .order_by(m.SchoolExamReport.created_at.desc(), m.SchoolExamReport.id.desc())
    ).scalars().all()
    if len(reports) <= 1:
        return 0

    clusters: list[list[m.SchoolExamReport]] = []
    for rep in reports:
        rep_links = [
            str(link.get("exam_id") or "")
            for link in (rep.linked_exam_ids or [])
            if isinstance(link, dict) and link.get("exam_id")
        ]
        placed = False
        for grp in clusters:
            anchor = grp[0]
            if reports_represent_same_exam(
                a_ext_id=rep.external_exam_id,
                a_year=rep.academic_year,
                a_grade=rep.grade,
                a_type=rep.exam_type,
                a_seq=rep.exam_sequence,
                a_title=rep.title,
                a_date=rep.exam_date,
                a_linked_ids=rep_links,
                b=anchor,
            ):
                grp.append(rep)
                placed = True
                break
        if not placed:
            clusters.append([rep])

    removed = 0
    for grp in clusters:
        if len(grp) <= 1:
            continue
        grp.sort(
            key=lambda r: (
                bool(r.external_exam_id),
                len(r.subjects or []),
                len(r.questions or []),
                r.pages or 0,
                bool(r.exam_date),
            ),
            reverse=True,
        )
        winner = grp[0]
        for loser in grp[1:]:
            if not winner.external_exam_id and loser.external_exam_id:
                winner.external_exam_id = loser.external_exam_id
            if not winner.exam_date and loser.exam_date:
                winner.exam_date = loser.exam_date
            if winner.total_participants is None and loser.total_participants is not None:
                winner.total_participants = loser.total_participants
            if winner.total_class_highest is None and loser.total_class_highest is not None:
                winner.total_class_highest = loser.total_class_highest
            if winner.total_grade_highest is None and loser.total_grade_highest is not None:
                winner.total_grade_highest = loser.total_grade_highest
            winner.subjects = _merge_report_subjects(loser.subjects, winner.subjects)
            if len(loser.questions or []) > len(winner.questions or []):
                winner.questions = loser.questions
            if len(loser.answer_card_pages or {}) > len(winner.answer_card_pages or {}):
                winner.answer_card_pages = loser.answer_card_pages
            if loser.status == "confirmed" and winner.status != "confirmed":
                winner.status = "confirmed"

            loser_key = loser.storage_key
            loser_rel = loser.relative_path
            loser_cards = db.execute(
                select(m.SchoolExamReportAttachment).where(m.SchoolExamReportAttachment.report_id == loser.id)
            ).scalars().all()
            loser_card_refs = [(c.storage_key, c.relative_path) for c in loser_cards]
            for card in loser_cards:
                db.delete(card)
            db.delete(loser)
            db.flush()
            _safe_unlink_unused_blob(db, loser_key, loser_rel)
            for ck, cr in loser_card_refs:
                _safe_unlink_unused_blob(db, ck, cr)
            removed += 1
        if winner.grade:
            norm_w_grade = normalize_grade(winner.grade)
            if norm_w_grade:
                winner.grade = norm_w_grade
        _refresh_canonical_exam_key(winner)
        match_report(db, report=winner)
        sync_answer_cards_to_ledger(db, report=winner)
    if removed:
        db.commit()
    return removed


def hydrate_incomplete_local_reports(
    db: Session,
    *,
    owner: str,
    auto_map_fn: Any = None,
) -> dict[str, Any]:
    """无需联网 k12100：合并重复报告、从本地已存 PDF 补全缺失最高分/排名/草稿/答题卡。"""
    deduped = consolidate_duplicate_reports(db, owner=owner)
    reports = db.execute(
        select(m.SchoolExamReport).where(m.SchoolExamReport.learner_id == owner)
    ).scalars().all()

    reparsed = 0
    ranks_synced = 0
    cards_synced = 0
    drafts_created = 0
    for report in reports:
        q_max_by_subj: dict[str, float] = {}
        for q in report.questions or []:
            if isinstance(q, dict) and q.get("subject"):
                s_code = str(q["subject"])
                q_max_by_subj[s_code] = q_max_by_subj.get(s_code, 0.0) + float(q.get("max_score") or 0.0)
        question_sum_mismatch = any(
            isinstance(s, dict)
            and s.get("subject")
            and s.get("max_score") is not None
            and float(s["max_score"]) > 0
            and abs(q_max_by_subj.get(str(s["subject"]), 0.0) - float(s["max_score"])) > 0.01
            for s in (report.subjects or [])
        )
        needs_reparse = (
            report.total_class_highest is None
            or report.total_grade_highest is None
            or not report.answer_card_pages
            or question_sum_mismatch
            or any(
                isinstance(s, dict) and (s.get("grade_highest") is None or s.get("class_highest") is None)
                for s in (report.subjects or [])
            )
        )
        if needs_reparse and report.storage_key:
            blob = files.attachment_file_path(report)
            if blob.is_file() and not blob.is_symlink():
                try:
                    doc = report_parser.parse_report_pdf(blob.read_bytes(), filename=report.filename, digest=report.sha256)
                    if doc.kind == "exam_analysis_report":
                        _apply_doc_fields_to_report(
                            report,
                            doc=doc,
                            resolved_title=doc.identity.title or report.title,
                            resolved_year=doc.identity.academic_year or report.academic_year,
                            resolved_grade=normalize_grade(doc.identity.grade) or normalize_grade(report.grade),
                            resolved_type=doc.identity.exam_type or report.exam_type,
                            resolved_seq=doc.identity.exam_sequence if doc.identity.exam_sequence is not None else report.exam_sequence,
                            ext_id=report.external_exam_id,
                            norm_date_str=report.exam_date,
                        )
                        reparsed += 1
                except Exception:
                    pass

        linked_archive_id: str | None = None
        for lnk in report.linked_exam_ids or []:
            if isinstance(lnk, dict) and lnk.get("exam_id"):
                cand = db.get(m.SchoolExam, str(lnk["exam_id"]))
                if cand is not None and cand.subject == "all":
                    linked_archive_id = cand.id
                    break
        if report.exam_date:
            upsert = upsert_exams_from_report(
                db,
                report=report,
                platform_meta={},
                allow_create=linked_archive_id is None,
                archive_exam_id=linked_archive_id,
            )
            ranks_synced += int(upsert.get("ranks_synced") or 0)
        else:
            match_report(db, report=report)
            ranks_synced += sync_report_ranks_and_benchmarks(
                db,
                report=report,
                ownership_basis="k12100_total_report_pdf" if report.external_exam_id else "matched_report_pdf",
            )
        db.commit()
        db.refresh(report)

        drafts = generate_item_drafts(db, report=report, update_unconfirmed_drafts=True)
        drafts_created += int(drafts.get("created") or 0)
        if auto_map_fn:
            if auto_map_fn(db, report):
                db.commit()
        _refresh_canonical_exam_key(report)
        if report.answer_card_pages:
            try:
                cards = build_answer_card_attachments(db, report=report, rotation=0)
                cards_synced += int(cards.get("ledger_synced") or 0)
            except HTTPException:
                pass
        db.commit()

    return {
        "deduped_reports": deduped,
        "reparsed_reports": reparsed,
        "ranks_synced": ranks_synced,
        "cards_synced": cards_synced,
        "drafts_created": drafts_created,
    }


def collect_complete_skip_targets(db: Session, *, owner: str) -> dict[str, Any]:
    """核对库中所有已同步场次完整性，生成下载前跳过列表与完整身份列表。"""
    synced = papers._serialize_synced_reports(db, owner=owner)
    complete_ext_ids: set[str] = set()
    complete_identities: list[dict[str, Any]] = []
    incomplete_reports: list[dict[str, Any]] = []
    for rep in synced:
        comp = rep.get("completeness") or {}
        if not comp.get("complete"):
            incomplete_reports.append(
                {
                    "id": rep["id"],
                    "title": rep.get("title"),
                    "external_exam_id": rep.get("external_exam_id"),
                    "missing": comp.get("missing") or [],
                }
            )
            continue
        if rep.get("external_exam_id"):
            complete_ext_ids.add(str(rep["external_exam_id"]).strip())
        ctype, seq = canonical_report_type_and_seq(rep.get("exam_type"), None, rep.get("title"))
        grade = normalize_grade(rep.get("grade"))
        year = normalize_academic_year(rep.get("academic_year"))
        if year and grade and ctype:
            complete_identities.append(
                {
                    "report_id": rep["id"],
                    "academic_year": year,
                    "grade": grade,
                    "exam_type": ctype,
                    "exam_sequence": seq,
                    "exam_date_ym": str(rep.get("exam_date") or "")[:7] or None,
                }
            )
    return {
        "synced_reports": synced,
        "complete_external_exam_ids": sorted(complete_ext_ids),
        "complete_identities": complete_identities,
        "incomplete_reports": incomplete_reports,
        "all_complete": bool(synced) and len(incomplete_reports) == 0,
    }
