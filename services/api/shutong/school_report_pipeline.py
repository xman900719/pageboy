"""本地分析报告册发现/解析/登记兼容门面。

所有实现已按职责拆分至 `school_report_registry`、`school_report_ledger` 与 `school_report_items`。
"""

from __future__ import annotations

from . import private_files as files
from . import school_exam_pipeline as papers
from .school_exam_matcher import normalize_grade
from .school_report_parser import parse_report_pdf
from .school_report_items import (
    ai_map_report_items,
    generate_item_drafts,
)
from .school_report_ledger import (
    _serialize_card,
    apply_report_to_ledger,
    build_answer_card_attachments,
    collect_complete_skip_targets,
    consolidate_duplicate_reports,
    hydrate_incomplete_local_reports,
    list_answer_card_attachments,
    scan_reports,
    sync_answer_cards_to_ledger,
    sync_report_ranks_and_benchmarks,
    upsert_exams_from_report,
)
from .school_report_registry import (
    SUBJECT_CN,
    VALID_SCHOOL_SUBJECTS,
    _apply_doc_fields_to_report,
    _clean_report_series_title,
    _exam_matches_identity,
    _exam_matches_subject,
    _extract_exam_type_from_text,
    _find_canonical_report,
    _merge_report_subjects,
    _normal_report_type,
    _parse_k12100_exam_date,
    _refresh_canonical_exam_key,
    _safe_unlink_unused_blob,
    _write_report_scoped_blob,
    match_report,
    normalize_report_exam_type,
    register_report_bytes,
    serialize_report,
)

__all__ = [
    "SUBJECT_CN",
    "VALID_SCHOOL_SUBJECTS",
    "_apply_doc_fields_to_report",
    "_clean_report_series_title",
    "_exam_matches_identity",
    "_exam_matches_subject",
    "_extract_exam_type_from_text",
    "_find_canonical_report",
    "_merge_report_subjects",
    "_normal_report_type",
    "_parse_k12100_exam_date",
    "_refresh_canonical_exam_key",
    "_safe_unlink_unused_blob",
    "_serialize_card",
    "_write_report_scoped_blob",
    "ai_map_report_items",
    "apply_report_to_ledger",
    "build_answer_card_attachments",
    "collect_complete_skip_targets",
    "consolidate_duplicate_reports",
    "files",
    "generate_item_drafts",
    "hydrate_incomplete_local_reports",
    "list_answer_card_attachments",
    "match_report",
    "normalize_grade",
    "normalize_report_exam_type",
    "papers",
    "parse_report_pdf",
    "register_report_bytes",
    "scan_reports",
    "serialize_report",
    "sync_answer_cards_to_ledger",
    "sync_report_ranks_and_benchmarks",
    "upsert_exams_from_report",
]
