"""État et résultat d'une tâche (lu dans SQLite, jamais chez Auchan)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Request

from ..schemas import JobOut, job_out
from . import get_gateway

router = APIRouter()


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(request: Request, job_id: Annotated[str, Path(max_length=64)]) -> JobOut:
    job = get_gateway(request).jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "tâche inconnue")
    return job_out(job)
