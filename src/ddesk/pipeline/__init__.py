"""Deterministic, zero-LLM pipeline runner (`ddesk run`)."""
from __future__ import annotations

from .run import PipelineResult, run_pipeline

__all__ = ["PipelineResult", "run_pipeline"]
