"""Installer for the portable d-desk Agent Pack (`ddesk init-agents`).

Installs persona charters, configurable `persona_guard.py`, `AGENTS.md`, `CLAUDE.md`,
and portable skills into `.agents/skills/` and/or `.claude/` inside any user vault.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from .common import VaultPaths, write_json, write_text_atomic

AGENTS_MD_TEMPLATE = """# AGENTS.md — Decision Desk (`d-desk`)

This vault is governed by four isolated personas with clear goals:
- **Researcher** (`Researcher/CHARTER.md`) -> **Signals** (blind to money; reads `Desk/.cache/universe.json` only)
- **Trader** (`Trader/CHARTER.md`) -> **Strategies** (theses, playbooks, invalidation before sizing; never places orders)
- **Auditor** (`Auditor/CHARTER.md`) -> **Survivorship** (mechanical veto on `desk.toml` limits; reconcile-gated truth)
- **Desk** (`Desk/CHARTER.md`) -> **Decisions** (routes handoffs in sequence; human holds final authority)

Authority order: **Human (dated exception) > Auditor (Survivorship) > Trader (Strategy) > Researcher (Signal)**.

Non-negotiable rules:
- Never place, modify, or cancel broker orders.
- Never publish or audit money reports when `ddesk reconcile` fails.
- Always run `ddesk history <SYMBOL>` before planning a trade.
"""

CLAUDE_SETTINGS = {
    "hooks": {
        "PreToolUse": [
            {
                "matcher": ".*",
                "hooks": [
                    {
                        "type": "command",
                        "command": "python3 .claude/hooks/persona_guard.py",
                    }
                ],
            }
        ]
    }
}


def _pack_root() -> Path:
    # Works both from source checkout (`<repo>/agent_pack`) and installed editable package
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "agent_pack"
        if candidate.is_dir():
            return candidate
    raise FileNotFoundError("agent_pack directory not found alongside ddesk package.")


def install_agent_pack(
    vault: VaultPaths,
    *,
    target: str = "all",  # "all" | "claude" | "agents"
    force: bool = False,
) -> dict[str, int]:
    """Install persona charters, guardrail hook, and skills into `vault`."""
    pack = _pack_root()
    counts = {"charters": 0, "skills": 0, "hooks": 0}

    # 1. Install top-level AGENTS.md + CLAUDE.md
    for name in ("AGENTS.md", "CLAUDE.md"):
        dest = vault.root / name
        if force or not dest.exists():
            write_text_atomic(dest, AGENTS_MD_TEMPLATE)

    # 2. Install persona CHARTER.md inside each persona folder
    charter_map = {
        "researcher.md": vault.researcher / "CHARTER.md",
        "trader.md": vault.trader / "CHARTER.md",
        "auditor.md": vault.auditor / "CHARTER.md",
        "desk.md": vault.desk / "CHARTER.md",
    }
    for src_name, dest in charter_map.items():
        src = pack / "personas" / src_name
        if src.is_file() and (force or not dest.exists()):
            write_text_atomic(dest, src.read_text(encoding="utf-8"))
            counts["charters"] += 1

    # 3. Install Claude Code pack (.claude/agents, .claude/hooks, .claude/skills, settings.json)
    if target in ("all", "claude"):
        claude_dir = vault.root / ".claude"
        for sub in ("agents", "hooks", "skills"):
            (claude_dir / sub).mkdir(parents=True, exist_ok=True)
        for src in (pack / "personas").glob("*.md"):
            dest = claude_dir / "agents" / src.name
            if force or not dest.exists():
                shutil.copy2(src, dest)
        guard_src = pack / "hooks" / "persona_guard.py"
        guard_dest = claude_dir / "hooks" / "persona_guard.py"
        if guard_src.is_file() and (force or not guard_dest.exists()):
            shutil.copy2(guard_src, guard_dest)
            counts["hooks"] += 1
        settings_dest = claude_dir / "settings.json"
        if force or not settings_dest.exists():
            write_json(settings_dest, CLAUDE_SETTINGS)
        for skill_dir in (pack / "skills").iterdir():
            if not skill_dir.is_dir():
                continue
            dest_dir = claude_dir / "skills" / skill_dir.name
            if dest_dir.exists() and force:
                shutil.rmtree(dest_dir)
            if not dest_dir.exists():
                shutil.copytree(skill_dir, dest_dir)
                counts["skills"] += 1

    # 4. Install portable .agents/skills/ (Antigravity / Codex / generic agents)
    if target in ("all", "agents"):
        agents_skills = vault.root / ".agents" / "skills"
        agents_skills.mkdir(parents=True, exist_ok=True)
        for skill_dir in (pack / "skills").iterdir():
            if not skill_dir.is_dir():
                continue
            dest_dir = agents_skills / skill_dir.name
            if dest_dir.exists() and force:
                shutil.rmtree(dest_dir)
            if not dest_dir.exists():
                shutil.copytree(skill_dir, dest_dir)
                counts["skills"] += 1

    return counts
