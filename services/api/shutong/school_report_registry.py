"""本地分析报告册规范化、注册、去重键刷新与考次匹配。"""

from __future__ import annotations

from datetime import date
from hashlib import sha256
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m
from . import private_files as files
from . import school_exam_pipeline as papers
from .school_exam_matcher import (
    build_canonical_exam_key,
    normalize_academic_year,
    normalize_exam_date,
    normalize_grade,
    reports_represent_same_exam,
)
from . import school_report_parser as report_parser

VALID_SCHOOL_SUBJECTS = ("chinese", "math", "english", "physics", "ethics")
SUBJECT_CN = {
    "chinese": "语文",
    "math": "数学",
    "english": "英语",
    "physics": "物理",
    "ethics": "道德与法治",
}
_STANDARD_TYPE_LABELS = {
    "monthly": "月考",
    "midterm": "期中",
    "final": "期末",
    "unified_practice": "统一练习",
}


def serialize_report(report: m.SchoolExamReport) -> dict[str, Any]:
    return {
        "id": report.id,
        "sha256": report.sha256,
        "filename": report.filename,
        "media_type": report.media_type,
        "byte_size": report.byte_size,
        "source_ref": report.source_ref,
        "title": report.title,
        "academic_year": report.academic_year,
        "grade": report.grade,
        "exam_type": report.exam_type,
        "exam_sequence": report.exam_sequence,
        "report_time": report.report_time,
        "external_exam_id": report.external_exam_id,
        "exam_date": report.exam_date,
        "report_total_score": report.report_total_score,
        "report_total_max": report.report_total_max,
        "total_class_rank": report.total_class_rank,
        "total_grade_rank": report.total_grade_rank,
        "total_participants": report.total_participants,
        "total_class_highest": report.total_class_highest,
        "total_grade_highest": report.total_grade_highest,
        "listed_subject_score": report.listed_subject_score,
        "listed_subject_max": report.listed_subject_max,
        "scope_status": report.scope_status,
        "pages": report.pages,
        "confidence": report.confidence,
        "status": report.status,
        "match_state": report.match_state,
        "linked_exam_ids": report.linked_exam_ids or [],
        "subjects": report.subjects or [],
        "questions": report.questions or [],
        "answer_card_pages": report.answer_card_pages or {},
        "warnings": report.warnings or [],
        "error_code": report.error_code,
        "created_at": report.created_at.isoformat() if report.created_at else None,
        "updated_at": report.updated_at.isoformat() if report.updated_at else None,
    }


def _parse_k12100_exam_date(raw: Any) -> tuple[str | None, date | None]:
    """按 k12100 实际日期格式解析：兼容完整日 YYYY-MM-DD 与年月 YYYY-MM（锚定 1 日入 Date 列）。"""
    normalized = normalize_exam_date(raw)
    if normalized is None:
        return None, None
    if len(normalized) == 10:
        try:
            return normalized, date.fromisoformat(normalized)
        except ValueError:
            return None, None
    if len(normalized) == 7:
        try:
            year, month = int(normalized[:4]), int(normalized[5:7])
            return normalized, date(year, month, 1)
        except ValueError:
            return None, None
    return None, None


def _extract_exam_type_from_text(text: str | None) -> tuple[str | None, int | None]:
    raw = str(text or "").strip()
    if not raw:
        return None, None
    match = re.search(r"(统一练习\s*[一二三四五六七八九十0-9]*|期中考试|期末考试|期中|期末|月考|阶段检测|模拟考试)", raw)
    if not match:
        return None, None
    token = re.sub(r"\s+", "", match.group(1))
    seq = None
    if token.startswith("统一练习"):
        suffix = token.removeprefix("统一练习")
        seq = {"一": 1, "1": 1, "二": 2, "2": 2, "三": 3, "3": 3}.get(suffix)
    return token, seq


def normalize_report_exam_type(
    raw_type: str | None,
    *,
    fallback_title: str | None = None,
    platform_type_name: str | None = None,
) -> tuple[str | None, str | None, str | None]:
    """返回 (canonical_type, canonical_type_label, raw_display_label)。"""
    raw = str(raw_type or "").strip()
    if not raw and fallback_title:
        inferred, _ = _extract_exam_type_from_text(fallback_title)
        raw = inferred or ""
    if not raw and platform_type_name:
        raw = str(platform_type_name).strip()
    if not raw:
        return None, None, None

    if raw.startswith("统一练习") or raw == "unified_practice":
        return "unified_practice", _STANDARD_TYPE_LABELS["unified_practice"], raw
    if raw.startswith("期中") or raw == "midterm":
        return "midterm", _STANDARD_TYPE_LABELS["midterm"], raw
    if raw.startswith("期末") or raw == "final":
        return "final", _STANDARD_TYPE_LABELS["final"], raw
    if raw.startswith("月考") or raw.startswith("月度") or raw == "monthly":
        return "monthly", _STANDARD_TYPE_LABELS["monthly"], raw
    return "other", raw[:40], raw


def _clean_report_series_title(raw_title: str | None, fallback_label: str | None = None) -> str:
    text = str(raw_title or "").strip()
    text = re.sub(r"\[已脱敏\]", "", text)
    text = re.sub(r"(?:分析报告册|分析报告)\s*$", "", text).strip(" ·-_")
    return (text or fallback_label or "校考")[:160]


def _write_report_scoped_blob(filename: str, data: bytes) -> tuple[str, str | None]:
    if files.write_blob is files._ORIGINAL_WRITE_BLOB:
        return files.write_school_exam_scoped_blob("reports", filename, data)
    return files.write_blob(data), None


def _safe_unlink_unused_blob(db: Session, storage_key: str | None, relative_path: str | None = None) -> None:
    """仅当没有任何报告/附件再引用同一 storage_key 时删除私有 blob。"""
    if not storage_key:
        return
    in_use = any(
        db.execute(select(model.id).where(model.storage_key == storage_key).limit(1)).first() is not None
        for model in (
            m.SchoolExamReport,
            m.SchoolExamReportAttachment,
            m.SchoolExamPaper,
            m.SchoolPaperAttachment,
        )
    )
    if not in_use:
        try:
            if relative_path:
                files.school_exam_file_path(relative_path).unlink(missing_ok=True)
            else:
                files.blob_path(storage_key).unlink(missing_ok=True)
        except OSError:
            pass


def _merge_report_subjects(existing_subjects: list[dict[str, Any]] | None, incoming_subjects: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """无损合并同场报告两版解析结果，保留最完整的排名与最高分字段。"""
    merged: dict[str, dict[str, Any]] = {}
    for entry in existing_subjects or []:
        if isinstance(entry, dict) and entry.get("subject"):
            merged[str(entry["subject"])] = dict(entry)
    for entry in incoming_subjects or []:
        if not isinstance(entry, dict) or not entry.get("subject"):
            continue
        subj = str(entry["subject"])
        prev = merged.get(subj)
        if prev is None:
            merged[subj] = dict(entry)
            continue
        combined = dict(prev)
        for k, v in entry.items():
            if v is not None:
                combined[k] = v
        merged[subj] = combined
    return list(merged.values())


def _refresh_canonical_exam_key(report: m.SchoolExamReport) -> str | None:
    ckey = build_canonical_exam_key(
        academic_year=report.academic_year,
        grade=report.grade,
        exam_type=report.exam_type,
        exam_sequence=report.exam_sequence,
        title=report.title,
        exam_date=report.exam_date,
    )
    if ckey:
        report.canonical_exam_key = ckey
    return ckey


def _find_canonical_report(
    db: Session,
    *,
    owner: str,
    ext_id: str | None,
    academic_year: str | None,
    grade: str | None,
    exam_type: str | None,
    exam_sequence: int | None,
    title: str | None,
    exam_date: str | None,
) -> m.SchoolExamReport | None:
    if ext_id:
        by_ext = db.execute(
            select(m.SchoolExamReport).where(
                m.SchoolExamReport.learner_id == owner,
                m.SchoolExamReport.external_exam_id == ext_id,
            )
        ).scalars().first()
        if by_ext is not None:
            return by_ext
    ckey = build_canonical_exam_key(
        academic_year=academic_year,
        grade=grade,
        exam_type=exam_type,
        exam_sequence=exam_sequence,
        title=title,
        exam_date=exam_date,
    )
    if ckey:
        by_ckey = db.execute(
            select(m.SchoolExamReport).where(
                m.SchoolExamReport.learner_id == owner,
                m.SchoolExamReport.canonical_exam_key == ckey,
            )
        ).scalars().first()
        if by_ckey is not None:
            return by_ckey
    candidates = db.execute(
        select(m.SchoolExamReport)
        .where(m.SchoolExamReport.learner_id == owner)
        .order_by(m.SchoolExamReport.created_at.desc(), m.SchoolExamReport.id.desc())
    ).scalars().all()
    for cand in candidates:
        if reports_represent_same_exam(
            a_ext_id=ext_id,
            a_year=academic_year,
            a_grade=grade,
            a_type=exam_type,
            a_seq=exam_sequence,
            a_title=title,
            a_date=exam_date,
            b=cand,
        ):
            return cand
    return None


def _apply_doc_fields_to_report(
    report: m.SchoolExamReport,
    *,
    doc: Any,
    resolved_title: str | None,
    resolved_year: str | None,
    resolved_grade: str | None,
    resolved_type: str | None,
    resolved_seq: int | None,
    ext_id: str | None,
    norm_date_str: str | None,
) -> None:
    keep_existing_authority = bool(
        (report.external_exam_id or str(report.source_ref or "").startswith("k12100/"))
        and not ext_id
    )
    if resolved_title and len(resolved_title) <= 200 and not keep_existing_authority:
        if not report.title or len(doc.subjects) >= len(report.subjects or []):
            report.title = resolved_title[:200]
    elif resolved_title and not report.title:
        report.title = resolved_title[:200]
    if resolved_year and not report.academic_year:
        report.academic_year = resolved_year
    norm_grade = normalize_grade(resolved_grade)
    if norm_grade and (not report.grade or not keep_existing_authority):
        report.grade = norm_grade
    if resolved_type and not report.exam_type:
        report.exam_type = resolved_type[:40]
    if resolved_seq is not None and report.exam_sequence is None:
        report.exam_sequence = resolved_seq
    if doc.identity.report_time:
        report.report_time = doc.identity.report_time
    if ext_id and not report.external_exam_id:
        report.external_exam_id = ext_id
    if norm_date_str and not report.exam_date:
        report.exam_date = norm_date_str
    if doc.report_total_score is not None:
        report.report_total_score = doc.report_total_score
    if doc.report_total_max is not None:
        report.report_total_max = doc.report_total_max
    if doc.total_class_rank is not None:
        report.total_class_rank = doc.total_class_rank
    if doc.total_grade_rank is not None:
        report.total_grade_rank = doc.total_grade_rank
    if doc.total_participants is not None:
        report.total_participants = doc.total_participants
    if getattr(doc, "total_class_highest", None) is not None:
        report.total_class_highest = doc.total_class_highest
    if getattr(doc, "total_grade_highest", None) is not None:
        report.total_grade_highest = doc.total_grade_highest
    if doc.listed_subject_score is not None:
        report.listed_subject_score = doc.listed_subject_score
    if doc.listed_subject_max is not None:
        report.listed_subject_max = doc.listed_subject_max
    report.scope_status = doc.scope_status
    report.subjects = _merge_report_subjects(report.subjects, [item.__dict__ for item in doc.subjects])
    if len(doc.questions) >= len(report.questions or []):
        report.questions = [item.__dict__ for item in doc.questions]
    if len(doc.answer_card_pages or {}) >= len(report.answer_card_pages or {}):
        report.answer_card_pages = doc.answer_card_pages
    report.pages = max(report.pages or 0, doc.pages)
    report.confidence = doc.confidence
    report.payload = doc.as_dict()
    report.warnings = doc.warnings
    _refresh_canonical_exam_key(report)


def register_report_bytes(
    db: Session,
    *,
    owner: str,
    data: bytes,
    filename: str,
    media_type: str = "application/pdf",
    source_ref: str,
    platform_meta: dict[str, Any] | None = None,
) -> tuple[m.SchoolExamReport, bool]:
    """解析并单场唯一登记分析报告册 PDF（按 sha256、external_exam_id 与规范身份去重合并）。"""
    meta = platform_meta or {}
    ext_id = str(meta.get("external_exam_id") or "").strip()[:80] or None
    norm_date_str, _ = _parse_k12100_exam_date(meta.get("exam_date"))
    meta_grade = normalize_grade(meta.get("grade"))
    meta_year = normalize_academic_year(meta.get("academic_year"))
    meta_name = str(meta.get("exam_name") or "").strip() or None
    meta_type_raw = str(meta.get("exam_type") or "").strip() or None

    digest = sha256(data).hexdigest()
    existing = db.execute(
        select(m.SchoolExamReport).where(
            m.SchoolExamReport.learner_id == owner,
            m.SchoolExamReport.sha256 == digest,
        )
    ).scalars().first()
    if existing is not None:
        changed = False
        if ext_id and not existing.external_exam_id:
            existing.external_exam_id = ext_id
            changed = True
        if norm_date_str and not existing.exam_date:
            existing.exam_date = norm_date_str
            changed = True
        if meta_grade and not existing.grade:
            existing.grade = meta_grade
            changed = True
        if meta_year and not existing.academic_year:
            existing.academic_year = meta_year
            changed = True
        if not existing.exam_type and (meta_name or meta_type_raw):
            inferred_type, inferred_seq = _extract_exam_type_from_text(meta_name or meta_type_raw)
            if inferred_type:
                existing.exam_type = inferred_type[:40]
                if existing.exam_sequence is None and inferred_seq is not None:
                    existing.exam_sequence = inferred_seq
                changed = True
        if changed:
            _refresh_canonical_exam_key(existing)
            match_report(db, report=existing)
        return existing, False

    doc = report_parser.parse_report_pdf(data, filename=filename, digest=digest)
    if doc.kind != "exam_analysis_report":
        raise ValueError("NOT_EXAM_ANALYSIS_REPORT")

    resolved_year = doc.identity.academic_year or meta_year
    resolved_grade = normalize_grade(doc.identity.grade) or meta_grade
    inferred_type, inferred_seq = _extract_exam_type_from_text(meta_name or doc.identity.title or meta_type_raw)
    resolved_type = doc.identity.exam_type or inferred_type or (meta_type_raw[:40] if meta_type_raw else None)
    resolved_seq = doc.identity.exam_sequence if doc.identity.exam_sequence is not None else inferred_seq
    resolved_title = doc.identity.title or meta_name

    canonical = _find_canonical_report(
        db,
        owner=owner,
        ext_id=ext_id,
        academic_year=resolved_year,
        grade=resolved_grade,
        exam_type=resolved_type,
        exam_sequence=resolved_seq,
        title=resolved_title,
        exam_date=norm_date_str,
    )
    if canonical is not None:
        old_richness = (len(canonical.subjects or []), len(canonical.questions or []), canonical.pages or 0)
        new_richness = (len(doc.subjects), len(doc.questions), doc.pages)
        _apply_doc_fields_to_report(
            canonical,
            doc=doc,
            resolved_title=resolved_title,
            resolved_year=resolved_year,
            resolved_grade=resolved_grade,
            resolved_type=resolved_type,
            resolved_seq=resolved_seq,
            ext_id=ext_id,
            norm_date_str=norm_date_str,
        )
        if (ext_id or not canonical.external_exam_id) and new_richness >= old_richness:
            old_key = canonical.storage_key
            old_rel = canonical.relative_path
            old_cards = db.execute(
                select(m.SchoolExamReportAttachment).where(m.SchoolExamReportAttachment.report_id == canonical.id)
            ).scalars().all()
            old_card_refs = [(c.storage_key, c.relative_path) for c in old_cards]
            for card in old_cards:
                db.delete(card)
            canonical.sha256 = digest
            canonical.filename = papers._safe_paper_filename(filename)
            canonical.media_type = media_type
            canonical.byte_size = len(data)
            new_key, new_rel = _write_report_scoped_blob(canonical.filename, data)
            canonical.storage_key = new_key
            canonical.relative_path = new_rel
            if source_ref.startswith("k12100/") or not str(canonical.source_ref or "").startswith("k12100/"):
                canonical.source_ref = source_ref[:255]
            db.flush()
            _safe_unlink_unused_blob(db, old_key, old_rel)
            for ck, cr in old_card_refs:
                _safe_unlink_unused_blob(db, ck, cr)
        else:
            db.flush()
        match_report(db, report=canonical)
        return canonical, False

    safe_name = papers._safe_paper_filename(filename)
    storage_key, rel_path = _write_report_scoped_blob(safe_name, data)
    report = m.SchoolExamReport(
        learner_id=owner,
        sha256=digest,
        filename=safe_name,
        media_type=media_type,
        byte_size=len(data),
        storage_key=storage_key,
        relative_path=rel_path,
        source_ref=source_ref[:255],
        title=resolved_title[:200] if resolved_title else None,
        academic_year=resolved_year,
        grade=resolved_grade,
        exam_type=resolved_type[:40] if resolved_type else None,
        exam_sequence=resolved_seq,
        report_time=doc.identity.report_time,
        external_exam_id=ext_id,
        canonical_exam_key=build_canonical_exam_key(
            academic_year=resolved_year,
            grade=resolved_grade,
            exam_type=resolved_type,
            exam_sequence=resolved_seq,
            title=resolved_title,
            exam_date=norm_date_str,
        ),
        exam_date=norm_date_str,
        report_total_score=doc.report_total_score,
        report_total_max=doc.report_total_max,
        total_class_rank=doc.total_class_rank,
        total_grade_rank=doc.total_grade_rank,
        total_participants=doc.total_participants,
        total_class_highest=getattr(doc, "total_class_highest", None),
        total_grade_highest=getattr(doc, "total_grade_highest", None),
        listed_subject_score=doc.listed_subject_score,
        listed_subject_max=doc.listed_subject_max,
        scope_status=doc.scope_status,
        pages=doc.pages,
        confidence=doc.confidence,
        status="needs_review",
        match_state="NEEDS_REVIEW",
        linked_exam_ids=[],
        subjects=[item.__dict__ for item in doc.subjects],
        questions=[item.__dict__ for item in doc.questions],
        answer_card_pages=doc.answer_card_pages,
        payload=doc.as_dict(),
        warnings=doc.warnings,
    )
    db.add(report)
    db.flush()
    match_report(db, report=report)
    return report, True

_REPORT_TYPE = {
    "期中考试": "midterm",
    "期中": "midterm",
    "期末考试": "final",
    "期末": "final",
    "月考": "monthly",
    "统一练习": "unified_practice",
}
_TYPE_ALIASES = {
    "midterm": {"midterm", "期中", "期中考试"},
    "final": {"final", "期末", "期末考试"},
    "monthly": {"monthly", "月考"},
    "unified_practice": {"unified_practice", "统一练习"},
}
_SEQUENCE_WORDS = {1: ("一", "1"), 2: ("二", "2"), 3: ("三", "3")}


def _normal_report_type(report: m.SchoolExamReport) -> str | None:
    value = (report.exam_type or "").strip()
    for prefix, code in _REPORT_TYPE.items():
        if value.startswith(prefix):
            return code
    return value or None


def _exam_matches_identity(report: m.SchoolExamReport, exam: m.SchoolExam) -> bool:
    if report.external_exam_id and exam.external_exam_id:
        return report.external_exam_id == exam.external_exam_id
    if report.academic_year and exam.academic_year and report.academic_year != exam.academic_year:
        return False
    rep_grade = normalize_grade(report.grade)
    ex_grade = normalize_grade(exam.grade)
    if rep_grade and ex_grade and rep_grade != ex_grade:
        return False
    report_date_str, _ = _parse_k12100_exam_date(report.exam_date)
    if report_date_str and exam.exam_date:
        exam_date_str = str(exam.exam_date)
        if report_date_str[:7] != exam_date_str[:7]:
            return False
        if len(report_date_str) == 10 and exam.source_kind == "k12100" and exam.exam_date.day != 1 and report_date_str != exam_date_str:
            return False
    report_type = _normal_report_type(report)
    haystack = " ".join(filter(None, (exam.title, exam.series_title)))
    if report_type:
        if exam.exam_type and exam.exam_type not in _TYPE_ALIASES.get(report_type, {report_type}):
            return False
        if not exam.exam_type:
            type_words = {
                "midterm": "期中",
                "final": "期末",
                "monthly": "月考",
                "unified_practice": "统一练习",
            }.get(report_type, report_type)
            if type_words not in haystack:
                return False
    if report.exam_sequence is not None and report_type == "unified_practice":
        patterns = {1: r"统一练习\s*(?:一|1)", 2: r"统一练习\s*(?:二|2)", 3: r"统一练习\s*(?:三|3)"}
        if report.exam_sequence in patterns and not re.search(patterns[report.exam_sequence], haystack):
            return False
    return True


def _exam_matches_subject(report: m.SchoolExamReport, exam: m.SchoolExam, subject: str) -> bool:
    return exam.subject == subject and _exam_matches_identity(report, exam)


def match_report(db: Session, *, report: m.SchoolExamReport) -> dict[str, Any]:
    """按学年度/年级/类型/序号/学科唯一关联；不做日期邻域兜底，不覆盖历史。"""
    subjects = report.subjects or []
    linked: list[dict[str, Any]] = []
    unresolved: list[str] = []
    ambiguous: list[str] = []
    for item in subjects:
        subject = str(item.get("subject") or "")
        if not subject:
            continue
        candidates = db.execute(
            select(m.SchoolExam).where(m.SchoolExam.learner_id == report.learner_id, m.SchoolExam.subject == subject)
        ).scalars().all()
        matches = [exam for exam in candidates if _exam_matches_subject(report, exam, subject)]
        if len(matches) == 1:
            exam = matches[0]
            linked.append(
                {
                    "subject": subject,
                    "exam_id": exam.id,
                    "title": exam.title,
                    "exam_date": str(exam.exam_date),
                    "match": "EXACT_MATCH",
                }
            )
        elif len(matches) > 1:
            ambiguous.append(subject)
        else:
            unresolved.append(subject)

    report_subjects = {str(item.get("subject") or "") for item in subjects}
    extra_by_subject: dict[str, list[m.SchoolExam]] = {}
    for exam in db.execute(
        select(m.SchoolExam).where(m.SchoolExam.learner_id == report.learner_id)
    ).scalars().all():
        if exam.subject == "all" or exam.subject in report_subjects:
            continue
        if _exam_matches_identity(report, exam):
            extra_by_subject.setdefault(exam.subject, []).append(exam)
    for subject, candidates in sorted(extra_by_subject.items()):
        if len(candidates) == 1:
            exam = candidates[0]
            linked.append(
                {
                    "subject": subject,
                    "exam_id": exam.id,
                    "title": exam.title,
                    "exam_date": str(exam.exam_date),
                    "match": "SESSION_ONLY",
                }
            )
    report.linked_exam_ids = linked
    if subjects and not unresolved and not ambiguous:
        report.match_state = "EXACT_MATCH"
    elif ambiguous:
        report.match_state = "AMBIGUOUS"
    elif not linked:
        report.match_state = "NOT_FOUND"
    elif subjects:

        report.match_state = "PARTIAL_MATCH"
    else:
        report.match_state = "NEEDS_REVIEW"
    report.status = "needs_review" if report.match_state not in {"EXACT_MATCH", "PARTIAL_MATCH"} else "matched"
    report.updated_at = m.now()
    return {
        "linked_exam_ids": linked,
        "unresolved_subjects": unresolved,
        "ambiguous_subjects": ambiguous,
        "match_state": report.match_state,
    }
