# -*- coding: utf-8 -*-
"""Trace record writer. Run: python tests/test_trace.py"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from oppagent.trace import RECORD_KEYS, write_record  # noqa: E402


def test_write_record_appends_full_schema():
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "r" / "run.jsonl"
        write_record(p, {"run_id": "r1", "event_id": "e1", "extra": 1})
        write_record(p, {"run_id": "r1", "event_id": "e2", "final_action": "silent"})
        rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]
        assert len(rows) == 2 and all(set(RECORD_KEYS) <= set(r) for r in rows)
        assert rows[0]["extra"] == 1 and rows[0]["ts"] and rows[1]["final_action"] == "silent"


if __name__ == "__main__":
    test_write_record_appends_full_schema()
    print("ok")
