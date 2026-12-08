"""P2: real HTTP and independent PostgreSQL transactions; synthetic temporary data only."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
import os
import socket
from threading import Barrier, Event, Lock, Thread
import time
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
import uvicorn

from shutong import models as m
from shutong import special_training as p2
from shutong.database import Base, get_db
from shutong.main import app

TEST_URL = os.environ.get('P2_TEST_DATABASE_URL')
WORKERS = 8
pytestmark = pytest.mark.skipif(not TEST_URL, reason='P2 requires isolated real PostgreSQL P2_TEST_DATABASE_URL')


@pytest.fixture
def p2_pg_engine():
    parsed = make_url(TEST_URL)
    assert parsed.drivername == 'postgresql+psycopg' and parsed.database == 'pageboy_p2_test'
    schema = 'p2_' + uuid4().hex
    admin = create_engine(parsed, connect_args={'connect_timeout': 5})
    with admin.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA {schema}'))
    engine = create_engine(parsed, pool_size=WORKERS, max_overflow=0, pool_timeout=30,
        connect_args={'connect_timeout': 5, 'options': f'-c search_path={schema} -c statement_timeout=30000 -c lock_timeout=20000'})
    try:
        Base.metadata.create_all(engine)
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))
        admin.dispose()


@pytest.fixture
def p2_pg_server(p2_pg_engine, monkeypatch):
    token = 'p2-test-student-' + uuid4().hex
    monkeypatch.setenv('SHUTONG_STUDENT_TOKEN', token)
    monkeypatch.setenv('SHUTONG_ADMIN_TOKEN', 'p2-test-admin-' + uuid4().hex)
    monkeypatch.delenv('SHUTONG_TOKEN', raising=False)
    clock = {'ms': 1000000}
    monkeypatch.setattr(p2, 'clock_ms', lambda: clock['ms'])
    def independent_session():
        with Session(p2_pg_engine) as db:
            yield db
    monkeypatch.setitem(app.dependency_overrides, get_db, independent_session)
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0))
    listener.listen(128)
    server = uvicorn.Server(uvicorn.Config(app, log_level='error', access_log=False))
    thread = Thread(target=server.run, kwargs={'sockets': [listener]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(.02)
        assert server.started
        yield f'http://127.0.0.1:{listener.getsockname()[1]}', {'Authorization': 'Bearer ' + token}, clock
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()
        assert not thread.is_alive()


def seed_chain(engine):
    """Bypass publication UI only; retain persisted reviewed content, school fact and predecessor chain."""
    with Session(engine) as db:
        source = m.SourceDocument(title='虚构测试数据：P2 PG', subject='math', rights_status='personal_use_reviewed', verified=True)
        db.add(source); db.flush()
        versions = []
        for index in range(2):
            question = m.Question(source_document_id=source.id, subject='math')
            db.add(question); db.flush()
            content = dict(specialty='math_function', pool='reserved', budget_seconds=900,
                source_locator='虚构测试数据：不是实际中考题',
                rubric=dict(version='synthetic-v1', basis='project_training',
                    parts=[dict(id='p1', max_points='10')],
                    steps=[dict(id='s1', part_id='p1', requirement='虚构测试步骤', max_points='10',
                                equivalent='虚构等价解法', omission='虚构遗漏')]))
            version = m.QuestionVersion(question_id=question.id, version=1, status='published', stem=f'虚构测试数据 {index}',
                kind='subjective', correct_answer='虚构参考内容', max_points=10.0, p2_content=content, p2_reviews=[])
            db.add(version); db.flush()
            version.p2_reviews = [dict(method='ai', model='synthetic-test-model', reviewed_at='2026-12-04',
                conclusion='approved', content_hash=p2.content_hash(version), findings='虚构测试数据')]
            versions.append(version.id)
        exam = m.SchoolExam(learner_id='owner', subject='math', exam_date=date(2026, 1, 1), title='虚构测试数据',
            earned_points=1, max_points=10, confirmed_by_user=True)
        db.add(exam); db.flush()
        school = m.SchoolExamItem(school_exam_id=exam.id, question_label='1', knowledge_id='math.func.quadratic',
            earned_points=1, max_points=10, scoring_origin='manual_entry', confirmed_by_user=True)
        db.add(school); db.flush()
        correction = m.PracticeSession(learner_id='owner', subject='math', target_count=1, purpose='training', status='sealed',
            composition_summary={}, p2_specialty='math_function', p2_stage='correction', p2_revision=0,
            p2_state={'source_item_id': school.id, 'used_ms': 0})
        db.add(correction); db.flush()
        variation = m.PracticeSession(learner_id='owner', subject='math', target_count=1, purpose='training', status='sealed',
            composition_summary={}, p2_specialty='math_function', p2_stage='variation', p2_predecessor_id=correction.id,
            p2_revision=0, p2_state={'source_item_id': school.id, 'used_ms': 0})
        db.add(variation); db.flush(); predecessor = variation.id; school_id = school.id
        db.commit()
    return dict(specialty='math_function', stage='timed', predecessor_id=predecessor,
                source_item_id=school_id, question_version_ids=versions)


def client_for(server):
    url, headers, _ = server
    return httpx.Client(base_url=url, headers=headers, timeout=45, trust_env=False)


def race(engine, server, request):
    start = Barrier(WORKERS)
    pids, lock = set(), Lock()
    def collect(conn, cursor, statement, parameters, context, executemany):
        with lock:
            pids.add(conn.connection.driver_connection.info.backend_pid)
    def call(index):
        with client_for(server) as client:
            start.wait(timeout=20)
            response = request(client, index)
            return response.status_code, response.json()
    event.listen(engine, 'after_cursor_execute', collect)
    try:
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            results = list(pool.map(call, range(WORKERS)))
    finally:
        event.remove(engine, 'after_cursor_execute', collect)
    assert len(pids) >= 2, 'Concurrent HTTP requests must use multiple PostgreSQL backends'
    print('P2_PG_RACE', Counter(status for status, _ in results), 'backend_count', len(pids))
    return results


def create_timed(engine, server):
    payload = seed_chain(engine)
    with client_for(server) as client:
        response = client.post('/api/practice/p2/sessions', json=payload)
        assert response.status_code == 201, response.text
        return response.json()


def test_pg_reserved_exposure_atomic_claim(p2_pg_engine, p2_pg_server):
    payload = seed_chain(p2_pg_engine)
    results = race(p2_pg_engine, p2_pg_server, lambda client, _: client.post('/api/practice/p2/sessions', json=payload))
    assert Counter(status for status, _ in results) == {201: 1, 409: 7}
    with Session(p2_pg_engine) as db:
        assert db.scalar(select(func.count()).select_from(m.Exposure)) == 2
        assert db.scalar(select(func.count()).select_from(m.PracticeSession).where(m.PracticeSession.p2_stage == 'timed')) == 1
        assert all(db.scalars(select(m.Exposure.is_unseen_at_exposure)))


def test_pg_different_predecessors_cannot_claim_after_eligibility_read(p2_pg_engine, p2_pg_server):
    """Both requests pass eligibility; B inserts only after A commits. No shared predecessor lock."""
    first = seed_chain(p2_pg_engine)
    with Session(p2_pg_engine) as db:
        original = db.get(m.PracticeSession, first['predecessor_id'])
        other = m.PracticeSession(learner_id='owner', subject='math', target_count=1,
            purpose='training', status='sealed', composition_summary={}, p2_specialty='math_function',
            p2_stage='variation', p2_predecessor_id=original.p2_predecessor_id,
            p2_revision=0, p2_state=dict(original.p2_state))
        db.add(other); db.flush(); second = dict(first, predecessor_id=other.id); db.commit()
    reached = Barrier(2)
    first_committed = Event()
    backend_pids = set()
    lock = Lock()
    def pause_before_insert(conn, cursor, statement, parameters, execution_context, executemany):
        if statement.lstrip().upper().startswith('INSERT INTO PRACTICE_SESSIONS'):
            with lock:
                backend_pids.add(conn.connection.driver_connection.info.backend_pid)
            reached.wait(timeout=15)
            if parameters['p2_predecessor_id'] == second['predecessor_id']:
                assert first_committed.wait(timeout=20), 'First claimant did not complete'
    def submit(index):
        with client_for(p2_pg_server) as client:
            try:
                response = client.post('/api/practice/p2/sessions', json=first if index == 0 else second)
                return response.status_code, response.json()
            finally:
                if index == 0:
                    first_committed.set()
    event.listen(p2_pg_engine, 'before_cursor_execute', pause_before_insert)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(submit, (0, 1)))
    finally:
        event.remove(p2_pg_engine, 'before_cursor_execute', pause_before_insert)
    assert len(backend_pids) == 2
    assert [status for status, _ in results] == [201, 409], results
    with Session(p2_pg_engine) as db:
        assert db.scalar(select(func.count()).select_from(m.Exposure)) == 2
        assert all(db.scalars(select(m.Exposure.is_unseen_at_exposure)))


def test_pg_lease_revision_serializes_multiple_pages(p2_pg_engine, p2_pg_server):
    state = create_timed(p2_pg_engine, p2_pg_server)
    results = race(p2_pg_engine, p2_pg_server, lambda client, _: client.post(
        f'/api/practice/p2/sessions/{state["id"]}/action', json={'action': 'resume', 'expected_revision': state['revision']}))
    assert Counter(status for status, _ in results) == {200: 1, 409: 7}
    with Session(p2_pg_engine) as db:
        stored = db.get(m.PracticeSession, state['id'])
        assert stored.status == 'active' and stored.p2_state['used_ms'] == 0
        assert stored.p2_state['lease_until_ms'] - stored.p2_state['lease_start_ms'] == 30000
    p2_pg_server[2]['ms'] += 12000
    with client_for(p2_pg_server) as client:
        saved = client.get(f'/api/practice/p2/sessions/{state["id"]}').json()
        paused = client.post(f'/api/practice/p2/sessions/{state["id"]}/action',
            json={'action': 'pause', 'expected_revision': saved['revision']})
        assert paused.status_code == 200, paused.text
        assert paused.json()['used_ms'] == 12000
    with Session(p2_pg_engine) as db:
        assert db.get(m.PracticeSession, state['id']).p2_state['used_ms'] == 12000


def test_pg_draft_freezes_once_and_rejects_late_write(p2_pg_engine, p2_pg_server):
    state = create_timed(p2_pg_engine, p2_pg_server)
    with client_for(p2_pg_server) as client:
        response = client.post(f'/api/practice/p2/sessions/{state["id"]}/action',
            json={'action': 'resume', 'expected_revision': state['revision']})
        assert response.status_code == 200, response.text
        state = response.json()
    item_id = state['items'][0]['id']
    results = race(p2_pg_engine, p2_pg_server, lambda client, index: client.post(
        f'/api/practice/p2/sessions/{state["id"]}/draft',
        json={'item_id': item_id, 'answer': f'虚构已保存草稿 {index}', 'expected_revision': state['revision']}))
    assert Counter(status for status, _ in results) == {200: 1, 409: 7}
    with Session(p2_pg_engine) as db:
        draft = db.get(m.PracticeSessionItem, item_id).p2_draft['answer']
        session = db.get(m.PracticeSession, state['id'])
        session.p2_state = dict(session.p2_state, used_ms=p2.BUDGET_MS - p2.LEASE_MS)
        db.commit()
    p2_pg_server[2]['ms'] += p2.LEASE_MS
    with client_for(p2_pg_server) as client:
        frozen = client.get(f'/api/practice/p2/sessions/{state["id"]}')
        assert frozen.status_code == 200, frozen.text
        sealed = frozen.json()
        assert sealed['status'] == 'sealed' and sealed['used_ms'] == 1800000
        late = client.post(f'/api/practice/p2/sessions/{state["id"]}/draft',
            json={'item_id': item_id, 'answer': '迟到覆盖', 'expected_revision': sealed['revision']})
        assert late.status_code == 409
    with Session(p2_pg_engine) as db:
        item = db.get(m.PracticeSessionItem, item_id)
        attempts = db.scalars(select(m.AnswerAttempt).where(m.AnswerAttempt.exposure_id == item.exposure_id)).all()
        assert len(attempts) == 1 and attempts[0].answer == draft
        assert attempts[0].earned_points is None and attempts[0].hints_used
        assert db.scalar(select(func.count()).select_from(m.AnswerAttempt)) == 2
        assert db.scalar(select(func.count()).select_from(m.SelfAssessment)) == 0


def test_pg_self_check_concurrent_once_and_no_objective_score(p2_pg_engine, p2_pg_server):
    state = create_timed(p2_pg_engine, p2_pg_server)
    with client_for(p2_pg_server) as client:
        state = client.post(f'/api/practice/p2/sessions/{state["id"]}/action',
            json={'action': 'resume', 'expected_revision': state['revision']}).json()
        state = client.post(f'/api/practice/p2/sessions/{state["id"]}/draft',
            json={'item_id': state['items'][0]['id'], 'answer': '虚构已保存答案', 'expected_revision': state['revision']}).json()
        response = client.post(f'/api/practice/p2/sessions/{state["id"]}/action',
            json={'action': 'seal', 'expected_revision': state['revision']})
        assert response.status_code == 200, response.text
        state = response.json()
    item = state['items'][0]
    results = race(p2_pg_engine, p2_pg_server, lambda client, _: client.post(
        f'/api/practice/p2/sessions/{state["id"]}/self-check',
        json={'item_id': item['id'], 'scores': {'s1': '8.5'}, 'rubric_hash': item['rubric_hash']}))
    assert Counter(status for status, _ in results) == {201: 1, 409: 7}
    with Session(p2_pg_engine) as db:
        assert db.scalar(select(func.count()).select_from(m.SelfAssessment)) == 1
        assert all(value is None for value in db.scalars(select(m.AnswerAttempt.earned_points)))
        assert db.scalar(select(m.SchoolExamItem.earned_points)) == 1
