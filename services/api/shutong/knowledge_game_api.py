"""成长状态、知识图谱与双游戏配置 API 路由。"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import models as m
from . import private_files as files
from .auth import require_admin, require_student
from .database import get_db
from .guidance import MODEL_VERSION, compute_knowledge_mastery, summarize_growth
from .learning_evidence import _get_mapped_evidence, _load_effective_knowledge_nodes
from .learning_growth import school_facts
from .schemas import (
    GrowthStatusOut,
    KnowledgeGameConfigMapOut,
    KnowledgeGameSubjectConfigIn,
    KnowledgeGameSubjectConfigOut,
    KnowledgeGraphOut,
    SchoolExamSubject,
    Subject,
)
from .taxonomy_bridge import get_prerequisite_edges

router = APIRouter(tags=["learning"])

_GAME_SUBJECTS: tuple[Subject, ...] = ("math", "chinese", "english", "physics")


@router.get("/api/growth/status", response_model=GrowthStatusOut)
def growth_status(
    subject: SchoolExamSubject,
    student: str = Depends(require_student),
    db: Session = Depends(get_db),
):
    """返回学生成长状态：优势知识点、薄弱不足、领域雷达、近期错题数与当前学习目标。"""
    nodes, release_version = _load_effective_knowledge_nodes(db, subject) if subject != "ethics" else ([], None)
    valid_codes = {n["code"] for n in nodes}
    evidence = _get_mapped_evidence(db, student, subject, valid_codes)
    mastery_items = compute_knowledge_mastery(nodes, evidence)
    growth = summarize_growth(mastery_items)

    recent_wrong_count = (
        db.scalar(
            select(func.count())
            .select_from(m.AnswerAttempt)
            .join(m.QuestionVersion, m.QuestionVersion.id == m.AnswerAttempt.question_version_id)
            .join(m.Question, m.Question.id == m.QuestionVersion.question_id)
            .where(
                m.AnswerAttempt.learner_id == student,
                m.Question.subject == subject,
                m.AnswerAttempt.earned_points.is_not(None),
                m.AnswerAttempt.earned_points < m.AnswerAttempt.max_points,
            )
        )
        or 0
    )

    latest_goal = db.execute(
        select(m.Goal)
        .where(m.Goal.learner_id == student, m.Goal.subject == subject)
        .order_by(m.Goal.version.desc())
        .limit(1)
    ).scalar_one_or_none()
    current_goal = (
        {
            "id": latest_goal.id,
            "version": latest_goal.version,
            "target_points": latest_goal.target_points,
            "max_points": latest_goal.max_points,
            "minutes_per_day": latest_goal.minutes_per_day,
        }
        if latest_goal is not None
        else None
    )

    facts, opportunities = school_facts(db, student, subject, {n["code"]: n["name"] for n in nodes})
    from .growth_index_api import list_verified_progress
    comparisons = list_verified_progress(db, student, subject)
    return GrowthStatusOut(
        subject=subject,
        school_exams=facts,
        opportunities=opportunities,
        progress_records=comparisons,
        evidence_gaps=(["不足以判断：尚无已确认的本学科校考成绩"] if not any(f["confirmed_by_user"] for f in facts) else [])
            + (["不足以判断：尚无已审核知识点"] if not nodes else [])
            + (["不足以判断：尚无具备完整可比性依据的后续校考"] if not comparisons else []),
        model_version=MODEL_VERSION,
        release_version=release_version,
        planning_threshold=growth["planning_threshold"],
        knowledge_status=("mapping_pending" if not nodes else "available" if any(item["sample_size"] > 0 for item in mastery_items) else "no_evidence"),
        summary_counts=growth["summary_counts"] if nodes else None,
        strengths=growth["strengths"],
        weaknesses=growth["weaknesses"],
        developing=growth["developing"],
        untested_highlights=growth["untested_highlights"],
        domain_radar=growth["domain_radar"],
        recent_wrong_count=recent_wrong_count,
        current_goal=current_goal,
        disclaimer=growth["disclaimer"],
    )


@router.get("/api/knowledge/graph", response_model=KnowledgeGraphOut)
def knowledge_graph(
    subject: Subject,
    student: str = Depends(require_student),
    db: Session = Depends(get_db),
):
    """返回学生端知识图谱（已发布非选学节点 + 层级/前置边 + 学生实时掌握状态高亮）。"""
    nodes, release_version = _load_effective_knowledge_nodes(db, subject)
    valid_codes = {n["code"] for n in nodes}
    evidence = _get_mapped_evidence(db, student, subject, valid_codes)
    mastery_items = compute_knowledge_mastery(nodes, evidence)
    growth = summarize_growth(mastery_items)

    edges: list[dict] = []
    for n in nodes:
        if n.get("parent_code") and n["parent_code"] in valid_codes:
            edges.append(
                {
                    "source": n["parent_code"],
                    "target": n["code"],
                    "relation": "所属模块",
                    "edge_type": "hierarchy",
                }
            )
    edges.extend(get_prerequisite_edges(subject, valid_codes=valid_codes))

    return KnowledgeGraphOut(
        subject=subject,
        release_version=release_version,
        model_version=MODEL_VERSION,
        summary_counts=growth["summary_counts"],
        nodes=mastery_items,
        edges=edges,
    )


_GAME_SUBJECTS: tuple[Subject, ...] = ("math", "chinese", "english", "physics")


def _knowledge_game_config_path() -> Path:
    """解析当前隔离环境下知识游戏管控配置文件路径（与真实答题证据及跨环境路径物理隔离）。"""
    root = files.private_root()
    root.mkdir(parents=True, exist_ok=True)
    return root / "_knowledge_game_config.json"


def _default_subject_game_config(subject: Subject) -> dict[str, Any]:
    return {
        "subject": subject,
        "alchemy_enabled": True,
        "expedition_enabled": True,
        "initial_shields": 3,
        "prioritize_weak": True,
        "practice_gate": "recommended",
        "reset_epoch": 0,
        "updated_at": None,
    }


def _load_knowledge_game_configs() -> dict[Subject, KnowledgeGameSubjectConfigOut]:
    path = _knowledge_game_config_path()
    raw: dict[str, Any] = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        except (OSError, json.JSONDecodeError):
            raw = {}
    out: dict[Subject, KnowledgeGameSubjectConfigOut] = {}
    for subj in _GAME_SUBJECTS:
        base = _default_subject_game_config(subj)
        entry = raw.get(subj)
        if isinstance(entry, dict):
            base.update({k: v for k, v in entry.items() if k in base})
        base["subject"] = subj
        try:
            out[subj] = KnowledgeGameSubjectConfigOut(**base)
        except Exception:
            out[subj] = KnowledgeGameSubjectConfigOut(**_default_subject_game_config(subj))
    return out


def _save_knowledge_game_configs(configs: dict[Subject, KnowledgeGameSubjectConfigOut]) -> None:
    path = _knowledge_game_config_path()
    payload = {subj: cfg.model_dump(mode="json") for subj, cfg in configs.items()}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


@router.get("/api/knowledge/game-config", response_model=KnowledgeGameConfigMapOut)
def get_student_knowledge_game_config(_student: str = Depends(require_student)):
    """学生端只读获取四科知识游戏基础管控开关与难度参数。"""
    return KnowledgeGameConfigMapOut(subjects=_load_knowledge_game_configs())


@router.get("/api/admin/knowledge/game-config", response_model=KnowledgeGameConfigMapOut)
def get_admin_knowledge_game_config(_admin: str = Depends(require_admin)):
    """管理端读取四科知识游戏基础管控开关与难度参数。"""
    return KnowledgeGameConfigMapOut(subjects=_load_knowledge_game_configs())


@router.put("/api/admin/knowledge/game-config/{subject}", response_model=KnowledgeGameSubjectConfigOut)
def update_admin_knowledge_game_config(
    subject: Subject,
    payload: KnowledgeGameSubjectConfigIn,
    _admin: str = Depends(require_admin),
):
    """管理端更新单学科知识游戏启停开关、护盾数、靶向策略或重置学生本学科游戏进度。"""
    configs = _load_knowledge_game_configs()
    prev = configs[subject]
    next_epoch = prev.reset_epoch + (1 if payload.increment_reset_epoch else 0)
    updated = KnowledgeGameSubjectConfigOut(
        subject=subject,
        alchemy_enabled=payload.alchemy_enabled,
        expedition_enabled=payload.expedition_enabled,
        initial_shields=payload.initial_shields,
        prioritize_weak=payload.prioritize_weak,
        practice_gate=payload.practice_gate,
        reset_epoch=next_epoch,
        updated_at=datetime.now(timezone.utc),
    )
    configs[subject] = updated
    _save_knowledge_game_configs(configs)
    return updated
