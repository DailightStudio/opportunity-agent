# -*- coding: utf-8 -*-
"""Deterministic pre-judgment gate: silences obvious no-ops before invoking the LLM."""
from __future__ import annotations

from datetime import date, timedelta
import re

from oppagent import eligibility
from oppagent import history as history_mod
from oppagent.vendor import rules

_DECISION_FIELDS = ("title", "organ", "fields", "target", "end", "desc", "price")
_MATERIAL_FIELDS = ("target", "end", "desc", "price")  # eligibility, deadline, format/details, fee


def _parse_date(val: str | date) -> date:
    if isinstance(val, date):
        return val
    return date.fromisoformat(str(val)[:10])


def _topic_match(notice: dict, profile: dict) -> bool:
    topics = profile.get("topics") or []
    if not topics:
        return True
    hay = f"{notice.get('title') or ''} {notice.get('fields') or ''} {notice.get('desc') or ''}"
    for kw in topics:
        if not kw:
            continue
        if kw.isascii():
            if re.search(rf"(?<![A-Za-z]){re.escape(kw)}(?![A-Za-z])", hay, re.I):
                return True
        elif kw in hay:
            return True
    return False


def _apply_changes(notice: dict, changes: dict | None) -> tuple[dict, bool]:
    if not changes:
        return notice, False
    updated = dict(notice)
    impacted = False
    for k in _DECISION_FIELDS:
        if k in changes and changes[k] != notice.get(k):
            updated[k] = changes[k]
            impacted = True
    return updated, impacted


def decide(
    event: dict,
    notice: dict,
    profile: dict,
    history: dict,
    today: str | date,
    notices_by_id: dict[str, dict] | None = None,
) -> dict:
    """Decide whether event is deterministically silent or should escalate to the agent."""
    today_dt = _parse_date(today)
    is_correction = event.get("type") == "correction"

    eff_notice, has_impact = _apply_changes(notice, event.get("changes")) if is_correction else (notice, True)
    elig = eligibility.check(eff_notice, profile, today=today_dt)
    hist = history_mod.lookup(history, eff_notice, notices_by_id=notices_by_id)

    material = False
    if is_correction:
        if not has_impact:
            return {"verdict": "silent", "reason": "correction without impact", "eligibility": elig}
        material = any(k in event["changes"] and event["changes"][k] != notice.get(k) for k in _MATERIAL_FIELDS)

    # A material correction to an applied notice (deadline/eligibility/fee/format) must reach the owner, not stay silent.
    if hist["applied"] and not material:
        return {"verdict": "silent", "reason": "already_applied", "eligibility": elig}

    if hist["rejected"]:
        return {"verdict": "silent", "reason": f"rejected_before: {hist['rejected']}", "eligibility": elig}

    if not is_correction:
        if hist["duplicate_of"]:
            return {"verdict": "silent", "reason": f"duplicate_of:{hist['duplicate_of']}", "eligibility": elig}
        if hist["seen"]:
            return {"verdict": "silent", "reason": "already_seen", "eligibility": elig}

    end_str = eff_notice.get("end") or ""
    if end_str:
        end_dt = _parse_date(end_str)
        if end_dt < today_dt + timedelta(days=rules.MIN_DDAY):
            return {"verdict": "silent", "reason": "expired_or_too_soon", "eligibility": elig}

    if (rules._media_only(eff_notice) or rules._event(eff_notice)) and not _topic_match(eff_notice, profile):
        return {"verdict": "silent", "reason": "off_topic", "eligibility": elig}

    if elig["status"] == "ineligible":
        reasons = ",".join(f["reason"] for f in elig["findings"] if f["verdict"] == "ineligible")
        return {"verdict": "silent", "reason": reasons or "ineligible", "eligibility": elig}

    return {"verdict": "escalate", "reason": "escalate", "eligibility": elig}
