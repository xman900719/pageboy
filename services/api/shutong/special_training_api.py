"""Bounded P2 training routes, reusing the existing persistence and source gates."""
from __future__ import annotations
from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from .auth import require_admin, require_student
from .database import get_db
from . import models as m
from . import special_training as p2
from .ingestion import require_import_integrity
from .learning_growth import item_matches_subject, valid_score

router = APIRouter(tags=['P2 special training'])
Specialty = Literal['math_function', 'ethics_open_book']


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid')


class SourceInput(Input):
    title: str = Field(min_length=1)
    subject: Literal['math', 'ethics']
    source_url: str | None = None
    rights_status: Literal['unknown', 'personal_use_reviewed', 'licensed'] = 'unknown'
    verified: bool = False


class QuestionInput(Input):
    source_document_id: str
    stem: str = Field(min_length=1)
    reference_answer: str = Field(min_length=1)
    max_points: Decimal = Field(gt=0)
    content: dict
    attachment_id: str | None = None
    attachment_confirmation: dict | None = None


class ReviewInput(Input):
    method: Literal['ai', 'human']
    reviewer: str = Field(min_length=1)
    model: str | None = None
    conclusion: Literal['approved', 'rejected']
    issues: list[str] = Field(default_factory=list)
    resolution: str = Field(min_length=1)
    derivation: str = Field(min_length=1)
    scoring_basis: str = Field(min_length=1)


class SourceReviewInput(Input):
    method: Literal['ai', 'human']
    reviewer: str = Field(min_length=1)
    model: str | None = None
    source_url: str = Field(min_length=1)
    rights_status: Literal['unknown', 'personal_use_reviewed', 'licensed']
    rights_basis: str = Field(min_length=1)
    applicability_note: str = Field(min_length=1)
    applicable: bool
    sha256: str = Field(pattern=r'^[0-9a-f]{64}$')


class SessionInput(Input):
    specialty: Specialty
    stage: Literal['correction', 'variation', 'timed', 'open_book']
    goal_id: str | None = None
    source_item_id: str | None = None
    predecessor_id: str | None = None
    question_version_ids: list[str] = Field(default_factory=list, max_length=18)


class ActionInput(Input):
    action: Literal['resume', 'renew', 'pause', 'seal']
    expected_revision: int = Field(ge=0)


class DraftInput(Input):
    item_id: str
    answer: str = Field(max_length=50000)
    expected_revision: int = Field(ge=0)
    error_reason: str = Field(default='', max_length=10000)
    ethics_steps: dict[str, str] = Field(default_factory=dict)


class CheckInput(Input):
    item_id: str
    scores: dict[str, Decimal]
    rubric_hash: str


def validate_content(content, maximum, subject):
    specialty = content.get('specialty')
    if specialty not in ('math_function', 'ethics_open_book') or subject != ('math' if specialty == 'math_function' else 'ethics'):
        raise HTTPException(422, detail='P2_SPECIALTY_SUBJECT_MISMATCH')
    if content.get('pool') not in ('training', 'reserved') or not isinstance(content.get('source_locator'), dict) or not content.get('source_locator'):
        raise HTTPException(422, detail='P2_SOURCE_AND_POOL_REQUIRED')
    budget = content.get('budget_seconds')
    if isinstance(budget, bool) or not isinstance(budget, int) or budget < 0 or budget > 1800:
        raise HTTPException(422, detail='P2_INVALID_BUDGET')
    if specialty == 'math_function' and budget <= 0:
        raise HTTPException(422, detail='P2_INVALID_BUDGET')
    if specialty == 'ethics_open_book':
        from .growth_index_api import load_textbook_index
        index = load_textbook_index()
        entry = next((e for e in index['entries'] if e['id'] == content.get('index_entry_id')
                      and e['book_id'] == 'ethics-pep-approved2024-g9-upper'), None)
        if entry is None:
            raise HTTPException(422, detail='P2_TEXTBOOK_ENTRY_REQUIRED')
        locator = content['source_locator']
        if locator.get('pdf_page') != entry.get('pdf_page') or locator.get('printed_page') != entry.get('page'):
            raise HTTPException(422, detail='P2_TEXTBOOK_PAGE_MISMATCH')
        if locator.get('origin') not in ('original', 'project_original_scenario') or locator.get('textbook_sha256', locator.get('source_sha256')) != next(b['source_sha256'] for b in index['books'] if b['id'] == entry['book_id']):
            raise HTTPException(422, detail='P2_ORIGINAL_AND_TEXTBOOK_HASH_REQUIRED')
    p2.validate_rubric(content, maximum)


@router.get('/api/admin/p2/questions')
def list_admin_p2_questions(
    specialty: Literal['math_function', 'ethics_open_book'] | None = None,
    pool: Literal['training', 'reserved'] | None = None,
    status: Literal['draft', 'reviewed', 'published'] | None = None,
    _owner=Depends(require_admin),
    db: Session = Depends(get_db),
):
    """只读列出 P2 专项训练题版本，供管理端复用既有审核与发布能力。"""
    rows = db.execute(
        select(m.QuestionVersion, m.Question)
        .join(m.Question, m.Question.id == m.QuestionVersion.question_id)
        .where(m.QuestionVersion.p2_content.is_not(None))
        .order_by(m.QuestionVersion.created_at.desc())
    ).all()
    out = []
    for version, question in rows:
        content = version.p2_content if isinstance(version.p2_content, dict) else {}
        if specialty and content.get('specialty') != specialty:
            continue
        if pool and content.get('pool') != pool:
            continue
        if status and version.status != status:
            continue
        out.append({
            'id': version.id,
            'question_id': question.id,
            'source_document_id': question.source_document_id,
            'subject': question.subject,
            'version': version.version,
            'status': version.status,
            'stem': version.stem,
            'max_points': version.max_points,
            'specialty': content.get('specialty'),
            'pool': content.get('pool'),
            'budget_seconds': content.get('budget_seconds'),
            'reviewed_by_human': version.reviewed_by_human,
            'review_count': len(version.p2_reviews or []),
        })
    return {'items': out}


@router.post('/api/admin/p2/sources', status_code=201)
def create_source(payload: SourceInput, owner=Depends(require_admin), db: Session = Depends(get_db)):
    source = m.SourceDocument(**payload.model_dump(), source_class='unclassified')
    db.add(source); db.commit(); db.refresh(source)
    return {'id': source.id}


@router.post('/api/admin/p2/questions', status_code=201)
def create_question(payload: QuestionInput, owner=Depends(require_admin), db: Session = Depends(get_db)):
    source = db.get(m.SourceDocument, payload.source_document_id)
    if source is None:
        raise HTTPException(404, detail='source not found')
    validate_content(payload.content, payload.max_points, source.subject)
    q = m.Question(source_document_id=source.id, subject=source.subject)
    db.add(q); db.flush()
    version = m.QuestionVersion(question_id=q.id, version=1, stem=payload.stem,
        correct_answer=payload.reference_answer, kind='subjective', max_points=float(payload.max_points),
        p2_content=payload.content, p2_reviews=[], options=[], knowledge_ids=[])
    db.add(version); db.flush()
    if payload.attachment_id:
        attachment = db.get(m.SourceAttachment, payload.attachment_id)
        if attachment is None or attachment.source_document_id != source.id or attachment.owner_id != owner:
            raise HTTPException(422, detail='P2_CONFIRMED_ATTACHMENT_REQUIRED')
        from .private_files import load_blob
        load_blob(attachment)
        confirmation = payload.attachment_confirmation
        if confirmation is not None:
            if (confirmation.get('method') not in ('ai', 'human') or not confirmation.get('reviewer')
                    or confirmation.get('sha256') != attachment.sha256
                    or (confirmation.get('method') == 'ai' and not confirmation.get('model'))):
                raise HTTPException(422, detail='P2_ATTACHMENT_REVIEW_INVALID')
            attachment.status = 'confirmed'
            attachment.confirmed_at = m.now()
            attachment.confirmed_by = confirmation['method'] + ':' + confirmation['reviewer'][:30]
            version.p2_reviews = [dict(scope='attachment', reviewed_at=m.now().isoformat(), **confirmation)]
        if attachment.status != 'confirmed':
            raise HTTPException(422, detail='P2_CONFIRMED_ATTACHMENT_REQUIRED')
        db.add(m.ImportedQuestion(question_version_id=version.id, attachment_id=attachment.id))
    db.commit(); db.refresh(version)
    return dict(id=version.id, question_id=q.id, content_hash=p2.content_hash(version))


@router.post('/api/admin/p2/questions/{version_id}/content')
def set_content(version_id: str, payload: dict, owner=Depends(require_admin), db: Session = Depends(get_db)):
    version = db.scalar(select(m.QuestionVersion).where(m.QuestionVersion.id == version_id).with_for_update())
    if version is None:
        raise HTTPException(404, detail='version not found')
    if version.status == 'published':
        raise HTTPException(409, detail='P2_PUBLISHED_VERSION_IMMUTABLE')
    validate_content(payload, version.max_points, db.get(m.Question, version.question_id).subject)
    version.p2_content = payload
    version.status = 'draft'
    version.reviewed_by_human = False
    db.commit()
    return dict(id=version.id, content_hash=p2.content_hash(version))


@router.post('/api/admin/p2/questions/{version_id}/review')
def review(version_id: str, payload: ReviewInput, owner=Depends(require_admin), db: Session = Depends(get_db)):
    version = db.scalar(select(m.QuestionVersion).where(m.QuestionVersion.id == version_id).with_for_update())
    if version is None or not version.p2_content:
        raise HTTPException(404, detail='P2_VERSION_NOT_FOUND')
    if version.status == 'published':
        raise HTTPException(409, detail='P2_PUBLISHED_VERSION_IMMUTABLE')
    if payload.method == 'ai' and not payload.model:
        raise HTTPException(422, detail='P2_AI_MODEL_REQUIRED')
    p2.validate_rubric(version.p2_content, version.max_points)
    record = payload.model_dump()
    record.update(scope='content', content_hash=p2.content_hash(version), reviewed_at=m.now().isoformat())
    version.p2_reviews = [*(version.p2_reviews or []), record]
    # AI and human identities are distinct even when both routes use admin authentication.
    version.reviewed_by_human = payload.method == 'human' and payload.conclusion == 'approved'
    version.status = 'reviewed' if payload.conclusion == 'approved' else 'draft'
    db.commit()
    return record


@router.post('/api/admin/p2/questions/{version_id}/source-review')
def review_source(version_id: str, payload: SourceReviewInput, owner=Depends(require_admin), db: Session = Depends(get_db)):
    version = db.scalar(select(m.QuestionVersion).where(m.QuestionVersion.id == version_id).with_for_update())
    if version is None or not version.p2_content:
        raise HTTPException(404, detail='P2_VERSION_NOT_FOUND')
    if version.status == 'published':
        raise HTTPException(409, detail='P2_PUBLISHED_VERSION_IMMUTABLE')
    if payload.method == 'ai' and not payload.model:
        raise HTTPException(422, detail='P2_AI_MODEL_REQUIRED')
    source = db.get(m.SourceDocument, db.get(m.Question, version.question_id).source_document_id)
    link = db.get(m.ImportedQuestion, version.id)
    expected_hash = (version.p2_content.get('source_locator') or {}).get('source_sha256')
    if link is not None:
        attachment = db.get(m.SourceAttachment, link.attachment_id)
        from .private_files import load_blob
        load_blob(attachment)
        expected_hash = attachment.sha256
    if expected_hash != payload.sha256:
        raise HTTPException(422, detail='P2_SOURCE_HASH_MISMATCH')
    record = dict(scope='source', reviewed_at=m.now().isoformat(), **payload.model_dump())
    version.p2_reviews = [*(version.p2_reviews or []), record]
    source.verified = payload.applicable and payload.rights_status != 'unknown'
    source.rights_status = payload.rights_status
    source.source_url = payload.source_url
    db.commit()
    return record


@router.post('/api/admin/p2/questions/{version_id}/publish')
def publish(version_id: str, owner=Depends(require_admin), db: Session = Depends(get_db)):
    version = db.scalar(select(m.QuestionVersion).where(m.QuestionVersion.id == version_id).with_for_update())
    if version is None or not version.p2_content:
        raise HTTPException(404, detail='P2_VERSION_NOT_FOUND')
    source = db.get(m.SourceDocument, db.get(m.Question, version.question_id).source_document_id)
    if version.status != 'reviewed' or not p2.reviewed_content(version) or not source.verified or source.rights_status not in ('licensed', 'personal_use_reviewed'):
        raise HTTPException(409, detail='P2_CONTENT_OR_SOURCE_NOT_APPROVED')
    if version.p2_content.get('specialty') == 'math_function':
        link = db.get(m.ImportedQuestion, version.id)
        if link is None:
            raise HTTPException(409, detail='P2_CONFIRMED_ATTACHMENT_REQUIRED')
    require_import_integrity(db, version)
    version.status = 'published'; version.published_at = m.now()
    db.commit()
    return dict(id=version.id, status=version.status)


@router.get('/api/practice/p2/pool')
def pool(specialty: Specialty, student=Depends(require_student), db: Session = Depends(get_db)):
    versions = db.scalars(select(m.QuestionVersion).where(m.QuestionVersion.status == 'published',
        m.QuestionVersion.p2_content.is_not(None)).order_by(m.QuestionVersion.question_id, m.QuestionVersion.version.desc())).all()
    seen, output = set(), []
    for version in versions:
        if version.question_id in seen:
            continue
        seen.add(version.question_id)
        c = version.p2_content
        if not c or c.get('specialty') != specialty or not p2.reviewed_content(version):
            continue
        # Showing selection metadata does not expose protected stems or answers.
        output.append(dict(id=version.id, question_id=version.question_id,
            label=c.get('source_locator', {}).get('label') or c.get('source_locator', {}).get('chapter') or '专项训练题', pool=c.get('pool'),
            budget_seconds=c.get('budget_seconds'), index_entry_id=c.get('index_entry_id')))
    return output


@router.post('/api/practice/p2/sessions', status_code=201)
def create_session(payload: SessionInput, student=Depends(require_student), db: Session = Depends(get_db)):
    subject = 'math' if payload.specialty == 'math_function' else 'ethics'
    if (subject == 'ethics') != (payload.stage == 'open_book'):
        raise HTTPException(422, detail='P2_INVALID_STAGE')
    goal_id, source_id = payload.goal_id, payload.source_item_id
    if payload.stage in ('variation', 'timed'):
        previous = p2.owned_session(db, student, payload.predecessor_id)
        if (previous.status != 'sealed' or previous.p2_specialty != payload.specialty or
                previous.p2_stage != ('correction' if payload.stage == 'variation' else 'variation')):
            raise HTTPException(409, detail='P2_PREDECESSOR_REQUIRED')
        goal_id = (previous.p2_state or {}).get('goal_id')
        source_id = (previous.p2_state or {}).get('source_item_id')
    if goal_id:
        goal = db.get(m.Goal, goal_id)
        if goal is None or goal.learner_id != student or goal.subject != subject:
            raise HTTPException(404, detail='GOAL_NOT_FOUND')
    if payload.stage == 'correction':
        item = db.get(m.SchoolExamItem, source_id) if source_id else None
        exam = db.get(m.SchoolExam, item.school_exam_id) if item else None
        if (not exam or exam.learner_id != student or not item.confirmed_by_user or not item_matches_subject(exam, item, subject)
                or not valid_score(item.earned_points, item.max_points) or item.earned_points >= item.max_points):
            raise HTTPException(422, detail='P2_CONFIRMED_LOST_SCHOOL_ITEM_REQUIRED')
        if item.stem_state != 'confirmed' or not (item.stem_text or '').strip():
            raise HTTPException(409, detail='P2_CONFIRMED_SOURCE_STEM_REQUIRED')
    elif payload.stage == 'open_book' and source_id is not None:
        item = db.get(m.SchoolExamItem, source_id) if source_id else None
        exam = db.get(m.SchoolExam, item.school_exam_id) if item else None
        if (not exam or exam.learner_id != student or not exam.confirmed_by_user or not item.confirmed_by_user
                or not item_matches_subject(exam, item, 'ethics')
                or not valid_score(item.earned_points, item.max_points) or item.earned_points >= item.max_points):
            raise HTTPException(422, detail='P2_CONFIRMED_LOST_SCHOOL_ITEM_REQUIRED')
    if payload.stage != 'correction' and not payload.question_version_ids:
        raise HTTPException(422, detail='P2_QUESTIONS_REQUIRED')
    versions, logical = [], set()
    for version_id in ([] if payload.stage == 'correction' else payload.question_version_ids):
        version = db.get(m.QuestionVersion, version_id)
        c = version.p2_content if version else None
        if (not version or version.status != 'published' or not c or c.get('specialty') != payload.specialty
                or c.get('pool') != ('reserved' if payload.stage == 'timed' else 'training') or not p2.reviewed_content(version)):
            raise HTTPException(409, detail='P2_QUESTION_NOT_ELIGIBLE')
        p2.validate_rubric(c, version.max_points)
        if version.question_id in logical:
            raise HTTPException(422, detail='P2_DUPLICATE_LOGICAL_QUESTION')
        logical.add(version.question_id)
        if payload.stage == 'timed' and db.scalar(select(m.Exposure.id).where(m.Exposure.learner_id == student,
                m.Exposure.question_id == version.question_id).limit(1)):
            raise HTTPException(409, detail='P2_RESERVED_QUESTION_ALREADY_EXPOSED')
        versions.append(version)
    if payload.stage == 'timed' and sum(v.p2_content['budget_seconds'] for v in versions) != 1800:
        raise HTTPException(422, detail='P2_BUDGET_MUST_TOTAL_1800_SECONDS')
    session = m.PracticeSession(learner_id=student, subject=subject, purpose='training', status='paused',
        target_count=len(versions), composition_summary=dict(goal_id=goal_id, source_item_ids=[source_id] if source_id else []),
        p2_specialty=payload.specialty, p2_stage=payload.stage, p2_predecessor_id=payload.predecessor_id,
        p2_state=dict(goal_id=goal_id, source_item_id=source_id, used_ms=0), p2_revision=0)
    db.add(session); db.flush()
    for seq, version in enumerate(versions, 1):
        seen = db.scalar(select(m.Exposure.id).where(m.Exposure.learner_id == student,
            m.Exposure.question_id == version.question_id).limit(1)) is not None
        exposure = m.Exposure(learner_id=student, question_id=version.question_id,
            question_version_id=version.id, purpose='training', is_unseen_at_exposure=True if payload.stage == 'timed' else not seen)
        db.add(exposure)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            raise HTTPException(409, detail='P2_EXPOSURE_CONFLICT')
        db.add(m.PracticeSessionItem(session_id=session.id, seq=seq, question_id=version.question_id,
            question_version_id=version.id, exposure_id=exposure.id, selection_reason='P2 ' + payload.stage,
            target_knowledge_codes=[], p2_budget_seconds=version.p2_content['budget_seconds'], p2_draft={}))
    db.commit()
    return p2.serialize(db, session)


@router.get('/api/practice/p2/sessions')
def list_sessions(subject: str | None = None, student=Depends(require_student), db: Session = Depends(get_db)):
    query = select(m.PracticeSession).where(m.PracticeSession.learner_id == student, m.PracticeSession.p2_specialty.is_not(None))
    if subject:
        query = query.where(m.PracticeSession.subject == subject)
    return [get_session(s.id, student, db) for s in db.scalars(query.order_by(m.PracticeSession.created_at.desc())).all()]


@router.get('/api/practice/p2/sessions/{session_id}')
def get_session(session_id: str, student=Depends(require_student), db: Session = Depends(get_db)):
    session = p2.owned_session(db, student, session_id)
    if session.status == 'active':
        state = dict(session.p2_state or {}); old = session.p2_revision
        p2.settle(db, session, state, p2.clock_ms())
        if session.status != 'sealed':
            session.status = 'paused'; state.update(lease_start_ms=None, lease_until_ms=None)
        p2.save_state(db, session, state, old)
    return p2.serialize(db, session)


@router.post('/api/practice/p2/sessions/{session_id}/action')
def action(session_id: str, payload: ActionInput, student=Depends(require_student), db: Session = Depends(get_db)):
    session = p2.owned_session(db, student, session_id, payload.expected_revision)
    if session.status == 'sealed':
        if payload.action == 'seal':
            return p2.serialize(db, session)
        raise HTTPException(409, detail='P2_SESSION_SEALED')
    state, old, at = dict(session.p2_state or {}), session.p2_revision, p2.clock_ms()
    p2.settle(db, session, state, at)
    if session.status == 'sealed':
        p2.save_state(db, session, state, old)
        return p2.serialize(db, session)
    if payload.action == 'seal':
        if session.p2_stage == 'correction':
            correction = state.get('source_correction', {})
            if not correction.get('answer', '').strip() or not correction.get('error_reason', '').strip():
                raise HTTPException(422, detail='P2_SOURCE_CORRECTION_REQUIRED')
        if session.p2_stage != 'timed':
            for item in p2.items_for(db, session):
                draft = item.p2_draft or {}
                if not draft.get('answer', '').strip():
                    raise HTTPException(422, detail='P2_ANSWER_REQUIRED')
                if session.p2_stage == 'correction' and not draft.get('error_reason', '').strip():
                    raise HTTPException(422, detail='P2_ERROR_REASON_REQUIRED')
                if session.p2_stage == 'open_book' and any(not draft.get('ethics_steps', {}).get(k, '').strip() for k in p2.ETHICS_KEYS):
                    raise HTTPException(422, detail='P2_FOUR_STEPS_REQUIRED')
        p2.freeze(db, session, state, at)
    elif payload.action == 'pause':
        session.status = 'paused'; state.update(lease_start_ms=None, lease_until_ms=None)
    else:
        if payload.action == 'renew' and session.status != 'active':
            # An expired lease requires an explicit resume; a background heartbeat cannot restart it.
            p2.save_state(db, session, state, old)
            raise HTTPException(409, detail='P2_EXPLICIT_RESUME_REQUIRED')
        session.status = 'active'
        if session.p2_stage == 'timed':
            state.update(lease_start_ms=at, lease_until_ms=at + min(p2.LEASE_MS, p2.BUDGET_MS - state.get('used_ms', 0)))
    p2.save_state(db, session, state, old)
    return p2.serialize(db, session)


@router.post('/api/practice/p2/sessions/{session_id}/draft')
def save_draft(session_id: str, payload: DraftInput, student=Depends(require_student), db: Session = Depends(get_db)):
    session = p2.owned_session(db, student, session_id, payload.expected_revision)
    state, old, at = dict(session.p2_state or {}), session.p2_revision, p2.clock_ms()
    p2.settle(db, session, state, at)
    if session.status == 'sealed':
        if session.p2_revision == old and session.p2_state != state:
            p2.save_state(db, session, state, old)
        raise HTTPException(409, detail='P2_SESSION_SEALED')
    if session.p2_stage == 'timed' and session.status != 'active':
        p2.save_state(db, session, state, old)
        raise HTTPException(409, detail='P2_EXPLICIT_RESUME_REQUIRED')
    if session.p2_stage == 'correction' and payload.item_id == 'source':
        state['source_correction'] = dict(answer=payload.answer, error_reason=payload.error_reason, received_at_ms=at)
        p2.save_state(db, session, state, old)
        return p2.serialize(db, session)
    item = next((i for i in p2.items_for(db, session) if i.id == payload.item_id), None)
    if item is None:
        raise HTTPException(404, detail='P2_ITEM_NOT_FOUND')
    if set(payload.ethics_steps) - set(p2.ETHICS_KEYS):
        raise HTTPException(422, detail='P2_INVALID_ETHICS_STEP')
    item.p2_draft = dict(answer=payload.answer, error_reason=payload.error_reason,
        ethics_steps=payload.ethics_steps, received_at_ms=at)
    p2.save_state(db, session, state, old)
    return p2.serialize(db, session)


@router.post('/api/practice/p2/sessions/{session_id}/self-check', status_code=201)
def self_check(session_id: str, payload: CheckInput, student=Depends(require_student), db: Session = Depends(get_db)):
    session = p2.owned_session(db, student, session_id)
    if session.status != 'sealed':
        raise HTTPException(403, detail='P2_ANSWERS_LOCKED_UNTIL_SEALED')
    item = next((i for i in p2.items_for(db, session) if i.id == payload.item_id), None)
    if item is None:
        raise HTTPException(404, detail='P2_ITEM_NOT_FOUND')
    version = db.get(m.QuestionVersion, item.question_version_id)
    steps = p2.validate_rubric(version.p2_content or {}, version.max_points)
    if payload.rubric_hash != p2.content_hash(version):
        raise HTTPException(409, detail='P2_RUBRIC_VERSION_MISMATCH')
    if set(payload.scores) != {s['id'] for s in steps}:
        raise HTTPException(422, detail='P2_ALL_VALID_STEPS_REQUIRED')
    earned = Decimal(0)
    for step in steps:
        value = p2.decimal_points(payload.scores[step['id']])
        if value > p2.decimal_points(step['max_points']):
            raise HTTPException(422, detail='P2_STEP_SCORE_OUT_OF_RANGE')
        if not (item.p2_draft or {}).get('answer', '').strip() and value != 0:
            raise HTTPException(422, detail='P2_UNANSWERED_MUST_SCORE_ZERO')
        earned += value
    attempt = db.scalar(select(m.AnswerAttempt).where(m.AnswerAttempt.exposure_id == item.exposure_id))
    if attempt is None:
        raise HTTPException(409, detail='P2_FROZEN_ATTEMPT_REQUIRED')
    if db.scalar(select(m.SelfAssessment.id).where(m.SelfAssessment.attempt_id == attempt.id)):
        raise HTTPException(409, detail='SELF_ASSESSMENT_ALREADY_RECORDED')
    db.add(m.SelfAssessment(attempt_id=attempt.id, learner_id=student, self_earned_points=float(earned),
        max_points=version.max_points, scoring_origin='p2_training_self_check',
        p2_step_scores={k: str(v) for k, v in payload.scores.items()}, p2_rubric_hash=payload.rubric_hash))
    try:
        db.commit()
    except IntegrityError:
        db.rollback(); raise HTTPException(409, detail='SELF_ASSESSMENT_ALREADY_RECORDED')
    return p2.serialize(db, session)
