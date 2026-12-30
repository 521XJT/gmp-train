# -*- coding: utf-8 -*-
"""Pydantic 输入输出模型。"""
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class ExamSpec(BaseModel):
    doc_ids: List[int] = Field(default_factory=list)
    counts: Dict[str, int] = Field(default_factory=lambda: {"judge": 5, "single": 8, "multi": 2})
    difficulty_mix: Dict[str, float] = Field(default_factory=lambda: {"easy": 0.3, "mid": 0.5, "hard": 0.2})
    pass_score: int = 80
    duration_min: int = 20
    title: Optional[str] = None


class StartRequest(BaseModel):
    user_id: int


class SubmitRequest(BaseModel):
    answers: Dict[str, Any] = Field(default_factory=dict)


class QuestionPatch(BaseModel):
    stem: Optional[str] = None
    options: Optional[List[str]] = None
    answer: Optional[Any] = None
    status: Optional[str] = None


class StatusRequest(BaseModel):
    status: str


class QARequest(BaseModel):
    question: str
    doc_ids: Optional[List[int]] = None


class DiffRequest(BaseModel):
    base_id: int


class GenerateRequest(BaseModel):
    doc_id: int
    limit: int = 60
    clause_id: Optional[int] = None


class DemoResetRequest(BaseModel):
    force: bool = True