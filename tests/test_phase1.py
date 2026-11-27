"""Phase 1 test suite: config, manifest, CSV fills, corporate actions, reconcile gate, history mirror, and CLI."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ddesk.cli import main as cli_main
from ddesk.common import VaultPaths, read_json, write_json, write_text_atomic
from ddesk.config import load_config
from ddesk.ledger import Book, render_history_markdown, run_reconcile, symbol_history
from ddesk.manifest import validate_manifest
from ddesk.scaffold import init_vault


class TestPhase1Foundation(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "demo"
        self.vault = init_vault(self.root, demo=True)
        self.cfg = load_config(self.vault.config_file)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_config_and_manifest_valid(self) -> None:
        self.assertEqual(self.cfg.vault.name, "Demo Decision Desk")
        self.assertEqual(self.cfg.market.currency, "USD")
        self.assertEqual(validate_manifest(self.vault.manifest_file), [])

    def test_invalid_config_rejected(self) -> None:
        bad = self.vault.config_file.read_text(encoding="utf-8").replace(
            'display_scale = "compact"', 'display_scale = "mars"'
        )
        write_text_atomic(self.vault.config_file, bad)
        with self.assertRaises(ValueError):
            load_config(self.vault.config_file)

    def test_ledger_replay_with_split_and_closed_round(self) -> None:
        book = Book(self.vault)
        self.assertEqual(book.errors, [])
        open_pos = book.open_positions()
        self.assertEqual(sorted(open_pos.keys()), ["ACME", "MEDCO", "ORBIT", "SOLARX"])

        # ACME: bought 100 @ 80 (+2) + 50 @ 92 (+1.50) = 150 sh, cost 12603.50
        # 2:1 split -> 300 sh, cost 12603.50 (avg 42.0117)
        # sold 60 @ 64 -> 240 sh left
        acme = open_pos["ACME"]
        self.assertAlmostEqual(acme.qty, 240.0, places=4)
        self.assertAlmostEqual(acme.avg_cost, 12603.50 / 300.0, places=4)
        self.assertGreater(acme.realized_pnl, 1300.0)

        # RUSTY fully exited at a loss
        replay = book.replay()
        self.assertEqual(replay.positions["RUSTY"].qty, 0.0)
        self.assertLess(replay.positions["RUSTY"].realized_pnl, -3000.0)
        self.assertEqual(replay.oversold_gaps, [])

    def test_as_of_point_in_time_replay(self) -> None:
        book = Book(self.vault)
        # Before ACME split (2025-03-01) and before SOLARX re-entry (2025-02-20)
        pos_2024 = book.open_positions(as_of="2024-12-31")
        self.assertAlmostEqual(pos_2024["ACME"].qty, 150.0, places=4)
        self.assertNotIn("SOLARX", pos_2024)
        self.assertNotIn("RUSTY", pos_2024)

    def test_reconcile_passes_on_demo_and_blocks_on_gap(self) -> None:
        res = run_reconcile(self.vault, self.cfg)
        self.assertEqual(res.status, "ok")
        self.assertTrue(res.allows_money_reports)
        self.assertEqual(res.matched, 4)

        # Introduce a snapshot mismatch -> must fail gate
        bad_snap = self.vault.holdings_snapshot.read_text(encoding="utf-8").replace(
            "ACME,240", "ACME,250"
        )
        write_text_atomic(self.vault.holdings_snapshot, bad_snap)
        res_gap = run_reconcile(self.vault, self.cfg)
        self.assertEqual(res_gap.status, "gaps")
        self.assertFalse(res_gap.allows_money_reports)
        self.assertEqual(res_gap.gaps[0]["symbol"], "ACME")

    def test_reconcile_unverified_without_snapshot_in_auto_mode(self) -> None:
        self.vault.holdings_snapshot.unlink()
        res = run_reconcile(self.vault, self.cfg)
        self.assertEqual(res.status, "unverified")
        self.assertTrue(res.allows_money_reports)

    def test_reconcile_strict_flags_stale_snapshot_behind_newer_fills(self) -> None:
        strict_toml = self.vault.config_file.read_text(encoding="utf-8").replace(
            'mode = "auto"', 'mode = "strict"'
        )
        write_text_atomic(self.vault.config_file, strict_toml)
        # Snapshot dated 2026-01-10 (before the 2026-01-15 ORBIT fill)
        write_text_atomic(
            self.vault.holdings_snapshot,
            "as_of,symbol,qty,avg_cost\n"
            "2026-01-10,ACME,240,42.02\n"
            "2026-01-10,SOLARX,100,84.02\n"
            "2026-01-10,MEDCO,260,115.01\n",
        )
        strict_cfg = load_config(self.vault.config_file)
        res = run_reconcile(self.vault, strict_cfg)
        self.assertEqual(res.status, "stale")
        self.assertFalse(res.allows_money_reports)

    def test_spinoff_and_rename_corporate_actions(self) -> None:
        vault = init_vault(Path(self._tmp.name) / "ca_test", demo=False)
        write_text_atomic(
            vault.fills_dir / "fills.csv",
            "date,symbol,side,qty,price,charges\n"
            "2024-01-10,OLDCO,buy,100,100,0\n",
        )
        write_json(
            vault.corporate_actions,
            [
                {"date": "2024-06-01", "kind": "rename", "symbol": "OLDCO", "new_symbol": "NEWCO", "ratio": 1.0},
                {"date": "2024-09-01", "kind": "spinoff", "symbol": "NEWCO", "new_symbol": "CHILD", "ratio": 0.5, "cost_pct": 0.25},
            ],
        )
        pos = Book(vault).open_positions()
        self.assertNotIn("OLDCO", pos)
        self.assertAlmostEqual(pos["NEWCO"].qty, 100.0)
        self.assertAlmostEqual(pos["NEWCO"].cost_basis, 7500.0)
        self.assertAlmostEqual(pos["CHILD"].qty, 50.0)
        self.assertAlmostEqual(pos["CHILD"].cost_basis, 2500.0)

    def test_history_mirror_flags_early_exit_and_averaging_down(self) -> None:
        book = Book(self.vault)
        # SOLARX sold 2024-07-15 at $59, synthetic prices keep rallying
        solar_px = read_json(self.vault.prices_dir / "SOLARX.json", {})["rows"]
        solar_hist = symbol_history(book, "SOLARX", price_rows=solar_px, today="2026-01-20")
        self.assertEqual(len(solar_hist.rounds), 2)
        self.assertIsNotNone(solar_hist.rounds[0].post_exit_90d_pct)
        self.assertGreater(solar_hist.rounds[0].post_exit_90d_pct, 0.0)
        self.assertTrue(any("early exit" in f for f in solar_hist.early_exit_flags))

        # RUSTY averaged down twice and closed at a loss -> behavioral flag
        rusty_hist = symbol_history(book, "RUSTY", today="2026-01-20")
        self.assertEqual(len(rusty_hist.rounds), 1)
        self.assertEqual(rusty_hist.rounds[0].averaging_down_buys, 2)
        self.assertTrue(any("averaged down" in f for f in rusty_hist.early_exit_flags))

        md = render_history_markdown(rusty_hist)
        self.assertIn("Behavioral flags:", md)

    def test_cli_end_to_end(self) -> None:
        self.assertEqual(cli_main(["check", "--vault", str(self.root)]), 0)
        self.assertEqual(cli_main(["reconcile", "--vault", str(self.root)]), 0)
        self.assertEqual(cli_main(["positions", "--vault", str(self.root)]), 0)
        self.assertEqual(cli_main(["history", "SOLARX", "--vault", str(self.root)]), 0)


if __name__ == "__main__":
    unittest.main()
