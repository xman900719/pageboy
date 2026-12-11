"""校考小题管理、草稿解析、知识点自动关联、题干抽取与教练只读回溯 API 路由。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import logging
import re
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import k12100_incremental_backfill as incremental_backfill
from . import k12100_reflection_sync
from . import models as m
from . import private_files as files
from . import school_exam_pipeline as exam_pipeline
from . import school_paper_parser as paper_parser
from .auth import require_admin
from .database import get_db
from .guidance import question_label_sort_key
from .learning_api import _load_effective_knowledge_nodes, serialize_school_coach_session
from .schemas import (
    AdminReturnReflectionIn,
    SchoolCoachSessionOut,
    SchoolExamAuditDuplicatesIn,
    SchoolExamAutoAssociateIn,
    SchoolExamAutoAssociateOut,
    SchoolExamIncrementalBackfillIn,
    SchoolExamItemAnalysisIn,
    SchoolExamItemsIn,
    SchoolExamParseDraftsIn,
    SchoolExamRecropIn,
    SchoolExamResolveConflictIn,
    SchoolExamStemsConfirmOut,
    SchoolExamSyncDraftsIn,
    SchoolItemConfirmBatchIn,
    SchoolItemConfirmIn,
    SchoolItemStemExtractIn,
    SchoolItemStemExtractOut,
    SchoolItemStemPatchIn,
)
from .taxonomy_bridge import resolve_question_to_candidate_codes
from .topic_labels import SYNTHETIC_MAP, TAXONOMY_MAP

logger = logging.getLogger(__name__)
router = APIRouter()
CORE_SUBJECTS = ("math", "chinese", "english", "physics")


def _infer_school_item_subject(item: m.SchoolExamItem, exam_subject: str) -> str:
    return exam_pipeline.infer_school_item_subject(item, exam_subject)

def _serialize_school_exam_item(
    i: m.SchoolExamItem,
    knowledge_name: str | None = None,
    *,
    coach_turn_count: int = 0,
) -> dict:
    """统一序列化校考逐题明细（含失分、结构化复盘状态与自动解析草稿元数据）。"""
    parsed_ref = paper_parser.parse_structured_reflection_note(
        i.error_note,
        i.error_category,
        is_lost=(i.earned_points < i.max_points),
    )
    out = {
        "id": i.id,
        "question_label": i.question_label,
        "knowledge_id": i.knowledge_id,
        "earned_points": i.earned_points,
        "max_points": i.max_points,
        "lost_points": round(max(0.0, i.max_points - i.earned_points), 2),
        "scoring_origin": i.scoring_origin,
        "confirmed_by_user": i.confirmed_by_user,
        "error_category": i.error_category,
        "error_note": i.error_note,
        "reflection_status": parsed_ref["reflection_status"],
        "stuck_point": parsed_ref["stuck_point"],
        "fix_strategy": parsed_ref["fix_strategy"],
        "return_reason": parsed_ref["return_reason"],
        "draft_source_attachment_id": i.draft_source_attachment_id,
        "draft_confidence": i.draft_confidence,
        "draft_reason": i.draft_reason,
        "draft_knowledge_candidates": i.draft_knowledge_candidates,
        "stem_text": i.stem_text,
        "student_answer_text": i.student_answer_text,
        "correct_answer_text": i.correct_answer_text,
        "stem_state": i.stem_state,
        "stem_source": i.stem_source,
        "external_question_id": i.external_question_id,
        "question_kind": i.question_kind,
        "scope_excluded": bool(i.scope_excluded),
        "structured_content": i.structured_content,
        "answer_states": i.answer_states,
        "reflection_rubric": i.reflection_rubric,
        "backfill_conflicts": i.backfill_conflicts,
        "coach_turn_count": coach_turn_count,
    }
    if knowledge_name is not None:
        out["knowledge_name"] = knowledge_name
    return out


def _serialize_school_exam_items_with_names(
    db: Session, subject: str, items: list[m.SchoolExamItem]
) -> list[dict]:
    """批量附带课标知识点中文名称及书童对话轮次计数序列化校考逐题记录。"""
    if not items:
        return []
    _, _, name_map, _ = _resolve_school_knowledge_meta(db, subject, {it.knowledge_id for it in items})
    item_ids = [it.id for it in items]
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
    turn_counts = {str(r[0]): int(r[1]) for r in cnt_rows}
    return [
        _serialize_school_exam_item(
            it,
            knowledge_name=name_map.get(it.knowledge_id, it.knowledge_id),
            coach_turn_count=turn_counts.get(it.id, 0),
        )
        for it in items
    ]


def _apply_school_item_confirmation(item: m.SchoolExamItem, payload: SchoolItemConfirmIn) -> None:
    """校验并执行单条校考草稿的人工核对确认（确认后分数与考点均锁定不可变）。"""
    if item.confirmed_by_user:
        if payload.earned_points == item.earned_points:
            raise HTTPException(409, detail="SCHOOL_ITEM_ALREADY_CONFIRMED")
        raise HTTPException(409, detail="SCHOOL_ITEM_IMMUTABLE")
    if item.scoring_origin != "ocr_draft":

        raise HTTPException(409, detail="SCHOOL_ITEM_ALREADY_CONFIRMED")
    effective_max = payload.max_points if payload.max_points is not None else item.max_points
    if payload.earned_points > effective_max:
        raise HTTPException(422, detail="earned_points exceeds max_points")
    if payload.max_points is not None:
        item.max_points = payload.max_points
    if payload.knowledge_id is not None:
        item.knowledge_id = payload.knowledge_id
    item.earned_points = payload.earned_points
    if "error_note" in payload.model_fields_set:
        item.error_note = payload.error_note
    if "error_category" in payload.model_fields_set:
        item.error_category = payload.error_category
    if item.earned_points >= item.max_points:
        item.error_category = None
    item.confirmed_by_user = True
    item.confirmed_at = m.now()


def _persist_draft_items(
    db: Session,
    exam: m.SchoolExam,
    draft_dicts: list[dict],
    *,
    replace_all_unconfirmed: bool = False,
    replace_matching_unconfirmed: bool = False,
) -> tuple[list[m.SchoolExamItem], list[str]]:
    """落库校考待核对草稿：强制保留 ocr_draft + confirmed_by_user=False，规范化判重与防父子题重复计分。"""
    incoming_canonical = {
        paper_parser.canonicalize_question_label(str(d["question_label"]))
        for d in draft_dicts
        if d.get("question_label")
    }
    if replace_all_unconfirmed:
        db.execute(
            delete(m.SchoolExamItem).where(
                m.SchoolExamItem.school_exam_id == exam.id,
                m.SchoolExamItem.confirmed_by_user.is_(False),
                m.SchoolExamItem.scoring_origin == "ocr_draft",
            )
        )
        db.flush()
    elif replace_matching_unconfirmed and incoming_canonical:
        unconf_rows = db.execute(
            select(m.SchoolExamItem.id, m.SchoolExamItem.question_label).where(
                m.SchoolExamItem.school_exam_id == exam.id,
                m.SchoolExamItem.confirmed_by_user.is_(False),
                m.SchoolExamItem.scoring_origin == "ocr_draft",
            )
        ).all()
        del_ids = [
            row_id
            for row_id, raw_lbl in unconf_rows
            if paper_parser.canonicalize_question_label(raw_lbl) in incoming_canonical
        ]
        if del_ids:
            db.execute(delete(m.SchoolExamItem).where(m.SchoolExamItem.id.in_(del_ids)))
            db.flush()

    existing_rows = db.execute(
        select(m.SchoolExamItem.question_label, m.SchoolExamItem.confirmed_by_user).where(
            m.SchoolExamItem.school_exam_id == exam.id
        )
    ).all()
    occupied_canonical = {paper_parser.canonicalize_question_label(lbl) for lbl, _ in existing_rows}
    confirmed_canonical = {
        paper_parser.canonicalize_question_label(lbl) for lbl, conf in existing_rows if conf
    }
    created: list[m.SchoolExamItem] = []
    skipped_labels: list[str] = []
    for entry in draft_dicts:
        raw_label = str(entry.get("question_label") or "").strip()
        if not raw_label:
            continue
        label = paper_parser.canonicalize_question_label(raw_label)
        parent_lbl = paper_parser.parent_question_label(label)
        has_confirmed_parent = bool(parent_lbl and parent_lbl in confirmed_canonical)
        has_confirmed_child = any(
            paper_parser.parent_question_label(c) == label for c in confirmed_canonical
        )
        if label in occupied_canonical or has_confirmed_parent or has_confirmed_child:
            skipped_labels.append(label)
            continue
        occupied_canonical.add(label)
        earned = float(entry.get("earned_points") or 0.0)
        max_pts = float(entry.get("max_points") or 2.0)
        err_cat = entry.get("error_category") if earned < max_pts else None
        record = m.SchoolExamItem(
            school_exam_id=exam.id,
            question_label=label,
            knowledge_id=str(entry.get("knowledge_id") or "unmapped"),
            earned_points=earned,
            max_points=max_pts,
            scoring_origin="ocr_draft",
            confirmed_by_user=False,
            confirmed_at=None,
            error_category=err_cat,
            error_note=entry.get("error_note"),
            draft_source_attachment_id=entry.get("draft_source_attachment_id"),
            draft_confidence=entry.get("draft_confidence"),
            draft_reason=entry.get("draft_reason"),
            draft_knowledge_candidates=entry.get("draft_knowledge_candidates"),
        )
        created.append(record)
        db.add(record)
    db.commit()
    for rec in created:
        db.refresh(rec)
    return created, skipped_labels


def _resolve_school_knowledge_meta(
    db: Session, subject: str, raw_kids: set[str]
) -> tuple[bool, list[dict], dict[str, str], dict[str, list[str]]]:
    """为管理端校考分析解析知识点中文名与旧新编码映射（道法保留自定义主题原名）。"""
    if subject == "all":
        merged_nodes: list[dict] = []
        node_names: dict[str, str] = {}
        alias_map: dict[str, list[str]] = {}
        for core_subj in CORE_SUBJECTS:
            sub_nodes, _ = _load_effective_knowledge_nodes(db, core_subj)
            merged_nodes.extend(sub_nodes)
            for n in sub_nodes:
                node_names[n["code"]] = n["name"]
        name_map: dict[str, str] = {}
        for kid in raw_kids:
            if kid == "ethics.general":
                name_map[kid] = "道法综合主题"
                continue
            mapped: list[str] = []
            for core_subj in CORE_SUBJECTS:
                if kid.startswith(core_subj):
                    mapped = resolve_question_to_candidate_codes(core_subj, [kid])
                    break
            if not mapped:
                for core_subj in CORE_SUBJECTS:
                    mapped = resolve_question_to_candidate_codes(core_subj, [kid])
                    if mapped:
                        break
            if mapped:
                alias_map[kid] = mapped
            resolved = node_names.get(kid) or TAXONOMY_MAP.get(kid) or SYNTHETIC_MAP.get(kid)
            if not resolved and mapped:
                resolved = node_names.get(mapped[0]) or TAXONOMY_MAP.get(mapped[0])
            name_map[kid] = resolved or kid
        return True, merged_nodes, name_map, alias_map

    if subject not in CORE_SUBJECTS:
        name_map = {
            kid: ("道法综合主题" if kid == "ethics.general" else (TAXONOMY_MAP.get(kid) or SYNTHETIC_MAP.get(kid) or kid))
            for kid in raw_kids
        }
        return False, [], name_map, {}

    nodes, _ = _load_effective_knowledge_nodes(db, subject)
    node_names = {n["code"]: n["name"] for n in nodes}
    alias_map: dict[str, list[str]] = {}
    name_map: dict[str, str] = {}
    for kid in raw_kids:
        mapped = resolve_question_to_candidate_codes(subject, [kid])
        if mapped:
            alias_map[kid] = mapped
        resolved = node_names.get(kid) or TAXONOMY_MAP.get(kid) or SYNTHETIC_MAP.get(kid)
        if not resolved and mapped:
            resolved = node_names.get(mapped[0]) or TAXONOMY_MAP.get(mapped[0])
        name_map[kid] = resolved or kid
    return True, nodes, name_map, alias_map


@router.post("/api/school-exams/{exam_id}/items", status_code=201)
def add_school_exam_items(exam_id: str, payload: SchoolExamItemsIn, owner: str = Depends(require_admin), db: Session = Depends(get_db)):
    """逐题得分录入：manual_entry 即人工确认；ocr_draft 须再走人工确认（AC-EVI-02）。"""
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    labels = [item.question_label for item in payload.items]
    if len(set(labels)) != len(labels):
        raise HTTPException(409, detail="SCHOOL_ITEM_LABEL_CONFLICT")
    records = []
    for item in payload.items:
        confirmed = item.scoring_origin == "manual_entry"
        candidates = (
            [c.model_dump() for c in item.draft_knowledge_candidates]
            if item.draft_knowledge_candidates is not None
            else None
        )
        record = m.SchoolExamItem(
            school_exam_id=exam.id,
            question_label=item.question_label,
            knowledge_id=item.knowledge_id,
            earned_points=item.earned_points,
            max_points=item.max_points,
            scoring_origin=item.scoring_origin,
            confirmed_by_user=confirmed,
            confirmed_at=m.now() if confirmed else None,
            error_category=item.error_category,
            error_note=item.error_note,
            draft_source_attachment_id=item.draft_source_attachment_id,
            draft_confidence=item.draft_confidence,
            draft_reason=item.draft_reason,
            draft_knowledge_candidates=candidates,
        )
        records.append(record)
        db.add(record)
    try:
        db.commit()
    except IntegrityError:

        db.rollback()
        raise HTTPException(409, detail="SCHOOL_ITEM_LABEL_CONFLICT")
    for record in records:
        db.refresh(record)
    return {
        "items": _serialize_school_exam_items_with_names(db, exam.subject, records),
        "evidence_created": sum(1 for r in records if r.confirmed_by_user),
    }


@router.post("/api/school-exams/{exam_id}/items/{item_id}/confirm")
def confirm_school_exam_item(exam_id: str, item_id: str, payload: SchoolItemConfirmIn, owner: str = Depends(require_admin), db: Session = Depends(get_db)):
    """仅 ocr_draft 草稿可人工确认（可修正得分、满分、考点与错因）；确认后不可变（INV-04）。"""
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    item = db.get(m.SchoolExamItem, item_id)
    if item is None or item.school_exam_id != exam_id:
        raise HTTPException(404, detail="item not found")
    _apply_school_item_confirmation(item, payload)
    db.commit()
    db.refresh(item)
    return _serialize_school_exam_items_with_names(db, exam.subject, [item])[0]


@router.post("/api/school-exams/{exam_id}/items/confirm-batch")
def confirm_school_exam_items_batch(
    exam_id: str,
    payload: SchoolItemConfirmBatchIn,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """批量人工确认本场校考草稿：任一条校验失败则整批回滚，绝不部分提交。"""
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    item_ids = [entry.item_id for entry in payload.items]
    if len(set(item_ids)) != len(item_ids):
        raise HTTPException(409, detail="SCHOOL_ITEM_DUPLICATE_CONFIRM")
    rows = db.execute(
        select(m.SchoolExamItem).where(
            m.SchoolExamItem.school_exam_id == exam.id,
            m.SchoolExamItem.id.in_(item_ids),
        )
    ).scalars().all()
    by_id = {row.id: row for row in rows}
    updated: list[m.SchoolExamItem] = []
    for entry in payload.items:
        item = by_id.get(entry.item_id)
        if item is None:
            db.rollback()
            raise HTTPException(404, detail="item not found")
        _apply_school_item_confirmation(item, entry)
        updated.append(item)
    db.commit()
    for row in updated:
        db.refresh(row)
    return {
        "items": _serialize_school_exam_items_with_names(db, exam.subject, updated),
        "evidence_created": len(updated),
    }


@router.post("/api/school-exams/{exam_id}/items/{item_id}/discard")
def discard_school_exam_item(
    exam_id: str,
    item_id: str,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """丢弃未人工确认的 ocr_draft 识别草稿；已确认题目不可撤销或删除（INV-04）。"""
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    item = db.get(m.SchoolExamItem, item_id)
    if item is None or item.school_exam_id != exam_id:
        raise HTTPException(404, detail="item not found")
    if item.confirmed_by_user or item.scoring_origin != "ocr_draft":
        raise HTTPException(409, detail="SCHOOL_ITEM_IMMUTABLE")
    label = item.question_label
    db.delete(item)
    db.commit()
    return {"status": "discarded", "id": item_id, "question_label": label}


def _infer_attachment_subject(filename: str, fallback: str = "math") -> str:
    return exam_pipeline.infer_attachment_subject(filename, fallback=fallback)


_SUBJECT_CN_PREFIX: dict[str, str] = {
    "chinese": "语文",
    "math": "数学",
    "english": "英语",
    "physics": "物理",
    "ethics": "道德与法治",
}


@router.post("/api/school-exams/{exam_id}/parse-drafts")
def parse_school_exam_drafts(
    exam_id: str,
    payload: SchoolExamParseDraftsIn,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """从校考已上传附件自动抽取 M2 逐题草稿（永不直接确认入画像）。"""
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    unique_ids = list(dict.fromkeys(payload.attachment_ids))
    rows = db.execute(
        select(m.SchoolPaperAttachment).where(
            m.SchoolPaperAttachment.school_exam_id == exam.id,
            m.SchoolPaperAttachment.owner_id == owner,
            m.SchoolPaperAttachment.id.in_(unique_ids),
        )
    ).scalars().all()
    att_map = {att.id: att for att in rows}
    if len(att_map) != len(unique_ids):
        raise HTTPException(404, detail="ATTACHMENT_NOT_FOUND")
    attachments = [att_map[aid] for aid in unique_ids]
    supported = {"application/pdf", "image/png", "image/jpeg", files.DOCX_MEDIA_TYPE}
    if any(att.media_type not in supported for att in attachments):
        raise HTTPException(422, detail="UNSUPPORTED_ATTACHMENT_FOR_PARSING")

    loaded = [
        {
            "id": att.id,
            "filename": att.filename,
            "media_type": att.media_type,
            "data": files.load_blob(att),
            "category": att.category,
            "relative_path": att.relative_path,
            "subject": exam.subject if exam.subject != "all" else _infer_attachment_subject(att.filename),
        }
        for att in attachments
    ]

    catalog_by_subj: dict[str, list[dict]] = {}

    def _catalog_for(subj: str) -> list[dict]:
        if subj not in catalog_by_subj:
            _, cat, _, _ = _resolve_school_knowledge_meta(db, subj, set())
            catalog_by_subj[subj] = cat
        return catalog_by_subj[subj]

    def _prefix_if_all(subj: str, row: dict) -> dict:
        if exam.subject == "all":
            cn = _SUBJECT_CN_PREFIX.get(subj)
            lbl = str(row.get("question_label") or "").strip()
            if cn and lbl and not any(lbl.startswith(f"{p}·") for p in _SUBJECT_CN_PREFIX.values()):
                row = {**row, "question_label": f"{cn}·{lbl}"[:160]}
        return row

    def _collect_skeleton() -> list[dict]:
        combined: list[dict] = []
        seen_lbls: set[str] = set()
        for item in loaded:
            text = paper_parser.extract_embedded_text(item["data"], item["media_type"])
            if not text:
                continue
            item_subj = item["subject"]
            for raw_row in paper_parser.parse_paper_skeleton_from_text(
                text, item_subj, _catalog_for(item_subj), attachment_id=item["id"]
            ):
                row = _prefix_if_all(item_subj, raw_row)
                row["question_label"] = paper_parser.canonicalize_question_label(row["question_label"])
                if row["question_label"] not in seen_lbls:
                    seen_lbls.add(row["question_label"])
                    combined.append(row)
        return combined

    meta: dict = {"pages_sent": 0, "masked_pages": 0}
    if payload.mode == "skeleton_only":
        draft_items = _collect_skeleton()
        if not draft_items:
            raise HTTPException(422, detail="NO_EMBEDDED_TEXT_FOR_SKELETON")
        parser_mode_used = "local_text_skeleton"
    else:
        cfg = paper_parser.load_vision_config(require_key=False)
        visual_attachments = [it for it in loaded if it["media_type"] != files.DOCX_MEDIA_TYPE]
        if cfg is not None and visual_attachments:
            draft_items = []
            seen_v_lbls: set[str] = set()
            by_subj_vis: dict[str, list[dict]] = {}
            for it in visual_attachments:
                by_subj_vis.setdefault(it["subject"], []).append(it)
            try:
                for vis_subj, vis_list in by_subj_vis.items():
                    sub_items, sub_meta = paper_parser.parse_items_with_deepseek_vision(
                        subject=vis_subj,
                        knowledge_catalog=_catalog_for(vis_subj),
                        attachments=vis_list,
                        mask_student_header=payload.mask_student_header,
                        cfg=cfg,
                    )
                    meta["pages_sent"] = int(meta.get("pages_sent") or 0) + int(sub_meta.get("pages_sent") or 0)
                    meta["masked_pages"] = int(meta.get("masked_pages") or 0) + int(sub_meta.get("masked_pages") or 0)
                    meta["model"] = sub_meta.get("model")
                    for raw_row in sub_items:
                        row = _prefix_if_all(vis_subj, raw_row)
                        row["question_label"] = paper_parser.canonicalize_question_label(row["question_label"])
                        if row["question_label"] not in seen_v_lbls:
                            seen_v_lbls.add(row["question_label"])
                            draft_items.append(row)
            except paper_parser.VisionParserConfigError as exc:
                raise HTTPException(503, detail=str(exc)) from exc
            except paper_parser.VisionParserUnavailableError as exc:
                raise HTTPException(503, detail=str(exc)) from exc
            parser_mode_used = f"deepseek_vision:{cfg.vision_model}"
        else:

            has_unparsed_visual = any(
                it["media_type"] in ("image/png", "image/jpeg")
                or not paper_parser.extract_embedded_text(it["data"], it["media_type"])
                for it in loaded
            )
            if has_unparsed_visual:
                raise HTTPException(503, detail="VISION_PARSER_NOT_CONFIGURED")
            draft_items = _collect_skeleton()
            if not draft_items:
                raise HTTPException(422, detail="NO_EMBEDDED_TEXT_FOR_SKELETON")
            parser_mode_used = "local_text_skeleton_fallback"

    created, skipped_labels = _persist_draft_items(
        db,
        exam,
        draft_items,
        replace_all_unconfirmed=payload.replace_unconfirmed_drafts,
    )
    return {
        "parser_mode_used": parser_mode_used,
        "meta": meta,
        "created_items": _serialize_school_exam_items_with_names(db, exam.subject, created),
        "skipped_labels": skipped_labels,
        "evidence_created": 0,
    }


@router.post("/api/school-exams/{exam_id}/sync-drafts")
def sync_school_exam_drafts(
    exam_id: str,
    payload: SchoolExamSyncDraftsIn,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """接收外部校考平台（如 k12100.com）安全抓取的逐题得分并生成待人工确认草稿。"""
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    _, knowledge_catalog, _, _ = _resolve_school_knowledge_meta(db, exam.subject, set())
    enriched_items, enrich_mode = paper_parser.enrich_external_items_with_deepseek(
        subject=exam.subject,
        knowledge_catalog=knowledge_catalog,
        external_items=[it.model_dump() for it in payload.items],
        use_ai=payload.use_ai,
    )
    created, skipped_labels = _persist_draft_items(
        db,
        exam,
        enriched_items,
        replace_matching_unconfirmed=payload.replace_unconfirmed_drafts,
    )
    return {
        "source_name": payload.source_name,
        "parser_mode_used": enrich_mode,
        "created_items": _serialize_school_exam_items_with_names(db, exam.subject, created),
        "skipped_labels": skipped_labels,
        "evidence_created": 0,
    }


@router.post("/api/school-exams/{exam_id}/reflection-sync", status_code=202)
def start_school_exam_reflection_sync(
    exam_id: str,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return k12100_reflection_sync.start_reflection_sync(db, owner=owner, exam_id=exam_id)


@router.post("/api/school-exams/{exam_id}/incremental-backfill")
def incremental_backfill_school_exam(
    exam_id: str,
    payload: SchoolExamIncrementalBackfillIn,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """非破坏性增量补全 K12100 题型/作答/答案/外部题号及听口排除标记，保证幂等与冲突保留。"""
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    return incremental_backfill.run_incremental_backfill(
        db, exam, payload.bundle or {}, dry_run=payload.dry_run
    )


@router.post("/api/school-exams/{exam_id}/audit-duplicates")
def audit_duplicates_school_exam(
    exam_id: str,
    payload: SchoolExamAuditDuplicatesIn,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """审计并受控清理确认无效的重复草稿（先落快照，父子题冲突与独立草稿交待核实队列）。"""
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    return incremental_backfill.audit_and_clean_duplicate_drafts(
        db, exam, dry_run=payload.dry_run
    )


@router.post("/api/school-exams/{exam_id}/items/{item_id}/resolve-conflict")
def resolve_item_backfill_conflict(
    exam_id: str,
    item_id: str,
    payload: SchoolExamResolveConflictIn,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """管理端裁决单题增量补全冲突：保留原值或采纳 K12100 来值。"""
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    item = db.get(m.SchoolExamItem, item_id)
    if item is None or item.school_exam_id != exam.id:
        raise HTTPException(404, detail="item not found")
    conflicts = list(item.backfill_conflicts or [])
    matched = None
    for c in conflicts:
        if c.get("field") == payload.field and not c.get("resolved"):
            if payload.incoming_value is None or str(c.get("incoming_value")) == str(payload.incoming_value):
                matched = c
                break
    if matched is None:
        raise HTTPException(404, detail="CONFLICT_NOT_FOUND")
    if payload.action == "accept_incoming":
        val = matched.get("incoming_value")
        if payload.field == "student_answer_text":
            item.student_answer_text = str(val or "") or None
        elif payload.field == "correct_answer_text":
            item.correct_answer_text = str(val or "") or None
        elif payload.field == "earned_points" and val is not None:
            item.earned_points = float(val)
    matched["resolved"] = True
    matched["resolution"] = payload.action
    matched["resolved_at"] = datetime.now(timezone.utc).isoformat()
    item.backfill_conflicts = conflicts
    db.commit()
    db.refresh(item)
    return _serialize_school_exam_item(item)

def _auto_associate_exam_items(
    db: Session,
    exam: m.SchoolExam,
    *,
    use_ai: bool = True,
    overwrite_existing: bool = False,
) -> dict[str, int]:
    """为校考未确认明细补全所属知识点与 Top-3 候选考点（绝不改写已确认小题）。"""
    rows = sorted(
        db.execute(select(m.SchoolExamItem).where(m.SchoolExamItem.school_exam_id == exam.id)).scalars().all(),
        key=lambda it: question_label_sort_key(it.question_label),
    )
    if not rows:
        return {"updated": 0, "tier1_matched": 0, "tier2_ai": 0, "tier3_inferred": 0, "skipped_confirmed": 0}

    _has_taxonomy, nodes, _names, _aliases = _resolve_school_knowledge_meta(db, exam.subject, set())
    attachments = db.execute(
        select(m.SchoolPaperAttachment).where(
            m.SchoolPaperAttachment.school_exam_id == exam.id,
            m.SchoolPaperAttachment.owner_id == exam.learner_id,
        )
    ).scalars().all()
    by_number: dict[str, str] = {}
    ordered_attachments = sorted(attachments, key=lambda a: (1 if "答题卡" in a.filename else 0, a.created_at, a.id))
    for att in ordered_attachments:
        if by_number:
            break
        try:
            data = files.attachment_file_path(att).read_bytes()
            text = paper_parser.extract_embedded_text(data, att.media_type)
        except Exception:
            text = ""
        if not text:
            continue
        for parsed in paper_parser.parse_paper_skeleton_from_text(text, exam.subject, nodes, attachment_id=att.id):
            m_num = re.search(r"(\d+)", str(parsed.get("question_label") or ""))
            stem = str(parsed.get("stem") or "").strip()
            if m_num and stem and m_num.group(1) not in by_number:
                by_number[m_num.group(1)] = stem

    skipped_confirmed = 0
    targets: list[m.SchoolExamItem] = []
    payload_rows: list[dict] = []
    for row in rows:
        if row.confirmed_by_user:
            skipped_confirmed += 1
            continue
        m_num = re.search(r"(\d+)", str(row.question_label or ""))
        stem = by_number.get(m_num.group(1), "") if m_num else ""
        has_kid = bool(row.knowledge_id and row.knowledge_id != "unmapped")
        has_three_cands = isinstance(row.draft_knowledge_candidates, list) and len(row.draft_knowledge_candidates) >= 3
        can_upgrade_inferred = row.draft_confidence == "type_inferred" and bool(stem)
        if not overwrite_existing and has_kid and has_three_cands and not can_upgrade_inferred:
            continue
        targets.append(row)
        payload_rows.append(
            {
                "question_label": row.question_label,
                "max_points": row.max_points,
                "stem_text": stem,
                "draft_reason": row.draft_reason,
                "knowledge_id": row.knowledge_id,
            }
        )

    if not targets:
        return {"updated": 0, "tier1_matched": 0, "tier2_ai": 0, "tier3_inferred": 0, "skipped_confirmed": skipped_confirmed}

    if exam.subject == "all":
        att_subj_by_id = {
            att.id: _infer_attachment_subject(att.filename)
            for att in attachments
        }
        targets_by_subj: dict[str, list[tuple[m.SchoolExamItem, dict]]] = {}
        for row, p_row in zip(targets, payload_rows):
            inferred = _infer_school_item_subject(row.question_label, None)
            if not inferred and row.draft_source_attachment_id:
                inferred = att_subj_by_id.get(row.draft_source_attachment_id)
            if not inferred:
                inferred = _infer_school_item_subject(row.question_label, row.knowledge_id) or "math"
            targets_by_subj.setdefault(inferred, []).append((row, p_row))
    else:
        targets_by_subj = {exam.subject: list(zip(targets, payload_rows))}

    updated = 0
    tier1 = 0
    tier2 = 0
    tier3 = 0

    for item_subj, pair_list in targets_by_subj.items():
        _, subj_nodes, _, _ = _resolve_school_knowledge_meta(db, item_subj, set())
        subj_targets = [pair[0] for pair in pair_list]
        subj_payloads = [pair[1] for pair in pair_list]
        assocs = paper_parser.auto_associate_school_items(
            subject=item_subj,
            knowledge_catalog=subj_nodes,
            items=subj_payloads,
            use_ai=use_ai,
        )
        valid_names = {str(n["code"]): str(n.get("name") or n["code"]) for n in subj_nodes if n.get("code")}

        for row, assoc in zip(subj_targets, assocs):
            has_kid = bool(row.knowledge_id and row.knowledge_id != "unmapped")
            cands = assoc["draft_knowledge_candidates"]
            if not overwrite_existing and has_kid and row.draft_confidence != "type_inferred":
                existing_first = [
                    {
                        "knowledge_id": row.knowledge_id,
                        "title": valid_names.get(row.knowledge_id, row.knowledge_id),
                        "reason": "保留既有已选考点",
                    }
                ]
                row.draft_knowledge_candidates = paper_parser.ensure_three_candidates(
                    existing_first,
                    subject=item_subj,
                    knowledge_catalog=subj_nodes,
                    question_label=row.question_label,
                    max_points=row.max_points,
                    fallback_candidates=cands,
                )
                updated += 1
                continue

            row.knowledge_id = assoc["knowledge_id"]
            row.draft_knowledge_candidates = cands
            row.draft_confidence = assoc["draft_confidence"]
            basis = str(assoc.get("basis_note") or "").strip()
            if basis:
                base_reason = re.sub(r"；(?:[^；]*先验|[^；]*命中[^；]*|AI语义:[^；]*)$", "", str(row.draft_reason or "").strip())
                row.draft_reason = f"{base_reason}；{basis}"[:500] if base_reason else basis[:500]
            method = assoc.get("method")
            if method == "auto_matched":
                tier1 += 1
            elif method == "ai_matched":
                tier2 += 1
            else:
                tier3 += 1
            updated += 1

    return {
        "updated": updated,
        "tier1_matched": tier1,
        "tier2_ai": tier2,
        "tier3_inferred": tier3,
        "skipped_confirmed": skipped_confirmed,
    }

@router.post("/api/school-exams/{exam_id}/items/auto-associate", response_model=SchoolExamAutoAssociateOut)
def auto_associate_school_exam_items(
    exam_id: str,
    payload: SchoolExamAutoAssociateIn | None = None,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """按三层混合管线为校考待核对明细补全所属知识点与 Top-3 候选考点；只写草稿，绝不自动确认。"""
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    opts = payload or SchoolExamAutoAssociateIn()
    summary = _auto_associate_exam_items(
        db,
        exam,
        use_ai=opts.use_ai,
        overwrite_existing=opts.overwrite_existing,
    )
    db.commit()
    return SchoolExamAutoAssociateOut(**summary)


@router.post("/api/school-exams/{exam_id}/items/{item_id}/analysis")
def update_school_exam_item_analysis(
    exam_id: str,
    item_id: str,
    payload: SchoolExamItemAnalysisIn,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """补充或修订校考失分小题的错因分类与复盘备注；绝不改写已核对得分与确认状态（INV-04）。"""
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    item = db.get(m.SchoolExamItem, item_id)
    if item is None or item.school_exam_id != exam_id:
        raise HTTPException(404, detail="item not found")
    if not item.confirmed_by_user:
        raise HTTPException(409, detail="SCHOOL_ITEM_NOT_CONFIRMED")
    if item.earned_points >= item.max_points and payload.error_category is not None:
        raise HTTPException(422, detail="FULL_SCORE_ITEM_HAS_NO_ERROR_CATEGORY")
    item.error_category = payload.error_category
    item.error_note = payload.error_note
    db.commit()
    db.refresh(item)
    return _serialize_school_exam_items_with_names(db, exam.subject, [item])[0]


@router.post("/api/school-exams/{exam_id}/items/{item_id}/return-reflection")
def return_school_exam_item_reflection(
    exam_id: str,
    item_id: str,
    payload: AdminReturnReflectionIn,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """管理端退回学生的校考失分复盘，要求重写；绝不改写已核对得分与知识点（INV-04）。"""
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    item = db.get(m.SchoolExamItem, item_id)
    if item is None or item.school_exam_id != exam_id:
        raise HTTPException(404, detail="item not found")
    if not item.confirmed_by_user:
        raise HTTPException(409, detail="SCHOOL_ITEM_NOT_CONFIRMED")
    if item.earned_points >= item.max_points:
        raise HTTPException(422, detail="FULL_SCORE_ITEM_HAS_NO_ERROR_CATEGORY")
    item.error_note = paper_parser.format_returned_reflection_note(payload.reason, item.error_note)
    item.error_category = None
    db.commit()
    db.refresh(item)
    return _serialize_school_exam_items_with_names(db, exam.subject, [item])[0]


_STEM_CLAIM_TTL = timedelta(minutes=10)


@router.post("/api/school-exams/{exam_id}/extract-stems", response_model=SchoolItemStemExtractOut)
def extract_school_exam_item_stems(
    exam_id: str,
    payload: SchoolItemStemExtractIn | None = None,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """按需分批抽取校考失分题题干与学生作答（原子认领，逐题仅 AI 解析一次，绝不覆盖已确认）。"""
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")

    batch_size = payload.batch_size if payload is not None else 3
    now_ts = m.now()
    stale_before = now_ts - _STEM_CLAIM_TTL
    claim_token = f"__claim:{m.uid()[:12]}"


    candidate_rows = db.execute(
        select(m.SchoolExamItem.id, m.SchoolExamItem.question_label).where(
            m.SchoolExamItem.school_exam_id == exam_id,
            m.SchoolExamItem.confirmed_by_user.is_(True),
            m.SchoolExamItem.max_points > 0,
            m.SchoolExamItem.earned_points < m.SchoolExamItem.max_points,
            or_(
                m.SchoolExamItem.stem_state.is_(None),
                (m.SchoolExamItem.stem_state == "extracting") & (m.SchoolExamItem.stem_state_at < stale_before),
            ),
        )
    ).all()
    candidate_rows.sort(key=lambda r: question_label_sort_key(r[1]))
    target_ids = [r[0] for r in candidate_rows[:batch_size]]

    if not target_ids:
        return SchoolItemStemExtractOut(
            requested=0,
            embedded=0,
            vision=0,
            not_found=0,
            remaining_unextracted=0,
            ai_called=False,
        )

    db.execute(
        update(m.SchoolExamItem)
        .where(
            m.SchoolExamItem.id.in_(target_ids),
            or_(
                m.SchoolExamItem.stem_state.is_(None),
                (m.SchoolExamItem.stem_state == "extracting") & (m.SchoolExamItem.stem_state_at < stale_before),
            ),
        )
        .values(stem_state="extracting", stem_source=claim_token, stem_state_at=now_ts)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    db.expire_all()

    claimed = db.execute(
        select(m.SchoolExamItem).where(
            m.SchoolExamItem.school_exam_id == exam_id,
            m.SchoolExamItem.stem_state == "extracting",
            m.SchoolExamItem.stem_source == claim_token,
        )
    ).scalars().all()
    claimed.sort(key=lambda r: question_label_sort_key(r.question_label))

    def _release_claim(rows_to_release: list[m.SchoolExamItem]) -> None:
        release_ids = [r.id for r in rows_to_release]
        if not release_ids:
            return
        db.execute(
            update(m.SchoolExamItem)
            .where(
                m.SchoolExamItem.id.in_(release_ids),
                m.SchoolExamItem.stem_source == claim_token,
            )
            .values(stem_state=None, stem_source=None, stem_state_at=None)
            .execution_options(synchronize_session=False)
        )
        db.commit()
        db.expire_all()

    if not claimed:
        remaining_cnt = db.execute(
            select(func.count()).select_from(m.SchoolExamItem).where(
                m.SchoolExamItem.school_exam_id == exam_id,
                m.SchoolExamItem.confirmed_by_user.is_(True),
                m.SchoolExamItem.max_points > 0,
                m.SchoolExamItem.earned_points < m.SchoolExamItem.max_points,
                m.SchoolExamItem.stem_state.is_(None),
            )
        ).scalar_one()
        return SchoolItemStemExtractOut(
            requested=0,
            embedded=0,
            vision=0,
            not_found=0,
            remaining_unextracted=int(remaining_cnt or 0),
            ai_called=False,
        )

    attachments = db.execute(
        select(m.SchoolPaperAttachment).where(
            m.SchoolPaperAttachment.school_exam_id == exam_id,
            m.SchoolPaperAttachment.owner_id == owner,
        )
    ).scalars().all()
    ordered_atts = sorted(attachments, key=lambda a: (1 if "答题卡" in a.filename else 0, a.created_at, a.id))

    loaded_atts: list[dict] = []
    embedded_by_num: dict[str, str] = {}
    _, nodes, _, _ = _resolve_school_knowledge_meta(db, exam.subject, set())
    for att in ordered_atts:
        try:
            data = files.load_blob(att)
        except Exception:
            continue
        loaded_atts.append(
            {
                "id": att.id,
                "filename": att.filename,
                "media_type": att.media_type,
                "data": data,
                "category": att.category,
                "relative_path": att.relative_path,
            }
        )
        if not embedded_by_num:
            try:
                txt = paper_parser.extract_embedded_text(data, att.media_type)
            except Exception:
                txt = ""
            if txt:
                for parsed in paper_parser.parse_paper_skeleton_from_text(txt, exam.subject, nodes, attachment_id=att.id):
                    m_num = re.search(r"(\d+)", str(parsed.get("question_label") or ""))
                    stem = str(parsed.get("stem") or "").strip()
                    if m_num and stem and m_num.group(1) not in embedded_by_num:
                        embedded_by_num[m_num.group(1)] = stem[:800]

    embedded_count = 0
    remaining: list[m.SchoolExamItem] = []
    for row in claimed:
        m_num = re.search(r"(\d+)", str(row.question_label or ""))
        emb_stem = embedded_by_num.get(m_num.group(1)) if m_num else None
        if emb_stem:
            row.stem_text = emb_stem
            row.stem_state = "embedded_draft"
            row.stem_source = "embedded_text"
            row.stem_state_at = m.now()
            embedded_count += 1
        else:
            remaining.append(row)

    vision_count = 0
    not_found_count = 0
    ai_called = False
    ai_unavailable_reason: str | None = None

    visual_atts = [it for it in loaded_atts if it["media_type"] in ("application/pdf", "image/png", "image/jpeg")]
    if remaining and visual_atts:
        cfg = paper_parser.load_vision_config(require_key=False)
        if cfg is None:
            _release_claim(remaining)
            if embedded_count == 0:
                raise HTTPException(503, detail="VISION_PARSER_NOT_CONFIGURED")
            ai_unavailable_reason = "VISION_PARSER_NOT_CONFIGURED"
        else:
            try:
                ai_called = True
                extracted = paper_parser.extract_lost_item_stems_with_deepseek(
                    subject=exam.subject,
                    attachments=visual_atts,
                    lost_labels=[r.question_label for r in remaining],
                    cfg=cfg,
                )
            except paper_parser.VisionParserUnavailableError as exc:
                logger.warning("extract-stems vision failed exam=%s labels=%s: %s", exam_id, [r.question_label for r in remaining], exc)
                _release_claim(remaining)
                if embedded_count == 0:
                    raise HTTPException(503, detail=str(exc)) from exc
                ai_unavailable_reason = str(exc)
            except Exception as exc:
                logger.exception("extract-stems unexpected failure exam=%s labels=%s", exam_id, [r.question_label for r in remaining])
                _release_claim(remaining)
                if embedded_count == 0:
                    raise HTTPException(500, detail="VISION_PARSER_UNAVAILABLE") from exc
                ai_unavailable_reason = "VISION_PARSER_UNAVAILABLE"
            else:
                batch_id = uuid4().hex
                for row in remaining:
                    hit = extracted.get(row.question_label)
                    if hit and hit.get("stem_text"):
                        row.stem_text = hit["stem_text"]
                        if not row.student_answer_text and hit.get("student_answer_text"):
                            row.student_answer_text = hit["student_answer_text"]
                        if hit.get("question_kind") and not row.question_kind:
                            row.question_kind = hit["question_kind"]
                        if hit.get("structured_content"):
                            row.structured_content = hit["structured_content"]
                            sm_grp = hit["structured_content"].get("shared_material_group")
                            sm_txt = hit["structured_content"].get("shared_material_text")
                            if sm_grp and sm_txt:
                                exists_sm = db.execute(
                                    select(m.SchoolExamItemAsset).where(
                                        m.SchoolExamItemAsset.school_exam_id == exam_id,
                                        m.SchoolExamItemAsset.material_group_key == sm_grp,
                                        m.SchoolExamItemAsset.asset_kind == "shared_material",
                                    )
                                ).scalar_one_or_none()
                                if exists_sm is None:
                                    db.add(
                                        m.SchoolExamItemAsset(
                                            school_exam_id=exam_id,
                                            school_exam_item_id=None,
                                            material_group_key=sm_grp,
                                            asset_kind="shared_material",
                                            material_text=sm_txt,
                                            batch_id=batch_id,
                                        )
                                    )
                        for crop in hit.get("derived_crops") or []:
                            png_bytes = crop.get("png_bytes") or b""
                            if not png_bytes:
                                continue
                            skey = files.write_blob(png_bytes)
                            db.add(
                                m.SchoolExamItemAsset(
                                    school_exam_id=exam_id,
                                    school_exam_item_id=row.id,
                                    asset_kind=str(crop.get("asset_kind") or "stem_figure"),
                                    storage_key=skey,
                                    sha256=sha256(png_bytes).hexdigest(),
                                    bbox_json=crop.get("bbox_json"),
                                    source_attachment_id=crop.get("source_attachment_id"),
                                    batch_id=batch_id,
                                )
                            )
                        row.stem_state = "vision_draft"
                        row.stem_source = "vision"
                        row.stem_state_at = m.now()
                        vision_count += 1
                    else:
                        row.stem_state = "not_found"
                        row.stem_source = "vision"
                        row.stem_state_at = m.now()
                        not_found_count += 1
    elif remaining:
        for row in remaining:
            row.stem_state = "not_found"
            row.stem_source = "embedded_text"
            row.stem_state_at = m.now()
            not_found_count += 1

    db.commit()
    remaining_cnt = db.execute(
        select(func.count()).select_from(m.SchoolExamItem).where(
            m.SchoolExamItem.school_exam_id == exam_id,
            m.SchoolExamItem.confirmed_by_user.is_(True),
            m.SchoolExamItem.max_points > 0,
            m.SchoolExamItem.earned_points < m.SchoolExamItem.max_points,
            m.SchoolExamItem.stem_state.is_(None),
        )
    ).scalar_one()
    return SchoolItemStemExtractOut(
        requested=len(claimed),
        embedded=embedded_count,
        vision=vision_count,
        not_found=not_found_count,
        remaining_unextracted=int(remaining_cnt or 0),
        ai_called=ai_called,
        ai_unavailable_reason=ai_unavailable_reason,
    )


@router.patch("/api/school-exams/{exam_id}/items/{item_id}/stem")
def patch_school_exam_item_stem(
    exam_id: str,
    item_id: str,
    payload: SchoolItemStemPatchIn,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """管理端手工编辑或确认失分题题干与学生作答（不触碰分数与知识点）。"""
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    item = db.get(m.SchoolExamItem, item_id)
    if item is None or item.school_exam_id != exam_id:
        raise HTTPException(404, detail="item not found")
    if not item.confirmed_by_user:
        raise HTTPException(409, detail="SCHOOL_ITEM_NOT_CONFIRMED")
    if item.earned_points >= item.max_points:
        raise HTTPException(422, detail="FULL_SCORE_ITEM_HAS_NO_STEM")

    edited = False
    if "stem_text" in payload.model_fields_set and payload.stem_text != item.stem_text:
        item.stem_text = payload.stem_text
        edited = True
    if "student_answer_text" in payload.model_fields_set and payload.student_answer_text != item.student_answer_text:
        item.student_answer_text = payload.student_answer_text
        edited = True
    if "correct_answer_text" in payload.model_fields_set and payload.correct_answer_text != item.correct_answer_text:
        item.correct_answer_text = payload.correct_answer_text
        states = dict(item.answer_states or {})
        if payload.correct_answer_text:
            states["correct_answer_state"] = "verified_manual"
            states["correct_answer_source"] = "owner_confirmed"
        else:
            states["correct_answer_state"] = "missing"
        item.answer_states = states
        edited = True
    if edited:
        item.stem_source = "owner_edited"

    if payload.confirm:
        if not (item.stem_text and item.stem_text.strip()):
            raise HTTPException(422, detail="STEM_TEXT_REQUIRED_TO_CONFIRM")
        item.stem_state = "confirmed"
        item.stem_state_at = m.now()
    elif edited and item.stem_state in (None, "not_found", "extracting"):
        item.stem_state = "vision_draft"
        item.stem_state_at = m.now()

    db.commit()
    db.refresh(item)
    return _serialize_school_exam_items_with_names(db, exam.subject, [item])[0]


@router.post("/api/school-exams/{exam_id}/items/{item_id}/recrop")
def recrop_school_exam_item_asset(
    exam_id: str,
    item_id: str,
    payload: SchoolExamRecropIn,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """管理端按归一化坐标对已脱敏派生图或源页执行微调重裁（生成新 batch_id 资产）。"""
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    item = db.get(m.SchoolExamItem, item_id)
    if item is None or item.school_exam_id != exam_id:
        raise HTTPException(404, detail="item not found")
    asset = db.get(m.SchoolExamItemAsset, payload.asset_id)
    if asset is None or asset.school_exam_id != exam_id or not asset.storage_key:
        raise HTTPException(404, detail="asset not found")
    src_path = files.blob_path(asset.storage_key)
    if not src_path.exists():
        raise HTTPException(404, detail="asset blob missing")
    cropped_bytes = paper_parser.crop_normalized_region(src_path.read_bytes(), payload.bbox_norm)
    new_key = files.write_blob(cropped_bytes)
    new_asset = m.SchoolExamItemAsset(
        school_exam_id=exam_id,
        school_exam_item_id=item.id,
        asset_kind=asset.asset_kind,
        storage_key=new_key,
        sha256=sha256(cropped_bytes).hexdigest(),
        bbox_json={"bbox_norm": payload.bbox_norm, "parent_asset_id": asset.id},
        source_attachment_id=asset.source_attachment_id,
        batch_id=uuid4().hex,
    )
    db.add(new_asset)
    db.commit()
    db.refresh(new_asset)
    return {
        "asset_id": new_asset.id,
        "asset_kind": new_asset.asset_kind,
        "batch_id": new_asset.batch_id,
        "bbox_json": new_asset.bbox_json,
    }


@router.post("/api/school-exams/{exam_id}/assets/rollback-batch/{batch_id}")
def rollback_school_exam_asset_batch(
    exam_id: str,
    batch_id: str,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """按 batch_id 精准回滚单批派生图像，绝不误删其他批次有效资产。"""
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    rows = list(
        db.execute(
            select(m.SchoolExamItemAsset).where(
                m.SchoolExamItemAsset.school_exam_id == exam_id,
                m.SchoolExamItemAsset.batch_id == batch_id,
            )
        ).scalars().all()
    )
    deleted = 0
    for row in rows:
        if row.storage_key:
            files.blob_path(row.storage_key).unlink(missing_ok=True)
        db.delete(row)
        deleted += 1
    db.commit()
    return {"exam_id": exam_id, "batch_id": batch_id, "deleted_assets": deleted}


@router.post("/api/school-exams/{exam_id}/confirm-stems", response_model=SchoolExamStemsConfirmOut)
def confirm_school_exam_item_stems(
    exam_id: str,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """管理端批量确认本场所有待核对题干草稿。"""
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    rows = db.execute(
        select(m.SchoolExamItem).where(
            m.SchoolExamItem.school_exam_id == exam_id,
            m.SchoolExamItem.confirmed_by_user.is_(True),
            m.SchoolExamItem.max_points > 0,
            m.SchoolExamItem.earned_points < m.SchoolExamItem.max_points,
            m.SchoolExamItem.stem_state.in_(("embedded_draft", "vision_draft")),
        )
    ).scalars().all()
    confirmed_count = 0
    for row in rows:
        if row.stem_text and row.stem_text.strip():
            row.stem_state = "confirmed"
            row.stem_state_at = m.now()
            confirmed_count += 1
    db.commit()
    return SchoolExamStemsConfirmOut(confirmed_count=confirmed_count)

@router.get("/api/school-exams/{exam_id}/items/{item_id}/coach", response_model=SchoolCoachSessionOut)
def get_admin_school_exam_item_coach(
    exam_id: str,
    item_id: str,
    owner: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """管理端第四阶段只读查看学生与书童的校考复盘对话过程（零 AI 调用）。"""
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    item = db.get(m.SchoolExamItem, item_id)
    if item is None or item.school_exam_id != exam_id:
        raise HTTPException(404, detail="item not found")
    session_obj = db.execute(
        select(m.SchoolReflectionCoachSession).where(
            m.SchoolReflectionCoachSession.school_exam_item_id == item_id,
            m.SchoolReflectionCoachSession.learner_id == owner,
        )
    ).scalar_one_or_none()
    return serialize_school_coach_session(db, item_id, session_obj)
