"""学生端智能综合练习、错题 AI 苏格拉底引导、成长状态与知识图谱 API 路由聚合门面。"""

from __future__ import annotations

from fastapi import APIRouter

from .admin_diagnostics_api import _safe_stem_excerpt
from .admin_diagnostics_api import router as admin_diagnostics_router
from .knowledge_game_api import router as knowledge_game_router
from .learning_evidence import (
    _get_mapped_evidence,
    _load_effective_knowledge_nodes,
    build_student_validation,
    get_evidence,
)
from .practice_session_api import router as practice_session_router
from .student_reflection_api import router as student_reflection_router
from .student_reflection_api import serialize_school_coach_session
from .tutor_api import router as tutor_router

router = APIRouter(tags=["learning"])
router.include_router(practice_session_router)
router.include_router(tutor_router)
router.include_router(knowledge_game_router)
router.include_router(student_reflection_router)
router.include_router(admin_diagnostics_router)

__all__ = [
    "_get_mapped_evidence",
    "_load_effective_knowledge_nodes",
    "_safe_stem_excerpt",
    "build_student_validation",
    "get_evidence",
    "router",
    "serialize_school_coach_session",
]
