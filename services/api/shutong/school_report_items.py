"""校考分析报告失分题草稿生成与 AI 知识点映射。"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m
from . import private_files as files
from .school_report_registry import SUBJECT_CN

def generate_item_drafts(
    db: Session,
    *,
    report: m.SchoolExamReport,
    update_unconfirmed_drafts: bool = False,
) -> dict[str, Any]:
    """把报告逐题表转成台账 ocr_draft，并自动生成 Top-3 候选与初始关联知识点（绝不确认、不进画像）。"""
    from .main import _resolve_school_knowledge_meta
    from .school_paper_parser import auto_associate_school_items, normalize_question_label

    links = {str(link.get("subject")): str(link.get("exam_id")) for link in (report.linked_exam_ids or [])}
    created = 0
    updated = 0
    skipped = 0
    unmapped_subjects: list[str] = []
    catalog_cache: dict[str, list[dict[str, Any]]] = {}
    exam_subject_cache: dict[str, str] = {}

    def _assoc_for(subject: str, label: str, qtype: str | None, max_score: float) -> dict[str, Any]:
        if subject not in catalog_cache:
            _has, nodes, _names, _aliases = _resolve_school_knowledge_meta(db, subject, set())
            catalog_cache[subject] = nodes
        return auto_associate_school_items(
            subject=subject,
            knowledge_catalog=catalog_cache[subject],
            items=[{"question_label": label, "question_type": qtype, "max_points": max_score}],
            use_ai=False,
        )[0]

    for question in report.questions or []:
        subject = str(question.get("subject") or "")
        exam_id = links.get(subject)
        if not exam_id:
            if subject not in unmapped_subjects:
                unmapped_subjects.append(subject)
            skipped += 1
            continue
        label = str(question.get("number") or "").strip()[:160]
        if not label:
            skipped += 1
            continue
        if exam_id not in exam_subject_cache:
            target_exam_row = db.get(m.SchoolExam, exam_id)
            exam_subject_cache[exam_id] = str(target_exam_row.subject) if target_exam_row is not None else ""
        if exam_subject_cache[exam_id] == "all":
            subj_prefix = f"{SUBJECT_CN.get(subject, subject)}·"
            if not label.startswith(subj_prefix):
                label = f"{subj_prefix}{label}"[:160]
        max_score = question.get("max_score")
        score = question.get("score")
        score_rate = question.get("score_rate")
        if max_score is not None and float(max_score) > 0 and score is not None and float(score) > float(max_score):
            if score_rate is not None and 0 <= float(score_rate) <= 100:
                score = round(float(max_score) * (float(score_rate) / 100.0), 2)
            elif float(score) / 10.0 <= float(max_score):
                score = round(float(score) / 10.0, 2)
            else:
                score = float(max_score)
        qtype = str(question.get("question_type") or "").strip() or None
        exists = db.execute(
            select(m.SchoolExamItem).where(
                m.SchoolExamItem.school_exam_id == exam_id,
                m.SchoolExamItem.question_label == label,
            )
        ).scalars().first()
        if exists is not None:
            if (
                update_unconfirmed_drafts
                and not exists.confirmed_by_user
                and exists.scoring_origin == "ocr_draft"
                and max_score is not None
                and score is not None
            ):
                new_earned = float(score)
                new_max = float(max_score)
                score_changed = new_earned <= new_max and (
                    abs(float(exists.earned_points) - new_earned) > 0.01
                    or abs(float(exists.max_points) - new_max) > 0.01
                )
                needs_assoc = (
                    not exists.knowledge_id
                    or exists.knowledge_id == "unmapped"
                    or not isinstance(exists.draft_knowledge_candidates, list)
                    or len(exists.draft_knowledge_candidates) < 3
                )
                if score_changed or needs_assoc:
                    if score_changed:
                        exists.earned_points = new_earned
                        exists.max_points = new_max
                        exists.draft_confidence = str(question.get("confidence") or exists.draft_confidence or "medium")
                        exists.draft_reason = f"分析报告册第{question.get('page')}页；题型={qtype or '未知'}"
                    if needs_assoc:
                        assoc = _assoc_for(subject, normalize_question_label(label), qtype, new_max)
                        if not exists.knowledge_id or exists.knowledge_id == "unmapped":
                            exists.knowledge_id = assoc["knowledge_id"]
                            exists.draft_confidence = assoc["draft_confidence"]
                            if assoc.get("basis_note") and assoc["basis_note"] not in (exists.draft_reason or ""):
                                exists.draft_reason = f"分析报告册第{question.get('page')}页；题型={qtype or '未知'}；{assoc['basis_note']}"
                        if not isinstance(exists.draft_knowledge_candidates, list) or len(exists.draft_knowledge_candidates) < 3:
                            exists.draft_knowledge_candidates = assoc["draft_knowledge_candidates"]
                    updated += 1
                    continue
            skipped += 1
            continue
        if max_score is None:
            skipped += 1
            continue
        max_val = float(max_score)
        assoc = _assoc_for(subject, normalize_question_label(label), qtype, max_val)
        base_reason = f"分析报告册第{question.get('page')}页；题型={qtype or '未知'}"
        if assoc.get("basis_note"):
            base_reason = f"{base_reason}；{assoc['basis_note']}"
        db.add(
            m.SchoolExamItem(
                school_exam_id=exam_id,
                question_label=label,
                knowledge_id=assoc["knowledge_id"],
                earned_points=float(score or 0),
                max_points=max_val,
                scoring_origin="ocr_draft",
                confirmed_by_user=False,
                draft_confidence=assoc["draft_confidence"] or str(question.get("confidence") or "type_inferred"),
                draft_reason=base_reason[:500],
                draft_knowledge_candidates=assoc["draft_knowledge_candidates"],
            )
        )
        created += 1
    db.commit()
    return {"created": created, "updated": updated, "skipped": skipped, "unmapped_subjects": unmapped_subjects}


def ai_map_report_items(db: Session, *, report: m.SchoolExamReport) -> dict[str, Any]:
    """用 DeepSeek 文本模型把题干映射到已发布知识点；只发题干+编码清单，只写候选。"""
    from .school_paper_parser import (
        VisionParserConfigError,
        VisionParserUnavailableError,
        _post_deepseek_json,
        load_vision_config,
        parse_paper_skeleton_from_text,
    )
    from .main import _resolve_school_knowledge_meta
    import json as _json
    import re as _re

    try:
        cfg = load_vision_config(require_key=True)
    except VisionParserConfigError as exc:
        raise HTTPException(503, detail="DEEPSEEK_NOT_CONFIGURED") from exc
    if cfg is None:
        raise HTTPException(503, detail="DEEPSEEK_NOT_CONFIGURED")
    links = {str(link.get("subject")): str(link.get("exam_id")) for link in (report.linked_exam_ids or [])}
    mapped = 0
    failures: list[str] = []
    for subject, exam_id in links.items():
        has_taxonomy, nodes, _names, _aliases = _resolve_school_knowledge_meta(db, subject, set())
        if not has_taxonomy or not nodes:
            continue
        attachments = db.execute(
            select(m.SchoolPaperAttachment).where(
                m.SchoolPaperAttachment.school_exam_id == exam_id,
                m.SchoolPaperAttachment.owner_id == report.learner_id,
            )
        ).scalars().all()
        original = next((a for a in attachments if "答题卡" not in a.filename), None)
        if original is None:
            continue
        try:
            data = files.attachment_file_path(original).read_bytes()
            text, _version = files.parse_text(data, original.media_type)
        except Exception:
            failures.append(subject)
            continue
        skeleton = parse_paper_skeleton_from_text(text, subject, nodes)
        by_number = {}
        for item in skeleton:
            match = _re.search(r"(\d+)", str(item.get("question_label") or ""))
            if match and item.get("stem"):
                by_number[match.group(1)] = item
        rows = db.execute(select(m.SchoolExamItem).where(m.SchoolExamItem.school_exam_id == exam_id)).scalars().all()
        pending = []
        for row in rows:
            if row.confirmed_by_user or row.knowledge_id != "unmapped":
                continue
            match = _re.search(r"(\d+)", row.question_label)
            stem = by_number.get(match.group(1), {}).get("stem") if match else None
            if stem:
                pending.append({"question": row.question_label, "stem": stem})
        if not pending:
            continue
        catalog = "\n".join(f"- {n['code']} : {n.get('name') or n['code']}" for n in nodes[:120])
        prompt = (
            "你是校考知识点标注器。只能从下面知识点编码中选择；无法确定填 null。"
            "不得编造编码。只返回 JSON：{\"mappings\":[{\"question\":\"题号\",\"knowledge_id\":\"编码或null\"}]}。\n"
            f"知识点编码：\n{catalog}\n\n题目：\n" + _json.dumps(pending, ensure_ascii=False)
        )
        try:
            result = _post_deepseek_json(
                cfg,
                model=cfg.text_model,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=2048,
            )
        except VisionParserUnavailableError:
            failures.append(subject)
            continue
        mappings = result.get("mappings") if isinstance(result, dict) else None
        if not isinstance(mappings, list):
            failures.append(subject)
            continue
        from .school_paper_parser import ensure_three_candidates
        valid = {str(n["code"]): str(n.get("name") or n["code"]) for n in nodes if n.get("code")}
        for entry in mappings:
            if not isinstance(entry, dict):
                continue
            code = str(entry.get("knowledge_id") or "").strip()
            question = str(entry.get("question") or "").strip()
            if code not in valid or not question:
                continue
            row = next((item for item in rows if item.question_label == question and not item.confirmed_by_user), None)
            if row is None:
                continue
            row.knowledge_id = code
            row.draft_confidence = "ai_matched"
            row.draft_knowledge_candidates = ensure_three_candidates(
                [{"knowledge_id": code, "title": valid[code], "reason": "DeepSeek 基于题干语义与知识点库匹配"}],
                subject=subject,
                knowledge_catalog=nodes,
                question_label=row.question_label,
                max_points=row.max_points,
            )
            row.draft_reason = (row.draft_reason or "") + "；知识点由 DeepSeek 文本匹配，待人工确认"
            mapped += 1
    db.commit()
    return {"mapped": mapped, "failed_subjects": failures}
