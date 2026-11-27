"""Phase 2 test suite: cards, theses, no-hindsight history, universe blindness, allocation, survival gate, relationships, and pipeline."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from ddesk.cli import main as cli_main
from ddesk.common import read_json, read_jsonl, write_text_atomic
from ddesk.config import load_config
from ddesk.ledger import Book
from ddesk.pipeline import run_pipeline
from ddesk.portfolio import compute_allocation, evaluate_buy_gate, labels_on, load_cards, load_theses
from ddesk.research import build_universe
from ddesk.scaffold import init_vault


class TestPhase2Engine(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "demo"
        self.vault = init_vault(self.root, demo=True)
        self.cfg = load_config(self.vault.config_file)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_full_offline_pipeline_and_outputs(self) -> None:
        res = run_pipeline(self.vault, self.cfg, offline=True, quiet=True)
        self.assertFalse(res.has_failures)
        self.assertEqual(res.status_of("reconcile"), "ok")
        self.assertEqual(res.status_of("allocation"), "ok")
        self.assertEqual(res.status_of("relationships"), "ok")
        self.assertEqual(res.status_of("home"), "ok")

        # Generated files exist
        self.assertTrue((self.vault.auditor / "reports" / "Allocation.md").is_file())
        self.assertTrue((self.vault.auditor / "reports" / "Survival.md").is_file())
        self.assertTrue((self.vault.desk / "00 - Home.md").is_file())
        self.assertTrue((self.vault.cache / "relationships.json").is_file())
        self.assertTrue((self.vault.cache / "run.json").is_file())

        # Generated history block injected into ACME card without erasing human thesis
        acme_text = (self.vault.cards_dir / "ACME.md").read_text(encoding="utf-8")
        self.assertIn("Industrial automation leader", acme_text)
        self.assertIn("### Trade history · ACME", acme_text)

    def test_researcher_universe_contains_zero_money_fields(self) -> None:
        cards = load_cards(self.vault)
        theses = load_theses(self.vault)
        uni = build_universe(self.vault, cards, theses, write=True)
        serialized = json.dumps(uni).lower()
        for forbidden in ("qty", "avg_cost", "cost_basis", "unrealized", "realized", "pnl", "book_value"):
            self.assertNotIn(forbidden, serialized)
        self.assertEqual(len(uni["symbols"]), 4)

    def test_allocation_blocks_when_reconcile_has_gaps(self) -> None:
        bad_snap = self.vault.holdings_snapshot.read_text(encoding="utf-8").replace(
            "ACME,240", "ACME,999"
        )
        write_text_atomic(self.vault.holdings_snapshot, bad_snap)
        res = run_pipeline(self.vault, self.cfg, offline=True, quiet=True)
        self.assertEqual(res.status_of("reconcile"), "blocked")
        self.assertEqual(res.status_of("allocation"), "skipped")
        self.assertEqual(res.status_of("survival"), "skipped")
        self.assertIsNone(res.allocation)

    def test_no_hindsight_card_history(self) -> None:
        run_pipeline(self.vault, self.cfg, offline=True, quiet=True)
        rows = read_jsonl(self.vault.card_history)
        self.assertGreaterEqual(len(rows), 4)
        # ACME was stated on 2024-02-10 -> untagged before that date, tagged on/after
        self.assertIsNone(labels_on(rows, "ACME", "2024-01-01"))
        acme_lbl = labels_on(rows, "ACME", "2024-06-01")
        self.assertIsNotNone(acme_lbl)
        self.assertEqual(acme_lbl["sector"], "Technology")

        # Historical --as-of allocation on 2024-12-31 works cleanly
        self.assertEqual(
            cli_main(["allocation", "--vault", str(self.root), "--as-of", "2024-12-31"]),
            0,
        )

    def test_survival_detects_medco_cap_breach_and_orbit_unconfirmed(self) -> None:
        res = run_pipeline(self.vault, self.cfg, offline=True, quiet=True)
        assert res.survival is not None
        breached_syms = [b["symbol"] for b in res.survival["breaches"]["single_name"]]
        self.assertIn("MEDCO", breached_syms)
        self.assertIn("ORBIT", res.survival["unconfirmed_holdings"])

    def test_auditor_buy_gate_vetoes_cap_breach_and_reentry_cooldown(self) -> None:
        res = run_pipeline(self.vault, self.cfg, offline=True, quiet=True)
        assert res.allocation is not None
        book = Book(self.vault)

        # MEDCO is already above 20% cap -> adding $5,000 must be VETOED
        v_medco = evaluate_buy_gate("MEDCO", 5000.0, res.allocation, self.cfg, book, today="2026-01-20")
        self.assertEqual(v_medco.verdict, "VETOED")
        self.assertTrue(any(c.rule == "single_name_cap" and c.status == "VETO" for c in v_medco.checks))

        # RUSTY closed at a loss on 2024-10-03 -> buying 3 days later must be VETOED by cooldown
        v_rusty = evaluate_buy_gate("RUSTY", 2000.0, res.allocation, self.cfg, book, today="2024-10-06")
        self.assertEqual(v_rusty.verdict, "VETOED")
        self.assertTrue(any(c.rule == "reentry_cooldown" and c.status == "VETO" for c in v_rusty.checks))

        # Small buy in a fresh name passes cleanly
        v_fresh = evaluate_buy_gate("NEWCO", 3000.0, res.allocation, self.cfg, book, today="2026-01-20", sector="Utilities")
        self.assertEqual(v_fresh.verdict, "CLEARED")

    def test_relationships_graph_connects_drivers_theses_cards(self) -> None:
        res = run_pipeline(self.vault, self.cfg, offline=True, quiet=True)
        assert res.relationships is not None
        node_ids = {n["id"] for n in res.relationships["nodes"]}
        self.assertIn("driver:industrial-capex", node_ids)
        self.assertIn("thesis:ai-automation", node_ids)
        self.assertIn("card:ACME", node_ids)
        self.assertGreaterEqual(len(res.relationships["links"]), 6)

    def test_cli_phase2_commands(self) -> None:
        self.assertEqual(cli_main(["run", "--vault", str(self.root), "--offline"]), 0)
        self.assertEqual(cli_main(["allocation", "--vault", str(self.root)]), 0)
        self.assertEqual(cli_main(["survival", "--vault", str(self.root)]), 0)
        # Gate veto exits 2, cleared exits 0
        self.assertEqual(cli_main(["gate", "MEDCO", "5000", "--vault", str(self.root)]), 2)
        self.assertEqual(cli_main(["gate", "NEWCO", "3000", "--sector", "Utilities", "--vault", str(self.root)]), 0)


if __name__ == "__main__":
    unittest.main()
