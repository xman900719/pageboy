"""PLAN-P0：仅在临时测试库使用虚构测试数据，验证证据安全归集。"""
from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from shutong import models as m
from shutong.database import Base
from shutong.guidance import Evidence, compute_knowledge_mastery
from shutong.learning_api import get_evidence, _get_mapped_evidence
from shutong.taxonomy_bridge import load_candidate_contracts


@pytest.fixture
def db():
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def exam(db, subject='all', learner='owner'):
    row = m.SchoolExam(subject=subject, learner_id=learner, exam_date=date(2026, 1, 1),
                       title='虚构测试数据', earned_points=80, max_points=100, confirmed_by_user=True)
    db.add(row)
    db.flush()
    return row


def school_item(db, parent, label, code, confirmed=True, maximum=4):
    row = m.SchoolExamItem(school_exam_id=parent.id, question_label=label, knowledge_id=code,
                          earned_points=2, max_points=maximum, confirmed_by_user=confirmed,
                          scoring_origin='manual_entry')
    db.add(row)
    db.flush()
    return row


@pytest.mark.parametrize('subject,label', [('math', '数学·1'), ('chinese', '语文·1'),
                                         ('english', '英语·1'), ('physics', '物理·1')])
def test_all_subject_isolation_and_growth(db, subject, label):
    code = load_candidate_contracts(subject)[0]['code']
    row = school_item(db, exam(db), label, code)
    evidence = get_evidence(db, 'owner', subject)
    assert [(e.source_event_id, e.knowledge_id, e.earned_points, e.max_points) for e in evidence] == [(row.id, code, 2, 4)]
    for other in {'math', 'chinese', 'english', 'physics'} - {subject}:
        assert get_evidence(db, 'owner', other) == []
    assert get_evidence(db, 'owner', subject, include_school_items=False) == []
    mapped = _get_mapped_evidence(db, 'owner', subject, {code})
    assert len(mapped) == 1 and mapped[0].source_event_id == row.id
    mastery = compute_knowledge_mastery([{'code': code, 'name': '虚构测试数据'}], mapped)
    assert mastery[0]['sample_size'] == 1


@pytest.mark.parametrize('label,code,confirmed,maximum', [
    ('第1题', 'unknown', True, 4), ('数学·1', 'math.x', False, 4),
    ('语文·1', 'math.x', True, 4), ('数学·1', 'math.x', True, 0),
    ('数学·1', 'math.x', True, float('inf')),
])
def test_unsafe_school_items_excluded(db, label, code, confirmed, maximum):
    school_item(db, exam(db), label, code, confirmed, maximum)
    for subject in ('math', 'chinese', 'english', 'physics'):
        assert get_evidence(db, 'owner', subject) == []


def test_single_subject_totals_and_owner(db):
    parent = exam(db, 'math')
    assert get_evidence(db, 'owner', 'math') == []
    assert get_evidence(db, 'owner', 'chinese') == []
    row = school_item(db, parent, '第1题', 'math.arithmetic')
    school_item(db, exam(db, learner='other'), '数学·1', 'math.arithmetic')
    assert [e.source_event_id for e in get_evidence(db, 'owner', 'math')] == [row.id]
    assert get_evidence(db, 'owner', 'chinese') == []


@pytest.mark.parametrize('links,expected', [
    ([], ['math.legacy']),
    ([('core', 'approved', 0, 'math')], ['math.core0']),
    ([('core', 'approved', 0, 'math'), ('aux', 'approved', 0, 'math')], ['math.core0']),
    ([('core', 'approved', 0, 'math'), ('core', 'approved', 0, 'math')], []),
    ([('aux', 'approved', 0, 'math')], []),
    ([('core', 'pending', 0, 'math')], []),
    ([('core', 'rejected', 0, 'math')], []),
    ([('core', 'approved', 1, 'math')], []),
    ([('core', 'approved', 0, 'chinese')], []),
])
def test_reviewed_core_only(db, links, expected):
    source = m.SourceDocument(title='虚构测试数据', subject='math', rights_status='personal_use_reviewed', verified=True)
    db.add(source); db.flush()
    question = m.Question(source_document_id=source.id, subject='math')
    db.add(question); db.flush()
    version = m.QuestionVersion(question_id=question.id, version=1, stem='虚构测试数据', correct_answer='A', knowledge_ids=['math.legacy'])
    db.add(version); db.flush()
    exposure = m.Exposure(question_id=question.id, question_version_id=version.id, purpose='evaluation', is_unseen_at_exposure=True)
    db.add(exposure); db.flush()
    db.add(m.AnswerAttempt(client_attempt_id='test', exposure_id=exposure.id, question_version_id=version.id,
                           answer='A', earned_points=1, max_points=2, scoring_origin='reviewed_answer_key', hints_used=True))
    for i, (role, status, sub_index, subject) in enumerate(links):
        node = m.KnowledgeNode(subject=subject, code=f'{subject}.{role}{i}')
        db.add(node); db.flush()
        db.add(m.QuestionKnowledgeLink(question_version_id=version.id, node_id=node.id, node_version=1,
                                      role=role, review_status=status, sub_index=sub_index))
    db.flush()
    evidence = get_evidence(db, 'owner', 'math')
    assert [e.knowledge_id for e in evidence] == expected
    version.knowledge_ids = ['math.legacy', 'math.second']
    db.flush()
    assert [e.knowledge_id for e in get_evidence(db, 'owner', 'math')] == (expected if links else [])
    if evidence:
        assert (evidence[0].earned_points, evidence[0].max_points, evidence[0].independent, evidence[0].is_first_exposure) == (1, 2, False, True)


def test_split_mapping_never_duplicates_score(db):
    evidence = Evidence('event', 'version', 'math.num.real', 1, 2, True, True)
    codes = {c['code'] for c in load_candidate_contracts('math')}
    assert _get_mapped_evidence(db, 'owner', 'math', codes, raw_evidence=[evidence]) == []


def test_all_totals_and_code_inference(db):
    parent = exam(db)
    for subject in ('math', 'chinese', 'english', 'physics'):
        assert get_evidence(db, 'owner', subject) == []
    row = school_item(db, parent, '第1题', 'english.reading')
    assert [e.source_event_id for e in get_evidence(db, 'owner', 'english')] == [row.id]
    assert get_evidence(db, 'owner', 'math') == []
