"""Vault configuration loader & validator for `desk.toml`.

Uses Python 3.11+ stdlib `tomllib` — zero third-party dependencies.
Every limit, budget, market convention, and guardrail in d-desk reads from here.
"""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SCHEMA_VERSION = 1

VALID_DISPLAY_SCALES = ("compact", "indian", "raw")
VALID_PRICE_PROVIDERS = ("yahoo", "csv")
VALID_SIZING_MODES = ("risk_pct", "fixed_ticket", "risk_ladder")
VALID_RECONCILE_MODES = ("auto", "strict", "ledger_only")
VALID_AUTH_MODES = ("local_token", "bearer_env", "trusted_proxy")


@dataclass(frozen=True)
class VaultMeta:
    name: str = "My Decision Desk"
    owner: str = "Investor"
    timezone: str = "UTC"


@dataclass(frozen=True)
class MarketConfig:
    currency: str = "USD"
    currency_symbol: str = "$"
    display_scale: str = "compact"
    default_exchange: str = "NASDAQ"
    ticker_suffix: str = ""
    benchmark: str = "^GSPC"
    price_provider: str = "yahoo"


@dataclass(frozen=True)
class SwingBudgetConfig:
    enabled: bool = True
    pool: float = 25000.0
    sizing_mode: str = "risk_pct"
    risk_per_trade_pct: float = 0.01
    fixed_ticket: float = 1000.0
    max_open_positions: int = 10
    max_heat_pct: float = 0.06
    circuit_breaker_loss: float = -2500.0
    stop_atr_min: float = 1.5
    stop_atr_max: float = 3.0
    breakeven_move_r: float = 1.5


@dataclass(frozen=True)
class BudgetConfig:
    total_capital: float = 100000.0
    swing: SwingBudgetConfig = field(default_factory=SwingBudgetConfig)


@dataclass(frozen=True)
class StressShocksConfig:
    single_name_drop: float = 0.40
    largest_sector_drop: float = 0.30
    weakening_thesis_drop: float = 0.30


@dataclass(frozen=True)
class SurvivalConfig:
    max_single_name_pct: float = 0.20
    max_sector_pct: float = 0.35
    max_thesis_pct: float = 0.40
    drawdown_alert_pct: float = -0.10
    drawdown_alarm_pct: float = -0.20
    liquidity_exit_days: int = 5
    reentry_cooldown_days: int = 10
    stress_shocks: StressShocksConfig = field(default_factory=StressShocksConfig)


@dataclass(frozen=True)
class ReconcileConfig:
    mode: str = "auto"
    max_snapshot_age_days: int = 7
    qty_tolerance: float = 0.01


@dataclass(frozen=True)
class ReviewCadenceConfig:
    thesis_review_days: int = 90
    reconcile_days: int = 7
    flag_untagged_holdings: bool = True


@dataclass(frozen=True)
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    auth_mode: str = "local_token"


@dataclass(frozen=True)
class GuardrailsConfig:
    forbid_order_execution: bool = True
    require_human_approval_tools: tuple[str, ...] = ()
    enforce_persona_boundaries: bool = True


@dataclass(frozen=True)
class DeskConfig:
    schema_version: int = SCHEMA_VERSION
    vault: VaultMeta = field(default_factory=VaultMeta)
    market: MarketConfig = field(default_factory=MarketConfig)
    budget: BudgetConfig = field(default_factory=BudgetConfig)
    survival: SurvivalConfig = field(default_factory=SurvivalConfig)
    reconcile: ReconcileConfig = field(default_factory=ReconcileConfig)
    review_cadence: ReviewCadenceConfig = field(default_factory=ReviewCadenceConfig)
    server: ServerConfig = field(default_factory=ServerConfig)
    guardrails: GuardrailsConfig = field(default_factory=GuardrailsConfig)


def _merge(cls, raw: dict | None):
    raw = raw or {}
    valid = {f.name: raw[f.name] for f in cls.__dataclass_fields__.values() if f.name in raw}
    return cls(**valid)


def load_config(path: Path) -> DeskConfig:
    """Load and validate a vault's `desk.toml`."""
    if not path.is_file():
        raise FileNotFoundError(f"Config file not found: {path}")
    data = tomllib.loads(path.read_text(encoding="utf-8"))

    budget_raw = dict(data.get("budget") or {})
    swing_raw = budget_raw.pop("swing", None)
    survival_raw = dict(data.get("survival") or {})
    shocks_raw = survival_raw.pop("stress_shocks", None)
    guard_raw = dict(data.get("guardrails") or {})
    if "require_human_approval_tools" in guard_raw:
        guard_raw["require_human_approval_tools"] = tuple(guard_raw["require_human_approval_tools"])

    cfg = DeskConfig(
        schema_version=int(data.get("schema_version", SCHEMA_VERSION)),
        vault=_merge(VaultMeta, data.get("vault")),
        market=_merge(MarketConfig, data.get("market")),
        budget=BudgetConfig(
            total_capital=float(budget_raw.get("total_capital", 100000.0)),
            swing=_merge(SwingBudgetConfig, swing_raw),
        ),
        survival=SurvivalConfig(
            **{
                k: v
                for k, v in survival_raw.items()
                if k in SurvivalConfig.__dataclass_fields__ and k != "stress_shocks"
            },
            stress_shocks=_merge(StressShocksConfig, shocks_raw),
        ),
        reconcile=_merge(ReconcileConfig, data.get("reconcile")),
        review_cadence=_merge(ReviewCadenceConfig, data.get("review_cadence")),
        server=_merge(ServerConfig, data.get("server")),
        guardrails=_merge(GuardrailsConfig, guard_raw),
    )

    errors = validate_config(cfg)
    if errors:
        joined = "\n  - ".join(errors)
        raise ValueError(f"Invalid desk.toml ({path}):\n  - {joined}")
    return cfg


def validate_config(cfg: DeskConfig) -> list[str]:
    """Return a list of validation errors (empty list = valid)."""
    errs: list[str] = []
    if cfg.schema_version != SCHEMA_VERSION:
        errs.append(f"schema_version must be {SCHEMA_VERSION}, got {cfg.schema_version}")
    try:
        ZoneInfo(cfg.vault.timezone)
    except ZoneInfoNotFoundError:
        errs.append(f"unknown vault.timezone: {cfg.vault.timezone!r}")

    if cfg.market.display_scale not in VALID_DISPLAY_SCALES:
        errs.append(f"market.display_scale must be one of {VALID_DISPLAY_SCALES}")
    if cfg.market.price_provider not in VALID_PRICE_PROVIDERS:
        errs.append(f"market.price_provider must be one of {VALID_PRICE_PROVIDERS}")

    sw = cfg.budget.swing
    if cfg.budget.total_capital <= 0:
        errs.append("budget.total_capital must be > 0")
    if sw.pool < 0:
        errs.append("budget.swing.pool must be >= 0")
    if sw.sizing_mode not in VALID_SIZING_MODES:
        errs.append(f"budget.swing.sizing_mode must be one of {VALID_SIZING_MODES}")
    if not (0 < sw.risk_per_trade_pct <= 0.25):
        errs.append("budget.swing.risk_per_trade_pct must be in (0, 0.25]")
    if sw.fixed_ticket <= 0:
        errs.append("budget.swing.fixed_ticket must be > 0")
    if sw.max_open_positions < 1:
        errs.append("budget.swing.max_open_positions must be >= 1")
    if not (0 < sw.max_heat_pct <= 1.0):
        errs.append("budget.swing.max_heat_pct must be in (0, 1.0]")
    if sw.circuit_breaker_loss > 0:
        errs.append("budget.swing.circuit_breaker_loss must be <= 0 (negative loss threshold)")
    if sw.stop_atr_min <= 0 or sw.stop_atr_max < sw.stop_atr_min:
        errs.append("budget.swing.stop_atr_min must be > 0 and <= stop_atr_max")

    sv = cfg.survival
    for field_name in ("max_single_name_pct", "max_sector_pct", "max_thesis_pct"):
        val = getattr(sv, field_name)
        if not (0 < val <= 1.0):
            errs.append(f"survival.{field_name} must be in (0, 1.0]")
    if not (-1.0 < sv.drawdown_alarm_pct <= sv.drawdown_alert_pct < 0):
        errs.append("survival.drawdown_alarm_pct must be <= drawdown_alert_pct < 0")
    if sv.liquidity_exit_days < 1:
        errs.append("survival.liquidity_exit_days must be >= 1")
    if sv.reentry_cooldown_days < 0:
        errs.append("survival.reentry_cooldown_days must be >= 0")

    if cfg.reconcile.mode not in VALID_RECONCILE_MODES:
        errs.append(f"reconcile.mode must be one of {VALID_RECONCILE_MODES}")
    if cfg.reconcile.qty_tolerance < 0:
        errs.append("reconcile.qty_tolerance must be >= 0")
    if cfg.server.auth_mode not in VALID_AUTH_MODES:
        errs.append(f"server.auth_mode must be one of {VALID_AUTH_MODES}")
    if not (1 <= cfg.server.port <= 65535):
        errs.append("server.port must be in 1..65535")

    return errs


DEFAULT_DESK_TOML = """# Decision Desk (d-desk) vault configuration.
# Customize your market, budget, survival limits, and hosting preferences here.
schema_version = 1

[vault]
name = "My Decision Desk"
owner = "Investor"
timezone = "UTC"                  # e.g. "America/New_York", "Asia/Kolkata", "Europe/London"

[market]
currency = "USD"                  # ISO 4217 currency code
currency_symbol = "$"
display_scale = "compact"         # "compact" ($1.2M / $45K) | "indian" (₹1.2 Cr / ₹45 L) | "raw"
default_exchange = "NASDAQ"
ticker_suffix = ""                # "" (US), ".NS" (NSE India), ".L" (LSE), ".TO" (TSX)
benchmark = "^GSPC"               # Yahoo Finance benchmark symbol ("^GSPC", "^NSEI", etc.)
price_provider = "yahoo"          # "yahoo" | "csv"

[budget]
total_capital = 100000.0          # Reference capital when cash is not tracked in fills

[budget.swing]
enabled = true
pool = 25000.0                    # Ring-fenced swing capital (hold book never funds swing)
sizing_mode = "risk_pct"          # "risk_pct" | "fixed_ticket" | "risk_ladder"
risk_per_trade_pct = 0.01         # 1% of swing pool risked per trade
fixed_ticket = 1000.0             # Used when sizing_mode = "fixed_ticket"
max_open_positions = 10
max_heat_pct = 0.06               # Max combined open stop-risk across swing pool
circuit_breaker_loss = -2500.0    # Pause new swing entries if realized sleeve loss hits this
stop_atr_min = 1.5                # Reject stops tighter than 1.5x ATR(14)
stop_atr_max = 3.0                # Soft warning above 3.0x ATR(14)
breakeven_move_r = 1.5            # Move stop to breakeven at +1.5R

[survival]                        # Hard mechanical vetoes enforced by Auditor
max_single_name_pct = 0.20        # Block new buys above 20% of book (never forces a sale)
max_sector_pct = 0.35
max_thesis_pct = 0.40
drawdown_alert_pct = -0.10
drawdown_alarm_pct = -0.20
liquidity_exit_days = 5           # Days to exit at 10% of 20-day median traded value
reentry_cooldown_days = 10        # Block revenge re-entries right after a stop-out

[survival.stress_shocks]
single_name_drop = 0.40
largest_sector_drop = 0.30
weakening_thesis_drop = 0.30

[reconcile]
mode = "auto"                     # "auto" (check snapshot if present) | "strict" | "ledger_only"
max_snapshot_age_days = 7
qty_tolerance = 0.01

[review_cadence]
thesis_review_days = 90
reconcile_days = 7
flag_untagged_holdings = true     # Flag any held position lacking a confirmed human thesis

[server]
host = "127.0.0.1"                # Set "0.0.0.0" in Docker / self-hosted behind a proxy
port = 8765
auth_mode = "local_token"         # "local_token" | "bearer_env" (DDESK_AUTH_TOKEN) | "trusted_proxy"

[guardrails]
forbid_order_execution = true     # Always deny broker order execution tools across all agents
require_human_approval_tools = [] # Optional MCP/CLI regex patterns requiring explicit confirmation
enforce_persona_boundaries = true
"""
