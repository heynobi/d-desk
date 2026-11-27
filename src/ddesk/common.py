"""Shared vault paths, atomic I/O, markdown helpers, and formatting.

100% Python standard library. Every file write is atomic (temp file + os.replace)
so synced vaults (Obsidian, iCloud, Syncthing, Git) never see half-written files.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@dataclass(frozen=True)
class VaultPaths:
    """Canonical directory layout for a d-desk vault.

    Four persona roots enforce clean ownership boundaries:
      - Desk/       orchestration, board, handoffs, machine cache
      - Researcher/ sources, raw items, claims, drivers, theories
      - Trader/     theses, company cards, swing plans, proposals
      - Auditor/    fills, corporate actions, instruments, snapshots, audit logs
    """

    root: Path

    @property
    def config_file(self) -> Path:
        return self.root / "desk.toml"

    @property
    def manifest_file(self) -> Path:
        return self.root / "MANIFEST.json"

    @property
    def desk(self) -> Path:
        return self.root / "Desk"

    @property
    def researcher(self) -> Path:
        return self.root / "Researcher"

    @property
    def trader(self) -> Path:
        return self.root / "Trader"

    @property
    def auditor(self) -> Path:
        return self.root / "Auditor"

    @property
    def cache(self) -> Path:
        return self.desk / ".cache"

    @property
    def prices_dir(self) -> Path:
        return self.cache / "prices"

    @property
    def handoffs_log(self) -> Path:
        return self.desk / "handoffs" / "status.jsonl"

    @property
    def fills_dir(self) -> Path:
        return self.auditor / "fills"

    @property
    def book_dir(self) -> Path:
        return self.auditor / "book"

    @property
    def ledger_dir(self) -> Path:
        return self.auditor / "ledger"

    @property
    def corporate_actions(self) -> Path:
        return self.book_dir / "corporate_actions.json"

    @property
    def instruments(self) -> Path:
        return self.book_dir / "instruments.json"

    @property
    def holdings_snapshot(self) -> Path:
        return self.book_dir / "holdings_snapshot.csv"

    @property
    def reconcile_json(self) -> Path:
        return self.book_dir / "reconcile.json"

    @property
    def events_log(self) -> Path:
        return self.ledger_dir / "events.jsonl"

    @property
    def card_history(self) -> Path:
        return self.ledger_dir / "card_history.jsonl"

    @property
    def cards_dir(self) -> Path:
        return self.trader / "cards"

    @property
    def theses_dir(self) -> Path:
        return self.trader / "theses"

    @property
    def plans_dir(self) -> Path:
        return self.trader / "plans"

    @property
    def drivers_dir(self) -> Path:
        return self.researcher / "drivers"

    @property
    def sources_dir(self) -> Path:
        return self.researcher / "sources"


def resolve_vault(explicit: str | Path | None = None) -> VaultPaths:
    """Resolve the active vault root.

    Order:
      1. Explicit --vault path
      2. DDESK_VAULT environment variable
      3. Walk upward from current working directory looking for `desk.toml`
    """
    if explicit is not None:
        p = Path(explicit).expanduser().resolve()
        return VaultPaths(p)

    env = os.environ.get("DDESK_VAULT")
    if env:
        return VaultPaths(Path(env).expanduser().resolve())

    cwd = Path.cwd().resolve()
    for candidate in (cwd, *cwd.parents):
        if (candidate / "desk.toml").is_file():
            return VaultPaths(candidate)

    raise FileNotFoundError(
        "No d-desk vault found. Pass --vault <dir>, set DDESK_VAULT, "
        "or run inside a directory containing desk.toml (create one with `ddesk init`)."
    )


def get_tz(tz_name: str = "UTC") -> dt.tzinfo:
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        return dt.timezone.utc


def now_tz(tz_name: str = "UTC") -> dt.datetime:
    return dt.datetime.now(get_tz(tz_name)).replace(microsecond=0)


def today_tz(tz_name: str = "UTC") -> str:
    return now_tz(tz_name).date().isoformat()


def stable_hash(*parts: str, length: int = 12) -> str:
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:length]


# --- Atomic I/O -------------------------------------------------------------------------


def write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=path.suffix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(path: Path, obj) -> None:
    write_text_atomic(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    out: list[dict] = []
    try:
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except FileNotFoundError:
        pass
    return out


def append_jsonl(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


# --- Markdown & Generated-Region Helpers ------------------------------------------------

_FM_RE = re.compile(r"^---\n(.*?)\n---\n?", re.S)


def split_frontmatter(text: str) -> tuple[dict, str, str]:
    """Parse lightweight YAML-like frontmatter (`key: value` and `key: [a, b]`)."""
    m = _FM_RE.match(text)
    if not m:
        return {}, "", text
    fields: dict = {}
    for line in m.group(1).splitlines():
        if ":" not in line or line.startswith(" ") or line.startswith("#"):
            continue
        k, v = line.split(":", 1)
        v = v.split(" #", 1)[0].strip()
        if v.startswith("[") and v.endswith("]"):
            fields[k.strip()] = [
                item.strip().strip("'\"") for item in v[1:-1].split(",") if item.strip()
            ]
        elif v.lower() in ("true", "false"):
            fields[k.strip()] = v.lower() == "true"
        else:
            fields[k.strip()] = v.strip("'\"")
    return fields, m.group(0), text[m.end():]


def table_after(heading: str, body: str) -> list[dict[str, str]]:
    """Parse the first Markdown table under `## <heading>` (any heading level >= 2)."""
    m = re.search(rf"^##+ {re.escape(heading)}\s*$", body, re.M)
    if not m:
        return []
    rows: list[dict[str, str]] = []
    header: list[str] | None = None
    for line in body[m.end():].splitlines():
        s = line.strip()
        if not s:
            if header:
                break
            continue
        if s.startswith("#"):
            break
        if not s.startswith("|"):
            if header:
                break
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if header is None:
            header = [re.sub(r"[*`]", "", c).strip().lower() for c in cells]
            continue
        if all(set(c) <= set("-: ") for c in cells):
            continue
        rows.append({h: (cells[i] if i < len(cells) else "") for i, h in enumerate(header)})
    return rows


def replace_generated_block(text: str, block_name: str, content: str) -> str:
    """Replace only `<!-- ddesk:<block_name>:start --> ... <!-- ddesk:<block_name>:end -->`."""
    start = f"<!-- ddesk:{block_name}:start -->"
    end = f"<!-- ddesk:{block_name}:end -->"
    replacement = f"{start}\n{content.rstrip()}\n{end}"
    if start in text and end in text:
        pre = text.split(start, 1)[0]
        post = text.split(end, 1)[1]
        return pre + replacement + post
    return text.rstrip() + "\n\n" + replacement + "\n"


def wikilink_target(cell: str) -> str:
    m = re.search(r"\[\[([^\]|#]+)", cell)
    return (m.group(1) if m else cell).strip()


# --- Display Formatting -----------------------------------------------------------------


def format_money(amount: float, symbol: str = "$", scale: str = "compact") -> str:
    """Format a monetary amount according to the vault's market.display_scale."""
    sign = "-" if amount < 0 else ""
    val = abs(amount)
    if scale == "indian":
        if val >= 1e7:
            return f"{sign}{symbol}{val / 1e7:.2f} Cr"
        if val >= 1e5:
            return f"{sign}{symbol}{val / 1e5:.2f} L"
        if val >= 1e3:
            return f"{sign}{symbol}{val:,.0f}"
        return f"{sign}{symbol}{val:,.2f}"
    if scale == "compact":
        if val >= 1e9:
            return f"{sign}{symbol}{val / 1e9:.2f}B"
        if val >= 1e6:
            return f"{sign}{symbol}{val / 1e6:.2f}M"
        if val >= 1e4:
            return f"{sign}{symbol}{val / 1e3:.1f}K"
        return f"{sign}{symbol}{val:,.2f}"
    return f"{sign}{symbol}{val:,.2f}"
