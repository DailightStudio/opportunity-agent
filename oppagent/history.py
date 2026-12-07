# -*- coding: utf-8 -*-
"""Atomic history persistence and deduplication lookup against seen notices."""
from __future__ import annotations

import json
import os
from pathlib import Path

from oppagent.vendor import dedupe


def _empty() -> dict:
    return {"seen": [], "applied": [], "rejected": [], "pending_hold": [], "seen_meta": {}}


def load(path: str | Path) -> dict:
    """Load history JSON from path, returning an initialized structure if missing."""
    p = Path(path)
    if not p.exists():
        return _empty()
    data = json.loads(p.read_text(encoding="utf-8"))
    out = _empty()
    out.update(data)
    return out


def save(path: str | Path, history: dict) -> None:
    """Atomically write history JSON via temp file + os.replace."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.tmp")
    tmp.write_text(json.dumps(history, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def mark_seen(history: dict, notice: dict) -> None:
    """Record notice id and minimal dedupe metadata in history."""
    nid = notice.get("id")
    if not nid:
        return
    seen = history.setdefault("seen", [])
    if nid not in seen:
        seen.append(nid)
    meta = history.setdefault("seen_meta", {})
    meta[nid] = {
        "id": nid,
        "title": notice.get("title") or "",
        "organ": notice.get("organ") or "",
        "end": notice.get("end") or "",
    }


def lookup(history: dict, notice: dict, notices_by_id: dict[str, dict] | None = None) -> dict:
    """Return {applied, rejected, seen, duplicate_of} for notice."""
    nid = notice.get("id") or ""
    applied = nid in set(history.get("applied") or [])

    rejected_entry = next(
        (r for r in (history.get("rejected") or []) if r.get("id") == nid),
        None,
    )
    rejected = rejected_entry.get("reason") if rejected_entry else None

    seen_items = history.get("seen") or []
    seen_ids = {item.get("id") if isinstance(item, dict) else item for item in seen_items}
    seen = nid in seen_ids

    seen_meta = dict(history.get("seen_meta") or {})
    for item in seen_items:
        if isinstance(item, dict) and item.get("id"):
            seen_meta.setdefault(item["id"], item)
        elif isinstance(item, str) and notices_by_id and item in notices_by_id:
            seen_meta.setdefault(item, notices_by_id[item])

    duplicate_of = None
    target_key = dedupe.key(notice)
    for other_id, other_notice in seen_meta.items():
        if other_id == nid:
            continue
        if dedupe.same(dedupe.key(other_notice), target_key):
            duplicate_of = other_id
            break

    return {
        "applied": applied,
        "rejected": rejected,
        "seen": seen,
        "duplicate_of": duplicate_of,
    }
