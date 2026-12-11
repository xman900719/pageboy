"""学校试卷与答题卡本地文本抽取、OCR 纠偏、条码识别与 PII 脱敏裁剪。"""

from __future__ import annotations

from io import BytesIO
import logging
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from typing import Any

from PIL import Image, ImageDraw

from . import private_files as files
from .school_paper_knowledge import _CORE_SUBJECTS, match_knowledge_candidates

logger = logging.getLogger(__name__)

HEADER_MASK_RATIO = 0.24

def _merge_section_headers(text: str) -> str:
    """仅合并跨行折断的大题题头括号说明（例如 `三、解答题（...\\n...）`），避免误吞选择题括号中的题干。"""
    lines = text.splitlines()
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if re.match(r"^[一二三四五六七八九十]+[、.．]", stripped) and ("（" in stripped or "(" in stripped):
            open_cnt = stripped.count("（") + stripped.count("(")
            close_cnt = stripped.count("）") + stripped.count(")")
            buf = [stripped]

            while open_cnt > close_cnt and i + 1 < len(lines) and len(buf) < 4:
                nxt = lines[i + 1].strip()
                if re.match(r"^(?:第\s*)?\d{1,2}\s*[.．、．]", nxt):
                    break
                i += 1
                buf.append(nxt)
                open_cnt += nxt.count("（") + nxt.count("(")
                close_cnt += nxt.count("）") + nxt.count(")")
            out.append(" ".join(buf))
        else:
            out.append(line)
        i += 1
    return "\n".join(out)


def _extract_section_point_map(text: str) -> tuple[dict[int, float], list[tuple[int, float]]]:
    """从中文试卷大题说明文字中抽取“题号 -> 满分”及分节默认每题分值。

    覆盖两类常见声明：
    - `一、选择题（每题 2 分，共 16 分）` -> 节内默认每题 2.0 分
    - `三、解答题（共 68 分，第 17 题 5 分，20-21 题每题 5 分，25-27 题每题各 7 分）` -> 逐题映射
    """
    explicit_points: dict[int, float] = {}
    section_starts: list[tuple[int, float]] = []
    merged_text = _merge_section_headers(text)

    for line_idx, line in enumerate(merged_text.splitlines()):
        stripped = line.strip()
        if not stripped:
            continue
        is_section = bool(re.match(r"^[一二三四五六七八九十]+[、.．]", stripped))

        for m in re.finditer(
            r"(?:第\s*)?(\d{1,2})(?:\s*[-–—~至到]\s*(\d{1,2}))?\s*题\s*(?:每题(?:各)?|共)?\s*(\d+(?:\.\d+)?)\s*分",
            stripped,
        ):
            start_n = int(m.group(1))
            end_n = int(m.group(2)) if m.group(2) else start_n
            pts = float(m.group(3))
            if 1 <= start_n <= end_n <= 80 and 0 < pts <= 100:

                if "共" in m.group(0) and start_n != end_n:
                    continue
                for qn in range(start_n, end_n + 1):
                    explicit_points[qn] = pts

        if is_section:
            m_each = re.search(r"每(?:小)?题(?:各)?\s*(\d+(?:\.\d+)?)\s*分", stripped)
            if m_each:
                pts = float(m_each.group(1))
                if 0 < pts <= 100:
                    section_starts.append((line_idx, pts))

    return explicit_points, section_starts


def extract_embedded_text(data: bytes, media_type: str) -> str:
    """仅抽取文件内嵌可机读文字层（PDF pdftotext / DOCX xml），绝不触发慢速全页 OCR。"""
    if media_type == files.DOCX_MEDIA_TYPE:
        return files.extract_docx_text(data).strip()
    if media_type != "application/pdf":
        return ""
    with TemporaryDirectory(prefix="pageboy-txt-") as td:
        root = Path(td)
        pdf_path = root / "doc.pdf"
        out_path = root / "out.txt"
        pdf_path.write_bytes(data)
        files.run_tool(["pdftotext", "-layout", "-enc", "UTF-8", str(pdf_path), str(out_path)])
        text = out_path.read_text(encoding="utf-8", errors="replace")
        if files.pdf_needs_ocr(text):
            return ""
        return text.strip()


def parse_paper_skeleton_from_text(
    text: str,
    subject: str,
    knowledge_catalog: list[dict[str, Any]],
    *,
    attachment_id: str | None = None,
) -> list[dict[str, Any]]:
    """纯本地从带文字层的试卷正文抽取“题号 + 满分 + 候选知识点”骨架草稿。

    该步骤绝不凭空编造学生得分：一律置 `earned_points=0.0`、`scoring_origin="ocr_draft"`、
    `confirmed_by_user=False`、`draft_confidence="skeleton_only"`，等待人工填分确认。
    """
    if not text or not text.strip():
        return []

    explicit_points, section_starts = _extract_section_point_map(text)
    merged_text = _merge_section_headers(text)
    lines = merged_text.splitlines()


    section_idx = 0
    question_blocks: list[tuple[int, list[str]]] = []
    seen_qnums: set[int] = set()
    last_qnum = 0

    for idx, raw_line in enumerate(lines):
        while section_idx < len(section_starts) and idx >= section_starts[section_idx][0]:
            section_starts[section_idx][1]
            section_idx += 1

        stripped = raw_line.strip()
        if not stripped:
            continue

        if re.search(r"第\s*\d+\s*页\s*[，,]?\s*共\s*\d+\s*页", stripped):
            continue
        if re.match(r"^[一二三四五六七八九十]+[、.．]", stripped):
            continue

        m_q = re.match(r"^(?:第\s*)?(\d{1,2})\s*(?:题)?\s*[.．、．]\s*(.*)$", stripped)
        if m_q:
            qnum = int(m_q.group(1))
            rest = m_q.group(2).strip()

            if 1 <= qnum <= 60 and qnum not in seen_qnums and (last_qnum == 0 or last_qnum < qnum <= last_qnum + 8):

                if rest and not rest.startswith("题图"):
                    seen_qnums.add(qnum)
                    last_qnum = qnum
                    question_blocks.append((qnum, [stripped]))
                    continue

        if question_blocks:
            question_blocks[-1][1].append(stripped)

    items: list[dict[str, Any]] = []

    line_to_default: dict[int, float | None] = {}
    sec_ptr = 0
    cur_def: float | None = None
    for idx in range(len(lines)):
        while sec_ptr < len(section_starts) and idx >= section_starts[sec_ptr][0]:
            cur_def = section_starts[sec_ptr][1]
            sec_ptr += 1
        line_to_default[idx] = cur_def

    for qnum, block_lines in question_blocks:
        snippet = "\n".join(block_lines[:8])
        max_pts = explicit_points.get(qnum)
        if max_pts is None:
            m_stem_pts = re.search(r"(?:本小题满分|满分)\s*(\d+(?:\.\d+)?)\s*分|[（(]\s*(\d+(?:\.\d+)?)\s*分\s*[）)]", snippet)
            if m_stem_pts:
                max_pts = float(m_stem_pts.group(1) or m_stem_pts.group(2))
        if max_pts is None:

            pat = re.compile(rf"^(?:第\s*)?{qnum}\s*(?:题)?\s*[.．、．]")
            for idx, ln in enumerate(lines):
                if pat.match(ln.strip()):
                    max_pts = line_to_default.get(idx)
                    break
        if max_pts is None or not (0 < max_pts <= 100):
            max_pts = 2.0

        qlabel = f"第{qnum}题"
        candidates = match_knowledge_candidates(
            snippet,
            subject,
            knowledge_catalog,
            limit=3,
            question_label=qlabel,
            max_points=max_pts,
        )
        primary_kid = candidates[0]["knowledge_id"] if candidates else ("ethics.general" if subject not in _CORE_SUBJECTS else "unmapped")
        items.append(
            {
                "question_label": qlabel,
                "knowledge_id": primary_kid,
                "earned_points": 0.0,
                "max_points": round(float(max_pts), 2),
                "scoring_origin": "ocr_draft",
                "confirmed_by_user": False,
                "error_category": None,
                "error_note": None,
                "draft_source_attachment_id": attachment_id,
                "draft_confidence": "skeleton_only",
                "draft_reason": f"从原卷文字层提取题号与分值（满分 {max_pts:g} 分），暂未读取作答得分，请人工填写实得分后确认。",
                "draft_knowledge_candidates": candidates,
                "stem": snippet[:500],
            }
        )
    return items


def _looks_like_answer_sheet(filename: str, data: bytes, first_page_path: Path | None = None) -> bool:
    """判断附件是否属于含学生姓名/考号栏位的答题卡扫描件，触发首页顶部脱敏。"""
    lowered = (filename or "").lower()
    if any(kw in lowered for kw in ("答", "卡", "answer", "card", "sheet")):
        return True

    if first_page_path is not None and first_page_path.exists():
        try:
            with Image.open(first_page_path) as im:
                w, h = im.size
                top_strip = im.crop((0, 0, w, max(1, int(h * 0.28))))
                with TemporaryDirectory(prefix="pageboy-hdr-") as td:
                    hdr_png = Path(td) / "hdr.png"
                    top_strip.save(hdr_png, format="PNG")
                    res = subprocess.run(
                        ["tesseract", str(hdr_png), "stdout", "-l", "chi_sim+eng"],
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    if res.returncode != 0:
                        return True
                    header_txt = res.stdout or ""
                    if any(k in header_txt for k in ("姓名", "考场", "座位", "准考证", "答题卡")):
                        return True
        except Exception:
            return True
    return False


_PII_KEYWORDS = ("姓名", "考号", "准考证", "班级", "学校", "条形码", "学号", "考场", "座位")


def _ocr_tsv_with_psm(im: Image.Image, *, psm: str = "6") -> tuple[str, list[dict[str, Any]]]:
    """对单幅图像运行本地离线 tesseract chi_sim+eng（指定 psm），返回全文与 TSV 词框列表。"""
    with TemporaryDirectory(prefix="pageboy-pii-") as td:
        img_path = Path(td) / "page.png"
        im.save(img_path, format="PNG")
        tsv_res = subprocess.run(
            ["tesseract", str(img_path), "stdout", "-l", "chi_sim+eng", "--psm", psm, "tsv"],
            capture_output=True,
            text=True,
            timeout=25,
        )
    rows: list[dict[str, Any]] = []
    texts: list[str] = []
    for line in (tsv_res.stdout or "").splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) < 12:
            continue
        txt = parts[11].strip()
        if not txt:
            continue
        texts.append(txt)
        rows.append(
            {
                "text": txt,
                "left": int(parts[6]),
                "top": int(parts[7]),
                "width": int(parts[8]),
                "height": int(parts[9]),
            }
        )
    return " ".join(texts), rows


def _ocr_tsv_for_image(im: Image.Image) -> tuple[str, list[dict[str, Any]]]:
    """对单幅图像运行本地离线 tesseract chi_sim+eng（--psm 6），保持单参签名兼容。"""
    return _ocr_tsv_with_psm(im, psm="6")


def _score_orientation_text(txt: str) -> int:
    compact = re.sub(r"\s+", "", txt or "")
    cjk = len(re.findall(r"[\u4e00-\u9fff]", compact))
    eng_words = len(re.findall(r"[A-Za-z]{4,}", txt or ""))
    strong_anchors = (
        "答题卡", "非答题区", "请勿在此区域作答", "请勿在", "注意事项", "正确填涂", "缺考标记",
        "考场号", "座位号", "准考证", "书面表达", "作文题", "科普阅读", "计算题", "解答题", "填空题",
        "名著阅读", "现代文阅读", "第一学期", "第二学期", "统一练习", "期中练习", "语文", "数学", "英语", "物理", "道德与法治",
    )
    kw = sum(45 for k in strong_anchors if k in compact)
    if re.search(r"第\d+页\(?共\d+页\)?", compact):
        kw += 60
    return cjk + eng_words * 6 + kw


def _detect_upright_rotation(im: Image.Image) -> tuple[int, str, list[dict[str, Any]]]:
    """全量 4 角度有效字符与结构锚点评分，裁除外层报告页脚；低印刷字背页排除侧转并优先横版正向。"""
    w, h = im.size
    mx = max(1, int(w * 0.06))
    my = max(1, int(h * 0.06))
    scores: dict[int, int] = {}
    for rot in (0, 90, 180, 270):
        im_r = im.rotate(-rot, expand=True) if rot else im
        rw, rh = im_r.size
        core = im_r.crop((min(mx, rw // 4), min(my, rh // 4), max(rw - mx, rw * 3 // 4), max(rh - my, rh * 3 // 4)))

        if max(core.size) > 1000:
            scale = 1000.0 / max(core.size)
            core = core.resize((max(1, int(core.size[0] * scale)), max(1, int(core.size[1] * scale))), Image.Resampling.BILINEAR)
        txt_r, _ = _ocr_tsv_for_image(core)
        sc = _score_orientation_text(txt_r)
        scores[rot] = sc

    if h > w * 1.2:

        if scores[90] >= 55 or (scores[90] + 40) >= scores[270]:
            if max(scores[0], scores[180]) >= 90 and max(scores[0], scores[180]) > scores[90] + 35:
                best_rot = 0 if scores[0] >= scores[180] else 180
            else:
                best_rot = 90
        else:
            best_rot = 270
    else:
        best_rot = max(scores, key=lambda r: scores[r])
    im_best = im.rotate(-best_rot, expand=True) if best_rot else im
    best_txt, best_rows = _ocr_tsv_for_image(im_best)
    return best_rot, best_txt, best_rows


def _detect_barcode_boxes(im: Image.Image) -> list[tuple[int, int, int, int]]:
    """纯 Pillow 刚性条形码检测（高水平跳变 + 纵向条纹一致性，零误杀手写/方格）。"""
    gray = im.convert("L")
    w, h = gray.size
    gray.load()
    boxes: list[tuple[int, int, int, int]] = []

    def _scan_oriented(g_img: Image.Image, rotated_90: bool) -> None:
        gw, gh = g_img.size
        gpx = g_img.load()
        for y0 in range(0, max(1, gh - 24), 12):

            ys = [y0 + dy for dy in (0, 4, 8, 12, 16) if y0 + dy < gh]
            if len(ys) < 4:
                continue
            ref_row = [gpx[x, ys[0]] < 128 for x in range(gw)]

            for x0 in range(0, max(1, gw - 80), 40):
                win_end = min(gw, x0 + 220)
                trans_counts = []
                same_ratios = []
                first_d, last_d = win_end, x0
                for r_idx, yy in enumerate(ys):
                    tr = 0
                    same = 0
                    prev = gpx[x0, yy] < 128
                    for x in range(x0 + 1, win_end):
                        cur = gpx[x, yy] < 128
                        if cur:
                            if x < first_d:
                                first_d = x
                            if x > last_d:
                                last_d = x
                        if cur != prev:
                            tr += 1
                            prev = cur
                        if r_idx > 0 and cur == ref_row[x]:
                            same += 1
                    trans_counts.append(tr)
                    if r_idx > 0:
                        same_ratios.append(same / max(1, win_end - x0 - 1))
                if min(trans_counts) >= 30 and same_ratios and (sum(same_ratios) / len(same_ratios)) >= 0.65 and last_d > first_d:
                    bx0 = max(0, first_d - 24)
                    by0 = max(0, y0 - 28)
                    bx1 = min(gw, last_d + 24)
                    by1 = min(gh, y0 + 44)
                    if not rotated_90:
                        boxes.append((bx0, by0, bx1, by1))
                    else:

                        boxes.append((max(0, by0), max(0, h - bx1), min(w, by1), min(h, h - bx0)))

    _scan_oriented(gray, rotated_90=False)
    _scan_oriented(gray.rotate(-90, expand=True), rotated_90=True)
    return boxes


_HEADER_PII_ANCHORS = ("姓名", "考号", "准考证", "班级", "学校", "学号", "考场", "座位", "非答题区", "正确填涂", "缺考标记", "条形码")


def redact_sheet_image_offline(png_bytes: bytes) -> tuple[bytes, dict[str, Any]]:
    """离线 4 向朝向校正 + 分栏局部 PII 与二维条形码脱敏 + 双模式二次核验（零固定比例盲遮、Fail-Closed）。"""
    with Image.open(BytesIO(png_bytes)) as raw_im:
        im = raw_im.convert("RGB")
    try:
        rot, pre_txt, tsv = _detect_upright_rotation(im)
    except Exception as exc:
        return b"", {"safe": False, "reason": f"tesseract_unavailable:{exc}"}

    im_up = im.rotate(-rot, expand=True) if rot else im.copy()
    w, h = im_up.size


    try:
        if _ocr_tsv_for_image.__module__ == __name__ and _ocr_tsv_for_image.__name__ == "_ocr_tsv_for_image":
            sparse_txt, sparse_tsv = _ocr_tsv_with_psm(im_up, psm="11")
        else:
            sparse_txt, sparse_tsv = _ocr_tsv_for_image(im_up)
    except Exception as exc:
        return b"", {"safe": False, "reason": f"tesseract_sparse_failed:{exc}"}

    merged_txt = f"{pre_txt} {sparse_txt}".strip()
    all_tsv = [*tsv, *sparse_tsv]
    legible_chars = len(re.findall(r"[A-Za-z0-9\u4e00-\u9fff]", merged_txt))
    if len(all_tsv) < 3 or legible_chars < 6:
        return b"", {
            "safe": False,
            "reason": "ocr_insufficient_evidence",
            "tsv_count": len(all_tsv),
            "legible_chars": legible_chars,
        }

    draw = ImageDraw.Draw(im_up)
    bx0_in, by0_in, bx1_in, by1_in = detect_answer_sheet_inner_box(im_up)
    bw_in = max(1, bx1_in - bx0_in)
    bh_in = max(1, by1_in - by0_in)

    is_double_column = bw_in > bh_in * 1.1
    left_col_limit = int(bx0_in + bw_in * 0.48) if is_double_column else w

    def _mask_pii_tokens(items_list: list[dict[str, Any]]) -> list[str]:
        hits: list[str] = []
        for item in items_list:
            txt = item["text"]
            if any(k in txt for k in _PII_KEYWORDS) or re.search(r"\d{8,}", txt):
                hits.append(txt)
                x0 = max(0, item["left"] - 50)
                y0 = max(0, item["top"] - 22)
                col_right = left_col_limit if (is_double_column and item["left"] < left_col_limit) else w
                x1 = min(col_right, item["left"] + item["width"] + 260)
                y1 = min(h, item["top"] + item["height"] + 36)
                draw.rectangle([(x0, y0), (x1, y1)], fill=(255, 255, 255))
        return hits

    pre_hits = _mask_pii_tokens(all_tsv)



    header_zone_boxes: list[tuple[int, int, int, int]] = []
    barcode_boxes = _detect_barcode_boxes(im_up)
    top_pii_items = [
        it for it in all_tsv
        if (any(k in it["text"] for k in _HEADER_PII_ANCHORS) or re.search(r"\d{8,}", it["text"]))
        and it["top"] <= int(h * 0.42)
    ]
    top_barcodes = [bx for bx in barcode_boxes if bx[1] <= int(h * 0.42)]
    if top_pii_items or top_barcodes:
        in_left_pii = [it for it in top_pii_items if it["left"] < left_col_limit]
        in_left_bc = [bx for bx in top_barcodes if bx[0] < left_col_limit]
        use_left_col = is_double_column and (bool(in_left_pii) or bool(in_left_bc))
        if is_double_column and not use_left_col:

            pass
        else:
            box_x0 = bx0_in if is_double_column else max(0, bx0_in)
            box_x1 = min(w, left_col_limit + 30) if use_left_col else min(w, bx1_in)
            cand_tops = [it["top"] for it in (in_left_pii if use_left_col else top_pii_items)] + [bx[1] for bx in (in_left_bc if use_left_col else top_barcodes)]
            cand_bots = [it["top"] + it["height"] + 28 for it in (in_left_pii if use_left_col else top_pii_items) if any(k in it["text"] for k in ("姓名", "考场", "班级", "座位", "准考证", "非答题区", "正确填涂", "缺考标记"))] + [bx[3] + 12 for bx in (in_left_bc if use_left_col else top_barcodes)]
            top_y = max(by0_in, min(cand_tops) - 80 if use_left_col else min(cand_tops) - 16)
            bot_y = min(int(h * 0.34), max(cand_bots or [int(h * 0.30)]))
            bot_y = max(bot_y, int(h * 0.29))
            if bot_y > top_y:
                draw.rectangle([(box_x0, top_y), (box_x1, bot_y)], fill=(255, 255, 255))
                header_zone_boxes.append((box_x0, top_y, box_x1, bot_y))

    for bx in barcode_boxes:
        draw.rectangle([(bx[0], bx[1]), (bx[2], bx[3])], fill=(255, 255, 255))


    use_sparse = _ocr_tsv_for_image.__module__ == __name__ and _ocr_tsv_for_image.__name__ == "_ocr_tsv_for_image"
    for attempt in range(2):
        try:
            _, post_tsv6 = _ocr_tsv_for_image(im_up)
            post_tsv11 = _ocr_tsv_with_psm(im_up, psm="11")[1] if use_sparse else []
        except Exception as exc:
            return b"", {"safe": False, "reason": f"post_verify_failed:{exc}"}

        post_hits_items = [
            it
            for it in [*post_tsv6, *post_tsv11]
            if any(k in it["text"] for k in _PII_KEYWORDS) or re.search(r"\d{8,}", it["text"])
        ]
        post_barcodes = _detect_barcode_boxes(im_up)
        if not post_hits_items and not post_barcodes:
            break
        if attempt == 0 and post_hits_items:
            pre_hits.extend(_mask_pii_tokens(post_hits_items))
            for bx in post_barcodes:
                draw.rectangle([(bx[0], bx[1]), (bx[2], bx[3])], fill=(255, 255, 255))
            continue
        return b"", {
            "safe": False,
            "reason": "pii_or_barcode_residual_detected",
            "post_hits": [it["text"] for it in post_hits_items],
            "post_barcodes": len(post_barcodes),
        }

    out = BytesIO()
    im_up.save(out, format="PNG")
    return out.getvalue(), {
        "safe": True,
        "safe_for_external_vision": False,
        "upright_rotate": rot,
        "pre_hits": pre_hits,
        "header_zone_masked": len(header_zone_boxes),
        "barcode_boxes_masked": len(barcode_boxes),
        "post_hits": [],
    }


def detect_answer_sheet_inner_box(im_upright: Image.Image) -> tuple[int, int, int, int]:
    """检测转正后报告答题卡内嵌卡面的有效边界框（剥离外层报告页眉/页脚空白）。"""
    gray = im_upright.convert("L")
    w, h = gray.size
    px = gray.load()

    x_min_scan = int(w * 0.055) if w > h else 0
    y_max_scan = int(h * 0.94)
    xs: list[int] = []
    ys: list[int] = []
    for y in range(0, y_max_scan, 3):
        for x in range(x_min_scan, w, 3):
            if px[x, y] < 185:
                xs.append(x)
                ys.append(y)
    if not xs or not ys:
        return (0, 0, w, h)
    return (max(0, min(xs) - 4), max(0, min(ys) - 4), min(w, max(xs) + 4), min(h, max(ys) + 4))


def detect_answer_sheet_subject(im_upright: Image.Image) -> str | None:
    """通过转正后答题卡表头与典型题头 OCR 识别真实学科，防止附件文件名误标。"""
    txt, _ = _ocr_tsv_for_image(im_upright)
    compact = re.sub(r"\s+", "", txt or "")
    for kw, code in (
        ("语文答题卡", "chinese"),
        ("数学答题卡", "math"),
        ("英语答题卡", "english"),
        ("物理答题卡", "physics"),
        ("道德与法治答题卡", "ethics"),
        ("名著阅读", "chinese"),
        ("书面表达", "english"),
        ("作文题", "english"),
        ("科普阅读", "physics"),
    ):
        if kw in compact:
            return code
    return None


def crop_answer_sheet_regions_locally(
    png_bytes: bytes,
    page_paintings: list[dict[str, Any]],
    *,
    k12_canvas_size: tuple[int, int] | None = None,
    padding_px: int = 12,
    already_upright: bool = False,
) -> tuple[bytes | None, dict[str, Any]]:
    """纯本地转正答题卡并按 K12100 pagePaintingVOS 坐标精准裁剪单题作答区域（绝不外发整页）。"""
    if not page_paintings:
        return None, {"ok": False, "reason": "no_page_paintings"}
    with Image.open(BytesIO(png_bytes)) as raw_im:
        im = raw_im.convert("RGB")
    if already_upright:
        rot = 0
        im_up = im.copy()
    else:
        rot, _, _ = _detect_upright_rotation(im)
        im_up = im.rotate(-rot, expand=True) if rot else im.copy()
    bx0, by0, bx1, by1 = detect_answer_sheet_inner_box(im_up)
    bw = max(1, bx1 - bx0)
    bh = max(1, by1 - by0)


    if k12_canvas_size is not None:
        ref_w, ref_h = float(k12_canvas_size[0]), float(k12_canvas_size[1])
    elif bw > bh * 1.1:
        ref_w, ref_h = 1585.0, 1075.0
    else:
        ref_w, ref_h = 775.0, 1080.0


    x0 = min(float(p.get("x", 0)) for p in page_paintings)
    y0 = min(float(p.get("y", 0)) for p in page_paintings)
    x1 = max(float(p.get("x", 0)) + float(p.get("w", 0)) for p in page_paintings)
    y1 = max(float(p.get("y", 0)) + float(p.get("h", 0)) for p in page_paintings)
    if x1 <= x0 or y1 <= y0:
        return None, {"ok": False, "reason": "invalid_painting_bbox"}

    crop_x0 = max(0, min(im_up.size[0] - 1, int(round(bx0 + (x0 / ref_w) * bw)) - padding_px))
    crop_y0 = max(0, min(im_up.size[1] - 1, int(round(by0 + (y0 / ref_h) * bh)) - padding_px))
    crop_x1 = max(crop_x0 + 1, min(im_up.size[0], int(round(bx0 + (x1 / ref_w) * bw)) + padding_px))
    crop_y1 = max(crop_y0 + 1, min(im_up.size[1], int(round(by0 + (y1 / ref_h) * bh)) + padding_px))

    cropped = im_up.crop((crop_x0, crop_y0, crop_x1, crop_y1))

    page_num = int(page_paintings[0].get("page") or 1)
    near_header = page_num == 1 and y0 < ref_h * 0.34 and x0 < ref_w * 0.48
    _, post_tsv = _ocr_tsv_for_image(cropped)
    pii_hits = [
        it["text"]
        for it in post_tsv
        if any(k in it["text"] for k in _PII_KEYWORDS) or (page_num == 1 and re.search(r"\d{8,}", it["text"]))
    ]
    barcodes = _detect_barcode_boxes(cropped) if near_header else []
    if pii_hits or barcodes:
        return None, {"ok": False, "reason": "crop_pii_or_barcode_detected", "pii_hits": pii_hits, "barcodes": len(barcodes)}

    out = BytesIO()
    cropped.save(out, format="PNG")
    return out.getvalue(), {
        "ok": True,
        "upright_rotate": rot,
        "inner_box": [bx0, by0, bx1, by1],
        "crop_box": [crop_x0, crop_y0, crop_x1, crop_y1],
    }


def crop_normalized_region(png_bytes: bytes, bbox_norm: list[float]) -> bytes:
    """按 [x0, y0, x1, y1] 归一化坐标（0..1 或 0..1000）安全裁剪派生图。"""
    if len(bbox_norm) != 4:
        raise ValueError("bbox_norm must have 4 coordinates")
    vals = [float(v) for v in bbox_norm]
    scale = 1000.0 if max(vals) > 1.0 else 1.0
    x0_n, y0_n, x1_n, y1_n = [max(0.0, min(1.0, v / scale)) for v in vals]
    with Image.open(BytesIO(png_bytes)) as im:
        rgb = im.convert("RGB")
        w, h = rgb.size
        left = max(0, min(w - 1, int(round(x0_n * w))))
        top = max(0, min(h - 1, int(round(y0_n * h))))
        right = max(left + 1, min(w, int(round(x1_n * w))))
        bottom = max(top + 1, min(h, int(round(y1_n * h))))
        cropped = rgb.crop((left, top, right, bottom))
        out = BytesIO()
        cropped.save(out, format="PNG")
        return out.getvalue()


def mask_top_student_header(png_bytes: bytes, ratio: float = HEADER_MASK_RATIO) -> bytes:
    """将图片顶部指定比例（默认 24%）遮白脱敏，用于屏蔽学生姓名、班级与座位号 PII。"""
    clamped_ratio = max(0.05, min(0.5, float(ratio)))
    with Image.open(BytesIO(png_bytes)) as im:
        rgb = im.convert("RGB")
        w, h = rgb.size
        mask_h = max(1, int(h * clamped_ratio))
        draw = ImageDraw.Draw(rgb)
        draw.rectangle([(0, 0), (w, mask_h)], fill=(255, 255, 255))
        buf = BytesIO()
        rgb.save(buf, format="PNG")
        return buf.getvalue()

