"""学校试卷/答题卡与外部成绩错题解析兼容门面。

所有实现已按职责拆分至 `school_paper_llm`、`school_paper_knowledge`、
`school_paper_ocr`、`school_paper_vision` 与 `school_reflection_validator`。
"""

from __future__ import annotations

from . import private_files as files
from .school_paper_knowledge import (
    auto_associate_school_items,
    canonicalize_question_label,
    ensure_three_candidates,
    match_knowledge_candidates,
    normalize_question_label,
    parent_question_label,
)
from .school_paper_llm import (
    VisionParserConfig,
    VisionParserConfigError,
    VisionParserUnavailableError,
    _open_httpx_client,
    _post_deepseek_json,
    load_vision_config,
    parse_model_json_content,
)
from .school_paper_ocr import (
    HEADER_MASK_RATIO,
    _detect_barcode_boxes,
    _detect_upright_rotation,
    _looks_like_answer_sheet,
    _ocr_tsv_for_image,
    _ocr_tsv_with_psm,
    _score_orientation_text,
    crop_answer_sheet_regions_locally,
    crop_normalized_region,
    detect_answer_sheet_inner_box,
    detect_answer_sheet_subject,
    extract_embedded_text,
    mask_top_student_header,
    parse_paper_skeleton_from_text,
    redact_sheet_image_offline,
)
from .school_paper_vision import (
    MAX_VISION_PAGES_PER_ATTACHMENT,
    _encode_vision_frame,
    _external_vision_paper_allowed,
    _normalize_ai_draft_items,
    enrich_external_items_with_deepseek,
    extract_lost_item_stems_with_deepseek,
    parse_items_with_deepseek_vision,
    render_masked_pages_for_vision,
)
from .school_reflection_validator import (
    audit_reflection_with_deepseek,
    format_returned_reflection_note,
    format_structured_reflection_note,
    parse_structured_reflection_note,
    validate_reflection_not_perfunctory,
)

__all__ = [
    "HEADER_MASK_RATIO",
    "MAX_VISION_PAGES_PER_ATTACHMENT",
    "VisionParserConfig",
    "VisionParserConfigError",
    "VisionParserUnavailableError",
    "_detect_barcode_boxes",
    "_detect_upright_rotation",
    "_encode_vision_frame",
    "_external_vision_paper_allowed",
    "_looks_like_answer_sheet",
    "_normalize_ai_draft_items",
    "_ocr_tsv_for_image",
    "_ocr_tsv_with_psm",
    "_open_httpx_client",
    "_post_deepseek_json",
    "_score_orientation_text",
    "audit_reflection_with_deepseek",
    "auto_associate_school_items",
    "canonicalize_question_label",
    "crop_answer_sheet_regions_locally",
    "crop_normalized_region",
    "detect_answer_sheet_inner_box",
    "detect_answer_sheet_subject",
    "enrich_external_items_with_deepseek",
    "ensure_three_candidates",
    "extract_embedded_text",
    "extract_lost_item_stems_with_deepseek",
    "files",
    "format_returned_reflection_note",
    "format_structured_reflection_note",
    "load_vision_config",
    "mask_top_student_header",
    "match_knowledge_candidates",
    "normalize_question_label",
    "parent_question_label",
    "parse_items_with_deepseek_vision",
    "parse_model_json_content",
    "parse_paper_skeleton_from_text",
    "parse_structured_reflection_note",
    "redact_sheet_image_offline",
    "render_masked_pages_for_vision",
    "validate_reflection_not_perfunctory",
]
