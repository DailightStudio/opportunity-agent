# -*- coding: utf-8 -*-
"""Execution trace: a LangChain callback collecting tool calls and token usage, plus a JSONL record writer."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler

OUT_MAX = 500
RECORD_KEYS = (
    "run_id", "event_id", "profile", "gate", "tool_calls", "verdict", "guard_override",
    "approval", "final_action", "hold_reason", "files_written", "model", "ts",
)


class TraceHandler(BaseCallbackHandler):
    """Collects every tool call (name, args, truncated output) and summed token usage."""

    def __init__(self) -> None:
        self.tool_calls: list[dict] = []
        self.usage = {"input_tokens": 0, "output_tokens": 0}
        self._open: dict[Any, dict] = {}

    def on_tool_start(self, serialized, input_str, *, run_id, inputs=None, **kw):
        name = (serialized or {}).get("name") or kw.get("name") or "?"
        call = {"name": name, "args": inputs if inputs is not None else input_str, "output": None}
        self._open[run_id] = call
        self.tool_calls.append(call)

    def on_tool_end(self, output, *, run_id, **kw):
        call = self._open.pop(run_id, None)
        if call is not None:
            text = getattr(output, "content", output)
            call["output"] = str(text)[:OUT_MAX]

    def on_tool_error(self, error, *, run_id, **kw):
        call = self._open.pop(run_id, None)
        if call is not None:
            call["output"] = f"ERROR: {error}"[:OUT_MAX]

    def on_llm_end(self, response, **kw):
        for gens in response.generations:
            for g in gens:
                u = getattr(getattr(g, "message", None), "usage_metadata", None) or {}
                self.usage["input_tokens"] += u.get("input_tokens", 0)
                self.usage["output_tokens"] += u.get("output_tokens", 0)


def write_record(path: str | Path, rec: dict) -> dict:
    """Append one JSON line; missing schema keys are filled with None so every record has the same shape."""
    full = {k: rec.get(k) for k in RECORD_KEYS}
    full.update({k: v for k, v in rec.items() if k not in full})
    full["ts"] = full["ts"] or datetime.now(timezone.utc).isoformat(timespec="seconds")
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(full, ensure_ascii=False, default=str) + "\n")
    return full
