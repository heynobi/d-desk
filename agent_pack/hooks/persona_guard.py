#!/usr/bin/env python3
"""Configurable PreToolUse guardrail hook for d-desk personas.

Enforces four mechanical rules read from `<VAULT>/desk.toml` (`[guardrails]`):
  1. Order execution tools (place/modify/cancel orders) are DENIED for every persona.
  2. Any user-configured approval tool regex (`require_human_approval_tools`) is
     DENIED for sub-personas and ASKS the human in the Desk main session.
  3. Persona write isolation: Researcher/Trader/Auditor may write ONLY inside their own folder.
  4. Researcher money blindness: Researcher cannot read Trader/, Auditor/, or money caches
     (it sees the book strictly through `Desk/.cache/universe.json`).
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import tomllib
from pathlib import Path

PERSONAS = {"researcher": "Researcher", "trader": "Trader", "auditor": "Auditor"}
IDENTITY_KEYS = ("agent_type", "agent_name", "subagent_type", "agent_id")
RESEARCHER_DENY_PREFIXES = ("Trader/", "Auditor/", "Desk/")
RESEARCHER_ALLOW_PREFIXES = (
    "Desk/.cache/universe.json",
    "Desk/.cache/prices/",
    "Desk/CHARTER.md",
)
ORDER_EXEC_RE = re.compile(
    r"(place_order|modify_order|cancel_order|submit_order|execute_order|__orders$)",
    re.I,
)
ORDER_WRITE_MODES = {"place", "modify", "cancel", "submit", "execute"}


def find_vault(start: Path | None = None) -> Path:
    env = os.environ.get("DDESK_VAULT") or os.environ.get("CLAUDE_PROJECT_DIR")
    if env:
        return Path(env).expanduser().resolve()
    cur = (start or Path(__file__).resolve()).resolve()
    for p in (cur, *cur.parents):
        if (p / "desk.toml").is_file():
            return p
    return Path.cwd().resolve()


def load_guardrail_settings(vault: Path) -> dict:
    cfg_path = vault / "desk.toml"
    defaults = {
        "forbid_order_execution": True,
        "require_human_approval_tools": [],
        "enforce_persona_boundaries": True,
    }
    if not cfg_path.is_file():
        return defaults
    try:
        data = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
        section = data.get("guardrails") or {}
        return {**defaults, **section}
    except (OSError, tomllib.TOMLDecodeError):
        return defaults


def detect_persona(event: dict) -> str | None:
    for key in IDENTITY_KEYS:
        val = str(event.get(key) or "").lower()
        for name, folder in PERSONAS.items():
            if name in val:
                return folder
    return None


def rel_path(vault: Path, raw_path: str) -> str:
    if not raw_path:
        return ""
    try:
        return Path(raw_path).expanduser().resolve().relative_to(vault.resolve()).as_posix()
    except (ValueError, OSError):
        return "<outside-vault>"


def decide(event: dict, vault: Path | None = None) -> tuple[str, str]:
    vault_root = vault or find_vault()
    settings = load_guardrail_settings(vault_root)

    tool = str(event.get("tool_name") or "")
    inp = event.get("tool_input") or {}
    mode = str(inp.get("mode") or "").lower()
    who = detect_persona(event)

    # 1. Never place, modify, or cancel orders
    if settings.get("forbid_order_execution", True):
        if ORDER_EXEC_RE.search(tool):
            if not mode or mode in ORDER_WRITE_MODES:
                return (
                    "deny",
                    "d-desk guardrail: order execution is forbidden for all agents. Place orders yourself.",
                )

    # 2. User-configured human-approval tool patterns (e.g. broker alerts/triggers)
    for pattern in settings.get("require_human_approval_tools") or []:
        try:
            if re.search(pattern, tool):
                if who:
                    return (
                        "deny",
                        f"{who} cannot invoke {tool}. Put exact parameters in a proposal so Desk can ask the human.",
                    )
                return (
                    "ask",
                    f"d-desk guardrail: confirm exact parameters for {tool} before proceeding.",
                )
        except re.error:
            continue

    if not settings.get("enforce_persona_boundaries", True):
        return "allow", ""

    # 3. Persona folder write isolation
    if who and tool in ("Write", "Edit", "NotebookEdit", "write_file", "edit_file"):
        target = str(inp.get("file_path") or inp.get("notebook_path") or inp.get("Path") or "")
        rel = rel_path(vault_root, target)
        if not rel.startswith(who + "/"):
            return (
                "deny",
                f"{who} may write only inside {who}/ (tried to write {rel or '<unknown>'}).",
            )

    # 4. Researcher blindness to money
    if who == "Researcher" and tool in ("Read", "Grep", "Glob", "read_file"):
        target = str(inp.get("file_path") or inp.get("path") or inp.get("Path") or "")
        if not target:
            return (
                "deny",
                "Researcher must target Researcher/ or Desk/.cache/universe.json (blind to money).",
            )
        rel = rel_path(vault_root, target)
        if rel.startswith(RESEARCHER_DENY_PREFIXES) and not rel.startswith(RESEARCHER_ALLOW_PREFIXES):
            return (
                "deny",
                f"Researcher is blind to money and cannot read {rel} (use Desk/.cache/universe.json).",
            )

    return "allow", ""


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0

    vault = find_vault()
    decision, reason = decide(event, vault=vault)

    try:
        log = vault / "Desk" / ".cache" / "logs" / "guard.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {
                        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "tool": event.get("tool_name"),
                        "persona": detect_persona(event) or "Desk",
                        "decision": decision,
                    }
                )
                + "\n"
            )
    except OSError:
        pass

    if decision == "allow":
        return 0

    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": decision,
                    "permissionDecisionReason": reason,
                }
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
