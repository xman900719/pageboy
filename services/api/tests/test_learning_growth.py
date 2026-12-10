"""P1 isolated temporary database tests; all records are 虚构测试数据."""
from datetime import date
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from shutong import models as m
from shutong.database import Base, get_db
from shutong.main import app
from shutong.learning_growth import subject_score, school_facts


@pytest.fixture
def db():
    engine = create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def exam(db, subject='all', learner='owner', score=400, confirmed=True):
    obj = m.SchoolExam(learner_id=learner, subject=subject, title='虚构测试数据',
        exam_date=date(2026,1,1), earned_points=score, max_points=500 if subject=='all' else 100,
        confirmed_by_user=confirmed)
    db.add(obj); db.flush()
    return obj


@pytest.mark.parametrize('subject', ['math','chinese','english','physics','ethics'])
def test_subject_totals_never_invented(db, subject):
    all_exam = exam(db)
    assert subject_score(db,all_exam,subject) == (None,None,False)
    zero = exam(db,subject,score=0)
    assert subject_score(db,zero,subject) == (0,100,True)
    facts, opportunities = school_facts(db,'owner',subject,{})
    assert len(facts)==2 and opportunities==[]
    assert next(f for f in facts if f['exam_id']==all_exam.id)['earned_points'] is None
    exam(db,subject,learner='someone_else')
    assert len(school_facts(db,'owner',subject,{})[0])==2


def test_confirmed_report_subject_and_conflict(db):
    parent=exam(db)
    def report(score):
        db.add(m.SchoolExamReport(learner_id='owner',sha256=str(score),filename='虚构测试数据',media_type='application/pdf',byte_size=1,storage_key='fake',source_ref='虚构测试数据',
            linked_exam_ids=[{'exam_id':parent.id}],subjects=[{'subject':'math','score':score,'max_score':100,'confirmed_by_user':True}]))
        db.flush()
    report(0)
    assert subject_score(db,parent,'math')==(0,100,True)
    report(20)
    assert subject_score(db,parent,'math')==(None,None,False)


def test_opportunities_isolated_and_raw_not_prediction(db):
    parent=exam(db)
    for label,code,confirmed in [('数学·1','math.algebra',True),('语文·1','chinese.read',True),('数学·2','math.algebra',False)]:
        db.add(m.SchoolExamItem(school_exam_id=parent.id,question_label=label,knowledge_id=code,earned_points=1,max_points=4,confirmed_by_user=confirmed,scoring_origin='manual_entry'))
    db.flush()
    _,opportunities=school_facts(db,'owner','math',{})
    assert len(opportunities)==1 and opportunities[0]['sample_count']==1
    record=opportunities[0]['records'][0]
    assert (record['earned_points'],record['max_points'])==(1,4)
    assert 'stem_text' not in record and 'student_answer_text' not in record


@pytest.mark.parametrize('subject',['math','chinese','english','physics','ethics'])
def test_goal_and_growth_five_subjects(client,student_auth,subject):
    response=client.post('/api/goals',headers=student_auth,json={'subject':subject,'target_points':80,'max_points':100,'minutes_per_day':20})
    assert response.status_code==201,response.text
    goal=response.json()
    response=client.get('/api/growth/status',headers=student_auth,params={'subject':subject})
    assert response.status_code==200,response.text
    growth=response.json()
    assert growth['current_goal']['id']==goal['id']
    assert growth['school_exams']==[] and growth['progress_records']==[]
    assert growth['evidence_gaps']
    for other in {'math','chinese','english','physics','ethics'}-{subject}:
        assert client.get('/api/growth/status',headers=student_auth,params={'subject':other}).json()['current_goal'] is None


def test_session_context_rejects_other_goal_before_question_selection(client,student_auth):
    goal=client.post('/api/goals',headers=student_auth,json={'subject':'english','target_points':80,'max_points':100,'minutes_per_day':20}).json()
    response=client.post('/api/practice/sessions',headers=student_auth,json={'subject':'math','goal_id':goal['id']})
    assert response.status_code==404
    response=client.post('/api/practice/sessions',headers=student_auth,json={'subject':'math','source_item_ids':['not-owned']})
    assert response.status_code==404


def test_context_persists_across_sessions_and_goal_versions(client, student_auth, admin_auth):
    from test_learning_loop_and_tutor import _publish_mapped_questions
    from shutong.learning_api import _load_effective_knowledge_nodes
    with next(app.dependency_overrides[get_db]()) as session:
        code = _load_effective_knowledge_nodes(session, 'math')[0][0]['code']
    _publish_mapped_questions(client, admin_auth, [{'stem':'虚构测试数据：关联追踪', 'knowledge_ids':[code]}])
    goal = client.post('/api/goals', headers=student_auth, json={'subject':'math','target_points':80,'max_points':100,'minutes_per_day':20}).json()
    with next(app.dependency_overrides[get_db]()) as session:
        parent = exam(session, subject='math', score=70)
        item = m.SchoolExamItem(school_exam_id=parent.id,question_label='1',knowledge_id=code,earned_points=1,max_points=4,confirmed_by_user=True,scoring_origin='manual_entry')
        session.add(item);session.commit();item_id=item.id
    payload={'subject':'math','goal_id':goal['id'],'source_item_ids':[item_id], 'focus_knowledge_code':code,'target_count':1}
    first=client.post('/api/practice/sessions',headers=student_auth,json=payload)
    assert first.status_code==201, first.text
    client.post('/api/goals',headers=student_auth,json={'subject':'math','target_points':90,'max_points':100,'minutes_per_day':20})
    restored=client.get('/api/practice/sessions/'+first.json()['id'],headers=student_auth).json()
    assert restored['goal_id']==goal['id'] and restored['source_item_ids']==[item_id]
    second=client.post('/api/practice/sessions',headers=student_auth,json=payload)
    assert second.status_code==201, second.text
    assert second.json()['goal_id']==goal['id'] and second.json()['source_item_ids']==[item_id]


@pytest.mark.parametrize('code,expected', [
    ('chinese.base.phonetics', 'chinese_cand.base.phonetics'),
    ('math.num.real', None),
    ('ethics.unreviewed', None),
])
def test_opportunity_practice_requires_unique_reviewed_node(db, code, expected):
    subject = code.split('.')[0]
    parent = exam(db, subject, score=10)
    db.add(m.SchoolExamItem(school_exam_id=parent.id, question_label='1',
        knowledge_id=code, earned_points=1, max_points=4,
        confirmed_by_user=True, scoring_origin='manual_entry'))
    db.flush()
    names = {'chinese_cand.base.phonetics': '字音', 'math_cand.num.real': '实数'}
    _, opportunities = school_facts(db, 'owner', subject, names)
    assert opportunities[0]['knowledge_id'] == code
    assert opportunities[0]['practice_knowledge_code'] == expected


def test_legacy_opportunity_starts_persisted_focused_practice(client, student_auth, admin_auth):
    from test_learning_loop_and_tutor import _publish_mapped_questions
    current = 'math_cand.ineq.linear'
    _publish_mapped_questions(client, admin_auth, [
        {'stem': '虚构测试数据：旧码失分后的专项练习', 'knowledge_ids': [current]},
    ])
    with next(app.dependency_overrides[get_db]()) as session:
        parent = exam(session, subject='math', score=70)
        item = m.SchoolExamItem(school_exam_id=parent.id, question_label='1',
            knowledge_id='math.ineq', earned_points=1, max_points=4,
            confirmed_by_user=True, scoring_origin='manual_entry')
        session.add(item); session.commit(); item_id = item.id
    growth = client.get('/api/growth/status?subject=math', headers=student_auth).json()
    opportunity = growth['opportunities'][0]
    assert opportunity['practice_knowledge_code'] == current
    response = client.post('/api/practice/sessions', headers=student_auth, json={
        'subject': 'math', 'focus_knowledge_code': opportunity['practice_knowledge_code'],
        'source_item_ids': [item_id], 'target_count': 1,
    })
    assert response.status_code == 201, response.text
    restored = client.get('/api/practice/sessions/' + response.json()['id'], headers=student_auth).json()
    assert restored['source_item_ids'] == [item_id]
    assert restored['focus_knowledge_code'] == current


def test_growth_mapping_pending_is_not_zero_statistics(client, student_auth):
    result = client.get('/api/growth/status?subject=ethics', headers=student_auth)
    assert result.status_code == 200
    data = result.json()
    assert data['knowledge_status'] == 'mapping_pending'
    assert data['summary_counts'] is None
    assert data['strengths'] == [] and data['domain_radar'] == []


def test_growth_existing_system_distinguishes_no_evidence(client, student_auth):
    data = client.get('/api/growth/status?subject=math', headers=student_auth).json()
    assert data['knowledge_status'] in {'no_evidence', 'mapping_pending'}
    if data['knowledge_status'] == 'no_evidence':
        assert data['summary_counts'] is not None
        assert data['summary_counts']['mastered_count'] == 0


def test_scope_excluded_school_items_not_learning_opportunities_or_observation(db):
    from shutong.effect_observation_api import _collect_school_items
    from shutong.k12100_incremental_backfill import is_scope_excluded_label
    parent = exam(db, 'english', score=80)
    for label, excluded in [('英语·3', True), ('英语·21', False), ('英语·4', True)]:
        db.add(m.SchoolExamItem(school_exam_id=parent.id, question_label=label,
            knowledge_id='english_cand.numeral.rules', earned_points=2 if label.endswith('4') else 0,
            max_points=2, confirmed_by_user=True, scope_excluded=excluded, scoring_origin='manual_entry'))
    db.flush()
    facts, opportunities = school_facts(db, 'owner', 'english', {})
    assert facts[0]['earned_points'] == 80
    assert [r['question_label'] for o in opportunities for r in o['records']] == ['英语·21']
    lost, all_items = _collect_school_items(db, 'owner', 'english')
    assert [r.question_label for r in lost] == ['英语·21']
    assert [r.question_label for r in all_items] == ['英语·21']
    assert is_scope_excluded_label('英语', '听力第3题')
    assert not is_scope_excluded_label('英语', '英语·21')
