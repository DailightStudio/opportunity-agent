# -*- coding: utf-8 -*-
"""Citation checker: every [L<n>] in a draft must point at a real notice line backed by an evidence quote."""
from __future__ import annotations

import re

_CITE = re.compile(r"\[L(\d+)\]")
_LINE = re.compile(r"^L(\d+):\s*(.*)$")
MIN_QUOTE = 4  # a 1-3 char quote ("" or "a") matches almost any line; shorter is accepted only when it is the whole line


def notice_lines(notice: dict) -> dict[int, str]:
    """Numbered lines of a notice: desc 'L<n>: text' lines, plus L0 = title and target."""
    lines = {0: f"{notice.get('title') or ''} {notice.get('target') or ''}".strip()}
    for raw in (notice.get("desc") or "").splitlines():
        m = _LINE.match(raw.strip())
        if m:
            lines[int(m.group(1))] = m.group(2)
    return lines


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def validate(draft: str, lines: dict[int, str], evidence: list[dict]) -> list[str]:
    """Return a list of problems (empty = ok). Checks: cited line exists, has an evidence quote found in it,
    and no body line lacks a citation. Headings and blank lines are exempt."""
    problems: list[str] = []
    quotes: dict[int, list[str]] = {}
    for ev in evidence:
        quotes.setdefault(int(ev["line"]), []).append(_norm(ev["quote"]))
    for ev in evidence:
        n, q = int(ev["line"]), _norm(ev["quote"])
        if n not in lines:
            problems.append(f"evidence line L{n} does not exist")
        elif q not in _norm(lines[n]):
            problems.append(f"evidence quote not found in L{n}: {q!r}")
        elif len(q) < MIN_QUOTE and q != _norm(lines[n]):
            problems.append(f"evidence quote too short in L{n}: {q!r}")
    cited = {int(n) for n in _CITE.findall(draft)}
    for n in sorted(cited):
        if n not in lines:
            problems.append(f"[L{n}] does not exist in notice")
        elif n not in quotes:
            problems.append(f"[L{n}] has no evidence quote")
    for raw in draft.splitlines():
        s = raw.strip()
        if s and not s.startswith("#") and not _CITE.search(s):
            problems.append(f"uncited line: {s[:40]!r}")
    return problems
