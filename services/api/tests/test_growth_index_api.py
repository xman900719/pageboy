"""虚构测试数据，仅隔离临时数据库；不灌入持久开发环境。"""
from datetime import date

import pytest
from sqlalchemy import select

from shutong import models as m
from shutong.database import get_db
from shutong.main import app
from shutong import growth_index_api as storage


def session():
    return next(app.dependency_overrides[get_db]())


def make_pair():
    with session() as db:
        ids = []
        for day, score in [(1, 1), (2, 3)]:
            exam = m.SchoolExam(learner_id="owner", subject="math", exam_date=date(2026, 1, day), title="虚构测试数据", earned_points=score, max_points=4, confirmed_by_user=True)
            db.add(exam); db.flush()
            item = m.SchoolExamItem(school_exam_id=exam.id, question_label="1", knowledge_id="math.test", earned_points=score, max_points=4, scoring_origin="manual_entry", confirmed_by_user=True)
            db.add(item); db.flush(); ids.append(item.id)
        db.commit()
    return dict(previous_item_id=ids[0], later_item_id=ids[1], basis={k: "虚构测试数据：人工核实同一要求" for k in storage.BASIS_KEYS}, verdict="comparable", reason="虚构测试数据：人工复核理由", confirmed_dimensions={k: True for k in storage.BASIS_KEYS})


def test_six_metadata_books_no_fabricated_pages(client, student_auth):
    data = client.get("/api/student/textbook-index", headers=student_auth).json()
    assert len(data["books"]) == len({b["id"] for b in data["books"]}) == 6
    assert len(data["entries"]) >= 146
    assert all(entry["review_status"] == "approved" and entry["source"] for entry in data["entries"])
    assert all(not entry["knowledge_codes"] for entry in data["entries"])
    assert all(b["isbn"] is None for b in data["books"])
    assert client.put("/api/student/textbook-annotations/fake", headers=student_auth, json={}).status_code == 404


def test_review_progress_snapshot_and_roles(client, admin_auth, student_auth):
    payload = make_pair()
    assert client.post("/api/admin/growth/comparisons", headers=student_auth, json=payload).status_code == 403
    assert client.post("/api/admin/growth/comparisons", headers=admin_auth, json=payload).status_code == 200
    records = client.get("/api/student/growth/comparisons?subject=math", headers=student_auth).json()["records"]
    assert records[0]["previous"]["earned_points"] == 1
    assert records[0]["later"]["earned_points"] == 3
    assert records[0]["change"] == "improved"
    assert client.get("/api/student/growth/comparisons?subject=english", headers=student_auth).json()["records"] == []
    with session() as db:
        db.get(m.SchoolExamItem, payload["later_item_id"]).earned_points = 2
        db.commit()
    assert client.get("/api/student/growth/comparisons?subject=math", headers=student_auth).json()["records"] == []


@pytest.mark.parametrize("missing", sorted(storage.BASIS_KEYS))
def test_missing_basis_rejected(client, admin_auth, missing):
    payload = make_pair(); del payload["basis"][missing]
    assert client.post("/api/admin/growth/comparisons", headers=admin_auth, json=payload).status_code == 422


def test_unconfirmed_foreign_and_noncomparable(client, admin_auth, student_auth):
    payload = make_pair()
    with session() as db:
        item = db.get(m.SchoolExamItem, payload["later_item_id"])
        exam = db.get(m.SchoolExam, item.school_exam_id)
        exam.learner_id = "other"
        db.commit()
    assert client.post("/api/admin/growth/comparisons", headers=admin_auth, json=payload).status_code == 404
    with session() as db:
        item = db.get(m.SchoolExamItem, payload["later_item_id"])
        db.get(m.SchoolExam, item.school_exam_id).learner_id = "owner"
        item.confirmed_by_user = False
        db.commit()
    assert client.post("/api/admin/growth/comparisons", headers=admin_auth, json=payload).status_code == 409
    with session() as db:
        db.get(m.SchoolExamItem, payload["later_item_id"]).confirmed_by_user = True
        db.commit()
    payload["verdict"] = "cannot_compare"
    assert client.post("/api/admin/growth/comparisons", headers=admin_auth, json=payload).status_code == 200
    assert client.get("/api/student/growth/comparisons?subject=math", headers=student_auth).json()["records"] == []


def test_private_annotations_never_change_index(client, student_auth, monkeypatch):
    data = storage.load_textbook_index()
    entry = dict(id="synthetic-test-only", book_id=data["books"][0]["id"], page=12, chapter="虚构测试数据", knowledge_codes=["ethics.synthetic"], source="虚构测试数据", review_status="approved")
    data["entries"] = [entry]
    monkeypatch.setattr(storage, "load_textbook_index", lambda: data)
    payload = dict(search_terms=["虚构测试检索词"], confusion="虚构易混知识", reminder="虚构答题提醒")
    assert client.put("/api/student/textbook-annotations/synthetic-test-only", headers=student_auth, json=payload).status_code == 200
    with session() as db:
        row = db.scalar(select(m.TextbookAnnotation)); row.learner_id = "other"; db.commit()
    assert client.get("/api/student/textbook-annotations", headers=student_auth).json()["annotations"] == []
    assert client.put("/api/student/textbook-annotations/synthetic-test-only", headers=student_auth, json=payload).status_code == 200
    rows = client.get("/api/student/textbook-annotations?page=12&knowledge_code=ethics.synthetic", headers=student_auth).json()["annotations"]
    assert len(rows) == 1 and rows[0]["search_terms"] == payload["search_terms"]
    assert client.get("/api/student/textbook-annotations?page=13", headers=student_auth).json()["annotations"] == []
    assert data["entries"] == [entry] and "confusion" not in entry


@pytest.mark.parametrize("dimension", sorted(storage.BASIS_KEYS))
def test_each_dimension_requires_explicit_confirmation(client, admin_auth, dimension):
    payload = make_pair()
    payload["confirmed_dimensions"][dimension] = False
    assert client.post("/api/admin/growth/comparisons", headers=admin_auth, json=payload).status_code == 409


@pytest.mark.parametrize("unknown", ["未知", "难度依据待确认", "unknown difficulty"])
def test_unknown_basis_never_creates_achievement(client, admin_auth, unknown):
    payload = make_pair()
    payload["basis"]["difficulty"] = unknown
    assert client.post("/api/admin/growth/comparisons", headers=admin_auth, json=payload).status_code == 409


@pytest.mark.parametrize('value', ['yes', 'true', 1])
def test_comparison_confirmation_requires_literal_boolean(client, admin_auth, value):
    payload = make_pair()
    payload['confirmed_dimensions'][next(iter(storage.BASIS_KEYS))] = value
    assert client.post('/api/admin/growth/comparisons', headers=admin_auth, json=payload).status_code == 422


def test_review_management_reason_insufficient_and_revoke_changed_source(client, admin_auth, student_auth):
    payload = make_pair()
    assert client.get('/api/admin/growth/comparisons', headers=student_auth).status_code == 403
    workspace = client.get('/api/admin/growth/comparisons', headers=admin_auth).json()
    assert len(workspace['items']) == 2 and workspace['records'] == []
    missing = dict(payload); missing.pop('reason')
    assert client.post('/api/admin/growth/comparisons', headers=admin_auth, json=missing).status_code == 422
    result = client.post('/api/admin/growth/comparisons', headers=admin_auth, json=payload).json()
    detail = client.get('/api/admin/growth/comparisons/' + result['id'], headers=admin_auth).json()
    assert detail['reason'] == payload['reason'] and detail['reviewed_by'] == 'owner'
    with session() as db:
        db.get(m.SchoolExamItem, payload['later_item_id']).confirmed_by_user = False
        db.commit()
    detail = client.get('/api/admin/growth/comparisons/' + result['id'], headers=admin_auth).json()
    assert not detail['source_valid']
    payload.update(previous_review_id=result['id'], verdict='evidence_insufficient')
    assert client.post('/api/admin/growth/comparisons', headers=admin_auth, json=payload).status_code == 200
    assert client.get('/api/student/growth/comparisons?subject=math', headers=student_auth).json()['records'] == []
    payload['verdict'] = 'comparable'
    assert client.post('/api/admin/growth/comparisons', headers=admin_auth, json=payload).status_code == 409


@pytest.mark.parametrize('field,value', [('stem_text','虚构修改题干'),('max_points',5),('scoring_origin','ocr_draft'),('knowledge_id','math.changed'),('question_label','2')])
def test_changed_source_invalidates_verified_progress(client, admin_auth, student_auth, field, value):
    payload=make_pair()
    assert client.post('/api/admin/growth/comparisons',headers=admin_auth,json=payload).status_code == 200
    with session() as db:
        setattr(db.get(m.SchoolExamItem,payload['later_item_id']),field,value)
        db.commit()
    assert client.get('/api/student/growth/comparisons?subject=math',headers=student_auth).json()['records'] == []


def test_old_annotation_survives_index_removal_and_conflicting_update(client, student_auth, monkeypatch):
    data=storage.load_textbook_index()
    entry=dict(id='synthetic-old',book_id=data['books'][0]['id'],page=1,chapter='虚构旧课节',knowledge_codes=[],source='虚构测试数据',review_status='approved')
    data['entries']=[entry]
    monkeypatch.setattr(storage,'load_textbook_index',lambda:data)
    path='/api/student/textbook-annotations/synthetic-old'
    first=client.put(path,headers=student_auth,json={'reminder':'虚构旧标注'}).json()
    assert first['updated_at']
    assert client.put(path,headers=student_auth,json={'reminder':'虚构竞争保存'}).status_code == 409
    data['entries']=[]
    rows=client.get('/api/student/textbook-annotations',headers=student_auth).json()['annotations']
    assert rows[0]['association_status']=='pending_review' and rows[0]['reminder']=='虚构旧标注'
    updated=client.put(path,headers=student_auth,json={'expected_updated_at':first['updated_at'],'reminder':'虚构已核对更新'})
    assert updated.status_code==200
    assert client.put(path,headers=student_auth,json={'expected_updated_at':first['updated_at'],'reminder':'虚构过期更新'}).status_code==409
    assert client.get('/api/student/textbook-annotations',headers=student_auth).json()['annotations'][0]['reminder']=='虚构已核对更新'


def test_reject_and_insufficient_allow_unmapped_different_knowledge(client, admin_auth):
    payload=make_pair()
    with session() as db:
        db.get(m.SchoolExamItem,payload['later_item_id']).knowledge_id='unmapped'
        db.commit()
    payload['verdict']='evidence_insufficient'
    assert client.post('/api/admin/growth/comparisons',headers=admin_auth,json=payload).status_code==200
    payload['verdict']='cannot_compare'
    assert client.post('/api/admin/growth/comparisons',headers=admin_auth,json=payload).status_code==200
    payload['verdict']='comparable'
    assert client.post('/api/admin/growth/comparisons',headers=admin_auth,json=payload).status_code==409


def test_annotation_unique_race_returns_conflict(client, student_auth, monkeypatch):
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.orm import Session
    data=storage.load_textbook_index()
    data['entries']=[dict(id='synthetic-race',book_id=data['books'][0]['id'],page=1,chapter='虚构',source='虚构测试数据',review_status='approved')]
    monkeypatch.setattr(storage,'load_textbook_index',lambda:data)
    def conflict(_self):
        raise IntegrityError('虚构唯一约束竞争',{},Exception('unique'))
    monkeypatch.setattr(Session,'commit',conflict)
    assert client.put('/api/student/textbook-annotations/synthetic-race',headers=student_auth,json={}).status_code==409


def test_textbook_index_resolves_container_layout(tmp_path, monkeypatch):
    """虚构测试数据：容器 /app/shutong 与 /app/contracts 为同级目录。"""
    app_root = tmp_path / 'app'
    module = app_root / 'shutong' / 'growth_index_api.py'
    module.parent.mkdir(parents=True)
    module.touch()
    contracts = app_root / 'contracts'
    contracts.mkdir()
    index = contracts / 'ethics_textbook_index.json'
    index.write_text('{"books": [], "entries": [], "fixture": "虚构测试数据"}', encoding='utf-8')
    monkeypatch.setattr(storage, '__file__', str(module))
    monkeypatch.chdir(tmp_path)
    assert storage.load_textbook_index()['fixture'] == '虚构测试数据'
    index.unlink()
    with pytest.raises(FileNotFoundError):
        storage.load_textbook_index()


def test_comparison_blocks_exam_delete_before_attachment_unlink(client, admin_auth, monkeypatch):
    from sqlalchemy import text
    from shutong import main
    pair = make_pair()
    response = client.post('/api/admin/growth/comparisons', headers=admin_auth, json=pair)
    assert response.status_code == 200
    comparison_id = response.json()['id']
    with session() as db:
        exam_id = db.get(m.SchoolExamItem, pair['previous_item_id']).school_exam_id
        attachment = m.SchoolPaperAttachment(school_exam_id=exam_id, owner_id='owner',
            filename='虚构测试附件.pdf', media_type='application/pdf', sha256='0'*64,
            byte_size=1, storage_key='fictional-attachment')
        db.add(attachment)
        db.commit()
        attachment_id = attachment.id
        db.execute(text('PRAGMA foreign_keys=ON'))
        assert db.execute(text('PRAGMA foreign_keys')).scalar_one() == 1
    unlinked = []
    monkeypatch.setattr(main.files, 'unlink_attachment_blob', lambda attachment: unlinked.append(attachment.id))
    response = client.delete(f'/api/school-exams/{exam_id}?confirm=true', headers=admin_auth)
    assert response.status_code == 409
    assert response.json()['detail'] == 'SCHOOL_EXAM_COMPARISON_HISTORY_EXISTS'
    assert unlinked == []
    with session() as db:
        assert db.get(m.SchoolExam, exam_id) is not None
        assert db.get(m.SchoolPaperAttachment, attachment_id) is not None
        assert db.get(m.SchoolItemComparison, comparison_id) is not None


def test_postgres_exam_delete_blocks_new_item_before_attachment_unlink(monkeypatch):
    """虚构测试数据：删除事务须阻止并发新增校考条目。仅独立临时 PG。"""
    import os
    from concurrent.futures import ThreadPoolExecutor
    from uuid import uuid4
    from sqlalchemy import create_engine, text
    from sqlalchemy.exc import OperationalError
    from sqlalchemy.orm import Session
    from shutong.database import Base
    from shutong import main

    url = os.environ.get('ST004_TEST_DATABASE_URL')
    if not url:
        pytest.skip('需要隔离 PostgreSQL ST004_TEST_DATABASE_URL')
    from sqlalchemy.engine import make_url
    assert make_url(url).database == 'pageboy_st004_test'
    schema = 'p1_delete_' + uuid4().hex
    admin = create_engine(url)
    with admin.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA {schema}'))
    engine = create_engine(url, connect_args={'options': f'-c search_path={schema} -c lock_timeout=500ms'})
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            exam = m.SchoolExam(learner_id='owner', subject='math', exam_date=date(2026, 1, 1),
                title='虚构测试数据', earned_points=0, max_points=1, confirmed_by_user=True)
            db.add(exam)
            db.flush()
            exam_id = exam.id
            db.add(m.SchoolExamItem(school_exam_id=exam_id, question_label='1', knowledge_id='math.test',
                earned_points=0, max_points=1, scoring_origin='manual_entry', confirmed_by_user=True))
            db.add(m.SchoolPaperAttachment(school_exam_id=exam_id, owner_id='owner',
                filename='虚构测试数据.pdf', media_type='application/pdf', sha256='0'*64,
                byte_size=1, storage_key='fictional-attachment'))
            db.commit()

        def concurrent_insert():
            with Session(engine) as other:
                other.add(m.SchoolExamItem(school_exam_id=exam_id, question_label='2', knowledge_id='math.test',
                    earned_points=0, max_points=1, scoring_origin='manual_entry', confirmed_by_user=True))
                try:
                    other.commit()
                except OperationalError as exc:
                    other.rollback()
                    return getattr(exc.orig, 'sqlstate', None)
                return 'INSERT_COMMITTED'

        observed = []
        def verify_locked_before_unlink(_attachment):
            with ThreadPoolExecutor(max_workers=1) as pool:
                observed.append(pool.submit(concurrent_insert).result(timeout=10))
            assert observed == ['55P03'], observed

        monkeypatch.setattr(main.files, 'unlink_attachment_blob', verify_locked_before_unlink)
        with Session(engine) as db:
            result = main.delete_school_exam(exam_id, confirm=True, owner='owner', db=db)
            assert result['deleted'] is True
        assert observed == ['55P03']
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))
        admin.dispose()
