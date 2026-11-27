"""Desk Control Plane UI backend (stdlib HTTP server + JSON view models)."""
from __future__ import annotations

from .board import build_board_payload
from .server import serve_board

__all__ = ["build_board_payload", "serve_board"]
