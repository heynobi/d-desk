"""Portfolio layer: cards, theses, no-hindsight allocation, survival/stress, and relationship graph."""
from __future__ import annotations

from .allocation import compute_allocation, render_allocation_markdown
from .cards import Card, CardProblem, labels_on, load_cards, sync_card_history, validate_cards
from .relationships import build_relationships
from .survival import GateCheck, GateVerdict, compute_survival, evaluate_buy_gate, render_survival_markdown
from .theses import Thesis, load_theses, sync_thesis_history, validate_theses

__all__ = [
    "Card",
    "CardProblem",
    "GateCheck",
    "GateVerdict",
    "Thesis",
    "build_relationships",
    "compute_allocation",
    "compute_survival",
    "evaluate_buy_gate",
    "labels_on",
    "load_cards",
    "load_theses",
    "render_allocation_markdown",
    "render_survival_markdown",
    "sync_card_history",
    "sync_thesis_history",
    "validate_cards",
    "validate_theses",
]
