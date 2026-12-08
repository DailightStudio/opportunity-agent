# -*- coding: utf-8 -*-
"""Citation checker: every body line of draft.md / checklist.md carries [L<n>] pointing at a real notice line, the verdict backs
each cited line with an evidence quote, and every number in a line also appears in the notice lines it cites.
One tag is not a notice line: [알림일] marks a computed line (the reminder date, deadline - 3 days) and must contain that date.
Runtime: the runner runs check_files at the submit interrupt and rejects the submit with the problems (the agent fixes the files
and submits again). Offline: python -m oppagent.cite [records-dir]."""
from __future__ import annotations

from datetime import date, timedelta
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent.parent
FILES = ("draft.md", "checklist.md")
REMIND = "[알림일]"
_CITE = re.compile(r"\[L(\d+)\]")
# measurement units must match the notice's unit too (80% vs 80명); a bare number or a date unit (일/월/년) matches the number alone,
# and a dotted bare number (2026.12.07, 12.21) matches when every part is in the cited lines
_NUM = re.compile(r"(?<![\d.])(\d[\d,]*(?:\.\d+)?)\s*(%|만\s?원|억\s?원|원|명|배|시간|개월|분)?")
_LEAD = re.compile(r"^\s*(?:[-*+]\s*)?(?:\[[ xX]\]\s*)?(?:\d+[.)]\s+)?")  # bullet, checkbox, "1. " are not numbers in the text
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


def remind_date(notice: dict, days: int = 3) -> str | None:
    """ISO reminder date (deadline - days), or None when the notice has no deadline. The inbox shows it and [알림일] lines must carry it."""
    end = notice.get("end") or ""
    return (date.fromisoformat(end[:10]) - timedelta(days=days)).isoformat() if end else None


def _numbers(text: str) -> list[tuple[str, str]]:
    """(number, unit) pairs; commas and spaces are ignored and leading zeros dropped (09:00 == 9시)."""
    return [(re.sub(r"^0+(?=\d)", "", n.replace(",", "").rstrip(".")), re.sub(r"\s", "", u or "")) for n, u in _NUM.findall(text)]


def validate(draft: str, lines: dict[int, str], evidence: list[dict] | None = None, remind: str | None = None) -> list[str]:
    """Return a list of problems (empty = ok). Checks: cited line exists, has an evidence quote found in it (skipped when evidence
    is None: the verdict is not out yet at submit time), no body line lacks a citation, every number in a cited line appears in
    the notice lines it cites, and a [알림일] line contains the reminder date. Headings and blank lines are exempt."""
    problems: list[str] = []
    quotes: dict[int, list[str]] = {}
    for ev in evidence or []:
        quotes.setdefault(int(ev["line"]), []).append(_norm(ev["quote"]))
    for ev in evidence or []:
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
        elif evidence is not None and n not in quotes:
            problems.append(f"[L{n}] has no evidence quote")
    for raw in draft.splitlines():
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        if REMIND in s:  # computed line: no notice line to compare with, but it must state the computed date
            if not remind or remind not in s:
                problems.append(f"{REMIND} line must contain the reminder date {remind}: {s[:40]!r}")
            continue
        ids = [int(n) for n in _CITE.findall(s)]
        if not ids:
            problems.append(f"uncited line: {s[:40]!r}")
            continue
        src = " ".join(lines.get(n, "") for n in ids)
        have = _numbers(src)
        dotted = {re.sub(r"^0+(?=\d)", "", part) for seq in re.findall(r"\d+(?:\.\d+)+", src) for part in seq.split(".")}  # "2026.12.20" is a date, not a decimal
        bare = {h[0] for h in have} | dotted
        for num, unit in _numbers(_LEAD.sub("", _CITE.sub("", s))):
            if (num, unit) not in have if unit else not all(part in bare for part in num.split(".")):
                src = "; ".join(f"L{n}={lines.get(n, '')[:50]!r}" for n in ids)  # show the cited text so the fix can move the number to the right line
                problems.append(f"number {num}{unit} is not in cited line(s) {src}: {s[:40]!r}")
    return problems


def check_files(out_dir: str | Path, notice: dict, evidence: list[dict] | None = None) -> list[str]:
    """validate() over draft.md and checklist.md in out_dir; a missing file is a problem. Problems are prefixed with the file name."""
    lines, remind, probs = notice_lines(notice), remind_date(notice), []
    for name in FILES:
        f = Path(out_dir) / name
        found = validate(f.read_text(encoding="utf-8"), lines, evidence, remind) if f.is_file() else ["missing"]
        probs += [f"{name}: {p}" for p in found]
    return probs


def main(argv: list[str]) -> int:
    """Check every <id>-files/<event_id>/ under a records dir against the notice of <id>.jsonl's record for that event."""
    rdir, bad = Path(argv[0] if argv else ROOT / "records"), 0
    for files in sorted(rdir.glob("*-files")):
        recs = [json.loads(ln) for ln in (rdir / f"{files.name[:-6]}.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
        for d in sorted(p for p in files.iterdir() if p.is_dir() and any(r["event_id"] == p.name for r in recs)):
            r = next(r for r in recs if r["event_id"] == d.name)
            notice = json.loads((ROOT / "data" / "notices" / f"{r['notice_id']}.json").read_text(encoding="utf-8"))
            probs = check_files(d, notice, (r.get("verdict") or {}).get("evidence") or [])
            print(f"{d.relative_to(rdir)}: {len(probs)} violation(s)")
            for p in probs:
                print(f"  - {p}")
            bad += len(probs)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main(sys.argv[1:]))
