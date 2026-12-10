from __future__ import annotations

from pathlib import Path
from fastapi import HTTPException
from sqlalchemy.orm import Session

from . import k12100_backfill as backfill
from . import k12100_incremental_backfill as incremental
from . import k12100_reflection_materials as materials
from . import k12100_report_exchange as exchange
from . import models as m


def _target(db: Session, owner: str, exam_id: str) -> dict:
    exam = db.get(m.SchoolExam, exam_id)
    if exam is None or exam.learner_id != owner:
        raise HTTPException(404, detail="exam not found")
    external_id = str(exam.external_exam_id or "").strip()
    name = str(exam.series_title or exam.title or "").strip()
    if not external_id or not name or not exam.exam_date or not exam.confirmed_by_user:
        raise HTTPException(409, detail="K12100_REFLECTION_IDENTITY_REQUIRED")
    return {"exam_name": name, "exam_date": exam.exam_date.isoformat(), "external_exam_id": external_id}


def start_reflection_sync(db: Session, *, owner: str, exam_id: str) -> dict:
    target = _target(db, owner, exam_id)

    def worker(job_id, root, creds, session_factory):
        backfill._update_job(job_id, state="collecting", progress_percent=20,
                            stage_message="正在获取校考逐题复盘数据，不重复下载总分报告")
        try:
            bundle, error = exchange.collect_reflection(root, **target)
        except Exception:
            raise RuntimeError("K12100_REFLECTION_SYNC_FAILED: 逐题数据交接失败") from None
        if error:
            code = error if error in exchange._ERRORS else "K12100_REFLECTION_SYNC_FAILED"
            raise RuntimeError(f"{code}: 逐题数据采集未完成")
        if not bundle:
            raise RuntimeError("K12100_REFLECTION_SYNC_FAILED: 未取得逐题数据")
        backfill._update_job(job_id, state="backfilling", progress_percent=65,
                            stage_message="正在核对考试身份及已确认逐题得分")
        try:
            with session_factory() as worker_db:
                if _target(worker_db, owner, exam_id) != target:
                    raise HTTPException(409, detail="K12100_REFLECTION_IDENTITY_REQUIRED")
                exam = worker_db.get(m.SchoolExam, exam_id)
                preview = incremental.run_incremental_backfill(worker_db, exam, bundle,
                            dry_run=True, require_verified_scores=True)
                if preview.get("identity_blocked") or preview["matched_records"] <= preview.get("blocked_matches", 0):
                    raise HTTPException(409, detail="K12100_REFLECTION_NO_VERIFIED_MATCH")
                result = incremental.run_incremental_backfill(worker_db, exam, bundle,
                            require_verified_scores=True)
        except HTTPException:
            raise
        except Exception:
            raise RuntimeError("K12100_REFLECTION_SYNC_FAILED: 逐题复盘补全失败，未返回原始数据") from None
        public = {key: result[key] for key in ("exam_id", "matched_records", "blocked_matches", "filled",
                   "metadata_updated_count", "student_answer_filled", "correct_answer_filled", "conflicts_added",
                   "skipped_unchanged", "scope_excluded_marked") if key in result}
        backfill._update_job(job_id, state="backfilling", progress_percent=80,
                            stage_message="逐题答案已补全，正在核对本地原卷及单题作答图")
        try:
            with session_factory() as material_db:
                if _target(material_db, owner, exam_id) != target:
                    raise ValueError("exam identity changed")
                material_result = materials.run_material_backfill(material_db, material_db.get(m.SchoolExam, exam_id), bundle)
        except Exception:
            material_result = {"status": "failed", "reason": "material_sync_failed"}
        public["materials"] = material_result
        needs_review = bool(material_result.get("pending") or material_result.get("status") == "failed" or public.get("blocked_matches") or public.get("conflicts_added"))
        backfill._update_job(job_id, state="completed", progress_percent=100,
                            stage_message="复盘增量同步结束，仍有待核实事项" if needs_review else "复盘增量同步结束，未发现新增待核实事项",
                            reflection_result=public)

    return backfill.launch_k12100_job(db, kind="reflection", initial_stage_message="准备同步校考逐题复盘数据",
                                       extra_fields={"exam_keyword": target["exam_name"], "confirm_total_scores": False},
                                       worker_fn=worker)
