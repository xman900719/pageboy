"""P2 behavior tests use synthetic data exclusively in temporary fixture databases."""
import copy
from datetime import date
from decimal import Decimal
import pytest
from sqlalchemy import select
from shutong import models as m, special_training as p2
from shutong.database import get_db
from shutong.main import app
from fastapi import HTTPException


def db_for():
    return next(app.dependency_overrides[get_db]())


def content(pool='training', budget=900, maximum='10'):
    return dict(specialty='math_function', pool=pool, budget_seconds=budget,
        source_locator={'label': '虚构测试函数题'}, rubric=dict(version='1',basis='project_training',
        parts=[dict(id='all',max_points=maximum)],steps=[dict(id='s',part_id='all',requirement='推导过程',
            max_points=maximum,equivalent='接受等价推导',omission='缺必要理由')]))


def fixture_session(client, student_auth, stage='timed', maximum=10, n=2):
    with db_for() as db:
        source=m.SourceDocument(title='虚构测试',subject='math',verified=True,rights_status='personal_use_reviewed')
        db.add(source);db.flush()
        previous=m.PracticeSession(learner_id='owner',subject='math',purpose='training',status='sealed',target_count=0,
            p2_specialty='math_function',p2_stage='variation',p2_revision=0,p2_state={})
        db.add(previous);db.flush()
        ids=[]
        for index in range(n):
            item_maximum = maximum[index] if isinstance(maximum, list) else maximum
            q=m.Question(source_document_id=source.id,subject='math');db.add(q);db.flush()
            v=m.QuestionVersion(question_id=q.id,version=1,stem='虚构测试函数题',correct_answer='独立推导',kind='subjective',
                max_points=item_maximum,status='published',p2_content=content('reserved',1800//n,str(item_maximum)),p2_reviews=[])
            db.add(v);db.flush();v.p2_reviews=[dict(method='ai',model='synthetic',conclusion='approved',content_hash=p2.content_hash(v))];ids.append(v.id)
        db.commit();previous_id=previous.id
    r=client.post('/api/practice/p2/sessions',headers=student_auth,json=dict(specialty='math_function',stage=stage,
        predecessor_id=previous_id,question_version_ids=ids))
    assert r.status_code==201,r.text
    return r.json()


def action(client, auth, session, act):
    r=client.post(f"/api/practice/p2/sessions/{session['id']}/action",headers=auth,
                  json=dict(action=act,expected_revision=session['revision']))
    assert r.status_code==200,r.text
    return r.json()


def draft(client, auth, session, index=0, answer='已保存推导'):
    r=client.post(f"/api/practice/p2/sessions/{session['id']}/draft",headers=auth,
        json=dict(item_id=session['items'][index]['id'],answer=answer,expected_revision=session['revision']))
    assert r.status_code==200,r.text
    return r.json()


@pytest.mark.parametrize('earned,passed',[('84.99',False),('85',True),('85.01',True),('84.995',None)])
def test_decimal_boundary(earned,passed):
    if passed is None:
        with pytest.raises(HTTPException):p2.decimal_points(earned)
    else:
        assert (p2.decimal_points(earned)*100>=Decimal(100)*85)==passed


def test_short_lease_pause_refresh_and_freeze(client,student_auth,monkeypatch):
    at=[1000000];monkeypatch.setattr(p2,'clock_ms',lambda:at[0])
    session=fixture_session(client,student_auth)
    assert all('reference_answer' not in i and 'rubric' not in i for i in session['items'])
    session=action(client,student_auth,session,'resume')
    assert session['lease_until']==at[0]+30000
    session=draft(client,student_auth,session)
    at[0]+=11000
    session=action(client,student_auth,session,'pause')
    assert session['used_ms']==11000
    at[0]+=100000
    session=action(client,student_auth,session,'resume')
    at[0]+=100000

    session=client.get(f"/api/practice/p2/sessions/{session['id']}",headers=student_auth).json()
    assert session['used_ms']==41000 and session['status']=='paused'
    session=action(client,student_auth,session,'resume')
    with db_for() as db:
        row=db.get(m.PracticeSession,session['id']);state=dict(row.p2_state);state['used_ms']=1799000;row.p2_state=state;db.commit()
    at[0]+=1000
    r=client.post(f"/api/practice/p2/sessions/{session['id']}/draft",headers=student_auth,
        json=dict(item_id=session['items'][0]['id'],answer='迟到覆盖',expected_revision=session['revision']))
    assert r.status_code==409
    session=client.get(f"/api/practice/p2/sessions/{session['id']}",headers=student_auth).json()
    assert session['status']=='sealed' and session['used_ms']==1800000
    assert session['items'][0]['draft']=='已保存推导'
    assert session['items'][0]['reference_answer']=='独立推导'
    with db_for() as db:
        attempts=db.scalars(select(m.AnswerAttempt)).all()
        assert len(attempts)==2 and {a.answer for a in attempts}=={'已保存推导',''}
        assert all(a.earned_points is None and a.hints_used for a in attempts)


def test_weighted_partial_zero_and_invalid_checks(client,student_auth,monkeypatch):
    session=fixture_session(client,student_auth,maximum=100)
    session=action(client,student_auth,session,'resume')
    session=draft(client,student_auth,session,0)
    session=draft(client,student_auth,session,1)
    session=action(client,student_auth,session,'seal')
    def check(item,scores):
        return client.post(f"/api/practice/p2/sessions/{session['id']}/self-check",headers=student_auth,
                          json=dict(item_id=item['id'],scores=scores,rubric_hash=item['rubric_hash']))
    assert not session['result']['complete'] and session['result']['passed'] is None
    assert check(session['items'][0],{'bogus':'85'}).status_code==422
    assert check(session['items'][0],{'s':'101'}).status_code==422
    assert check(session['items'][0],{'s':'-1'}).status_code==422
    assert check(session['items'][0],{'s':'84.99'}).status_code==201
    r=check(session['items'][1],{'s':'85'});assert r.status_code==201,r.text
    assert r.json()['result']['earned']=='169.99' and r.json()['result']['passed'] is False
    assert r.json()['result']['missing_steps']
    with db_for() as db:
        assert all(a.earned_points is None for a in db.scalars(select(m.AnswerAttempt)))


def test_answer_isolation_cross_version_and_old_apis(client,student_auth,auth,published,monkeypatch):
    session=fixture_session(client,student_auth)
    with db_for() as db:
        item=db.get(m.PracticeSessionItem,session['items'][0]['id']);v=db.get(m.QuestionVersion,item.question_version_id)
        old=m.QuestionVersion(question_id=v.question_id,version=2,stem='虚构旧版',correct_answer='秘密答案',kind='subjective',max_points=10,status='published')
        db.add(old);db.flush();exp=m.Exposure(learner_id='owner',question_id=v.question_id,question_version_id=old.id,purpose='training',is_unseen_at_exposure=False)
        db.add(exp);db.flush();attempt=m.AnswerAttempt(learner_id='owner',exposure_id=exp.id,question_version_id=old.id,
            client_attempt_id='legacy-cross',answer='wrong',earned_points=0,max_points=10,scoring_origin='reviewed_answer_key',hints_used=False)
        db.add(attempt);db.flush();tutor=m.AiTutorSession(learner_id='owner',attempt_id=attempt.id,question_version_id=old.id);db.add(tutor);db.commit();aid=attempt.id;tid=tutor.id;exp_id=item.exposure_id
    for path in (f'/api/practice/attempts/{aid}/reference',f'/api/tutor/attempts/{aid}'):
        assert client.get(path,headers=student_auth).status_code==403
    assert client.post(f'/api/tutor/attempts/{aid}/start',headers=student_auth).status_code==403
    assert client.post(f'/api/tutor/sessions/{tid}/message',headers=student_auth,json={'content':'hint'}).status_code==403
    assert aid not in str(client.get('/api/practice/wrong-attempts?subject=math',headers=student_auth).json())
    assert client.post('/api/practice/attempts',headers=student_auth,json={'exposure_id':exp_id,'answer':'绕过','client_attempt_id':'bypass'}).status_code==403
    assert client.post(f"/api/practice/sessions/{session['id']}/complete",headers=student_auth).status_code==409

    assert client.get('/api/practice/next?subject=math',headers=student_auth).status_code==200
    session=action(client,student_auth,session,'seal')
    assert client.get(f'/api/practice/attempts/{aid}/reference',headers=student_auth).status_code==200
    assert client.post(f"/api/practice/attempts/{session['items'][0]['attempt_id']}/self-assessment",headers=student_auth,json={'self_earned_points':10}).status_code==403


def test_rubric_part_conservation():
    c=content();p2.validate_rubric(c,10)
    c['rubric']['steps'][0]['max_points']='9'
    with pytest.raises(HTTPException):p2.validate_rubric(c,10)


def new_math_version(client, auth, *, with_attachment=True, verified=True, rights='personal_use_reviewed'):
    from test_ingestion import upload, synthetic_docx
    source=client.post('/api/admin/p2/sources',headers=auth,json=dict(title='虚构测试题源',subject='math',verified=verified,rights_status=rights)).json()['id']
    payload=dict(source_document_id=source,stem='虚构函数题',reference_answer='虚构推导',max_points=10,content=content())
    if with_attachment:
        result=upload(client,auth,source,data=synthetic_docx(),media_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document',filename='synthetic.docx')
        assert result.status_code==201,result.text
        attachment=result.json()
        payload.update(attachment_id=attachment['id'],attachment_confirmation=dict(method='ai',reviewer='synthetic-AI',model='synthetic-model',sha256=attachment['sha256']))
    result=client.post('/api/admin/p2/questions',headers=auth,json=payload)
    assert result.status_code==201,result.text
    version_id=result.json()['id']
    if with_attachment and verified:
        review=client.post(f'/api/admin/p2/questions/{version_id}/source-review',headers=auth,json=dict(
            method='ai',reviewer='synthetic-AI',model='synthetic-model',source_url='local://synthetic',
            rights_status=rights,rights_basis='虚构测试个人使用依据',applicability_note='虚构测试',applicable=True,
            sha256=attachment['sha256']))
        assert review.status_code==200,review.text
    return version_id


def review_payload(method='ai',conclusion='approved'):
    return dict(method=method,reviewer='synthetic-AI' if method=='ai' else 'synthetic-human',model='synthetic-model' if method=='ai' else None,
                conclusion=conclusion,issues=[],resolution='虚构测试处理',derivation='虚构测试独立推导',scoring_basis='项目训练规则')


def test_review_identity_latest_decision_and_content_invalidation(client,auth):
    version_id=new_math_version(client,auth)
    url=f'/api/admin/p2/questions/{version_id}'
    assert client.post(url+'/review',headers=auth,json=review_payload()).status_code==200
    with db_for() as db:
        version=db.get(m.QuestionVersion,version_id)
        assert version.reviewed_by_human is False
        assert version.p2_reviews[0]['scope']=='attachment'
        assert version.p2_reviews[0]['method']=='ai'
        assert version.p2_reviews[1]['scope']=='source'
    assert client.post(url+'/review',headers=auth,json=review_payload(conclusion='rejected')).status_code==200
    assert client.post(url+'/publish',headers=auth).status_code==409
    assert client.post(url+'/review',headers=auth,json=review_payload()).status_code==200
    changed=content();changed['rubric']['steps'][0]['requirement']='改动推导要求'
    assert client.post(url+'/content',headers=auth,json=changed).status_code==200
    assert client.post(url+'/publish',headers=auth).status_code==409
    assert client.post(url+'/review',headers=auth,json=review_payload(method='human')).status_code==200
    with db_for() as db:
        version=db.get(m.QuestionVersion,version_id);assert version.reviewed_by_human is True
        assert len(version.p2_reviews)==6
    assert client.post(url+'/publish',headers=auth).status_code==200
    assert client.post(url+'/content',headers=auth,json=content()).status_code==409
    assert client.post(f'/api/admin/questions/{version_id}/review',headers=auth).status_code==409
    assert client.post(f'/api/admin/questions/{version_id}/publish',headers=auth).status_code==409


@pytest.mark.parametrize('with_attachment,verified,rights',[(False,True,'licensed'),(True,False,'licensed'),(True,True,'unknown')])
def test_p2_source_attachment_rights_gates(client,auth,with_attachment,verified,rights):
    version_id=new_math_version(client,auth,with_attachment=with_attachment,verified=verified,rights=rights)
    url=f'/api/admin/p2/questions/{version_id}'
    assert client.post(url+'/review',headers=auth,json=review_payload()).status_code==200
    assert client.post(url+'/publish',headers=auth).status_code==409


@pytest.mark.parametrize('locator',['invalid',[],0])
def test_invalid_locator_fails_without_partial_question(client,auth,locator):
    source=client.post('/api/admin/p2/sources',headers=auth,json=dict(title='虚构测试题源',subject='math')).json()['id']
    c=content();c['source_locator']=locator
    result=client.post('/api/admin/p2/questions',headers=auth,json=dict(source_document_id=source,stem='虚构',reference_answer='答案',max_points=10,content=c))
    assert result.status_code==422,result.text
    with db_for() as db:
        assert db.scalars(select(m.Question)).all()==[]


@pytest.mark.parametrize('maxima,scores,expected',[([10,30],['10','24'],True),([10,30],['10','23.99'],False),([10,30],['10','24.01'],True)])
def test_actual_weighted_scoring_threshold(client,student_auth,maxima,scores,expected):
    session=fixture_session(client,student_auth,maximum=maxima)
    session=action(client,student_auth,session,'resume')
    for i in range(2):session=draft(client,student_auth,session,i)
    session=action(client,student_auth,session,'seal')
    for item,value in zip(session['items'],scores):
        result=client.post(f"/api/practice/p2/sessions/{session['id']}/self-check",headers=student_auth,
                          json=dict(item_id=item['id'],scores={'s':value},rubric_hash=item['rubric_hash']))
        assert result.status_code==201,result.text
    assert result.json()['result']['passed'] is expected
    assert result.json()['result']['max_points']=='40.0'


def test_unanswered_zero_rubric_required_and_selfcheck_complete(client,student_auth):
    session=fixture_session(client,student_auth)
    session=action(client,student_auth,session,'seal')
    for item in session['items']:
        url=f"/api/practice/p2/sessions/{session['id']}/self-check"
        invalid=client.post(url,headers=student_auth,json=dict(item_id=item['id'],scores={'s':'1'},rubric_hash=item['rubric_hash']))
        assert invalid.status_code==422
        result=client.post(url,headers=student_auth,json=dict(item_id=item['id'],scores={'s':'0'},rubric_hash=item['rubric_hash']))
        assert result.status_code==201,result.text
    assert result.json()['result']['complete'] and result.json()['result']['passed'] is False
    with db_for() as db:
        version=db.get(m.QuestionVersion,session['items'][0]['question_version_id']);c=copy.deepcopy(version.p2_content);c.pop('rubric');version.p2_content=c;db.commit()
    restored=client.get(f"/api/practice/p2/sessions/{session['id']}",headers=student_auth).json()
    assert restored['result']['passed'] is None and not restored['result']['complete']


def test_exact_1800_continuous_leases_and_stale_tab(client,student_auth,monkeypatch):
    at=[1000000];monkeypatch.setattr(p2,'clock_ms',lambda:at[0])
    session=fixture_session(client,student_auth)
    session=action(client,student_auth,session,'resume')
    old_revision=session['revision']
    session=draft(client,student_auth,session)
    stale=client.post(f"/api/practice/p2/sessions/{session['id']}/action",headers=student_auth,json=dict(action='renew',expected_revision=old_revision))
    assert stale.status_code==409
    for _ in range(62):
        at[0]+=29000
        session=action(client,student_auth,session,'renew')
    assert session['used_ms']==1798000 and session['status']=='active'
    at[0]+=2000
    session=action(client,student_auth,session,'renew')
    assert session['status']=='sealed' and session['used_ms']==1800000


def test_ethics_four_steps_index_annotations_and_resume(client,auth,student_auth):
    from shutong.growth_index_api import load_textbook_index
    index=load_textbook_index();entry=next(e for e in index['entries'] if e['book_id']=='ethics-pep-approved2024-g9-upper')
    source=client.post('/api/admin/p2/sources',headers=auth,json=dict(title='虚构测试原创道法',subject='ethics',verified=True,rights_status='personal_use_reviewed')).json()['id']
    c=content(budget=0);c.update(specialty='ethics_open_book',index_entry_id=entry['id'],
        source_locator=dict(chapter=entry['chapter'],origin='project_original_scenario',printed_page=entry['page'],pdf_page=entry['pdf_page'],
            source_sha256='39a7fc37373cd5ecd6dd6dfcadc407deeaa4ffd63e40ddffdf1a8efab498d9e1'))
    result=client.post('/api/admin/p2/questions',headers=auth,json=dict(source_document_id=source,stem='虚构测试原创道法情境',reference_answer='原创参考',max_points=10,content=c))
    assert result.status_code==201,result.text
    version_id=result.json()['id'];url=f'/api/admin/p2/questions/{version_id}'
    assert client.post(url+'/review',headers=auth,json=review_payload()).status_code==200
    assert client.post(url+'/publish',headers=auth).status_code==200

    assert client.get('/api/admin/sources',headers=auth).status_code==200
    assert client.post('/api/admin/sources',headers=auth,json=dict(title='非法全局扩科',subject='ethics')).status_code==422
    result=client.post('/api/practice/p2/sessions',headers=student_auth,json=dict(specialty='ethics_open_book',stage='open_book',question_version_ids=[version_id]))
    assert result.status_code==201,result.text
    session=result.json();item=session['items'][0]
    assert item['index_entry_id']==entry['id'] and item['mapping_status']=='mapping_pending'
    assert client.post(f"/api/practice/p2/sessions/{session['id']}/action",headers=student_auth,json=dict(action='seal',expected_revision=session['revision'])).status_code==422
    steps=dict(retrieval='按目录找页',matching='匹配知识并写理由',application='用情境事实分析',expression='规范组织要点')
    result=client.post(f"/api/practice/p2/sessions/{session['id']}/draft",headers=student_auth,json=dict(item_id=item['id'],answer='规范答案',ethics_steps=steps,expected_revision=session['revision']))
    assert result.status_code==200,result.text
    session=client.get(f"/api/practice/p2/sessions/{session['id']}",headers=student_auth).json()
    assert session['items'][0]['ethics_steps']==steps
    before=load_textbook_index()
    annotation=client.put(f"/api/student/textbook-annotations/{entry['id']}",headers=student_auth,json=dict(search_terms=['测试个人标注'],confusion='测试疑问',reminder='测试提醒'))
    assert annotation.status_code==200,annotation.text
    assert load_textbook_index()==before
    restored_annotations=client.get('/api/student/textbook-annotations',headers=student_auth).json()['annotations']
    assert restored_annotations[0]['search_terms']==['测试个人标注']
    session=action(client,student_auth,session,'seal');item=session['items'][0]
    result=client.post(f"/api/practice/p2/sessions/{session['id']}/self-check",headers=student_auth,json=dict(item_id=item['id'],scores={'s':'10'},rubric_hash=item['rubric_hash']))
    assert result.status_code==201,result.text
    assert result.json()['result']['complete'] is True and result.json()['result']['passed'] is None

 
@pytest.mark.parametrize('subject,stage,specialty', [
    ('math', 'correction', 'math_function'),
    ('ethics', 'open_book', 'ethics_open_book'),
])
@pytest.mark.parametrize('exam_confirmed,item_confirmed,excluded,expected', [
    (True, True, False, 201),
    (False, True, False, 422),
    (True, False, False, 422),
    (True, True, True, 422),
])
def test_school_source_admission(client, student_auth, subject, stage, specialty,
                                 exam_confirmed, item_confirmed, excluded, expected):
    with db_for() as db:
        exam = m.SchoolExam(learner_id='owner', subject=subject, exam_date=date(2026, 1, 1),
                            title='虚构校考', earned_points=1, max_points=10, confirmed_by_user=exam_confirmed)
        db.add(exam)
        db.flush()
        item = m.SchoolExamItem(school_exam_id=exam.id, question_label='1', knowledge_id=subject + '.synthetic',
                                earned_points=1, max_points=10, scoring_origin='manual_entry',
                                confirmed_by_user=item_confirmed, scope_excluded=excluded,
                                stem_state='confirmed', stem_text='虚构题干')
        db.add(item)
        db.flush()
        payload = dict(specialty=specialty, stage=stage, source_item_id=item.id)
        if subject == 'ethics':
            source = m.SourceDocument(title='虚构道法来源', subject=subject, verified=True, rights_status='personal_use_reviewed')
            db.add(source)
            db.flush()
            question = m.Question(source_document_id=source.id, subject=subject)
            db.add(question)
            db.flush()
            c = content(budget=0)
            c['specialty'] = specialty
            version = m.QuestionVersion(question_id=question.id, version=1, status='published',
                                        stem='虚构道法题', correct_answer='虚构答案', kind='subjective',
                                        max_points=10, p2_content=c, p2_reviews=[])
            db.add(version)
            db.flush()
            version.p2_reviews = [dict(method='ai', conclusion='approved', content_hash=p2.content_hash(version))]
            payload['question_version_ids'] = [version.id]
        db.commit()
    response = client.post('/api/practice/p2/sessions', headers=student_auth, json=payload)
    assert response.status_code == expected, response.text
    if expected == 422:
        assert response.json()['detail'] == 'P2_CONFIRMED_LOST_SCHOOL_ITEM_REQUIRED'
        with db_for() as db:
            assert not db.scalars(select(m.PracticeSession)).all()
            assert not db.scalars(select(m.Exposure)).all()

 
@pytest.mark.parametrize('field,invalid,detail', [
    ('part_id', [], 'P2_INVALID_RUBRIC_PART'),
    ('part_id', {}, 'P2_INVALID_RUBRIC_PART'),
    ('part_id', 1, 'P2_INVALID_RUBRIC_PART'),
    ('part_id', ' ', 'P2_INVALID_RUBRIC_PART'),
    ('step_id', [], 'P2_INVALID_RUBRIC_STEP'),
    ('step_id', {}, 'P2_INVALID_RUBRIC_STEP'),
    ('step_id', 1, 'P2_INVALID_RUBRIC_STEP'),
    ('step_id', ' ', 'P2_INVALID_RUBRIC_STEP'),
    ('step_part_id', [], 'P2_INVALID_RUBRIC_STEP'),
    ('step_part_id', {}, 'P2_INVALID_RUBRIC_STEP'),
    ('step_part_id', 1, 'P2_INVALID_RUBRIC_STEP'),
])
def test_rubric_identifier_types(client, auth, field, invalid, detail):
    c = content()
    if field == 'part_id':
        c['rubric']['parts'][0]['id'] = invalid
    elif field == 'step_id':
        c['rubric']['steps'][0]['id'] = invalid
    else:
        c['rubric']['steps'][0]['part_id'] = invalid
    source = client.post('/api/admin/p2/sources', headers=auth, json=dict(
        title='虚构函数题源', subject='math', verified=True, rights_status='personal_use_reviewed'))
    assert source.status_code == 201, source.text
    response = client.post('/api/admin/p2/questions', headers=auth, json=dict(
        source_document_id=source.json()['id'], stem='虚构函数题',
        reference_answer='虚构答案', max_points=10, content=c))
    assert response.status_code == 422, response.text
    assert response.json()['detail'] == detail
    with db_for() as db:
        assert not db.scalars(select(m.Question)).all()
