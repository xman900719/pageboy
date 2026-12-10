from __future__ import annotations

import hashlib
import math
import re
from collections import Counter, defaultdict
from io import BytesIO
from uuid import uuid4

from sqlalchemy import select

from PIL import Image

from . import models as m
from . import k12100_incremental_backfill as incremental
from . import private_files as files
from . import school_paper_parser as parser


def crop_bound_answer_page(exam, item, record, attachment, *, page_number: int,
                           canvas_size: tuple[int, int]) -> tuple[bytes | None, dict]:
    if (item.school_exam_id != exam.id or not item.confirmed_by_user or item.scope_excluded
            or item.earned_points >= item.max_points or item.question_kind != "subjective"
            or not item.external_question_id or item.external_question_id != record.get("external_question_id")
            or record.get("canonical_label") != parser.canonicalize_question_label(item.question_label)
            or record.get("scope_excluded") or record.get("question_kind") != "subjective"
            or attachment.school_exam_id != exam.id or attachment.owner_id != exam.learner_id
            or attachment.category != "answer_sheet"):
        return None, {"ok": False, "reason": "identity_or_scope_blocked"}
    try:
        for a, b in ((item.earned_points, record.get("earned_points")), (item.max_points, record.get("max_points"))):
            if not math.isfinite(float(a)) or not math.isfinite(float(b)) or abs(float(a)-float(b)) > 1e-4:
                raise ValueError
    except (TypeError, ValueError, OverflowError):
        return None, {"ok": False, "reason": "score_mismatch"}
    if type(page_number) is not int or not 1 <= page_number <= 20 or canvas_size not in ((1585, 1075), (775, 1080)):
        return None, {"ok": False, "reason": "page_or_canvas_unverified"}
    try:
        regions = []
        for pt in record.get("page_painting_vos") or []:
            if not isinstance(pt, dict) or type(pt.get("page")) is bool:
                raise ValueError
            pg = float(pt["page"])
            if not math.isfinite(pg) or not pg.is_integer() or not 1 <= pg <= 20:
                raise ValueError
            if pg != page_number:
                continue
            vals = [float(pt[k]) for k in ("x", "y", "w", "h")]
            x, y, w, h = vals
            if any(type(pt[k]) is bool for k in ("x", "y", "w", "h")) or not all(map(math.isfinite, vals)) or min(x,y)<0 or min(w,h)<=0 or x+w>canvas_size[0] or y+h>canvas_size[1]:
                raise ValueError
            regions.append(dict(zip(("x","y","w","h"), vals), page=page_number))
        if not regions:
            raise ValueError
        left=min(p["x"] for p in regions); top=min(p["y"] for p in regions)
        right=max(p["x"]+p["w"] for p in regions); bottom=max(p["y"]+p["h"] for p in regions)
        if (right-left)*(bottom-top) >= .9*canvas_size[0]*canvas_size[1]:
            raise ValueError
    except (KeyError, TypeError, ValueError, OverflowError):
        return None, {"ok": False, "reason": "invalid_painting_bbox"}
    try:
        raw = files.load_blob(attachment)
        if hashlib.sha256(raw).hexdigest() != attachment.sha256:
            raise ValueError
        with Image.open(BytesIO(raw)) as im:
            size=im.size
        data, meta = parser.crop_answer_sheet_regions_locally(raw, regions, k12_canvas_size=canvas_size)
        if not data or not meta.get("ok"):
            return None, {"ok": False, "reason": "local_crop_blocked"}
        with Image.open(BytesIO(data)) as im:
            if im.format != "PNG" or im.width*im.height >= .9*size[0]*size[1]:
                raise ValueError
        return data, {"ok": True, "page": page_number, "canvas_size": list(canvas_size),
                      "source_sha256": attachment.sha256, "source_attachment_id": attachment.id,
                      "upright_rotate": meta["upright_rotate"], "inner_box": meta["inner_box"],
                      "crop_box": meta["crop_box"]}
    except Exception:
        return None, {"ok": False, "reason": "source_or_crop_invalid"}

def _subject_code(label, exam_subject):
    prefix = parser.canonicalize_question_label(label).partition('·')
    subject = _SUBJECTS.get(prefix[0]) if prefix[1] else exam_subject
    return subject if subject in _SUBJECT_NAMES and exam_subject in ('all', subject) else None


_SUBJECT_NAMES = {'chinese': '语文', 'math': '数学', 'english': '英语', 'physics': '物理', 'ethics': '道德与法治'}
_SUBJECTS = {**{v: k for k, v in _SUBJECT_NAMES.items()}, **{k: k for k in _SUBJECT_NAMES}, '道法': 'ethics'}


def _paper_for_subject(papers, attachments, subject):
    # Link the source original by confirmed paper identity and hash, never by filename.
    hashes = set()
    for paper in papers:
        header = (paper.header_fields or {}).get('subject')
        if isinstance(header, dict):
            header = header.get('value')
        if _SUBJECTS.get(str(header)) == subject and paper.match_state in ('EXACT_MATCH', 'MANUAL_CONFIRMED'):
            hashes.add(paper.sha256)
    candidates = [a for a in attachments if a.category == 'exam_paper' and a.sha256 in hashes]
    if len(hashes) != 1 or len(candidates) != 1:
        return None
    att = candidates[0]
    source = {k: getattr(att, k) for k in ('id', 'filename', 'media_type', 'category', 'relative_path')}
    if not parser._external_vision_paper_allowed(source):
        return None
    return att


def _exact_record(item, records_by_label, records_by_id):
    label = parser.canonicalize_question_label(item.question_label)
    candidates = records_by_label.get(label, [])
    if len(candidates) != 1 or not item.external_question_id or len(records_by_id.get(item.external_question_id, [])) != 1:
        return None
    rec = candidates[0]
    if rec is not records_by_id[item.external_question_id][0] or rec.get('scope_excluded'):
        return None
    try:
        for local, incoming in ((item.earned_points, rec.get('earned_points')), (item.max_points, rec.get('max_points'))):
            if not math.isfinite(float(incoming)) or abs(float(local) - float(incoming)) > 1e-4:
                return None
    except (TypeError, ValueError, OverflowError):
        return None
    return rec


def _card_binding(db, exam, reports, attachments, subject, source_page):
    # Report-side page number and subject must identify one original, with a verified ledger hash.
    reports = [r for r in reports if r.external_exam_id == exam.external_exam_id
               and str(r.exam_date) == exam.exam_date.isoformat()
               and r.match_state in ('EXACT_MATCH', 'MANUAL_CONFIRMED')
               and any(link.get('exam_id') == exam.id and link.get('subject') == subject
                       for link in (r.linked_exam_ids or []) if isinstance(link, dict))]
    if len(reports) != 1:
        return None
    report = reports[0]
    numbers = (report.answer_card_pages or {}).get(subject) or []
    if (not all(type(n) is int and n > 0 for n in numbers)
            or sorted(set(numbers)) != numbers or not 1 <= source_page <= len(numbers)):
        return None
    rows = db.scalars(select(m.SchoolExamReportAttachment).where(
        m.SchoolExamReportAttachment.report_id == report.id,
        m.SchoolExamReportAttachment.learner_id == exam.learner_id,
        m.SchoolExamReportAttachment.subject == subject,
        m.SchoolExamReportAttachment.page_number == numbers[source_page - 1])).all()
    if len(rows) != 1 or rows[0].rotation != 0:
        return None
    card = rows[0]
    candidates = [a for a in attachments if a.category == 'answer_sheet' and a.sha256 == card.sha256]
    if len(candidates) != 1:
        return None
    try:
        att = candidates[0]
        raw = files.load_blob(att)
        if hashlib.sha256(raw).hexdigest() != att.sha256 or files.load_blob(card) != raw:
            return None
        with Image.open(BytesIO(raw)) as im:
            rgb = im.convert('RGB')
            rot, text, _ = parser._detect_upright_rotation(rgb)
            upright = rgb.rotate(-rot, expand=True) if rot else rgb
            compact = re.sub(r'\s+', '', text or '')
            # Do not trust report/filename alone: earlier real reports had a wrong subject label.
            name = _SUBJECT_NAMES[subject]
            if name + '答题卡' not in compact:
                return None
            markers = set(re.findall(r'第(\d+)页[（(]?共(\d+)页', compact))
            if markers != {(str(source_page), str(len(numbers)))}:
                return None
            x0, y0, x1, y1 = parser.detect_answer_sheet_inner_box(upright)
            if x1 <= x0 or y1 <= y0:
                return None
            aspect = (x1-x0)/(y1-y0)
            # The two formats used by the existing cropper. Reject ambiguous/atypical aspect ratios.
            fits = [size for size in ((1585,1075),(775,1080)) if abs(aspect/(size[0]/size[1])-1) <= .05]
            if len(fits) != 1:
                return None
        return att, fits[0]
    except Exception:
        return None


def _item_identity(item):
    return (item.school_exam_id, item.question_label, item.external_question_id, item.earned_points,
            item.max_points, item.confirmed_by_user, item.scope_excluded)


def _stem_claim(db, item):
    expected = _item_identity(item)
    db.refresh(item, with_for_update=True)
    if (_item_identity(item) != expected or item.stem_text or item.stem_state is not None or item.structured_content
            or db.scalars(select(m.SchoolExamItemAsset).where(m.SchoolExamItemAsset.school_exam_item_id == item.id,
                m.SchoolExamItemAsset.asset_kind.in_(("stem_fallback_crop", "stem_figure")))).first()):
        db.rollback()
        return None
    token = "__claim:" + uuid4().hex[:12]
    item.stem_state = "extracting"
    item.stem_source = token
    item.stem_state_at = m.now()
    db.commit()
    return token, expected


def _finish_claim(db, item, token, not_found=False):
    db.refresh(item, with_for_update=True)
    if item.stem_source == token and item.stem_state == "extracting":
        item.stem_state = "not_found" if not_found else None
        item.stem_source = "vision" if not_found else None
        item.stem_state_at = m.now() if not_found else None
        db.commit()
    else:
        db.rollback()


def _save_material(db, exam, item, *, stem=None, crops=(), claim=None, expected=None):
    # Recheck the row after extraction, then persist one item atomically. Never overwrite a concurrent owner edit.
    created = []
    expected = expected or _item_identity(item)
    try:
        db.refresh(item, with_for_update=True)
        if (_item_identity(item) != expected or item.school_exam_id != exam.id or not item.confirmed_by_user
                or item.scope_excluded or item.earned_points >= item.max_points):
            db.rollback()
            return 0
        kinds = set(crop['asset_kind'] for crop in crops)
        if db.scalars(select(m.SchoolExamItemAsset).where(m.SchoolExamItemAsset.school_exam_item_id == item.id,
                m.SchoolExamItemAsset.asset_kind.in_(kinds))).first():
            db.rollback()
            return 0
        if stem is not None:
            if item.stem_text or item.structured_content or item.stem_state != "extracting" or item.stem_source != claim:
                db.rollback()
                return 0
            item.stem_text = stem['stem_text']
            item.structured_content = stem['structured_content']
            item.stem_state = 'vision_draft'
            item.stem_source = 'vision'
            item.stem_state_at = m.now()
        batch_id = uuid4().hex
        for crop in crops:
            data = crop['png_bytes']
            key = files.write_blob(data)
            created.append(key)
            db.add(m.SchoolExamItemAsset(school_exam_id=exam.id, school_exam_item_id=item.id,
                asset_kind=crop['asset_kind'], storage_key=key, sha256=hashlib.sha256(data).hexdigest(),
                bbox_json=crop['bbox_json'], source_attachment_id=crop['source_attachment_id'], batch_id=batch_id))
        db.flush()
        db.commit()
        return len(created)
    except Exception:
        db.rollback()
        # Only unlink freshly written blobs that have no committed row.
        for key in created:
            try:
                if not db.scalars(select(m.SchoolExamItemAsset).where(m.SchoolExamItemAsset.storage_key == key)).first():
                    files.blob_path(key).unlink(missing_ok=True)
            except Exception:
                pass
        raise


def _usable_asset(asset):
    try:
        path = files.blob_path(asset.storage_key)
        if not path.is_file() or path.is_symlink() or path.stat().st_size > files.MAX_BYTES:
            return False
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != asset.sha256:
            return False
        with Image.open(BytesIO(data)) as im:
            if im.format != "PNG":
                return False
            im.verify()
        return True
    except Exception:
        return False


def run_material_backfill(db, exam, bundle):
    records = incremental._extract_bundle_records(bundle, exam=exam)
    by_label, by_id = defaultdict(list), defaultdict(list)
    for rec in records:
        by_label[rec['canonical_label']].append(rec)
        if rec.get('external_question_id'):
            by_id[rec['external_question_id']].append(rec)
    all_items = db.scalars(select(m.SchoolExamItem).where(m.SchoolExamItem.school_exam_id == exam.id)).all()
    items = [it for it in all_items if it.confirmed_by_user and not it.scope_excluded and 0 <= it.earned_points < it.max_points]
    if not items:
        return {'eligible_items': 0, 'stem_drafts_added': 0, 'handwriting_assets_added': 0, 'pending': []}
    attachments = db.scalars(select(m.SchoolPaperAttachment).where(m.SchoolPaperAttachment.school_exam_id == exam.id,
        m.SchoolPaperAttachment.owner_id == exam.learner_id)).all()
    papers = db.scalars(select(m.SchoolExamPaper).where(m.SchoolExamPaper.school_exam_id == exam.id,
        m.SchoolExamPaper.learner_id == exam.learner_id)).all()
    reports = db.scalars(select(m.SchoolExamReport).where(m.SchoolExamReport.learner_id == exam.learner_id,
        m.SchoolExamReport.external_exam_id == exam.external_exam_id)).all()
    assets = defaultdict(list)
    for a in db.scalars(select(m.SchoolExamItemAsset).where(m.SchoolExamItemAsset.school_exam_id == exam.id)).all():
        assets[a.school_exam_item_id].append(a)
    stats = {'eligible_items': len(items), 'stem_drafts_added': 0, 'handwriting_assets_added': 0, 'pending': []}
    local_label_counts = Counter(parser.canonicalize_question_label(it.question_label) for it in all_items)
    local_id_counts = Counter(it.external_question_id for it in all_items if it.external_question_id)
    work = defaultdict(list)
    card_cache = {}
    def pending(it, reason):
        stats['pending'].append({'item_id': it.id, 'label': it.question_label, 'reason': reason})
    for item in items:
        subject = _subject_code(item.question_label, exam.subject)
        rec = _exact_record(item, by_label, by_id)
        if (not subject or rec is None or _SUBJECTS.get(rec['subject_cn']) != subject
                or local_label_counts[parser.canonicalize_question_label(item.question_label)] != 1
                or local_id_counts[item.external_question_id] != 1):
            pending(item, 'source_identity_or_score_unverified')
            continue
        old = assets[item.id]
        # Preserve any existing stem or extraction attempt; drafts must be reviewed, not re-extracted.
        if not item.stem_text and item.stem_state is None and not item.structured_content and not any(a.asset_kind in ('stem_fallback_crop','stem_figure') for a in old):
            work[subject].append(item)
        elif item.stem_state != 'confirmed' or not item.stem_text:
            pending(item, 'stem_review_required')
        if item.question_kind == 'subjective':
            existing_crops = [a for a in old if a.asset_kind == 'handwriting_crop']
            if existing_crops and not all(_usable_asset(a) for a in existing_crops):
                pending(item, 'existing_handwriting_asset_invalid')
            if not existing_crops:
                try:
                    expected = _item_identity(item)
                    page_values = [float(p['page']) for p in rec.get('page_painting_vos') or [] if type(p.get('page')) is not bool]
                    if not page_values or len(page_values) != len(rec.get('page_painting_vos') or []) or any(not p.is_integer() or not 1 <= p <= 20 for p in page_values):
                        raise ValueError
                    pages = sorted(set(map(int, page_values)))
                    crops = []
                    for page in pages:
                        key = (subject,page)
                        if key not in card_cache:
                            card_cache[key] = _card_binding(db, exam, reports, attachments, subject, page)
                        binding = card_cache[key]
                        if not binding:
                            break
                        att, canvas = binding
                        data, meta = crop_bound_answer_page(exam, item, rec, att, page_number=page, canvas_size=canvas)
                        if not data or not meta.get('ok'):
                            break
                        crops.append({'asset_kind':'handwriting_crop','png_bytes':data,'bbox_json':meta,'source_attachment_id':att.id})
                    # Do not silently store a partial multi-page response.
                    if len(crops) != len(pages):
                        pending(item, 'handwriting_source_or_crop_unverified')
                    else:
                        added = _save_material(db, exam, item, crops=crops, expected=expected)
                        stats['handwriting_assets_added'] += added
                        if not added:
                            pending(item, 'handwriting_save_recheck_required')
                except Exception:
                    pending(item, 'handwriting_source_or_crop_unverified')
        if not item.correct_answer_text:
            pending(item, 'correct_answer_review_required')
        if item.question_kind == 'objective' and not item.student_answer_text:
            pending(item, 'student_answer_review_required')
        if item.question_kind not in ('objective', 'subjective'):
            pending(item, 'question_kind_review_required')
    for subject, rows in work.items():
        att = _paper_for_subject(papers, attachments, subject)
        if att is None:
            for item in rows: pending(item, 'original_paper_identity_unverified')
            continue
        try:
            data = files.load_blob(att)
            source = {k:getattr(att,k) for k in ('id','filename','media_type','category','relative_path')}
            source['data'] = data
            cfg = parser.load_vision_config(require_key=False)
        except Exception:
            cfg = None
        if cfg is None:
            for item in rows: pending(item, 'original_paper_or_vision_unavailable')
            continue
        for i in range(0,len(rows),2):
            chunk = rows[i:i+2]
            claimed = []
            for item in chunk:
                claim = _stem_claim(db, item)
                if claim:
                    claimed.append((item,claim))
                else:
                    pending(item,'stem_review_required')
            if not claimed:
                continue
            labels = [parser.canonicalize_question_label(it.question_label).split('·',1)[-1] for it,_ in claimed]
            if len(set(labels)) != len(labels):
                for item,(token,_) in claimed:
                    _finish_claim(db,item,token)
                    pending(item,'stem_label_ambiguous')
                continue
            try:
                hits = parser.extract_lost_item_stems_with_deepseek(subject=subject, attachments=[source], lost_labels=labels, cfg=cfg, strict_reflection=True)
            except Exception:
                for item,(token,_) in claimed:
                    _finish_claim(db,item,token)
                    pending(item,'stem_extraction_unavailable')
                continue
            for (item,(token,expected)),label in zip(claimed,labels):
                hit = hits.get(label)
                crops = (hit.get('derived_crops') or []) if hit else []
                valid = [c for c in crops if c.get('asset_kind') in ('stem_fallback_crop','stem_figure') and c.get('source_attachment_id') == att.id]
                if not hit or not hit.get('stem_text') or not hit.get('structured_content') or not any(c.get('asset_kind')=='stem_fallback_crop' for c in valid):
                    _finish_claim(db,item,token,not_found=True)
                    pending(item,'stem_not_found_review_required')
                    continue
                stem = {'stem_text':hit['stem_text'],'structured_content':dict(hit['structured_content'])}
                stem['structured_content']['shared_material_group'] = None
                try:
                    count = _save_material(db, exam, item, stem=stem, crops=valid, claim=token, expected=expected)
                    if count:
                        stats['stem_drafts_added'] += 1
                    else:
                        _finish_claim(db,item,token)
                except Exception:
                    _finish_claim(db,item,token)
                    pending(item,'stem_save_failed')
                    continue
                pending(item,'stem_review_required')
    return stats
