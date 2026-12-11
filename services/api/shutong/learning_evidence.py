"""学习证据聚合、有效知识节点加载、题库负载序列化与学生验证汇总。"""

from __future__ import annotations

import math

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import models as m
from .guidance import (
    MIN_DISTINCT_ITEMS,
    Evidence,
    compare_validation,
)
from .school_exam_pipeline import infer_school_item_subject
from .schemas import PracticeQuestionPayloadOut, Subject
from .taxonomy_bridge import (
    get_elective_codes,
    load_candidate_contracts,
    resolve_question_to_candidate_codes,
)
from .topic_labels import get_topic_label

def get_evidence(
    db: Session,
    learner_id: str,
    subject: str,
    include_school_items: bool = True,
) -> list[Evidence]:
    """收集指定学科有效客观作答证据（单知识点已审核真题；默认含已人工确认的校考逐题明细）。"""
    rows = db.execute(
        select(m.AnswerAttempt, m.Exposure, m.QuestionVersion)
        .join(m.Exposure, m.Exposure.id == m.AnswerAttempt.exposure_id)
        .join(m.QuestionVersion, m.QuestionVersion.id == m.AnswerAttempt.question_version_id)
        .join(m.Question, m.Question.id == m.QuestionVersion.question_id)
        .where(m.AnswerAttempt.learner_id == learner_id, m.Question.subject == subject)
    ).all()
    result: list[Evidence] = []
    links_by_version: dict[str, list] = {}
    if rows:
        links = db.execute(
            select(m.QuestionKnowledgeLink, m.KnowledgeNode)
            .outerjoin(m.KnowledgeNode, m.KnowledgeNode.id == m.QuestionKnowledgeLink.node_id)
            .where(m.QuestionKnowledgeLink.question_version_id.in_({q.id for _, _, q in rows}))
        ).all()
        for link, node in links:
            links_by_version.setdefault(link.question_version_id, []).append((link, node))
    for a, ex, q in rows:
        if a.earned_points is None or a.scoring_origin != "reviewed_answer_key":
            continue
        associations = links_by_version.get(q.id, [])
        if associations:
            cores = [(link, node) for link, node in associations
                     if link.review_status == "approved" and link.role == "core" and link.sub_index == 0]
            if len(cores) != 1 or cores[0][1] is None or cores[0][1].subject != subject:
                continue
            knowledge_id = cores[0][1].code
        elif len(q.knowledge_ids) == 1:
            knowledge_id = q.knowledge_ids[0]
        else:
            continue
        result.append(
            Evidence(
                source_event_id=a.id,
                question_version_id=q.id,
                knowledge_id=knowledge_id,
                earned_points=a.earned_points,
                max_points=a.max_points,
                independent=not a.hints_used,
                is_first_exposure=ex.is_unseen_at_exposure,
            )
        )
    if include_school_items:

        school_rows = db.execute(
            select(m.SchoolExamItem, m.SchoolExam).where(
                m.SchoolExam.id == m.SchoolExamItem.school_exam_id,
                m.SchoolExam.learner_id == learner_id,
                m.SchoolExam.subject.in_([subject, "all"]),
                m.SchoolExamItem.confirmed_by_user.is_(True),
                m.SchoolExamItem.scope_excluded.is_(False),
                m.SchoolExamItem.max_points > 0,
            )
        ).all()
        for item, exam in school_rows:
            if (not math.isfinite(item.max_points) or not math.isfinite(item.earned_points)
                    or not 0 <= item.earned_points <= item.max_points):
                continue
            if exam.subject == "all":
                item_subject = infer_school_item_subject(item.question_label, item.knowledge_id)
                code_subject = infer_school_item_subject("", item.knowledge_id)
                if item_subject != subject or (code_subject is not None and code_subject != item_subject):
                    continue
            result.append(
                Evidence(
                    source_event_id=item.id,
                    question_version_id=f"school-item:{item.id}",
                    knowledge_id=item.knowledge_id,
                    earned_points=item.earned_points,
                    max_points=item.max_points,
                    independent=True,
                    is_first_exposure=True,
                )
            )
    return result


def _load_effective_knowledge_nodes(db: Session, subject: str) -> tuple[list[dict], str | None]:
    """加载有效非选学知识节点（优先读取最新发布版本快照，未发布时优雅回退到未驳回节点/契约）。"""
    contract_by_code = {c["code"]: c for c in load_candidate_contracts(subject)}
    elective_codes = get_elective_codes(subject)

    latest_release = db.execute(
        select(m.KnowledgeTaxonomyRelease)
        .where(
            m.KnowledgeTaxonomyRelease.subject == subject,
            m.KnowledgeTaxonomyRelease.status == "published",
        )
        .order_by(m.KnowledgeTaxonomyRelease.published_at.desc(), m.KnowledgeTaxonomyRelease.id.desc())
        .limit(1)
    ).scalar_one_or_none()

    if latest_release is not None and isinstance(latest_release.snapshot, dict):
        raw_nodes = latest_release.snapshot.get("nodes") or []
        nodes: list[dict] = []
        for n in raw_nodes:
            code = n.get("code")
            if not code or n.get("is_elective") or code in elective_codes:
                continue
            meta = contract_by_code.get(code, {})
            nodes.append(
                {
                    "code": code,
                    "name": n.get("name") or meta.get("name") or code,
                    "domain": n.get("domain") or meta.get("domain"),
                    "parent_code": n.get("parent_code") if "parent_code" in n else meta.get("parent_code"),
                    "level": n.get("level") or meta.get("level") or 2,
                    "description": n.get("description") or meta.get("description"),
                    "is_elective": False,
                }
            )
        if nodes:
            return nodes, latest_release.release_version

    db_nodes = db.execute(
        select(m.KnowledgeNode)
        .where(
            m.KnowledgeNode.subject == subject,
            m.KnowledgeNode.status == "active",
            m.KnowledgeNode.is_elective.is_(False),
        )
        .order_by(m.KnowledgeNode.created_at.asc(), m.KnowledgeNode.code.asc())
    ).scalars().all()
    if db_nodes:
        id_to_code = {n.id: n.code for n in db_nodes}
        latest_ver_sub = (
            select(
                m.KnowledgeNodeVersion.node_id,
                func.max(m.KnowledgeNodeVersion.version).label("max_ver"),
            )
            .where(m.KnowledgeNodeVersion.node_id.in_([n.id for n in db_nodes]))
            .group_by(m.KnowledgeNodeVersion.node_id)
            .subquery()
        )
        ver_rows = db.execute(
            select(m.KnowledgeNodeVersion).join(
                latest_ver_sub,
                (m.KnowledgeNodeVersion.node_id == latest_ver_sub.c.node_id)
                & (m.KnowledgeNodeVersion.version == latest_ver_sub.c.max_ver),
            )
        ).scalars().all()
        ver_by_node = {v.node_id: v for v in ver_rows}
        nodes = []
        for n in db_nodes:
            if n.code in elective_codes:
                continue
            ver = ver_by_node.get(n.id)
            if ver is not None and ver.review_status == "rejected":
                continue
            meta = contract_by_code.get(n.code, {})
            parent_code = (
                (ver.parent_code if ver is not None and ver.parent_code else None)
                or (id_to_code.get(n.parent_id) if n.parent_id else None)
                or meta.get("parent_code")
            )
            nodes.append(
                {
                    "code": n.code,
                    "name": (ver.name if ver is not None else None) or meta.get("name") or n.code,
                    "domain": meta.get("domain"),
                    "parent_code": parent_code,
                    "level": meta.get("level", 2),
                    "description": (ver.description if ver is not None else None) or meta.get("description"),
                    "is_elective": False,
                }
            )
        if nodes:
            return nodes, None

    fallback = [
        {
            "code": c["code"],
            "name": c["name"],
            "domain": c.get("domain"),
            "parent_code": c.get("parent_code"),
            "level": c.get("level", 2),
            "description": c.get("description"),
            "is_elective": False,
        }
        for c in contract_by_code.values()
        if not c.get("is_elective")
    ]
    return fallback, None


def _get_mapped_evidence(
    db: Session,
    learner_id: str,
    subject: str,
    valid_codes: set[str],
    include_school_items: bool = True,
    raw_evidence: list[Evidence] | None = None,
) -> list[Evidence]:
    """将作答证据中的旧/新考点编码统一映射到当前有效非选学节点。"""
    source_evidence = (
        raw_evidence
        if raw_evidence is not None
        else get_evidence(db, learner_id, subject, include_school_items=include_school_items)
    )
    mapped: list[Evidence] = []
    for ev in source_evidence:
        targets = resolve_question_to_candidate_codes(subject, [ev.knowledge_id])
        if not targets and ev.knowledge_id in valid_codes:
            targets = [ev.knowledge_id]
        targets = list(dict.fromkeys(targets))
        if len(targets) != 1:
            continue
        for code in targets:
            if code in valid_codes:
                mapped.append(
                    Evidence(
                        source_event_id=ev.source_event_id,
                        question_version_id=ev.question_version_id,
                        knowledge_id=code,
                        earned_points=ev.earned_points,
                        max_points=ev.max_points,
                        independent=ev.independent,
                        is_first_exposure=ev.is_first_exposure,
                    )
                )
    return mapped


def _resolve_question_knowledge(
    subject: str, raw_codes: list[str] | None, name_map: dict[str, str]
) -> tuple[list[str], list[str]]:
    """解析题目对应的当前知识点编码与面向学生的自然语言标题。"""
    cand_codes = resolve_question_to_candidate_codes(subject, raw_codes)
    if cand_codes:
        titles = [name_map.get(code) or get_topic_label(code) for code in cand_codes]
        return cand_codes, titles
    fallback_codes = list(raw_codes or [])
    titles = [name_map.get(code) or get_topic_label(code) for code in fallback_codes]
    return fallback_codes, titles


def _serialize_question_payload(
    exp: m.Exposure,
    v: m.QuestionVersion,
    subject: str,
    selection_reason: str | None,
    name_map: dict[str, str],
) -> PracticeQuestionPayloadOut:
    """组装面向学生的作答题目载荷，绝不附带参考答案。"""
    _codes, titles = _resolve_question_knowledge(subject, v.knowledge_ids, name_map)
    return PracticeQuestionPayloadOut(
        exposure_id=exp.id,
        question_version_id=v.id,
        purpose=exp.purpose,
        unseen_at_exposure=exp.is_unseen_at_exposure,
        stem=v.stem,
        kind=v.kind,
        group_context=v.group_context,
        media_attachment_id=v.media_attachment_id,
        options=list(v.options or []),
        max_points=v.max_points,
        subject=subject,
        selection_reason=selection_reason,
        knowledge_titles=titles,
    )

def build_student_validation(db: Session, learner_id: str, subject: Subject) -> dict:
    """独立未见题复测的可观察对比；不可比或证据不足绝不宣称涨分。学生端响应移除内部知识点编号。"""
    rows = db.execute(
        select(m.AnswerAttempt, m.QuestionVersion)
        .join(m.Exposure, m.Exposure.id == m.AnswerAttempt.exposure_id)
        .join(m.QuestionVersion, m.QuestionVersion.id == m.AnswerAttempt.question_version_id)
        .join(m.Question, m.Question.id == m.QuestionVersion.question_id)
        .where(
            m.AnswerAttempt.learner_id == learner_id,
            m.Question.subject == subject,
            m.Exposure.purpose == "evaluation",
            m.Exposure.is_unseen_at_exposure.is_(True),
            m.AnswerAttempt.hints_used.is_(False),
            m.AnswerAttempt.earned_points.is_not(None),
            m.AnswerAttempt.scoring_origin == "reviewed_answer_key",
        )
        .order_by(m.AnswerAttempt.created_at, m.AnswerAttempt.id)
    ).all()
    per_kid: dict[str, dict[str, Evidence]] = {}
    for a, v in rows:
        if len(v.knowledge_ids) != 1:
            continue

        per_kid.setdefault(v.knowledge_ids[0], {}).setdefault(
            v.id,
            Evidence(
                source_event_id=a.id,
                question_version_id=v.id,
                knowledge_id=v.knowledge_ids[0],
                earned_points=a.earned_points,
                max_points=a.max_points,
                independent=True,
                is_first_exposure=True,
            ),
        )
    baseline, retest = [], []
    for kid in sorted(per_kid):
        items = list(per_kid[kid].values())
        baseline.extend(items[:MIN_DISTINCT_ITEMS])
        retest.extend(items[MIN_DISTINCT_ITEMS:])
    raw_val = compare_validation(baseline, retest)
    student_knowledge = []
    for item in raw_val["knowledge"]:
        entry = {
            "topic": get_topic_label(item["knowledge_id"]),
            "verdict": item["verdict"],
            "baseline_items": item["baseline_items"],
            "retest_items": item["retest_items"],
        }
        if "baseline_rate" in item:
            entry["baseline_rate"] = item["baseline_rate"]
        if "retest_rate" in item:
            entry["retest_rate"] = item["retest_rate"]
        if "reason" in item:
            entry["reason"] = item["reason"]
        student_knowledge.append(entry)
    return {
        "subject": subject,
        "model_version": raw_val["model_version"],
        "verdict": raw_val["verdict"],
        "comparable": raw_val["comparable"],
        "score_prediction": raw_val["score_prediction"],
        "knowledge": student_knowledge,
        "disclaimer": raw_val["disclaimer"],
    }
