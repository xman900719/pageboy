"""Student-safe school facts for the P1 decision centre; no score prediction."""
import math
from sqlalchemy import select
from . import models as m
from .school_exam_pipeline import infer_school_item_subject
from .taxonomy_bridge import resolve_question_to_candidate_codes


def valid_score(score, maximum):
    return (isinstance(score, (int, float)) and isinstance(maximum, (int, float))
            and math.isfinite(score) and math.isfinite(maximum) and maximum > 0
            and 0 <= score <= maximum)


def subject_score(db, exam, subject):
    """A whole-paper total is never a subject score. Conflicting reports fail closed."""
    if exam.subject == subject:
        if exam.confirmed_by_user and valid_score(exam.earned_points, exam.max_points):
            return exam.earned_points, exam.max_points, True
        return None, None, False
    if exam.subject != 'all':
        return None, None, False
    candidates = set()
    reports = db.scalars(select(m.SchoolExamReport).where(m.SchoolExamReport.learner_id == exam.learner_id))
    for report in reports:
        if not any(isinstance(link, dict) and link.get('exam_id') == exam.id for link in (report.linked_exam_ids or [])):
            continue
        for entry in report.subjects or []:
            if (isinstance(entry, dict) and entry.get('subject') == subject
                    and entry.get('confirmed_by_user') is True
                    and valid_score(entry.get('score'), entry.get('max_score'))):
                candidates.add((float(entry['score']), float(entry['max_score'])))
    if len(candidates) == 1:
        score, maximum = candidates.pop()
        return score, maximum, True
    return None, None, False


def item_matches_subject(exam, item, subject):
    if exam.subject == subject:
        inferred = infer_school_item_subject('', item.knowledge_id)
        return inferred is None or inferred == subject
    if exam.subject != 'all':
        return False
    inferred = infer_school_item_subject(item.question_label, item.knowledge_id)
    code_subject = infer_school_item_subject('', item.knowledge_id)
    return inferred == subject and (code_subject is None or code_subject == subject)


def school_facts(db, learner, subject, names):
    exams = db.scalars(select(m.SchoolExam).where(
        m.SchoolExam.learner_id == learner, m.SchoolExam.subject.in_([subject, 'all'])
    ).order_by(m.SchoolExam.exam_date.desc(), m.SchoolExam.id)).all()
    facts, grouped = [], {}
    for exam in exams:
        score, maximum, confirmed = subject_score(db, exam, subject)
        facts.append(dict(exam_id=exam.id, title=exam.title, exam_date=str(exam.exam_date),
                          earned_points=score, max_points=maximum, confirmed_by_user=confirmed,
                          missing_reason=None if confirmed else '不足以判断：缺少已确认的本学科有效成绩'))
        for item in db.scalars(select(m.SchoolExamItem).where(m.SchoolExamItem.school_exam_id == exam.id)):
            if (not item.confirmed_by_user or item.scope_excluded or not item_matches_subject(exam, item, subject)
                    or not valid_score(item.earned_points, item.max_points)
                    or item.knowledge_id in ('unmapped', 'unknown', '') or item.earned_points >= item.max_points):
                continue
            grouped.setdefault(item.knowledge_id, []).append(dict(
                exam_id=exam.id, item_id=item.id, exam_date=str(exam.exam_date),
                earned_points=item.earned_points, max_points=item.max_points,
                question_label=item.question_label))
    opportunities = []
    for code, records in grouped.items():
        count = len({r['exam_id'] for r in records})
        targets = resolve_question_to_candidate_codes(subject, [code]) if subject != 'ethics' else []
        practice_code = targets[0] if len(targets) == 1 and targets[0] in names else None
        opportunities.append(dict(knowledge_id=code, practice_knowledge_code=practice_code,
                                  knowledge_name=names.get(practice_code, names.get(code, code)),
                                  exam_count=count, sample_count=len(records), records=records,
                                  reason='多次校考出现已确认失分，建议先复盘原题' if count > 1 else '本次校考存在已确认失分，可先核查问题'))
    # Existing analysis prioritises recurrence; no unvalidated score recovery weights.
    opportunities.sort(key=lambda r: (-r['exam_count'], r['knowledge_id']))
    return facts, opportunities
