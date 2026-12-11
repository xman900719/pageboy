"""Private API foundation. Read CODEX_START_HERE.md before extending."""

from __future__ import annotations

import os

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.orm import Session

from . import private_files as files
from .auth import require_admin, require_student
from .database import get_db
from .effect_observation_api import router as p3_observation_router
from .fourcorpus import router as corpus_router
from .growth_index_api import router as p1_storage_router
from .guidance_api import router as guidance_router
from .ingestion import router as ingestion_router
from .learning_api import router as learning_router
from .practice_attempt_api import router as practice_attempt_router
from .question_bank_api import router as question_bank_router
from .school_exam_api import router as school_exam_router
from .school_exam_api import save_school_paper
from .school_exam_items_api import (
    _persist_draft_items,
    _resolve_school_knowledge_meta,
)
from .school_exam_items_api import router as school_exam_items_router
from .school_exam_sync_api import router as school_exam_sync_router
from .special_training_api import router as p2_router

app = FastAPI(title="书童 ShuTong API", version="0.1.0", docs_url=None, redoc_url=None)
app.include_router(ingestion_router)
app.include_router(corpus_router)
app.include_router(learning_router)
app.include_router(p1_storage_router)
app.include_router(p2_router)
app.include_router(p3_observation_router)
app.include_router(question_bank_router)
app.include_router(practice_attempt_router)
app.include_router(school_exam_sync_router)
app.include_router(school_exam_items_router)
app.include_router(school_exam_router)
app.include_router(guidance_router)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[x.strip() for x in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if x.strip()],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.get("/health/live")
def live():
    return {"status": "alive", "app_revision": os.getenv("SHUTONG_APP_REVISION", "dev"), "env": os.getenv("SHUTONG_ENV", "dev")}


@app.get("/health/ready")
def ready(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        raise HTTPException(503, detail="database unavailable")
    return {"status": "ready"}


@app.get("/api/admin/verify")
def verify_admin(owner: str = Depends(require_admin)):
    return {"status": "ok", "role": "admin"}


@app.get("/api/student/verify")
def verify_student(student: str = Depends(require_student)):
    return {"status": "ok", "role": "student"}


__all__ = [
    "_persist_draft_items",
    "_resolve_school_knowledge_meta",
    "app",
    "files",
    "get_db",
    "save_school_paper",
]
