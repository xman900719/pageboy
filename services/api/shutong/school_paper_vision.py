"""学校试卷与失分题 DeepSeek 多模态/文本抽取与外部题项增强。"""

from __future__ import annotations

import base64
from io import BytesIO
import json
import logging
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from typing import Any

import httpx
from PIL import Image

from . import private_files as files
from .guidance import SCHOOL_ERROR_CATEGORIES
from .school_paper_knowledge import (
    _CORE_SUBJECTS,
    _SUBJECT_CN,
    canonicalize_question_label,
    ensure_three_candidates,
    match_knowledge_candidates,
    normalize_question_label,
)
from . import school_paper_llm as llm
from .school_paper_llm import VisionParserConfig, VisionParserUnavailableError, load_vision_config
from . import school_paper_ocr as ocr
from .school_paper_ocr import crop_normalized_region

logger = logging.getLogger(__name__)

MAX_VISION_PAGES_PER_ATTACHMENT = 10

_VALID_CONFIDENCE = {
    "high",
    "medium",
    "low",
    "skeleton_only",
    "external_sync",
    "auto_matched",
    "ai_matched",
    "type_inferred",
}
_CONFIDENCE_TO_SOURCE_LABEL = {
    "high": "高置信识别草稿",
    "medium": "中等置信草稿",
    "low": "低置信待人工核对",
    "skeleton_only": "仅原卷题号与分值骨架",
    "external_sync": "外部平台抓取待核对",
    "auto_matched": "关键词自动关联",
    "ai_matched": "AI 语义智能关联",
    "type_inferred": "题型考纲先验关联",
}


def _encode_vision_frame(
    im: Image.Image,
    *,
    mask_header: bool,
    compress_jpeg: bool,
    max_edge: int,
    jpeg_quality: int,
) -> str:
    """对单页图像执行可选脱敏、等比缩放并编码为可安全外发的 Data URL。"""
    rgb = im.convert("RGB")
    if mask_header:
        raise VisionParserUnavailableError("WHOLE_ANSWER_SHEET_EXTERNAL_VISION_BLOCKED")

    if compress_jpeg:
        w, h = rgb.size
        longest = max(w, h)
        if max_edge > 0 and longest > max_edge:
            scale = max_edge / float(longest)
            rgb = rgb.resize((max(1, int(round(w * scale))), max(1, int(round(h * scale)))), Image.Resampling.LANCZOS)
        out = BytesIO()
        rgb.save(out, format="JPEG", quality=jpeg_quality, optimize=True)
        return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode("ascii")

    out = BytesIO()
    rgb.save(out, format="PNG")
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode("ascii")


def _external_vision_paper_allowed(att: dict[str, Any]) -> bool:
    if att.get("category") != "exam_paper":
        return False
    name = str(att.get("filename") or "").casefold()
    path = str(att.get("relative_path") or "").replace("\\", "/").casefold()
    private_markers = ("答题卡", "答题纸", "作答", "报告", "成绩单", "answer", "sheet", "report", "scorecard", "card")
    return bool(name) and not any(marker in name for marker in private_markers) and not any(
        marker in path for marker in ("answer-sheet/", "answer_sheet/", "answer-card/", "report/", "reports/")
    )


def render_masked_pages_for_vision(
    attachments: list[dict[str, Any]],
    *,
    mask_student_header: bool = True,
    max_pages_per_file: int = MAX_VISION_PAGES_PER_ATTACHMENT,
    compress_jpeg: bool = False,
    max_edge: int = 1600,
    jpeg_quality: int = 85,
) -> list[dict[str, Any]]:
    rendered: list[dict[str, Any]] = []
    for att in attachments:
        if not _external_vision_paper_allowed(att):
            continue
        att_id = str(att["id"])
        filename = str(att["filename"])
        media_type = str(att["media_type"])
        data = bytes(att["data"])
        if ocr._looks_like_answer_sheet(filename, data):
            continue

        def append_frame(im, page):
            rendered.append({
                "attachment_id": att_id, "filename": filename, "page": page,
                "masked_header": False,
                "data_url": _encode_vision_frame(im, mask_header=False,
                    compress_jpeg=compress_jpeg, max_edge=max_edge, jpeg_quality=jpeg_quality),
            })

        if media_type in ("image/png", "image/jpeg"):
            with TemporaryDirectory(prefix="pageboy-vis-check-") as td:
                with Image.open(BytesIO(data)) as im:
                    local_page = Path(td) / "page.png"
                    im.convert("RGB").save(local_page, format="PNG")
                    if not ocr._looks_like_answer_sheet(filename, data, first_page_path=local_page):
                        append_frame(im, 1)
            continue
        if media_type != "application/pdf":
            continue
        with TemporaryDirectory(prefix="pageboy-vis-") as td:
            root = Path(td)
            pdf_path = root / "doc.pdf"
            pdf_path.write_bytes(data)
            files.run_tool(
                ["pdftoppm", "-r", str(files.PDF_RENDER_DPI), "-png", "-l",
                 str(max(1, min(files.MAX_PAGES, max_pages_per_file))), str(pdf_path), str(root / "page")],
                timeout=files.PDF_RENDER_TIMEOUT,
            )
            page_files = sorted(root.glob("page-*.png"), key=lambda p: int(p.stem.rsplit("-", 1)[1]))
            if not page_files:
                continue
            if any(ocr._looks_like_answer_sheet(filename, data, first_page_path=p) for p in page_files):
                continue
            for page_idx, page_file in enumerate(page_files, 1):
                with Image.open(page_file) as im:
                    append_frame(im, page_idx)
    return rendered


def _normalize_ai_draft_items(
    raw_items: Any,
    *,
    subject: str,
    knowledge_catalog: list[dict[str, Any]],
    default_attachment_id: str | None = None,
    default_confidence: str = "medium",
) -> list[dict[str, Any]]:
    """对模型返回的小题草稿执行严格白名单、分值钳位与未确认门禁归一化。"""
    if not isinstance(raw_items, list):
        return []
    valid_codes = {str(n["code"]): str(n.get("name") or n["code"]) for n in knowledge_catalog if n.get("code")}
    normalized: list[dict[str, Any]] = []
    seen_labels: set[str] = set()

    for entry in raw_items:
        if not isinstance(entry, dict):
            continue
        label = normalize_question_label(str(entry.get("question_label") or entry.get("label") or ""))
        if not label or label == "未命名题" or label in seen_labels:
            continue
        seen_labels.add(label)

        try:
            max_pts = float(entry.get("max_points") or 0)
        except (TypeError, ValueError):
            max_pts = 0.0
        if not (0 < max_pts <= 100):
            max_pts = 2.0
        max_pts = round(max_pts, 2)

        raw_earned = entry.get("draft_earned_points", entry.get("earned_points"))
        try:
            earned_pts = float(raw_earned) if raw_earned is not None else 0.0
        except (TypeError, ValueError):
            earned_pts = 0.0
        earned_pts = round(max(0.0, min(max_pts, earned_pts)), 2)

        raw_kid = str(entry.get("knowledge_id") or "").strip()
        stem_hint = str(entry.get("stem_summary") or entry.get("reason") or entry.get("error_note") or label)
        fallback_candidates = match_knowledge_candidates(
            stem_hint,
            subject,
            knowledge_catalog,
            limit=3,
            question_label=label,
            max_points=max_pts,
        )

        if subject not in _CORE_SUBJECTS:
            final_kid = raw_kid if raw_kid and raw_kid != "unmapped" and len(raw_kid) <= 100 else "ethics.general"
            primary_cands = [{"knowledge_id": final_kid, "title": "道法综合主题" if final_kid == "ethics.general" else final_kid, "reason": "非核心刷题学科复盘主题"}]
            candidates = ensure_three_candidates(
                primary_cands,
                subject=subject,
                knowledge_catalog=knowledge_catalog,
                question_label=label,
                max_points=max_pts,
            )
            final_kid = candidates[0]["knowledge_id"] if candidates else final_kid
        elif raw_kid in valid_codes:
            final_kid = raw_kid
            candidates = ensure_three_candidates(
                [{"knowledge_id": raw_kid, "title": valid_codes[raw_kid], "reason": "模型直接匹配课标编码"}],
                subject=subject,
                knowledge_catalog=knowledge_catalog,
                question_label=label,
                max_points=max_pts,
                fallback_candidates=fallback_candidates,
            )
        else:
            candidates = ensure_three_candidates(
                fallback_candidates,
                subject=subject,
                knowledge_catalog=knowledge_catalog,
                question_label=label,
                max_points=max_pts,
            )
            final_kid = candidates[0]["knowledge_id"] if candidates else (next(iter(valid_codes), "unmapped"))

        conf = str(entry.get("confidence") or entry.get("draft_confidence") or default_confidence).strip().lower()
        if conf not in _VALID_CONFIDENCE:
            conf = default_confidence

        raw_cat = entry.get("error_category")
        err_cat = raw_cat if (earned_pts < max_pts and raw_cat in SCHOOL_ERROR_CATEGORIES) else None
        raw_note = entry.get("error_note")
        err_note = str(raw_note).strip()[:500] or None if (earned_pts < max_pts and raw_note) else None
        reason = str(entry.get("reason") or entry.get("draft_reason") or _CONFIDENCE_TO_SOURCE_LABEL.get(conf, "待核对草稿")).strip()[:500]

        normalized.append(
            {
                "question_label": label,
                "knowledge_id": final_kid,
                "earned_points": earned_pts,
                "max_points": max_pts,
                "scoring_origin": "ocr_draft",
                "confirmed_by_user": False,
                "error_category": err_cat,
                "error_note": err_note,
                "draft_source_attachment_id": default_attachment_id,
                "draft_confidence": conf,
                "draft_reason": reason,
                "draft_knowledge_candidates": candidates,
            }
        )
    return normalized


def parse_items_with_deepseek_vision(
    *,
    subject: str,
    knowledge_catalog: list[dict[str, Any]],
    attachments: list[dict[str, Any]],
    mask_student_header: bool = True,
    cfg: VisionParserConfig | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """使用 DeepSeek 多模态视觉模型（deepseek-flash）联合解析原卷与答题卡为 ocr_draft 草稿。"""
    resolved_cfg = cfg or load_vision_config(require_key=True)
    assert resolved_cfg is not None

    frames = render_masked_pages_for_vision(attachments, mask_student_header=mask_student_header)
    if not frames:
        raise VisionParserUnavailableError("NO_EXTERNAL_VISION_ELIGIBLE_PAPER")

    subject_cn = _SUBJECT_CN.get(subject, subject)
    if subject in _CORE_SUBJECTS and knowledge_catalog:
        catalog_lines = "\n".join(f"- {n['code']} : {n.get('name', n['code'])}" for n in knowledge_catalog[:120])
        kid_rule = f"knowledge_id 必须严格从以下已发布{subject_cn}课标编码中择一填写：\n{catalog_lines}"
    else:
        kid_rule = "当前科目未启用标准刷题知识点编码，请将 knowledge_id 填为 'ethics.general' 或简洁中文主题词。"

    prompt_text = (
        f"你是严谨的初中教研辅助助手。请逐页查看上传的【{subject_cn}】学校考试原卷与（或）学生答题卡图像，"
        "抽取出每一道独立小题的结构化草稿 JSON，供家长在界面中核对实得分与错因。\n"
        "【硬性纪律】\n"
        "1. 仅输出严格 JSON 对象，格式为 {\"items\": [...]}，每项包含：\n"
        "   - question_label: 字符串，格式如 \"第1题\"、\"第18题\"\n"
        "   - max_points: 数字，该题满分（如 2、4、6、8），依据卷面大题/小题配分推断\n"
        "   - draft_earned_points: 数字（范围 0 到 max_points）。**如果图上能看清老师批改扣分（如 -1/-2）或对错钩叉且能算出得分，请填写推算得分并将 confidence 设为 high/medium；如果图上完全看不到批改分数或无法确定主观作答得分，严禁胡编高分，请填 0 并将 confidence 设为 'low'，同时在 reason 中诚实写明“纸面无明确评分标记，请家长人工填分”。**\n"
        "   - knowledge_id: 最匹配的考点编码\n"
        "   - error_category: 仅当 draft_earned_points < max_points 时从 [\"concept\", \"calculation\", \"reading\", \"method\", \"norm\", \"other\"] 中猜测最可能一项，否则填 null\n"
        "   - error_note: 仅当发现明确错点线索时给简短复盘草稿（50 字内），否则 null\n"
        "   - confidence: \"high\" | \"medium\" | \"low\"\n"
        "   - reason: 简述判断依据（例如“原卷二大题每题2分；答题卡涂选B；纸面左缘标-1”）\n"
        f"2. {kid_rule}\n"
        "3. 严禁虚构不存在的题号或预测总分。\n"
    )

    default_att_id = str(frames[0]["attachment_id"])
    batch_size = 4

    def _run_batch(batch_frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
        content_parts: list[dict[str, Any]] = [{"type": "text", "text": prompt_text}]
        for frame in batch_frames:
            content_parts.append(
                {
                    "type": "text",
                    "text": f"[附件 {frame['filename']} 第 {frame['page']} 页{'（顶部已脱敏）' if frame['masked_header'] else ''}]",
                }
            )
            content_parts.append(
                {
                    "type": "image_url",
                    "image_url": {"url": frame["data_url"], "detail": "high"},
                }
            )
        try:
            parsed_json = llm._post_deepseek_json(
                resolved_cfg,
                model=resolved_cfg.vision_model,
                messages=[
                    {
                        "role": "system",
                        "content": "你只输出符合要求的严格 JSON 对象，不要做长思考或推理过程，直接输出结果，绝不附带 Markdown 代码块或多余文字。",
                    },
                    {"role": "user", "content": content_parts},
                ],
                max_tokens=16384,
            )
        except VisionParserUnavailableError as exc:
            if str(exc) == "VISION_PARSER_TRUNCATED" and len(batch_frames) > 1:
                split_items: list[dict[str, Any]] = []
                for single_frame in batch_frames:
                    split_items.extend(_run_batch([single_frame]))
                return split_items
            raise
        batch_att_id = str(batch_frames[0].get("attachment_id") or default_att_id or "") or None
        return _normalize_ai_draft_items(
            parsed_json.get("items"),
            subject=subject,
            knowledge_catalog=knowledge_catalog,
            default_attachment_id=batch_att_id,
            default_confidence="medium",
        )

    items: list[dict[str, Any]] = []
    seen_labels: set[str] = set()
    for start in range(0, len(frames), batch_size):
        batch_frames = frames[start : start + batch_size]
        for row in _run_batch(batch_frames):
            lbl = str(row.get("question_label") or "")
            if lbl and lbl in seen_labels:
                continue
            if lbl:
                seen_labels.add(lbl)
            items.append(row)

    meta = {
        "pages_sent": len(frames),
        "masked_pages": sum(1 for f in frames if f["masked_header"]),
        "model": resolved_cfg.vision_model,
    }
    return items, meta


_STEM_ANSWER_LEAK_RE = re.compile(r"(?:参考答案|正确答案|【答案】|【解析】|解题步骤\s*[：:])")


def extract_lost_item_stems_with_deepseek(
    *,
    subject: str,
    attachments: list[dict[str, Any]],
    lost_labels: list[str],
    cfg: VisionParserConfig,
    strict_reflection: bool = False,
) -> dict[str, dict[str, str | None]]:
    """按需抽取指定失分题号的题干与学生作答（JPEG 适度压缩脱敏外发、只转写不解题）。"""
    if not lost_labels or not attachments:
        return {}
    if strict_reflection and (len(attachments) != 1 or not _external_vision_paper_allowed(attachments[0])):
        raise VisionParserUnavailableError("NO_EXTERNAL_VISION_ELIGIBLE_PAPER")
    frames = render_masked_pages_for_vision(
        attachments,
        mask_student_header=True,
        compress_jpeg=True,
        max_edge=1600,
        jpeg_quality=85,
    )
    if not frames:
        raise VisionParserUnavailableError("NO_EXTERNAL_VISION_ELIGIBLE_PAPER")

    subject_cn = _SUBJECT_CN.get(subject, subject)
    formatted_labels = [
        f"{lbl}（第{lbl}题）" if str(lbl).strip().isdigit() else str(lbl)
        for lbl in lost_labels
    ]
    labels_text = "、".join(formatted_labels)
    prompt_text = (
        f"你是严谨的初中【{subject_cn}】教研辅助助手。请查看上传的学校考试原卷与（或）学生答题卡图像，"
        f"仅转写以下指定失分题号的题干与学生作答：{labels_text}。\n"
        "【硬性纪律】\n"
        "1. 只输出严格 JSON 对象，格式为 {\"stems\": [{\"question_label\": \"...\", \"question_kind\": \"objective|subjective|unknown\", \"stem\": \"...\", \"options\": [\"A. ...\"], \"shared_material_group\": \"M1或null\", \"shared_material_text\": \"共用材料原文或null\", \"student_answer\": \"...或null\", \"confidence\": \"high|medium|low\", \"page_index\": 1, \"question_bbox\": [x0,y0,x1,y1], \"figure_bbox\": [x0,y0,x1,y1], \"handwriting_bbox\": [x0,y0,x1,y1]}]}。\n"
        "2. question_label 请保留原始题号（如 \"8\" 或 \"第8题\"）；找不到的题号不要编造，直接省略。\n"
        "3. stem：逐字转写原题题干（750字以内），数学/物理公式使用 $...$ 或 $$...$$ LaTeX 写法（JSON 字符串内所有 LaTeX 反斜杠必须双写，例如 \\\\frac、\\\\sqrt、\\\\triangle、\\\\angle）；若题干含几何图/电路图/图表，在对应位置写 [图：简述关键已知条件] 并尽可能给出 figure_bbox（0..1000 归一化坐标）；语文/英语共用阅读材料请填 shared_material_group 与 shared_material_text。\n"
        "4. student_answer：若能在答题卡或卷面上看清学生针对该题号的作答笔迹（含划掉重写的痕迹），请客观转写（350字以内）并尽量给出 handwriting_bbox（0..1000）；若未上传答题卡、未作答或字迹看不清，填 null。\n"
        "5. 严禁解答题目、推算正确答案、给出解题思路或评价对错；不要输出“参考答案”“解析”字样，也不要用 Markdown 代码块包裹 JSON。\n"
    )

    if strict_reflection:
        prompt_text += ("\n【本次仅有已匹配的空白原卷】不得生成学生作答；完整转写原题、选项及共同阅读材料。"
                        "题号必须与指定题号严格相同，子题不能合并。每题必须给出实际原卷页号及完整 question_bbox，"
                        "找不到完整题目或跨页内容无法定位时省略，不能用第一页代替。"
                        "图像是核对依据；不要编造缺失内容。")
    content_parts: list[dict[str, Any]] = [{"type": "text", "text": prompt_text}]
    for frame in frames:
        content_parts.append(
            {
                "type": "text",
                "text": f"[附件 {frame['filename']} 第 {frame['page']} 页{'（顶部已脱敏）' if frame['masked_header'] else ''}]",
            }
        )
        content_parts.append(
            {
                "type": "image_url",
                "image_url": {"url": frame["data_url"], "detail": "high"},
            }
        )

    read_timeout = max(cfg.timeout_seconds, 90.0)
    parsed_json = llm._post_deepseek_json(
        cfg,
        model=cfg.vision_model,
        messages=[
            {
                "role": "system",
                "content": "你只输出符合要求的严格 JSON 对象，只客观转写题干与作答，不要做解题推理或长思考，直接输出结果。",
            },
            {"role": "user", "content": content_parts},
        ],
        max_tokens=8192,
        timeout_override=httpx.Timeout(connect=15.0, read=read_timeout, write=30.0, pool=15.0),
    )

    raw_stems = parsed_json.get("stems")
    if not isinstance(raw_stems, list):
        return {}

    allowed_exact = {lbl: lbl for lbl in lost_labels}
    allowed_norm = {normalize_question_label(lbl): lbl for lbl in lost_labels}
    allowed_num: dict[str, str] = {}
    for lbl in lost_labels:
        m_num = re.search(r"(\d+)", str(lbl))
        if m_num and m_num.group(1) not in allowed_num:
            allowed_num[m_num.group(1)] = lbl

    strict_allowed = {}
    strict_counts = {}
    if strict_reflection:
        for lbl in lost_labels:
            key = canonicalize_question_label(lbl)
            if key in strict_allowed:
                raise ValueError("ambiguous requested question labels")
            strict_allowed[key] = lbl
        for row in raw_stems:
            if isinstance(row, dict):
                key = canonicalize_question_label(row.get("question_label") or row.get("label") or "")
                strict_counts[key] = strict_counts.get(key, 0) + 1

    result: dict[str, dict[str, str | None]] = {}
    for entry in raw_stems:
        if not isinstance(entry, dict):
            continue
        if not isinstance(entry, dict):
            continue
        raw_lbl = str(entry.get("question_label") or entry.get("label") or "").strip()
        if not raw_lbl:
            continue
        norm_lbl = normalize_question_label(raw_lbl)
        if strict_reflection:
            canon = canonicalize_question_label(raw_lbl)
            target_lbl = strict_allowed.get(canon) if strict_counts.get(canon) == 1 else None
        else:
            target_lbl = allowed_exact.get(raw_lbl) or allowed_norm.get(norm_lbl)
            if target_lbl is None:
                m_num = re.search(r"(\d+)", raw_lbl)
                if m_num:
                    target_lbl = allowed_num.get(m_num.group(1))
        if target_lbl is None or target_lbl in result:
            continue

        stem = str(entry.get("stem") or "").strip()
        if _STEM_ANSWER_LEAK_RE.search(stem) or (not stem and not strict_reflection):
            continue
        raw_ans = None if strict_reflection else entry.get("student_answer")
        ans = str(raw_ans).strip()[:400] if raw_ans is not None else None
        if ans == "":
            ans = None
        conf = str(entry.get("confidence") or ("low" if strict_reflection else "high")).strip().lower()
        if conf not in ("high", "medium", "low"):
            conf = "medium"
        q_kind = str(entry.get("question_kind") or "").strip().lower()
        if q_kind not in ("objective", "subjective", "unknown"):
            q_kind = "unknown"
        options = [str(o).strip() for o in (entry.get("options") or []) if str(o).strip()]
        sm_group = str(entry.get("shared_material_group") or "").strip() or None
        sm_text = str(entry.get("shared_material_text") or "").strip() or None
        derived_crops: list[dict[str, Any]] = []
        if strict_reflection:
            page = entry.get("page_index")
            if type(page) is not int or not 1 <= page <= len(frames):
                continue
            p_idx = page - 1
            frame_obj = frames[p_idx]
        else:
            p_idx = int(entry.get("page_index") or 1) - 1
            frame_obj = frames[p_idx] if 0 <= p_idx < len(frames) else frames[0]
        frame_bytes = b""
        du = str(frame_obj.get("data_url") or "")
        if "," in du:
            try:
                frame_bytes = base64.b64decode(du.split(",", 1)[1])
            except Exception:
                frame_bytes = b""

        def _try_crop(bbox_key: str, asset_kind: str) -> None:
            bbox = entry.get(bbox_key)
            if frame_bytes and isinstance(bbox, list) and len(bbox) == 4:
                if strict_reflection:
                    if any(type(v) not in (int, float) or not 0 <= v <= 1000 for v in bbox):
                        return
                    x0, y0, x1, y1 = bbox
                    if x1 <= x0 or y1 <= y0 or max(bbox) <= 1 or (x1-x0)*(y1-y0) >= 900000:
                        return
                try:
                    png_crop = crop_normalized_region(frame_bytes, bbox)
                    derived_crops.append(
                        {
                            "asset_kind": asset_kind,
                            "png_bytes": png_crop,
                            "bbox_json": {"bbox_norm": bbox, "page": frame_obj.get("page")},
                            "source_attachment_id": frame_obj.get("attachment_id"),
                        }
                    )
                except Exception:
                    pass

        _try_crop("figure_bbox", "stem_figure")
        if conf == "low" or strict_reflection:
            _try_crop("question_bbox", "stem_fallback_crop")
        if strict_reflection:
            if not any(c["asset_kind"] == "stem_fallback_crop" for c in derived_crops):
                continue
            if not stem:
                stem = "原题见图"
                conf = "low"
        else:
            _try_crop("handwriting_bbox", "handwriting_crop")

        result[target_lbl] = {
            "stem_text": stem[:16000] if strict_reflection else stem[:800],
            "student_answer_text": ans,
            "question_kind": q_kind,
            "structured_content": {
                "options": options,
                "shared_material_group": sm_group,
                "shared_material_text": sm_text,
                "render_mode": "image_fallback" if conf == "low" else "structured",
                "extraction_confidence": conf,
            },
            "derived_crops": derived_crops,
        }
    return result


def enrich_external_items_with_deepseek(
    *,
    subject: str,
    knowledge_catalog: list[dict[str, Any]],
    external_items: list[dict[str, Any]],
    use_ai: bool = True,
) -> tuple[list[dict[str, Any]], str]:
    """为外部平台（如 k12100.com）抓取的逐题得分与错题信息补全课标考点与错因草稿。

    即使未配置 DeepSeek API Key，也会优雅回退至本地关键词匹配，不阻断客观成绩导入。
    """
    if not external_items:
        return [], "none"

    cfg = load_vision_config(require_key=False) if use_ai else None
    subject_cn = _SUBJECT_CN.get(subject, subject)

    if cfg is not None:
        try:
            catalog_lines = (
                "\n".join(f"- {n['code']} : {n.get('name', n['code'])}" for n in knowledge_catalog[:120])
                if (subject in _CORE_SUBJECTS and knowledge_catalog)
                else "- ethics.general : 道法综合主题"
            )
            sanitized_rows = [
                {
                    "question_label": normalize_question_label(str(row.get("question_label") or "")),
                    "earned_points": float(row.get("earned_points") or 0.0),
                    "max_points": float(row.get("max_points") or 2.0),
                    "stem_text": str(row.get("stem_text") or "")[:400],
                    "wrong_reason": str(row.get("wrong_reason") or "")[:200],
                }
                for row in external_items
            ]

            batch_size = 18
            ai_by_label: dict[str, dict[str, Any]] = {}
            for start in range(0, len(sanitized_rows), batch_size):
                batch_rows = sanitized_rows[start : start + batch_size]
                prompt = (
                    f"请为以下来自校考成绩平台的【{subject_cn}】逐题记录匹配课标考点与错因建议。\n"
                    "必须输出严格 JSON 对象 {\"items\": [...]}，保留每题原 question_label 与分数，"
                    "补充 knowledge_id（必须选自下方列表）、error_category（仅当 earned_points < max_points 时选 "
                    "[\"concept\", \"calculation\", \"reading\", \"method\", \"norm\", \"other\"] 之一，否则 null）、"
                    "error_note（失分复盘建议 60 字内，满分题填 null）与 reason（匹配理由）。\n"
                    f"合法考点列表：\n{catalog_lines}\n\n待对齐明细：\n{json.dumps(batch_rows, ensure_ascii=False)}"
                )
                data = llm._post_deepseek_json(
                    cfg,
                    model=cfg.text_model,
                    messages=[
                        {"role": "system", "content": "你是初中教学知识点标注助手，只输出严格 JSON 对象。"},
                        {"role": "user", "content": prompt},
                    ],
                    max_tokens=4096,
                )
                for row in data.get("items") or []:
                    if not isinstance(row, dict):
                        continue
                    ai_lbl = normalize_question_label(str(row.get("question_label") or ""))
                    if ai_lbl:
                        ai_by_label[ai_lbl] = row
            merged: list[dict[str, Any]] = []
            for row in sanitized_rows:
                lbl = row["question_label"]
                ai_row = ai_by_label.get(lbl, {})
                merged.append(
                    {
                        "question_label": lbl,
                        "earned_points": row["earned_points"],
                        "max_points": row["max_points"],
                        "knowledge_id": ai_row.get("knowledge_id"),
                        "error_category": ai_row.get("error_category"),
                        "error_note": ai_row.get("error_note") or (row["wrong_reason"] or None),
                        "confidence": "external_sync",
                        "reason": str(ai_row.get("reason") or "来源平台真实分值 + DeepSeek 考点与错因匹配（待核对）"),
                        "stem_summary": f"{row['stem_text']} {row['wrong_reason']}".strip(),
                    }
                )
            return (
                _normalize_ai_draft_items(
                    merged,
                    subject=subject,
                    knowledge_catalog=knowledge_catalog,
                    default_confidence="external_sync",
                ),
                f"external_plus_{cfg.text_model}",
            )
        except VisionParserUnavailableError:
            pass


    fallback_rows = []
    for row in external_items:
        lbl = normalize_question_label(str(row.get("question_label") or ""))
        earned = float(row.get("earned_points") or 0.0)
        max_pts = float(row.get("max_points") or 2.0)
        hint_txt = f"{row.get('stem_text') or ''} {row.get('wrong_reason') or ''}".strip()
        fallback_rows.append(
            {
                "question_label": lbl,
                "earned_points": earned,
                "max_points": max_pts,
                "knowledge_id": row.get("knowledge_id"),
                "error_category": row.get("error_category") if earned < max_pts else None,
                "error_note": (row.get("wrong_reason") or None) if earned < max_pts else None,
                "confidence": "external_sync",
                "reason": "来源平台实得分数 + 本地关键词候选考点（未调用 AI，待人工核对）",
                "stem_summary": hint_txt or lbl,
            }
        )
    return (
        _normalize_ai_draft_items(
            fallback_rows,
            subject=subject,
            knowledge_catalog=knowledge_catalog,
            default_confidence="external_sync",
        ),
        "external_local_rules",
    )
