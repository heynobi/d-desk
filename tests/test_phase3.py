"""Phase 3 test suite: sizing, plain-text plans, handoff authorization, RSS/Inbox source ingestion, agent pack, and persona_guard."""
from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

from ddesk.agents import install_agent_pack
from ddesk.cli import main as cli_main
from ddesk.common import read_jsonl, write_text_atomic
from ddesk.config import load_config
from ddesk.pipeline import run_pipeline
from ddesk.planning import create_trade_plan, latest_handoff_states, load_plans, log_handoff
from ddesk.research import ingest_sources, parse_feed_xml
from ddesk.scaffold import init_vault


def _load_guard_module():
    guard_path = Path(__file__).resolve().parents[1] / "agent_pack" / "hooks" / "persona_guard.py"
    spec = importlib.util.spec_from_file_location("persona_guard", guard_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestPhase3PlanningAndGuardrails(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "demo"
        self.vault = init_vault(self.root, demo=True)
        self.cfg = load_config(self.vault.config_file)
        self.pipe = run_pipeline(self.vault, self.cfg, offline=True, quiet=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_plan_requires_invalidation_before_sizing(self) -> None:
        with self.assertRaises(ValueError):
            create_trade_plan(
                self.vault,
                self.cfg,
                symbol="NEWCO",
                entry=50.0,
                stop=45.0,
                invalidation="   ",
                alloc=self.pipe.allocation,
            )

    def test_plan_cleared_writes_markdown_and_logs_handoffs(self) -> None:
        rec, sizing, verdict = create_trade_plan(
            self.vault,
            self.cfg,
            symbol="NEWCO",
            entry=50.0,
            stop=45.0,
            invalidation="Weekly close below 45",
            thesis="Grid utility steady growth",
            sector="Utilities",
            atr_14=2.5,  # 5.0 / 2.5 = 2.0x ATR (within 1.5..3.0)
            alloc=self.pipe.allocation,
            date="2026-01-20",
        )
        self.assertEqual(verdict.verdict, "CLEARED")
        self.assertEqual(rec.status, "proposed")
        # 1% of 25,000 = $250 risk / $5 risk_per_share = 50 shares
        self.assertEqual(sizing.shares, 50)
        self.assertTrue(rec.path.is_file())
        md = rec.path.read_text(encoding="utf-8")
        self.assertIn("### Trade history · NEWCO", md)
        self.assertIn("Weekly close below 45", md)

        plans = load_plans(self.vault)
        self.assertTrue(any(p.id == rec.id for p in plans))

        states = latest_handoff_states(self.vault)
        self.assertEqual(states[rec.id]["status"], "cleared")
        self.assertEqual(states[rec.id]["actor"], "auditor")

    def test_plan_vetoed_for_cap_breach_and_tight_atr_stop(self) -> None:
        rec, _, verdict = create_trade_plan(
            self.vault,
            self.cfg,
            symbol="MEDCO",
            entry=150.0,
            stop=149.0,  # $1 stop vs $2 ATR -> 0.5x ATR (< 1.5x min) AND MEDCO > 20% cap
            invalidation="Break below 149",
            atr_14=2.0,
            alloc=self.pipe.allocation,
            date="2026-01-20",
        )
        self.assertEqual(verdict.verdict, "VETOED")
        self.assertEqual(rec.status, "vetoed")
        veto_rules = {c.rule for c in verdict.checks if c.status == "VETO"}
        self.assertIn("single_name_cap", veto_rules)
        self.assertIn("stop_atr_floor", veto_rules)

    def test_handoff_role_authorization_and_override_requires_note(self) -> None:
        # Trader cannot self-approve or clear its own plan
        with self.assertRaises(PermissionError):
            log_handoff(self.vault, item_id="P-1", status="approved", actor="trader")
        with self.assertRaises(PermissionError):
            log_handoff(self.vault, item_id="P-1", status="cleared", actor="trader")
        # Human override without a dated reason is rejected
        with self.assertRaises(ValueError):
            log_handoff(self.vault, item_id="P-1", status="overridden", actor="human", note="")
        # Human override with explicit reason succeeds
        row = log_handoff(
            self.vault,
            item_id="P-1",
            status="overridden",
            actor="human",
            note="Temporary exception approved post earnings review",
        )
        self.assertEqual(row["status"], "overridden")

    def test_rss_parser_and_inbox_source_ingest(self) -> None:
        sample_rss = """<?xml version="1.0"?>
        <rss version="2.0"><channel><title>Macro Feed</title>
          <item><title>PMI rises to 53.2</title><link>https://example.com/pmi</link><description>Expansion</description></item>
        </channel></rss>"""
        parsed = parse_feed_xml(sample_rss, "macro-rss")
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["title"], "PMI rises to 53.2")
        self.assertEqual(parsed[0]["grade"], "unverified")

        # Add manual inbox source + note bullet -> offline ingest picks it up and deduplicates
        write_text_atomic(
            self.vault.sources_dir / "inbox.md",
            "---\nid: inbox\nkind: manual\nstatus: active\n---\n# Inbox\n",
        )
        write_text_atomic(
            self.vault.researcher / "Inbox.md",
            "# Research Inbox\n- Check utility CapEx orders from Q4 filings\n",
        )
        s1 = ingest_sources(self.vault, offline=True)
        self.assertEqual(s1["new_items"], 1)
        s2 = ingest_sources(self.vault, offline=True)
        self.assertEqual(s2["new_items"], 0)
        items = read_jsonl(self.vault.researcher / "raw" / "items.jsonl")
        self.assertEqual(len(items), 1)

    def test_init_agents_and_persona_guard_rules(self) -> None:
        counts = install_agent_pack(self.vault, target="all")
        self.assertEqual(counts["charters"], 4)
        self.assertEqual(counts["hooks"], 1)
        self.assertTrue((self.vault.root / ".claude" / "hooks" / "persona_guard.py").is_file())
        self.assertTrue((self.vault.root / ".agents" / "skills" / "research" / "SKILL.md").is_file())
        self.assertTrue((self.vault.researcher / "CHARTER.md").is_file())

        guard = _load_guard_module()

        # 1. Order execution denied for everyone (even Desk)
        d, _ = guard.decide({"tool_name": "mcp__broker__place_order", "tool_input": {}}, vault=self.vault.root)
        self.assertEqual(d, "deny")

        # 2. Researcher cannot read Auditor/ or Trader/
        d, _ = guard.decide(
            {
                "agent_type": "researcher",
                "tool_name": "Read",
                "tool_input": {"file_path": str(self.vault.auditor / "reports" / "Allocation.md")},
            },
            vault=self.vault.root,
        )
        self.assertEqual(d, "deny")

        # 3. Researcher CAN read Desk/.cache/universe.json
        d, _ = guard.decide(
            {
                "agent_type": "researcher",
                "tool_name": "Read",
                "tool_input": {"file_path": str(self.vault.cache / "universe.json")},
            },
            vault=self.vault.root,
        )
        self.assertEqual(d, "allow")

        # 4. Trader cannot write inside Auditor/
        d, _ = guard.decide(
            {
                "agent_type": "trader",
                "tool_name": "Write",
                "tool_input": {"file_path": str(self.vault.auditor / "fills" / "fake.csv")},
            },
            vault=self.vault.root,
        )
        self.assertEqual(d, "deny")

        # 5. Trader CAN write inside Trader/
        d, _ = guard.decide(
            {
                "agent_type": "trader",
                "tool_name": "Write",
                "tool_input": {"file_path": str(self.vault.trader / "plans" / "P-test.md")},
            },
            vault=self.vault.root,
        )
        self.assertEqual(d, "allow")

    def test_cli_phase3_commands(self) -> None:
        self.assertEqual(cli_main(["init-agents", "--vault", str(self.root)]), 0)
        self.assertEqual(
            cli_main(
                [
                    "plan",
                    "NEWCO",
                    "--entry",
                    "50",
                    "--stop",
                    "45",
                    "--invalidation",
                    "Close below 45",
                    "--sector",
                    "Utilities",
                    "--vault",
                    str(self.root),
                ]
            ),
            0,
        )
        self.assertEqual(
            cli_main(
                [
                    "handoff",
                    "P-TEST-01",
                    "--status",
                    "approved",
                    "--actor",
                    "human",
                    "--note",
                    "Reviewed mirror and cap headroom",
                    "--vault",
                    str(self.root),
                ]
            ),
            0,
        )


if __name__ == "__main__":
    unittest.main()
