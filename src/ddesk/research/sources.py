"""Open signal source ingestion (`Researcher/sources/*.md`) — 100% Python stdlib.

Supports:
  - `kind: rss`          RSS 2.0 / Atom feeds via urllib + xml.etree.ElementTree
  - `kind: local_folder` Local `.md` / `.txt` notes dropped into a folder
  - `kind: manual`       Bullets/sections from `Researcher/Inbox.md`

Outputs deduplicated raw items to `Researcher/raw/items.jsonl` (append-only, zero LLM).
Remember the Researcher Charter: raw items are *unverified noise* until validated!
"""
from __future__ import annotations

import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from ..common import (
    VaultPaths,
    append_jsonl,
    now_tz,
    read_jsonl,
    split_frontmatter,
    stable_hash,
)

VALID_SOURCE_KINDS = ("rss", "local_folder", "manual")


@dataclass(frozen=True)
class SourceConfig:
    id: str
    path: Path
    kind: str
    status: str  # active | paused
    url: str = ""
    folder: str = ""
    max_items: int = 20


def load_sources(vault: VaultPaths) -> list[SourceConfig]:
    if not vault.sources_dir.is_dir():
        return []
    out: list[SourceConfig] = []
    for md in sorted(vault.sources_dir.glob("*.md")):
        if md.name.startswith(".") or md.stem.upper().startswith("TEMPLATE"):
            continue
        fm, _, _ = split_frontmatter(md.read_text(encoding="utf-8"))
        sid = str(fm.get("id") or md.stem).strip().lower()
        kind = str(fm.get("kind") or "manual").strip().lower()
        status = str(fm.get("status") or "active").strip().lower()
        try:
            max_items = int(fm.get("max_items", 20))
        except (TypeError, ValueError):
            max_items = 20
        out.append(
            SourceConfig(
                id=sid,
                path=md,
                kind=kind,
                status=status,
                url=str(fm.get("url") or "").strip(),
                folder=str(fm.get("folder") or "").strip(),
                max_items=max_items,
            )
        )
    return out


def parse_feed_xml(xml_text: str, source_id: str, limit: int = 20) -> list[dict]:
    """Parse RSS 2.0 or Atom XML into raw item dicts (pure stdlib)."""
    root = ET.fromstring(xml_text)
    items: list[dict] = []

    def _text(el, names: tuple[str, ...]) -> str:
        for child in el:
            tag = child.tag.split("}", 1)[-1].lower()
            if tag in names:
                if tag == "link" and child.attrib.get("href"):
                    return child.attrib["href"].strip()
                if child.text:
                    return child.text.strip()
        return ""

    # RSS <item> or Atom <entry>
    entries = [el for el in root.iter() if el.tag.split("}", 1)[-1].lower() in ("item", "entry")]
    for el in entries[:limit]:
        title = _text(el, ("title",))
        link = _text(el, ("link",))
        pub = _text(el, ("pubdate", "published", "updated"))
        summary = _text(el, ("description", "summary", "content"))
        if not title and not link:
            continue
        uid = stable_hash(source_id, link or title)
        items.append(
            {
                "id": uid,
                "source": source_id,
                "kind": "rss",
                "title": title,
                "url": link,
                "published": pub,
                "excerpt": summary[:400],
                "grade": "unverified",
            }
        )
    return items


def _fetch_rss(src: SourceConfig) -> list[dict]:
    if not src.url:
        return []
    req = urllib.request.Request(src.url, headers={"User-Agent": "Mozilla/5.0 (d-desk)"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            xml_text = resp.read().decode("utf-8", errors="replace")
        return parse_feed_xml(xml_text, src.id, limit=src.max_items)
    except (urllib.error.URLError, TimeoutError, ET.ParseError):
        return []


def _scan_local_folder(vault: VaultPaths, src: SourceConfig) -> list[dict]:
    folder = (vault.root / src.folder) if src.folder else (vault.researcher / "inbox_files")
    if not folder.is_dir():
        return []
    items: list[dict] = []
    for p in sorted(folder.iterdir()):
        if not p.is_file() or p.suffix.lower() not in (".md", ".txt") or p.name.startswith("."):
            continue
        body = p.read_text(encoding="utf-8", errors="replace").strip()
        uid = stable_hash(src.id, p.name, str(len(body)))
        items.append(
            {
                "id": uid,
                "source": src.id,
                "kind": "local_folder",
                "title": p.stem,
                "url": p.relative_to(vault.root).as_posix(),
                "published": "",
                "excerpt": body[:400],
                "grade": "unverified",
            }
        )
    return items[: src.max_items]


def _scan_inbox(vault: VaultPaths, src: SourceConfig) -> list[dict]:
    inbox = vault.researcher / "Inbox.md"
    if not inbox.is_file():
        return []
    items: list[dict] = []
    for line in inbox.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s.startswith(("- ", "* ")):
            continue
        content = s[2:].strip()
        if not content:
            continue
        uid = stable_hash(src.id, content)
        items.append(
            {
                "id": uid,
                "source": src.id,
                "kind": "manual",
                "title": content[:120],
                "url": "Researcher/Inbox.md",
                "published": "",
                "excerpt": content[:400],
                "grade": "unverified",
            }
        )
    return items[: src.max_items]


def ingest_sources(
    vault: VaultPaths,
    *,
    offline: bool = False,
    tz_name: str = "UTC",
) -> dict:
    """Ingest all active sources into `Researcher/raw/items.jsonl` (deduplicated)."""
    raw_file = vault.researcher / "raw" / "items.jsonl"
    existing_ids = {r.get("id") for r in read_jsonl(raw_file) if r.get("id")}

    sources = [s for s in load_sources(vault) if s.status == "active"]
    added: list[dict] = []
    ts = now_tz(tz_name).isoformat()

    for src in sources:
        if src.kind == "rss":
            if offline:
                continue
            batch = _fetch_rss(src)
        elif src.kind == "local_folder":
            batch = _scan_local_folder(vault, src)
        elif src.kind == "manual":
            batch = _scan_inbox(vault, src)
        else:
            continue

        for item in batch:
            if item["id"] not in existing_ids:
                existing_ids.add(item["id"])
                added.append({"ingested_at": ts, **item})

    append_jsonl(raw_file, added)
    return {
        "active_sources": len(sources),
        "new_items": len(added),
        "total_items": len(existing_ids),
    }
