"""Phase 4 test suite: Control Plane UI payload, Sankey, Survivorship score, custom widgets, and hardened HTTP server."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from ddesk.cli import main as cli_main
from ddesk.config import load_config
from ddesk.pipeline import run_pipeline
from ddesk.planning import load_backtests, log_backtest
from ddesk.research import test_signals_forward
from ddesk.scaffold import init_vault
from ddesk.ui.board import build_board_payload
from ddesk.ui.server import create_server


class TestPhase4ControlPlaneUI(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "demo"
        self.vault = init_vault(self.root, demo=True)
        self.cfg = load_config(self.vault.config_file)
        run_pipeline(self.vault, self.cfg, offline=True, quiet=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_board_payload_covers_all_five_tabs(self) -> None:
        payload = build_board_payload(self.vault, self.cfg)

        # Home: attention queue, survivorship score, playbooks mix, custom widgets
        score = payload["home"]["survivorship_score"]
        self.assertGreaterEqual(score["score"], 0)
        self.assertLessEqual(score["score"], 100)
        self.assertTrue(len(payload["home"]["attention"]) >= 2)
        self.assertIn("01-discipline-mantra.js", payload["home"]["custom_widgets"])
        self.assertGreaterEqual(len(payload["home"]["playbooks"]["rows"]), 2)

        # Researcher: signals with backtest + strength-coded Sankey + Theses->Drivers->Stocks->Anti-Theses Sankey
        signals = payload["researcher"]["signals"]
        self.assertGreaterEqual(len(signals), 6)
        self.assertTrue(any(s["used"] for s in signals))
        self.assertTrue(any(not s["used"] for s in signals))
        self.assertTrue(any(s.get("backtest", {}).get("sample_size") for s in signals))
        sankey = payload["researcher"]["sankey"]
        self.assertGreater(len(sankey["nodes"]), 4)
        self.assertTrue(all("band" in l for l in sankey["links"]))
        tsankey = payload["researcher"]["thesis_sankey"]
        self.assertEqual(tsankey["columns"][:3], ["Theses", "Drivers", "Stocks"])
        self.assertGreater(len(tsankey["links"]), 4)

        # Trader: summary strip, multi-screener buckets, backtests, waiting, vetoed, ladders, trades done
        tr = payload["trader"]
        self.assertGreaterEqual(tr["summary"]["screener_buckets"], 3)
        self.assertGreaterEqual(tr["summary"]["backtest_trials"], 3)
        self.assertGreaterEqual(len(tr["backtests"]), 3)
        self.assertGreaterEqual(len(tr["screener_buckets"]), 3)
        self.assertGreaterEqual(len(tr["screener"]), 7)
        self.assertGreaterEqual(len(tr["plans_waiting"]), 1)
        self.assertGreaterEqual(len(tr["plans_missed_or_vetoed"]), 1)
        self.assertGreaterEqual(len(tr["ladders"]), 2)
        self.assertGreaterEqual(len(tr["trades_done"]), 4)

        # Auditor: allocation, survival, expandable audit log
        au = payload["auditor"]
        self.assertIsNotNone(au["allocation"])
        self.assertIsNotNone(au["survival"])
        self.assertGreaterEqual(len(au["audit_log"]), 5)

        # Desk / System
        self.assertEqual(payload["desk"]["manifest_errors"], [])
        self.assertGreaterEqual(len(payload["desk"]["run"]["stages"]), 8)

    def test_http_server_security_csrf_widgets_and_refresh(self) -> None:
        httpd, state = create_server(self.vault, self.cfg, host="127.0.0.1", port=0)
        port = httpd.server_address[1]
        base = f"http://127.0.0.1:{port}"
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        try:
            # 1. GET / serves hardened HTML with CSP + injected CSRF token + persona tabs in order
            with urllib.request.urlopen(f"{base}/") as resp:
                html = resp.read().decode("utf-8")
                self.assertIn("default-src 'self'", resp.headers.get("Content-Security-Policy", ""))
                self.assertIn(state.csrf_token, html)
                self.assertNotIn("cdn.jsdelivr", html)
                self.assertLess(html.index('data-tab="researcher"'), html.index('data-tab="trader"'))
                self.assertLess(html.index('data-tab="trader"'), html.index('data-tab="auditor"'))
                self.assertLess(html.index('data-tab="auditor"'), html.index('data-tab="desk"'))

            # 2. GET /api/board and /api/section/researcher return JSON
            with urllib.request.urlopen(f"{base}/api/board") as resp:
                data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(data["vault"]["name"], "Demo Decision Desk")

            with urllib.request.urlopen(f"{base}/api/section/researcher?refresh=1") as resp:
                sec = json.loads(resp.read().decode("utf-8"))
                self.assertIn("signals", sec["researcher"])

            # 2b. GET /api/stock/SOLARX returns full company audit trail + CLI commands
            with urllib.request.urlopen(f"{base}/api/stock/SOLARX") as resp:
                stock = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(stock["symbol"], "SOLARX")
                self.assertGreaterEqual(len(stock["history"]["rounds"]), 2)
                self.assertGreaterEqual(len(stock["timeline"]), 3)
                self.assertIn("ddesk history SOLARX", stock["cli_commands"]["history"])

            # 3. Custom widget served safely; path traversal blocked
            with urllib.request.urlopen(f"{base}/widgets/01-discipline-mantra.js") as resp:
                js = resp.read().decode("utf-8")
                self.assertIn("DDESK_WIDGETS", js)
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"{base}/widgets/../../desk.toml")
            self.assertEqual(ctx.exception.code, 404)

            # 4. POST /api/refresh without CSRF token -> 403
            req_bad = urllib.request.Request(
                f"{base}/api/refresh",
                data=b'{"action":"rebuild_offline"}',
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req_bad)
            self.assertEqual(ctx.exception.code, 403)

            # 5. POST /api/refresh with valid CSRF token -> 200 ok
            req_ok = urllib.request.Request(
                f"{base}/api/refresh",
                data=b'{"action":"rebuild_offline"}',
                headers={"Content-Type": "application/json", "X-Desk-Token": state.csrf_token},
                method="POST",
            )
            with urllib.request.urlopen(req_ok) as resp:
                out = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(out["status"], "ok")
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_backtest_log_and_signal_forward_tester(self) -> None:
        before = len(load_backtests(self.vault))
        row = log_backtest(
            self.vault,
            name="200DMA Quality Pullback",
            kind="strategy",
            status="challenger",
            period="2019-2025",
            trades=42,
            win_rate=0.60,
            avg_r=1.25,
            max_dd=-0.12,
            vs_benchmark=0.05,
            engine="python",
            notes="Verified net of charges",
        )
        self.assertEqual(len(load_backtests(self.vault)), before + 1)
        self.assertEqual(row["status"], "challenger")

        # CLI list and test-signals both exit cleanly
        self.assertEqual(cli_main(["backtest-log", "--list", "--vault", str(self.root)]), 0)
        self.assertEqual(cli_main(["test-signals", "--offline", "--vault", str(self.root)]), 0)
        sig_res = test_signals_forward(self.vault, self.cfg, offline=True)
        self.assertGreaterEqual(len(sig_res), 4)

    def test_read_only_mode_blocks_post_refresh(self) -> None:
        httpd, state = create_server(self.vault, self.cfg, host="127.0.0.1", port=0, read_only=True)
        port = httpd.server_address[1]
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/refresh",
                data=b'{"action":"rebuild_offline"}',
                headers={"Content-Type": "application/json", "X-Desk-Token": state.csrf_token},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req)
            self.assertEqual(ctx.exception.code, 403)
        finally:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    unittest.main()
