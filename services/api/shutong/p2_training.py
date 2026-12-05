"""P2-specific state and authorization; no objective attainment evidence is produced."""
from __future__ import annotations
import hashlib
import json
import time
from decimal import Decimal, InvalidOperation
from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from . import models as m

BUDGET_MS = 1800000
LEASE_MS = 30000
ETHICS_KEYS = ('retrieval', 'matching', 'application', 'expression')


def clock_ms():
    return time.time_ns() // 1000000


def decimal_points(value):
    try:
        if isinstance(value, bool):
            raise ValueError()
        number = Decimal(str(value))
        if not number.is_finite() or number < 0 or number.as_tuple().exponent < -2:
            raise ValueError()
        return number
    except (InvalidOperation, ValueError, TypeError):
        raise HTTPException(422, detail='P2_INVALID_POINTS')


def content_hash(version):
    payload = dict(stem=version.stem, answer=version.correct_answer, max_points=format(Decimal(str(version.max_points)).normalize(), 'f'),
                   kind=version.kind, options=version.options, group_context=version.group_context,
                   media_attachment_id=version.media_attachment_id, content=version.p2_content)
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def validate_rubric(content, maximum):
    rubric = content.get('rubric') or {}
    if not isinstance(rubric, dict):
        raise HTTPException(422, detail='P2_VALID_RUBRIC_REQUIRED')
    steps, parts = rubric.get('steps') or [], rubric.get('parts') or []
    if not isinstance(steps, list) or not isinstance(parts, list) or not steps or not parts or not rubric.get('version') or rubric.get('basis') not in ('official', 'project_training'):
        raise HTTPException(422, detail='P2_VALID_RUBRIC_REQUIRED')
    part_totals, step_ids = {}, set()
    for part in parts:
        if not isinstance(part, dict):
            raise HTTPException(422, detail='P2_INVALID_RUBRIC_PART')
        key = part.get('id')
        if not key or key in part_totals or decimal_points(part.get('max_points')) <= 0:
            raise HTTPException(422, detail='P2_INVALID_RUBRIC_PART')
        part_totals[key] = Decimal(0)
    for step in steps:
        if not isinstance(step, dict):
            raise HTTPException(422, detail='P2_INVALID_RUBRIC_STEP')
        key, part = step.get('id'), step.get('part_id')
        if not key or key in step_ids or part not in part_totals or not step.get('requirement'):
            raise HTTPException(422, detail='P2_INVALID_RUBRIC_STEP')
        points = decimal_points(step.get('max_points'))
        if points <= 0 or not step.get('equivalent') or not step.get('omission'):
            raise HTTPException(422, detail='P2_INVALID_RUBRIC_STEP')
        step_ids.add(key)
        part_totals[part] += points
    if any(part_totals[p['id']] != decimal_points(p['max_points']) for p in parts):
        raise HTTPException(422, detail='P2_RUBRIC_PART_SUM_MISMATCH')
    if sum(part_totals.values()) != decimal_points(maximum):
        raise HTTPException(422, detail='P2_RUBRIC_TOTAL_MISMATCH')
    return steps


def reviewed_content(version):
    if not version.p2_content:
        return False
    digest = content_hash(version)
    records = [r for r in (version.p2_reviews or []) if r.get('content_hash') == digest and r.get('scope', 'content') == 'content']
    return bool(records and records[-1].get('conclusion') == 'approved' and records[-1].get('method') in ('ai', 'human'))


def special_question_ids(db):
    # All P2 versions are isolated from generic practice; reserved identities remain isolated across revisions.
    return select(m.QuestionVersion.question_id).where(
        m.QuestionVersion.p2_content['specialty'].as_string().in_(['math_function', 'ethics_open_book']))


def answer_blocked(db, learner, question_id):
    return db.scalar(select(m.PracticeSession.id).join(m.PracticeSessionItem).where(
        m.PracticeSession.learner_id == learner, m.PracticeSession.p2_stage == 'timed',
        m.PracticeSession.status != 'sealed', m.PracticeSessionItem.question_id == question_id).limit(1)) is not None


def require_answer_access(db, learner, version):
    if answer_blocked(db, learner, version.question_id):
        raise HTTPException(403, detail='P2_ANSWERS_LOCKED_UNTIL_SEALED')


def session_for_exposure(db, exposure_id):
    return db.scalar(select(m.PracticeSession).join(m.PracticeSessionItem).where(
        m.PracticeSessionItem.exposure_id == exposure_id, m.PracticeSession.p2_specialty.is_not(None)).limit(1))


def owned_session(db, learner, session_id, expected=None):
    session = db.scalar(select(m.PracticeSession).where(m.PracticeSession.id == session_id,
        m.PracticeSession.learner_id == learner, m.PracticeSession.p2_specialty.is_not(None)).with_for_update())
    if session is None:
        raise HTTPException(404, detail='P2_SESSION_NOT_FOUND')
    if expected is not None and session.p2_revision != expected:
        raise HTTPException(409, detail='P2_STALE_REVISION')
    return session


def items_for(db, session):
    return db.scalars(select(m.PracticeSessionItem).where(
        m.PracticeSessionItem.session_id == session.id).order_by(m.PracticeSessionItem.seq)).all()


def freeze(db, session, state, at):
    if session.status == 'sealed':
        return
    session.status = 'sealed'
    session.completed_at = m.now()
    state.update(lease_start_ms=None, lease_until_ms=None, sealed_at_ms=at)
    for item in items_for(db, session):
        v = db.get(m.QuestionVersion, item.question_version_id)
        draft = item.p2_draft or {}
        db.add(m.AnswerAttempt(learner_id=session.learner_id, client_attempt_id='p2:' + item.id,
            exposure_id=item.exposure_id, question_version_id=v.id, answer=draft.get('answer', ''),
            earned_points=None, max_points=v.max_points, scoring_origin='p2_training_self_check', hints_used=True))


def settle(db, session, state, at):
    start, end = state.get('lease_start_ms'), state.get('lease_until_ms')
    if session.p2_stage != 'timed' or session.status != 'active' or start is None or end is None:
        return
    end_used = min(max(at, start), end)
    state['used_ms'] = min(BUDGET_MS, state.get('used_ms', 0) + max(0, end_used - start))
    state['lease_start_ms'] = end_used
    if state['used_ms'] >= BUDGET_MS:
        freeze(db, session, state, end_used)
    elif at >= end:
        session.status = 'paused'
        state.update(lease_start_ms=None, lease_until_ms=None)


def save_state(db, session, state, old_revision):
    # CAS also protects SQLite; PostgreSQL additionally serializes on the session row lock.
    status, completed_at = session.status, session.completed_at
    db.expire(session, ['status', 'completed_at'])
    result = db.execute(update(m.PracticeSession).where(m.PracticeSession.id == session.id,
        m.PracticeSession.p2_revision == old_revision).values(p2_state=state, p2_revision=old_revision + 1,
        status=status, completed_at=completed_at), execution_options={'synchronize_session': False})
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, detail='P2_STALE_REVISION')
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, detail='P2_CONCURRENT_WRITE')
    db.refresh(session)


def result_for(db, session, items):
    earned, maximum, complete, missing = Decimal(0), Decimal(0), True, []
    for item in items:
        version = db.get(m.QuestionVersion, item.question_version_id)
        try:
            steps = validate_rubric(version.p2_content or {}, version.max_points)
        except HTTPException:
            return dict(complete=False, passed=None, message='缺少有效Rubric，不足以判断', earned=None, max_points=None, missing_steps=[])
        maximum += decimal_points(version.max_points)
        attempt = db.scalar(select(m.AnswerAttempt).where(m.AnswerAttempt.exposure_id == item.exposure_id))
        assessment = db.scalar(select(m.SelfAssessment).where(m.SelfAssessment.attempt_id == attempt.id)) if attempt else None
        if not assessment or assessment.p2_rubric_hash != content_hash(version):
            complete = False
            continue
        earned += sum((decimal_points(v) for v in (assessment.p2_step_scores or {}).values()), Decimal(0))
        for step in steps:
            if decimal_points((assessment.p2_step_scores or {}).get(step['id'], '0')) < decimal_points(step['max_points']):
                missing.append(step['requirement'] + '：' + step['omission'])
    passed = earned * 100 >= maximum * 85 if complete and maximum > 0 and session.p2_specialty == 'math_function' and session.p2_stage == 'timed' else None
    message = ('训练达标，等待考试验证' if passed else '尚未达标，请针对失分步骤继续训练') if passed is not None else ('训练自检已保存' if complete else '逐项自检尚未完成，不足以判断')
    return dict(complete=complete, earned=str(earned), max_points=str(maximum), passed=passed, message=message, missing_steps=missing)


def serialize(db, session):
    state = session.p2_state or {}
    output_items = []
    source_item = db.get(m.SchoolExamItem, state.get('source_item_id')) if state.get('source_item_id') else None
    source_question = None
    if source_item is not None:
        source_exam = db.get(m.SchoolExam, source_item.school_exam_id)
        source_question = dict(exam_title=source_exam.title if source_exam else None, exam_date=str(source_exam.exam_date) if source_exam else None, question_label=source_item.question_label,
            stem=source_item.stem_text if source_item.stem_state == 'confirmed' else None,
            student_answer=source_item.student_answer_text if source_item.stem_state == 'confirmed' else None,
            earned_points=source_item.earned_points, max_points=source_item.max_points)
    items = items_for(db, session)
    if session.p2_stage == 'correction':
        correction = state.get('source_correction', {})
        output_items.append(dict(id='source', question_version_id=None,
            stem=(source_question or {}).get('stem') or '请对照原校考题完成纠错（题干未确认，不自动展示）',
            draft=correction.get('answer', ''), error_reason=correction.get('error_reason', ''),
            ethics_steps={}, budget_seconds=0, attempt_id=None, index_entry_id=None))
    for item in items:
        version = db.get(m.QuestionVersion, item.question_version_id)
        attempt = db.scalar(select(m.AnswerAttempt).where(m.AnswerAttempt.exposure_id == item.exposure_id))
        row = dict(id=item.id, question_version_id=version.id, stem=version.stem,
                   draft=(item.p2_draft or {}).get('answer', ''), error_reason=(item.p2_draft or {}).get('error_reason', ''), ethics_steps=(item.p2_draft or {}).get('ethics_steps', {}), budget_seconds=item.p2_budget_seconds,
                   attempt_id=attempt.id if attempt else None,
                   index_entry_id=(version.p2_content or {}).get('index_entry_id'),
                   source_locator=(version.p2_content or {}).get('source_locator'),
                   prompts=(version.p2_content or {}).get('four_stage_prompts', {}),
                   mapping_status='mapping_pending' if session.p2_specialty == 'ethics_open_book' else None)
        if session.status == 'sealed':
            row.update(reference_answer=version.correct_answer, rubric=(version.p2_content or {}).get('rubric', {}).get('steps', []), rubric_hash=content_hash(version))
            assessment = db.scalar(select(m.SelfAssessment).where(m.SelfAssessment.attempt_id == attempt.id)) if attempt else None
            row['scores'] = assessment.p2_step_scores if assessment else None
        output_items.append(row)
    return dict(id=session.id, specialty=session.p2_specialty, stage=session.p2_stage, status=session.status,
                revision=session.p2_revision, used_ms=state.get('used_ms', 0), budget_ms=BUDGET_MS if session.p2_stage == 'timed' else None,
                lease_until=state.get('lease_until_ms'), goal_id=state.get('goal_id'), source_item_id=state.get('source_item_id'),
                predecessor_id=session.p2_predecessor_id, source_question=source_question, items=output_items,
                result=result_for(db, session, items) if session.status == 'sealed' else None,
                scoring_origin='训练自检')
